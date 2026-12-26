"""History, cost, timed holds, scenes, room sensors, health checks and the Home Assistant bridge."""
import datetime as dt, json, os, sys, threading, time
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import main as m, store, features as fx
from test_app import env, make, MOCK  # noqa: F401  (fixtures and helpers)


def writes(env):
    """set_zone/set_system calls the mock panel received."""
    p = env / "mock.json"
    return [a for a in json.load(open(p))["log"] if a and a[0] in ("set_zone", "set_system")] if p.exists() else []


# ---------------------------------------------------------------- store / cost
def test_runtime_accumulates_and_filter_counter(env):
    c = make(env); c.poll_once()
    st = c.status
    c._last_rt = None
    t0 = 1_700_000_000.0
    c._record(st, t0); c._record(st, t0 + 30); c._record(st, t0 + 60)
    rows = {k: s for _h, k, s in c.history.runtime_rows(t0 - 10, t0 + 100)}
    assert rows["fan"] == 60 and rows["heat"] == 60            # mock: compressor + fan on, Auto leaning to heat
    assert c.history.counter("filter_fan_s") >= 60


def test_gaps_are_not_counted_as_runtime(env):
    c = make(env); c.poll_once(); c._last_rt = None
    t0 = 1_700_000_000.0
    c._record(c.status, t0); c._record(c.status, t0 + 3 * 3600)   # panel was unreachable for 3 h
    assert sum(s for _h, k, s in c.history.runtime_rows(t0 - 10, t0 + 4 * 3600) if k == "fan") <= c.poll_seconds * 2 + 5


def test_history_series_downsamples_and_marks_runs(env):
    h = store.History(":memory:")
    st = {"zones": [{"temperature": 70, "heat_setpoint": 68, "cool_setpoint": 76, "damper_position": 40}],
          "outside_temp": 50, "system_mode": "Heat", "compressor": 1, "fan": 1}
    for i in range(600):
        h.sample(1_700_000_000 + i * 300, st, [("office", 71.5, 40)])
    s = h.series(1, 1_700_000_000, 1_700_000_000 + 600 * 300, sensors=["office"], limit=100)
    assert len(s["zone"]) <= 101 and len(s["rooms"]["office"]) <= 101
    assert s["runs"] and s["runs"][0][2] == "heat"


def test_energy_cost_with_peak_window():
    e = store.Energy({"price_kwh": 0.10, "peak_start": "15:00", "peak_end": "20:00", "peak_price": 0.30,
                      "kw_cool": 3.0, "kw_fan": 0.5})
    day = dt.datetime(2026, 7, 1)
    off, peak = day.replace(hour=10).timestamp(), day.replace(hour=16).timestamp()
    out = e.summarize([(off, "cool", 3600), (peak, "cool", 3600), (peak, "fan", 3600)])
    assert out["total"]["kwh"] == pytest.approx(3 + 3 + 0.5)
    assert out["total"]["cost"] == pytest.approx(3 * .10 + 3 * .30 + .5 * .30)
    assert out["configured"] and not out["total"]["partial"]


def test_energy_without_settings_reports_hours_only_and_flags_partial():
    out = store.Energy().summarize([(1_700_000_000, "cool", 7200)])
    assert out["total"]["cool_h"] == 2 and out["total"]["cost"] == 0 and out["total"]["partial"] and not out["configured"]


def test_energy_gas_backup_uses_therms():
    e = store.Energy({"aux_fuel": "gas", "therms_aux": 1.0, "price_therm": 1.50})
    assert e.summarize([(1_700_000_000, "aux", 3600)])["total"]["cost"] == pytest.approx(1.5)


@pytest.mark.parametrize("bad", [{"price_kwh": -1}, {"price_kwh": "x"}, {"peak_start": "15:00"},
                                 {"peak_start": "25:00", "peak_end": "26:00", "peak_price": 1}, {"aux_fuel": "coal"}])
def test_energy_settings_are_validated(env, bad):
    c = make(env)
    with pytest.raises(m.ValidationError): c.set_energy(bad)


def test_energy_settings_persist(env):
    c = make(env); c.set_energy({"price_kwh": 0.12, "kw_cool": 3.5})
    assert make(env).energy.s["price_kwh"] == 0.12


def test_runtime_summary_has_one_row_per_day(env):
    c = make(env)
    s = c.runtime_summary(7)
    assert len(s["days"]) == 7 and s["days"][-1]["day"] == dt.date.today().strftime("%Y-%m-%d")


# ---------------------------------------------------------------- timed holds
def test_timed_hold_sets_timer_and_expires_back_to_schedule(env):
    c = make(env); c.poll_once()
    c.set_zone(1, 72, 76, "hold", for_minutes=90)
    assert 5300 < c.timers.remaining()["1"] <= 5400
    assert c.status["zones"][0]["hold"]
    c.timers.t[1] = time.time() - 1                    # time is up
    c.run_automation()
    z = c.status["zones"][0]
    assert not z["hold"] and not z["temporary"] and "1" not in c.timers.remaining()


def test_timed_hold_survives_restart(env):
    c = make(env); c.poll_once(); c.set_zone(2, mode="hold", for_minutes=30)
    assert "2" in make(env).timers.remaining()


def test_manual_change_cancels_timer(env):
    c = make(env); c.poll_once(); c.set_zone(1, mode="hold", for_minutes=60)
    c.set_zone(1, 70, 76)                              # plain change, no timer
    assert c.timers.remaining() == {}


def test_expired_timer_does_not_clobber_a_zone_already_released(env):
    c = make(env); c.poll_once(); c.set_zone(1, mode="hold", for_minutes=60)
    c.set_zone(1, mode="temp", heat=70)                # cancels the timer and drops hold
    c.timers.t[1] = time.time() - 1
    n = len(writes(env)); c.run_automation()
    assert len(writes(env)) == n and c.timers.remaining() == {}


def test_timed_hold_validation(env):
    c = make(env); c.poll_once()
    for kw in (dict(for_minutes=0), dict(for_minutes=2000), dict(for_minutes="x"), dict(for_minutes=60, mode="temp"),
               dict(for_minutes=60, mode="resume"), dict(for_minutes=True)):
        with pytest.raises(m.ValidationError): c.set_zone(1, **kw)


def test_timer_runs_even_with_autonomy_off(env):
    c = make(env); c.poll_once(); c.set_zone(1, mode="hold", for_minutes=5)
    c.autonomy = False; c.timers.t[1] = time.time() - 1; c.run_automation()
    assert not c.status["zones"][0]["hold"]


# ---------------------------------------------------------------- scenes
SCENE = {"name": "Guests", "mode": "hold", "for_minutes": 240, "zones": {"1": {"heat": 70, "cool": 75}, "3": {"heat": 70, "cool": 75}, "4": {"heat": 66}}}


def test_scene_save_apply_and_persist(env):
    c = make(env); c.poll_once(); c.set_scenes([SCENE])
    c.apply_scene("guests")
    zs = c.status["zones"]
    assert (zs[0]["heat_setpoint"], zs[2]["cool_setpoint"], zs[3]["heat_setpoint"]) == (70, 75, 66)
    assert all(zs[i]["hold"] for i in (0, 2, 3)) and not zs[1]["hold"]
    assert set(c.timers.remaining()) == {"1", "3", "4"} and c.last_scene == "Guests"
    assert make(env).scenes.names() == ["Guests"]


def test_scene_groups_identical_zones_into_one_write(env):
    c = make(env); c.poll_once(); c.set_scenes([SCENE]); n = len(writes(env)); c.apply_scene("Guests")
    assert len(writes(env)) - n == 2               # zones 1+3 together, zone 4 alone


@pytest.mark.parametrize("bad", [
    [{"name": "", "zones": {"1": {"heat": 70}}}], [{"name": "A", "zones": {}}],
    [{"name": "A", "zones": {"9": {"heat": 70}}}], [{"name": "A", "zones": {"1": {}}}],
    [{"name": "A", "zones": {"1": {"heat": 90}}}], [{"name": "A", "zones": {"1": {"heat": 72, "cool": 73}}}],
    [{"name": "A", "mode": "temp", "for_minutes": 30, "zones": {"1": {"heat": 70}}}],
    [{"name": "A", "zones": {"1": {"heat": 70}}}, {"name": "a", "zones": {"1": {"heat": 70}}}],
    "nope"])
def test_scene_validation(env, bad):
    with pytest.raises(m.ValidationError): make(env).set_scenes(bad)


def test_scene_blocked_by_away_and_read_only(env):
    c = make(env); c.poll_once(); c.set_scenes([SCENE]); c.set_away(True)
    with pytest.raises(m.ValidationError, match="Away"): c.apply_scene("Guests")
    ro = make(env, read_only=True)
    with pytest.raises(m.ReadOnlyError): ro.apply_scene("Guests") if ro.scenes.items else (_ for _ in ()).throw(m.ReadOnlyError())
    with pytest.raises(m.ValidationError, match="no scene"): c.apply_scene("Nope")


# ---------------------------------------------------------------- room sensors and rules
def test_room_sensor_ingest_and_staleness():
    s = fx.RoomSensors([{"id": "Office", "name": "Office (ThermoPro)", "zone": 4}])
    now = 1000.0
    s.update("office", temp=71.5, humidity=44, now=now)
    assert s.reading("office", now + 60) == 71.5 and s.reading("office", now + 3600) is None
    assert s.for_zone(4) == ["office"]
    for bad in (dict(temp=500), dict(humidity=150)):
        with pytest.raises(ValueError): s.update("office", **bad)
    with pytest.raises(ValueError): s.update("x", occupied="maybe")


def test_vacancy_minutes_count_from_the_change():
    s = fx.RoomSensors(); s.update("o", occupied=True, now=0); s.update("o", occupied=False, now=600)
    assert s.vacant_minutes("o", 600 + 1800) == pytest.approx(30)
    s.update("o", occupied=False, now=900)                      # repeat reports don't reset it
    assert s.vacant_minutes("o", 3000) == pytest.approx(40)
    s.update("o", occupied=True, now=2500); assert s.vacant_minutes("o", 2600) is None


def _rule_ctl(env, when, then=None):
    cfg = {"automation": {"rules": [{"name": "r", "when": when, "then": then or {"zones": [4], "heat": 64, "cool": 80, "mode": "hold"},
                                     "resume_on_exit": True}]}}
    c = make(env, cfg=cfg); c.poll_once(); return c


def test_vacant_rule_sets_back_the_zone_and_restores_it(env):
    c = _rule_ctl(env, {"vacant_for": {"sensor": "office", "minutes": 30}})
    c.sensors.update("office", occupied=True); c.run_automation()          # first sight: records state
    c.sensors.update("office", occupied=False, now=time.time() - 40 * 60); c.sensors.data["office"]["changed"] = time.time() - 40 * 60
    c.run_automation()
    z = c.status["zones"][3]; assert z["hold"] and z["heat_setpoint"] == 64
    c.sensors.update("office", occupied=True); c.run_automation()
    assert not c.status["zones"][3]["hold"]


def test_room_temperature_rule(env):
    c = _rule_ctl(env, {"room_below": {"sensor": "den", "temp": 66}}, {"zones": [1], "heat": 72, "cool": 78, "mode": "temp"})
    c.sensors.update("den", temp=70); c.run_automation()
    c.sensors.update("den", temp=64); c.run_automation()
    assert c.status["zones"][0]["heat_setpoint"] == 72


def test_rule_with_unknown_sensor_never_fires_and_bad_rule_is_ignored(env):
    c = _rule_ctl(env, {"occupied": "ghost"}); c.run_automation(); c.run_automation()
    assert not c.status["zones"][3]["hold"]
    bad = make(env, cfg={"automation": {"rules": [{"name": "b", "when": {"vacant_for": {}}, "then": {"heat": 64}}]}})
    assert bad.rules == []


# ---------------------------------------------------------------- health
class Spy:
    def __init__(self, c):
        self.events, self.pushed = [], []
        c.event_listeners.append(lambda *a: self.events.append(a))
        c.notifier = m.Notifier("t", "u", sender=self.pushed.append)


def _status(c, **zone):
    st = json.loads(json.dumps(c.status)); st["zones"][0].update(zone); return st


def test_zone_not_reaching_setpoint_alerts_after_the_delay_and_clears(env):
    c = make(env); c.poll_once(); spy = Spy(c); t0 = 1_700_000_000.0
    hot = _status(c, temperature=85, damper_position=60)
    c.health.check(hot, t0); assert not c.health.issues
    c.health.check(hot, t0 + 119 * 60); assert not c.health.issues
    c.health.check(hot, t0 + 121 * 60)
    assert "offrange:1" in c.health.issues
    c.notifier.drain(); assert len(spy.pushed) == 1 and "setpoint" in spy.pushed[0]["title"]
    assert spy.events[0][0] == "health_issue"
    c.health.check(hot, t0 + 125 * 60); c.notifier.drain(); assert len(spy.pushed) == 1       # no repeat
    c.health.check(_status(c, temperature=76), t0 + 130 * 60)
    assert not c.health.issues and spy.events[-1][0] == "health_cleared"


def test_changing_a_setpoint_restarts_the_clock(env):
    c = make(env); c.poll_once(); t0 = 1_700_000_000.0
    c.health.check(_status(c, temperature=85), t0)
    c.health.check(_status(c, temperature=85, cool_setpoint=74), t0 + 3 * 3600)    # user lowered it
    assert not c.health.issues


def test_vents_closed_while_calling(env):
    c = make(env); c.poll_once(); t0 = 1_700_000_000.0
    st = _status(c, temperature=80, damper_position=0)
    c.health.check(st, t0); c.health.check(st, t0 + 46 * 60)
    assert "damper:1" in c.health.issues


def test_short_cycling_and_long_run(env):
    c = make(env); c.poll_once(); t0 = 1_700_000_000.0
    on, off = _status(c), _status(c); on["compressor"], off["compressor"] = 1, 0
    off["system_mode"] = on["system_mode"] = "Cool"
    c.health.check(off, t0)
    for i in range(5):
        c.health.check(on, t0 + 60 + i * 400); c.health.check(off, t0 + 200 + i * 400)
    assert "cycling" in c.health.issues
    c.health.check(off, t0 + 3 * 3600); assert "cycling" not in c.health.issues
    c.health.check(on, t0 + 4 * 3600); c.health.check(on, t0 + 15 * 3600)
    assert "longrun" in c.health.issues


def test_panel_clock_drift_parsing_and_alert(env):
    now = dt.datetime(2026, 12, 21, 10, 0)                     # a Monday
    assert fx.clock_drift_minutes("Mon 10:07am", now) == 7
    assert fx.clock_drift_minutes("Mon 9:55am", now) == -5
    assert fx.clock_drift_minutes("Sun 11:58pm", dt.datetime(2026, 12, 21, 0, 1)) == -3     # across the week wrap
    assert fx.clock_drift_minutes("nonsense", now) is None
    c = make(env); c.poll_once(); t0 = 1_700_000_000.0
    c.health._since.clear()                                    # forget the real-time poll above
    st = _status(c); st["system_time"] = dt.datetime.fromtimestamp(t0 + 3600).strftime("%a %-I:%M%p").lower()
    c.health.check(st, t0); assert "clock" not in c.health.issues       # needs to persist
    c.health.check(st, t0 + 16 * 60); assert "clock" in c.health.issues


def test_clock_autosync_when_enabled(env):
    c = make(env, cfg={"health": {"clock_autosync": True}}); c.poll_once()
    c.health.issues["clock"] = {"id": "clock", "kind": "clock", "msg": "", "title": "x", "since": 0, "zone": None}
    c.health.automation()
    assert [a[0] for a in json.load(open(env / "mock.json"))["log"]][-1:] == ["sync_time"]


def test_filter_reminder_and_reset(env):
    c = make(env, cfg={"health": {"filter_hours": 10}}); c.poll_once(); t0 = 1_700_000_000.0
    c.history.counter_add("filter_fan_s", 11 * 3600)
    c.health.check(_status(c), t0); assert "filter" in c.health.issues
    c.health.filter_reset(); assert "filter" not in c.health.issues and c.history.counter("filter_fan_s") == 0


def test_health_never_breaks_polling(env):
    c = make(env); c.health.check = lambda *a: 1 / 0
    assert c.poll_once() and c.status


# ---------------------------------------------------------------- Home Assistant bridge
class FakeClient:
    def __init__(self): self.sent = []
    def publish(self, topic, payload=None, retain=False): self.sent.append((topic, payload, retain))
    def subscribe(self, *a): pass


class Msg:
    def __init__(self, topic, payload, retain=False): self.topic, self.payload, self.retain = topic, str(payload).encode(), retain


def bridge(c):
    b = m.MqttBridge.__new__(m.MqttBridge)
    b.ctl, b.p = c, "czii"; b.dev = {"identifiers": ["czii_controller"], "name": "ComfortZone II"}
    b._pending, b._timers, b._pend_lock = {}, {}, threading.Lock()
    b._cache, b._sig, b._dyn = {}, None, set(); b.c = FakeClient()
    c.listeners.append(b.publish_state); c.event_listeners.append(b.publish_event)
    return b


def topics(b): return {t: (json.loads(p) if t.startswith("homeassistant") and p else p) for t, p, _r in b.c.sent}


def test_discovery_publishes_the_new_entities(env):
    c = make(env); c.poll_once(); c.set_scenes([SCENE]); c.set_presence("Alex", True); b = bridge(c)
    b._discovery(); b.publish_state(); t = topics(b)
    for k in ("homeassistant/climate/czii_zone1/config", "homeassistant/sensor/czii_humidity/config",
              "homeassistant/binary_sensor/czii_compressor/config", "homeassistant/binary_sensor/czii_panel_ok/config",
              "homeassistant/binary_sensor/czii_problem/config", "homeassistant/event/czii_events/config",
              "homeassistant/button/czii_filter_reset/config", "homeassistant/select/czii_scene/config",
              "homeassistant/binary_sensor/czii_person_alex/config", "homeassistant/sensor/czii_zone1_vents/config",
              "homeassistant/sensor/czii_cost_today/config"):
        assert k in t, k
    assert t["homeassistant/climate/czii_zone1/config"]["action_topic"] == "czii/zone/1/action"
    assert t["homeassistant/select/czii_scene/config"]["options"] == ["Guests"]
    assert t["homeassistant/event/czii_events/config"]["event_types"][0] == "weather_active"
    assert "czii/zone/1/preset" in t and t["czii/equipment"] in ("heating", "cooling", "backup heat", "fan only", "idle")
    assert t["czii/panel_ok"] == "ON" and t["czii/problem"] == "OFF"
    # unchanged values are not republished
    n = len(b.c.sent); b.publish_state(); assert len(b.c.sent) == n


def test_removed_scene_removes_its_entity(env):
    c = make(env); c.poll_once(); c.set_scenes([SCENE]); b = bridge(c); b._discovery(); b.publish_state()
    c.set_scenes([]); b.publish_state()
    assert ("homeassistant/select/czii_scene/config", "", True) in b.c.sent


def test_events_are_published_for_alerts(env):
    c = make(env); c.poll_once(); b = bridge(c)
    c.set_away(True, source="mqtt")
    ev = [json.loads(p) for t, p, r in b.c.sent if t == "czii/event"]
    assert ev and ev[0]["event_type"] == "away_on" and not [r for t, p, r in b.c.sent if t == "czii/event" and r]


def test_ha_commands(env):
    c = make(env); c.poll_once(); c.set_scenes([SCENE]); b = bridge(c)
    b._on_message(None, None, Msg("czii/zone/2/hold_for/set", 45)); assert c.status["zones"][1]["hold"] and "2" in c.timers.remaining()
    b._on_message(None, None, Msg("czii/zone/2/hold_for/set", 0)); assert not c.status["zones"][1]["hold"]
    b._on_message(None, None, Msg("czii/zone/3/preset/set", "hold")); assert c.status["zones"][2]["hold"]
    b._on_message(None, None, Msg("czii/zone/3/preset/set", "none")); assert not c.status["zones"][2]["hold"]
    b._on_message(None, None, Msg("czii/scene/set", "Guests")); assert c.last_scene == "Guests"
    b._on_message(None, None, Msg("czii/presence/Alex/set", "not_home")); assert c.presence == {"Alex": False}
    b._on_message(None, None, Msg("czii/sensor/office/temp", "71.2", retain=True)); assert c.sensors.reading("office") == 71.2
    b._on_message(None, None, Msg("czii/occupancy/office/set", "OFF")); assert c.sensors.data["office"]["occupied"] is False
    c.history.counter_add("filter_fan_s", 99); b._on_message(None, None, Msg("czii/filter/reset", "PRESS"))
    assert c.history.counter("filter_fan_s") == 0


def test_ha_bad_commands_are_logged_not_raised(env):
    c = make(env); c.poll_once(); b = bridge(c)
    for t, v in (("czii/zone/1/hold_for/set", "banana"), ("czii/zone/1/preset/set", "weird"), ("czii/scene/set", "none"),
                 ("czii/presence/Alex/set", "maybe"), ("czii/sensor/x/temp", "9999"), ("czii/zone/9/hold_for/set", 5)):
        b._on_message(None, None, Msg(t, v))
    assert sum(1 for e in c.events if e["source"] == "mqtt") == 6


def test_retained_commands_are_still_ignored(env):
    c = make(env); c.poll_once(); b = bridge(c)
    b._on_message(None, None, Msg("czii/away/set", "ON", retain=True)); b._on_message(None, None, Msg("czii/presence/Alex/set", "home", retain=True))
    assert not c.away and not c.presence


# ---------------------------------------------------------------- HTTP API
def test_api_endpoints(env):
    c = make(env); c.poll_once(); cl = m.create_app(c).test_client()
    j = lambda r: (r.status_code, r.get_json())
    assert j(cl.post("/api/scenes", json={"scenes": [SCENE]}))[0] == 200
    assert j(cl.post("/api/scene/apply", json={"name": "Guests"}))[0] == 200
    assert cl.get("/api/status").get_json()["timers"]
    assert j(cl.post("/api/zone", json={"zone": 2, "mode": "hold", "for_minutes": 30}))[0] == 200
    assert cl.post("/api/zone", json={"zone": 2, "mode": "temp", "for_minutes": 30}).status_code == 400
    assert j(cl.post("/api/sensor", json={"id": "Office", "temp": 70.1, "occupied": "ON"}))[1]["sensors"][0]["id"] == "office"
    assert cl.post("/api/sensor", json={"temp": 70}).status_code == 400
    assert cl.post("/api/sensor", json={"id": "o", "temp": 999}).status_code == 400
    c.record = c._record(c.status, time.time())
    h = cl.get("/api/history?hours=6&zone=1").get_json(); assert h["zone_n"] == 1 and "runs" in h
    assert cl.get("/api/history?hours=abc").status_code == 400
    r = cl.get("/api/runtime?days=3").get_json(); assert len(r["days"]) == 3 and "configured" in r
    assert cl.post("/api/energy", json={"price_kwh": 0.12, "kw_cool": 3}).status_code == 200
    assert cl.post("/api/energy", json={"price_kwh": -3}).status_code == 400
    assert cl.post("/api/filter/reset", json={}).status_code == 200


def test_read_only_still_allows_non_panel_settings_but_not_scenes_apply(env):
    c = make(env, read_only=True); c.poll_once(); cl = m.create_app(c).test_client()
    assert cl.post("/api/scenes", json={"scenes": [SCENE]}).status_code == 200
    assert cl.post("/api/scene/apply", json={"name": "Guests"}).status_code == 403
    assert cl.post("/api/energy", json={"price_kwh": 0.1}).status_code == 200
    assert cl.post("/api/zone", json={"zone": 1, "mode": "hold", "for_minutes": 30}).status_code == 403


# ---------------------------------------------------------------- Home Assistant files
import yaml as _yaml
from app import ha as _ha


class _Loader(_yaml.SafeLoader):
    pass


_Loader.add_constructor("!input", lambda l, n: {"__input__": l.construct_scalar(n)})


def test_blueprints_are_valid_and_every_input_is_declared():
    names = _ha.blueprint_names()
    assert len(names) >= 5
    for n in names:
        doc = _yaml.load(open(os.path.join(_ha.BLUEPRINTS, n + ".yaml"), encoding="utf-8"), Loader=_Loader)
        bp = doc["blueprint"]
        assert bp["domain"] == "automation" and bp["name"].startswith("ComfortZone II") and bp["description"]
        declared = set(bp["input"])
        used = set()
        def walk(x):
            if isinstance(x, dict):
                if "__input__" in x: used.add(x["__input__"])
                for v in x.values(): walk(v)
            elif isinstance(x, list):
                for v in x: walk(v)
        walk({k: v for k, v in doc.items() if k != "blueprint"})
        assert used <= declared, (n, used - declared)
        assert declared <= used, (n, "declared but never used:", declared - used)
        assert "triggers" in doc and "actions" in doc


def test_dashboard_entity_ids_follow_home_assistant_naming(env):
    assert _ha.ha_slug("Children's Rooms") == "children_s_rooms"
    assert _ha.ha_slug("Alex's Office/Sunroom") == "alex_s_office_sunroom"
    assert _ha.eid("sensor", "Forecast low (24 h)") == "sensor.comfortzone_ii_forecast_low_24_h"
    d = _yaml.safe_load(_ha.dashboard(["Living Room", "Children's Rooms"]))
    text = _yaml.safe_dump(d)
    assert "climate.comfortzone_ii_children_s_rooms" in text and "select.comfortzone_ii_scene" in text
    assert d["views"][0]["cards"]
    assert "select.comfortzone_ii_scene" not in _ha.dashboard(["A"], scenes=False)


def test_ha_files_are_served(env):
    c = make(env); c.poll_once(); cl = m.create_app(c).test_client()
    r = cl.get("/ha/dashboard.yaml"); assert r.status_code == 200 and b"climate.comfortzone_ii_zone_1" in r.data
    r = cl.get("/ha/blueprints/czii_presence_from_person.yaml"); assert r.status_code == 200 and b"mqtt.publish" in r.data
    assert cl.get("/ha/blueprints/nope.yaml").status_code == 404
    assert cl.get("/ha/blueprints/..%2Fmain.yaml").status_code == 404


# ---- a slow panel read must not make a fresh write flicker back -------------------------
def test_stale_read_does_not_undo_a_recent_write(env):
    c = make(env); c.poll_once()
    c.last_write = time.time()
    c._remember_writes([4], [("heat", 66)], c.last_write)   # what set_zone does when the write finishes
    assert c.status["zones"][3]["heat_setpoint"] == 66   # shown at once, before any re-read
    # a read that began BEFORE the write finished returns the old value ...
    old = json.loads(json.dumps(c.status)); old["zones"][3]["heat_setpoint"] = 68
    with c.state_lock:
        c._apply_recent_writes(old, started=c.last_write - 5, now=time.time())
    assert old["zones"][3]["heat_setpoint"] == 66        # ... and is corrected
    # a read that began AFTER the write is the truth, even if the panel refused the change
    fresh = json.loads(json.dumps(old)); fresh["zones"][3]["heat_setpoint"] = 68
    with c.state_lock:
        c._apply_recent_writes(fresh, started=c.last_write + 1, now=time.time())
    assert fresh["zones"][3]["heat_setpoint"] == 68 and not c.recent_writes


def test_recent_writes_expire(env):
    c = make(env); c.poll_once()
    c.last_write = time.time()
    c._remember_writes([1], [("cool", 79)], c.last_write)
    st = json.loads(json.dumps(c.status)); st["zones"][0]["cool_setpoint"] = 75
    with c.state_lock:
        c._apply_recent_writes(st, started=c.last_write - 1, now=c.last_write + 121)
    assert st["zones"][0]["cool_setpoint"] == 75         # a write that never took effect is forgotten


def test_write_does_not_wait_for_the_verifying_read(env, monkeypatch):
    c = make(env); c.poll_once(); c.verify_async = True
    started = []
    import threading
    gate = threading.Event()
    orig = c.poll_once
    def slow():
        started.append(1); gate.wait(5); return orig()
    monkeypatch.setattr(c, "poll_once", slow)
    t0 = time.time(); c.set_zone(2, heat=67)
    assert time.time() - t0 < 2                          # returned while the read is still running
    assert c.status["zones"][1]["heat_setpoint"] == 67
    gate.set()
    for _ in range(50):
        if not c._verifying.locked(): break
        time.sleep(0.05)
    assert started and c.status["zones"][1]["heat_setpoint"] == 67


# ---- which zones are actually being conditioned (card shading, HA action) ----------------
def _st(system="Auto", mode="Cool", compressor=0, aux=0, fan=0, dampers=(100, 0, 40, 0)):
    return {"system_mode": system, "effective_mode": mode, "compressor": compressor, "aux_heat": aux, "fan": fan,
            "zones": [{"temperature": 72, "heat_setpoint": 68, "cool_setpoint": 76, "damper_position": d} for d in dampers]}


def test_zone_actions_need_running_equipment_and_open_vents():
    assert store.zone_actions(_st(compressor=1, fan=1)) == ["cooling", "idle", "cooling", "idle"]
    assert store.zone_actions(_st(mode="Heat", compressor=1, fan=1)) == ["heating", "idle", "heating", "idle"]
    assert store.zone_actions(_st(compressor=0)) == ["idle"] * 4            # vents open but nothing running
    assert store.zone_actions(_st(mode="Heat", aux=1, fan=1)) == ["heating", "idle", "heating", "idle"]
    assert store.zone_actions(_st(fan=1)) == ["fan", "idle", "fan", "idle"]  # air moving, no conditioning
    assert store.zone_actions(_st(system="Off", compressor=1)) == ["off"] * 4
    assert store.zone_actions({}) == []


def test_snapshot_carries_zone_actions(env):
    c = make(env); c.poll_once()
    s = c.snapshot()
    assert len(s["zone_actions"]) == 4 and set(s["zone_actions"]) <= {"cooling", "heating", "fan", "idle", "off"}


def test_follow_schedule_clears_out_as_well(env):
    c = make(env); c.poll_once()
    c.set_zone(2, out=True); c.set_zone(2, hold=True)
    z = c.status["zones"][1]; assert z["out"] and z["hold"]
    c.set_zone(2, mode="resume")
    z = c.status["zones"][1]
    assert not (z["out"] or z["hold"] or z["temporary"])


def test_ha_sees_a_requested_change_at_once_and_is_corrected_if_refused(env):
    c = make(env); c.poll_once(); b = bridge(c); b.publish_state(); b.c.sent.clear()
    b._on_message(None, None, Msg("czii/zone/1/heat/set", 71))
    assert ("czii/zone/1/heat", "71", True) in b.c.sent or ("czii/zone/1/heat", "71", False) in b.c.sent   # echoed before any write
    for t in b._timers.values(): t.cancel()
    # a refused change (out of limits) goes back to the real value
    b.c.sent.clear(); b._pending[1] = {"heat": 99}; b._flush_setpoints(1)
    real = str(c.status["zones"][0]["heat_setpoint"])
    assert [x for x in b.c.sent if x[0] == "czii/zone/1/heat"][-1][1] == real
    # a preset is echoed too
    b.c.sent.clear(); b._on_message(None, None, Msg("czii/zone/2/preset/set", "hold"))
    assert any(x[0] == "czii/zone/2/preset" and x[1] == "hold" for x in b.c.sent)
    # read-only controllers do not pretend a change happened
    ro = make(env, read_only=True); ro.poll_once(); rb = bridge(ro); rb.publish_state(); rb.c.sent.clear()
    rb._on_message(None, None, Msg("czii/away/set", "ON"))
    assert not any(x[0] == "czii/away" and x[1] == "ON" for x in rb.c.sent)


def test_filter_reminder_defaults_to_the_panels_800_hours_and_shows_in_the_snapshot(env):
    c = make(env); c.poll_once()
    assert c.health.snapshot()["filter"]["limit"] == 800
    c.history.counter_set("filter_fan_s", 801 * 3600); c.health.check(c.status, time.time())
    assert any(i["kind"] == "filter" for i in c.snapshot()["health"]["issues"])   # what the header badge reads
