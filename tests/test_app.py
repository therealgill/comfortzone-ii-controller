import datetime as dt, json, os, sys, time
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import main as m

MOCK = os.path.join(os.path.dirname(__file__), "mock_cz2")

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_STATE", str(tmp_path / "mock.json"))
    monkeypatch.delenv("MOCK_FAIL", raising=False)
    return tmp_path

def make(env, read_only=False, cfg=None, raw=False):
    panel = m.Panel(MOCK, "/dev/null", "4")
    c = m.Controller(panel, cfg or {}, read_only, str(env / "state.json"), 30, raw)
    c.last_write = 0
    return c

def test_poll_and_snapshot(env):
    c = make(env); assert c.poll_once()
    s = c.snapshot()
    assert s["status"]["zones"][0]["heat_setpoint"] == 68 and s["autonomy"] is True
    assert "raw" not in s["status"]

def test_read_only_blocks_every_write(env):
    c = make(env, read_only=True); c.poll_once()
    for fn in (lambda: c.set_zone(1, heat=70), lambda: c.set_system(mode="heat"),
               lambda: c.set_away(True), lambda: c.sync_time(),
               lambda: c.set_time("mon", "10:00"),
               lambda: c.set_schedule(1, "all", "all", heat=66, cool=75)):
        with pytest.raises(m.ReadOnlyError): fn()
    assert not os.path.exists(env / "mock.json") or not json.load(open(env / "mock.json"))["log"]

def test_zone_validation(env):
    c = make(env); c.poll_once()
    for kw in (dict(heat=50), dict(heat=80), dict(cool=90), dict(heat=72, cool=73),
               dict(heat="x"), dict(heat=True), dict(mode="bogus"), dict()):
        with pytest.raises(m.ValidationError): c.set_zone(1, **kw)
    with pytest.raises(m.ValidationError): c.set_zone(9, heat=70)
    with pytest.raises(m.ValidationError): c.set_zone([1, "a"], heat=70)
    with pytest.raises(m.ValidationError): c.set_zone(1, heat=70, mode="resume")

def test_zone_write_and_modes(env):
    c = make(env); c.poll_once()
    c.set_zone([2, 3], heat=70, cool=78)             # defaults to temp
    z = c.status["zones"]
    assert z[1]["heat_setpoint"] == 70 and z[1]["temporary"] and not z[1]["hold"] and z[2]["cool_setpoint"] == 78
    c.set_zone(2, mode="hold"); assert c.status["zones"][1]["hold"] and not c.status["zones"][1]["temporary"]
    assert 2 in c.hold_since
    c.set_zone(2, mode="resume"); assert not c.status["zones"][1]["hold"] and 2 not in c.hold_since
    c.set_zone(1, out=True); assert c.status["zones"][0]["out"]
    c.set_zone(1, out=False, temp=True, hold=True)
    z0 = c.status["zones"][0]; assert z0["temporary"] and z0["hold"] and not z0["out"]
    with pytest.raises(m.ValidationError): c.set_zone(1, hold="on")

def test_one_sided_setpoint_checked_against_current(env):
    c = make(env); c.poll_once()          # 68 / 76
    with pytest.raises(m.ValidationError): c.set_zone(1, heat=74)   # 76-74 < gap 3
    c.set_zone(1, heat=73)

def test_system(env):
    c = make(env); c.poll_once()
    c.set_system(mode="heat", fan="always_on", all_zones=True)
    s = c.status; assert s["system_mode"] == "Heat" and s["fan_mode"] == "Always On" and s["all_mode"] == 1
    for kw in (dict(mode="x"), dict(fan="x"), dict(all_zones="yes"), dict()):
        with pytest.raises(m.ValidationError): c.set_system(**kw)

def test_schedules_roundtrip(env):
    c = make(env)
    s = c.get_schedules(refresh=True)
    assert s[1]["mon"]["wake"] == {"start": "06:00", "cool": 76, "heat": 68, "out": False}
    assert len(s) == 4 and len(s[4]) == 7
    c.set_schedule([1, 2], ["mon", "tue"], ["eve"], start="18:30", heat=66, cool=75)
    s = c.get_schedules(refresh=True)
    assert s[2]["tue"]["eve"] == {"start": "18:30", "cool": 75, "heat": 66, "out": False}
    assert s[3]["tue"]["eve"]["start"] == "17:00"
    c.set_schedule(1, "sun", "sleep", out=True)
    assert c.get_schedules(refresh=True)[1]["sun"]["sleep"]["out"] is True
    for kw in (dict(heat=66, out=True), dict(), dict(heat=50), dict(start="25:00"),
               dict(programs="bogus", heat=66), dict(days="funday", heat=66)):
        args = dict(zones=1, days="mon", programs="day"); args.update(kw)
        with pytest.raises(m.ValidationError): c.set_schedule(**args)
    with pytest.raises(m.ValidationError): c.set_schedule(1, "mon", "day", heat=74)  # 76-74 gap

def test_time(env):
    c = make(env); c.set_time("Mon", "7:05"); c.sync_time()
    with pytest.raises(m.ValidationError): c.set_time("xyz", "7:05")
    with pytest.raises(m.ValidationError): c.set_time("mon", "noon")

def test_away_and_autonomy_persist(env):
    c = make(env); c.poll_once()
    c.set_away(True)
    assert all(z["hold"] and z["heat_setpoint"] == 62 for z in c.status["zones"])
    c.set_autonomy(False)
    c2 = make(env); assert c2.away and not c2.autonomy
    c.set_away(False); assert not any(z["hold"] for z in c.status["zones"])

def test_panel_failure_marks_stale(env, monkeypatch):
    c = make(env); assert c.poll_once() and not c.is_stale()
    monkeypatch.setenv("MOCK_FAIL", "1"); c.panel.env["MOCK_FAIL"] = "1"
    assert not c.poll_once() and "serial timeout" in c.last_error
    assert c.status is not None                       # last good data kept
    c.last_ok = time.time() - 1000; assert c.is_stale()

RULE_CFG = {"limits": {}, "automation": {"enabled": True, "hold_max_hours": 1, "rules": [
    {"name": "night", "when": {"between": ["22:30", "05:30"]},
     "then": {"zones": [1, 2], "heat": 64, "cool": 78}, "resume_on_exit": True},
    {"name": "bad", "when": {"nonsense": 1}, "then": {}}]}}

def at(h, mi=0): return dt.datetime(2026, 12, 19, h, mi)   # a Saturday

def test_rules_edge_triggered_and_autonomy_gate(env):
    c = make(env, cfg=RULE_CFG); assert len(c.rules) == 1       # bad rule dropped
    c.poll_once()
    c.run_automation(at(23))                      # first sight: record, do not act
    assert c.status["zones"][0]["heat_setpoint"] == 68
    c.run_automation(at(12))                      # night -> day edge (resume)
    c.run_automation(at(23))                      # day -> night edge: apply
    assert c.status["zones"][0]["heat_setpoint"] == 64 and c.status["zones"][0]["temporary"]
    assert c.status["zones"][2]["heat_setpoint"] == 68
    n = len(c.events); c.run_automation(at(23, 30)); assert len(c.events) == n   # no repeat
    c.run_automation(at(6)); assert not c.status["zones"][0]["temporary"]        # resume_on_exit
    c.set_autonomy(False)
    n = len(c.events)
    c.run_automation(at(23)); c.run_automation(at(12)); c.run_automation(at(23, 5))
    assert len(c.events) == n                                  # autonomy off: nothing happens
    c.set_autonomy(True); n = len(c.events)
    c.run_automation(at(23, 10)); assert len(c.events) == n    # no stale burst after re-enable
    c.run_automation(at(7)); c.run_automation(at(23, 20))      # real transitions work again
    assert len(c.events) > n

def test_rules_read_only_logs_not_crashes(env):
    c = make(env, read_only=True, cfg=RULE_CFG); c.poll_once()
    c.run_automation(at(12)); c.run_automation(at(23))
    assert any("skipped" in e["msg"] for e in c.events)

def test_hold_timeout(env):
    c = make(env, cfg=RULE_CFG); c.poll_once()
    c.set_zone(1, mode="hold"); c.hold_since[1] = time.time() - 7200
    c.run_automation(at(12)); assert not c.status["zones"][0]["hold"]
    c.set_autonomy(False); c.set_zone(1, mode="hold"); c.hold_since[1] = time.time() - 7200
    c.run_automation(at(12)); assert c.status["zones"][0]["hold"]       # gated

def test_rules_suppressed_while_away(env):
    c = make(env, cfg=RULE_CFG); c.poll_once(); c.run_automation(at(12))
    c.set_away(True); c.run_automation(at(23))
    assert c.status["zones"][0]["heat_setpoint"] == 62

def test_raw_write_gate(env):
    c = make(env)
    with pytest.raises(m.ReadOnlyError): c.raw_write(1, 1, 18, [1, 2])
    c = make(env, raw=True); c.raw_write(1, 1, 18, [4, 12, 30, 0])
    with pytest.raises(m.ValidationError): c.raw_write(1, 1, 18, [300])
    assert "frame dump" in c.raw_read(1, 1) or c.raw_read(1, 1, 5)

def test_http_api(env):
    c = make(env); c.poll_once(); app = m.create_app(c).test_client()
    assert app.get("/healthz").json["ok"]
    assert app.get("/").status_code == 200
    r = app.post("/api/zone", json={"zone": 1, "heat": 70, "mode": "hold"}); assert r.status_code == 200
    assert r.json["status"]["zones"][0]["heat_setpoint"] == 70
    assert app.post("/api/zone", data="x=1").status_code == 400          # not JSON
    assert app.post("/api/zone", json={"zone": 1, "heat": 99}).status_code == 400
    assert app.post("/api/system", json={"mode": "cool", "all": False}).status_code == 200
    assert app.post("/api/autonomy", json={"autonomy": False}).json["autonomy"] is False
    assert app.post("/api/time", json={"sync": True}).status_code == 200
    assert app.get("/api/schedules").json["schedules"]["1"]["mon"]["day"]["start"] == "09:00"
    assert app.post("/api/schedule", json={"zones": 1, "days": "mon", "programs": "day", "heat": 67}).status_code == 200
    assert app.post("/api/raw/write", json={"dest": 1, "table": 1, "row": 1, "data": [1]}).status_code == 403
    ro = m.create_app(make(env, read_only=True)).test_client()
    assert ro.post("/api/zone", json={"zone": 1, "heat": 70}).status_code == 403
    assert ro.post("/api/autonomy", json={"autonomy": False}).status_code == 200

def test_basic_auth(env, monkeypatch):
    monkeypatch.setenv("WEB_USER", "alex"); monkeypatch.setenv("WEB_PASS", "pw")
    c = make(env); c.poll_once()
    app = m.create_app(c).test_client()
    assert app.get("/api/status").status_code == 401
    assert app.get("/healthz").status_code == 200
    import base64
    h = {"Authorization": "Basic " + base64.b64encode(b"alex:pw").decode()}
    assert app.get("/api/status", headers=h).status_code == 200
    h = {"Authorization": "Basic " + base64.b64encode(b"alex:no").decode()}
    assert app.get("/api/status", headers=h).status_code == 401


# ---------------------------------------------------------------- weather
def hourly(temps, start_offset=-1800):
    now = time.time()
    return [(int(now + start_offset + i * 3600), float(t)) for i, t in enumerate(temps)]

class FakeFetch:
    def __init__(self, temps): self.temps = temps; self.fail = False; self.calls = 0
    def __call__(self):
        self.calls += 1
        if self.fail: raise OSError("network down")
        return hourly(self.temps)

WX_CFG = {"weather": {"rules": [
    {"name": "Freeze", "zones": [1, 2], "when": {"forecast_low_below": 32, "lookahead_hours": 12, "margin": 3},
     "then": {"heat_floor": 70}},
    {"name": "Heat wave", "zones": [3], "when": {"forecast_high_above": 100},
     "then": {"cool_cap": 74}}]}}

def wmake(env, temps, **kw):
    f = FakeFetch(temps)
    ws = m.WeatherService(30.0, -91.0, fetcher=f); ws.refresh_if_due(force=True)
    c = make(env, cfg=kw.pop("cfg", WX_CFG), **kw); c.weather = ws; c.poll_once()
    return c, f

def test_weather_activates_floor_with_hold_and_releases(env):
    c, f = wmake(env, [45, 40, 30, 28, 33, 40])
    c.run_automation(at(12))
    z = c.status["zones"]
    assert z[0]["heat_setpoint"] == 70 and z[0]["hold"] and z[1]["hold"] and not z[2]["hold"]
    assert c.wx_owned == {1: (70, 76), 2: (70, 76)}
    n = len(c.events); c.run_automation(at(12)); assert len(c.events) == n      # steady: no spam
    f.temps = [40, 41, 42, 43, 44, 45]; c.weather.refresh_if_due(force=True)    # 40 < 32+3? no -> clears
    c.run_automation(at(12))
    assert not c.status["zones"][0]["hold"] and c.wx_owned == {}

def test_weather_hysteresis(env):
    c, f = wmake(env, [34, 34, 34])                # not < 32: stays off
    c.run_automation(at(12)); assert not c.wx_owned
    f.temps = [30, 31, 34]; c.weather.refresh_if_due(force=True); c.run_automation(at(12)); assert c.wx_owned
    f.temps = [34, 34, 34]; c.weather.refresh_if_due(force=True); c.run_automation(at(12))
    assert c.wx_owned                              # 34 < 32+3: still active
    f.temps = [36, 36, 36]; c.weather.refresh_if_due(force=True); c.run_automation(at(12))
    assert not c.wx_owned                          # 36 >= 35: released

def test_weather_never_lowers_and_respects_existing(env):
    c, f = wmake(env, [20, 20, 20])
    c.set_zone(1, heat=72, cool=78)                # already above the floor
    c.run_automation(at(12))
    assert c.status["zones"][0]["heat_setpoint"] == 72 and 1 not in c.wx_owned
    assert c.status["zones"][1]["heat_setpoint"] == 70      # raised

def test_weather_cool_cap(env):
    c, f = wmake(env, [95, 101, 99])
    c.run_automation(at(15))
    z = c.status["zones"][2]
    assert z["cool_setpoint"] == 74 and z["hold"] and z["heat_setpoint"] == 68

def test_weather_manual_change_is_respected_and_not_released(env):
    c, f = wmake(env, [20, 20, 20]); c.run_automation(at(12))
    c.set_zone(1, heat=71, mode="hold")           # a person changes zone 1 (not our 70)
    c.run_automation(at(12))
    assert 1 in c.wx_manual
    c.set_zone(1, heat=69, mode="hold"); c.run_automation(at(12))
    assert c.status["zones"][0]["heat_setpoint"] == 69      # we do not fight back
    f.temps = [50, 50, 50]; c.weather.refresh_if_due(force=True); c.run_automation(at(12))
    assert c.status["zones"][0]["hold"] and c.status["zones"][0]["heat_setpoint"] == 69   # left alone
    assert not c.status["zones"][1]["hold"]                  # zone 2 handed back
    assert c.wx_owned == {} and not c.wx_manual

def test_weather_stale_forecast_changes_nothing(env):
    c, f = wmake(env, [20, 20, 20]); c.run_automation(at(12)); owned = dict(c.wx_owned)
    c.weather.updated = time.time() - 7 * 3600
    f.temps = [60, 60, 60]
    c.run_automation(at(12)); assert c.wx_owned == owned and c.status["zones"][0]["hold"]
    assert any("stale" in e["msg"] for e in c.events)

def test_weather_fetch_failure_is_survivable(env):
    f = FakeFetch([20]); f.fail = True
    ws = m.WeatherService(30, -91, fetcher=f); ws.refresh_if_due(force=True)
    assert ws.error and not ws.fresh() and ws.window(12) == []
    c = make(env, cfg=WX_CFG); c.weather = ws; c.poll_once(); c.run_automation(at(12))
    assert not c.wx_owned

def test_weather_gated_by_autonomy_and_rule_enabled(env):
    c, f = wmake(env, [20, 20, 20]); c.set_autonomy(False); c.run_automation(at(12))
    assert not c.wx_owned
    c.set_autonomy(True)
    rules = [dict(r, enabled=False) for r in c.wrules]; c.set_weather_rules(rules)
    c.run_automation(at(12)); assert not c.wx_owned
    assert c.weather_snapshot()["rules"][0]["reason"] == "rule disabled"

def test_weather_ownership_survives_restart_and_releases(env):
    c, f = wmake(env, [20, 20, 20]); c.run_automation(at(12))
    c2 = make(env, cfg=WX_CFG); assert c2.wx_owned == {1: (70, 76), 2: (70, 76)}
    ws = m.WeatherService(30, -91, fetcher=FakeFetch([60, 60, 60])); ws.refresh_if_due(force=True)
    c2.weather = ws; c2.poll_once(); c2.run_automation(at(12))
    assert not c2.status["zones"][0]["hold"] and c2.wx_owned == {}

def test_weather_blocks_time_rules_and_hold_timeout_on_owned_zones(env):
    cfg = {**WX_CFG, **RULE_CFG}
    c, f = wmake(env, [20, 20, 20], cfg=cfg)
    c.run_automation(at(12)); c.run_automation(at(23))      # "night" rule edge targets zones 1,2
    z = c.status["zones"]
    assert z[0]["heat_setpoint"] == 70 and 1 not in c.wx_manual    # time rule did not trample it
    c.hold_since[1] = time.time() - 99999; c.run_automation(at(23, 10))
    assert c.status["zones"][0]["hold"]                           # hold timeout skipped it

def test_weather_unreachable_floor_logged_once(env):
    # floor 74 forces cool up to 77, which the configured limits forbid
    cfg = {"limits": {"cool_max": 76}, "weather": {"rules": [
        {"name": "Hi", "when": {"forecast_low_below": 40}, "then": {"heat_floor": 74}}]}}
    c, f = wmake(env, [20, 20], cfg=cfg)
    count = lambda: sum("could not apply" in e["msg"] for e in c.events)
    c.run_automation(at(12)); first = count()
    assert first == 4                               # once per affected zone
    for _ in range(3): c.run_automation(at(12))
    assert count() == first                         # and not again every poll
    assert not c.wx_owned and not c.status["zones"][0]["hold"]

def test_weather_rule_validation_and_api(env):
    c, f = wmake(env, [50]); app = m.create_app(c).test_client()
    ok = {"name": "Cold", "zones": [4], "when": {"forecast_low_below": 25}, "then": {"heat_floor": 71}}
    r = app.post("/api/weather/rules", json={"rules": [ok]}); assert r.status_code == 200
    assert r.json["weather"]["rules"][0]["name"] == "Cold" and c.wrules[0]["zones"] == [4]
    for bad in ({**ok, "when": {}}, {**ok, "then": {}}, {**ok, "zones": [9]}, {**ok, "then": {"heat_floor": 99}},
                {**ok, "when": {"forecast_low_below": "cold"}}, {**ok, "when": {"bogus": 1}}):
        r = app.post("/api/weather/rules", json={"rules": [bad]}); assert r.status_code == 400, bad
    assert app.post("/api/weather/rules", json={"rules": [ok, ok]}).status_code == 400   # duplicate names
    assert c.wrules[0]["name"] == "Cold"                                                   # unchanged by failures
    assert make(env).wrules[0]["name"] == "Cold"                                           # persisted
    assert app.post("/api/weather/location", json={"latitude": 95, "longitude": 0}).status_code == 400
    assert app.post("/api/weather/refresh", json={}).status_code == 200

def test_forecast_url_and_parsing(env, monkeypatch):
    import io
    seen = {}
    def fake(url, timeout=0):
        seen["url"] = url
        return io.BytesIO(json.dumps({"hourly": {"time": [1, 2, 3], "temperature_2m": [50.1, None, 49.0]}}).encode())
    monkeypatch.setattr(m.urllib.request, "urlopen", fake)
    ws = m.WeatherService(30.45, -91.15)
    assert ws._fetch() == [(1, 50.1), (3, 49.0)]
    for frag in ("temperature_unit=fahrenheit", "timeformat=unixtime", "latitude=30.45", "longitude=-91.15"):
        assert frag in seen["url"]


# ---- notifications, presence, widget ---------------------------------------
class Sink:
    def __init__(self): self.sent = []
    def __call__(self, p): self.sent.append(p)

def with_notifier(c, cats=None):
    sink = Sink(); c.notifier = m.Notifier("tok", "usr", None, cats, sender=sink); return sink

def test_notifier_filters_and_clamps(env):
    c = make(env); sink = with_notifier(c, ["weather"])
    c.notifier.send("panel", "x", "y"); c.notifier.send("weather", "t", "msg", priority=2)
    c.notifier.drain()
    assert len(sink.sent) == 1 and sink.sent[0]["priority"] == 1 and sink.sent[0]["token"] == "tok"

def test_presence_leave_and_arrive(env):
    c = make(env, cfg={"presence": {"enabled": True}}); c.poll_once(); sink = with_notifier(c)
    c.set_presence("Alex", True); c.set_presence("Sam", True)
    assert not c.away
    c.set_presence("Alex", False); assert not c.away          # Sam still home
    c.set_presence("Sam", False)
    assert c.away and c.away_by_presence
    assert all(z["hold"] for z in c.status["zones"]) and c.status["zones"][0]["heat_setpoint"] == 62
    c.set_presence("Alex", True)
    assert not c.away and not c.away_by_presence and not c.status["zones"][0]["hold"]
    c.notifier.drain()
    titles = [p["title"] for p in sink.sent]
    assert "Away mode on" in titles and "Away mode off" in titles and "Sam left home" in titles

def test_presence_leaves_manual_away_alone(env):
    c = make(env, cfg={"presence": {"enabled": True}}); c.poll_once()
    c.set_presence("Alex", False)                             # away by presence
    c.set_away(False)                                         # user overrides
    c.set_away(True)                                          # user turns it on manually
    assert c.away and not c.away_by_presence
    c.set_presence("Alex", True)
    assert c.away                                             # not ours to clear

def test_presence_gated_by_switches_and_readonly(env):
    c = make(env); c.poll_once()                              # presence control off by default
    c.set_presence("Alex", False); assert not c.away
    c.set_presence_auto(True); assert c.away                  # turning it on applies current state
    c.set_presence_auto(False); c.set_presence("Alex", True); assert c.away   # off: no auto-return
    c2 = make(env / "x" if False else env, cfg={"presence": {"enabled": True}}); 
    c2.autonomy = False; c2.away = False; c2.away_by_presence = False
    c2.presence = {"Alex": False}; c2._auto_presence(); assert not c2.away

def test_presence_retries_after_failure_and_persists(env, monkeypatch):
    c = make(env, cfg={"presence": {"enabled": True}}); c.poll_once()
    real = c.set_zone
    def boom(*a, **k): raise m.PanelError("serial timeout")
    c.set_zone = boom
    c.set_presence("Alex", False)
    assert not c.away                                         # panel refused
    c.set_zone = real; c.run_automation(at(12))
    assert c.away
    c2 = make(env, cfg={"presence": {"enabled": True}})
    assert c2.presence == {"Alex": False} and c2.away_by_presence and c2.away

def test_presence_validation(env):
    c = make(env)
    for who, home in (("", True), ("a" * 40, True), ("x;y", True), ("Alex", "yes")):
        with pytest.raises(m.ValidationError): c.set_presence(who, home)

def test_panel_down_alert_once_and_recovery(env, monkeypatch):
    c = make(env); sink = with_notifier(c); c.poll_once()
    c.panel.env["MOCK_FAIL"] = "1"
    for _ in range(5): c.poll_once()
    c.panel.env.pop("MOCK_FAIL"); c.poll_once(); c.notifier.drain()
    assert [p["title"] for p in sink.sent] == ["HVAC panel unreachable", "HVAC panel back online"]
    assert sink.sent[0]["priority"] == 1

def test_widget_payload_and_api(env, monkeypatch):
    c = make(env); c.poll_once()
    w = c.widget([2, 4, 9])
    assert [z["n"] for z in w["zones"]] == [2, 4] and w["zones"][0]["heat"] == 68 and w["away"] is False
    monkeypatch.setenv("API_TOKEN", "s3cret"); monkeypatch.setenv("WEB_USER", "u"); monkeypatch.setenv("WEB_PASS", "p")
    cl = m.create_app(c).test_client()
    assert cl.get("/api/widget").status_code == 401
    h = {"Authorization": "Bearer s3cret"}
    assert len(cl.get("/api/widget?zones=1,2", headers=h).get_json()["zones"]) == 2
    assert cl.get("/api/widget?zones=a", headers=h).status_code == 400
    assert cl.get("/api/widget", headers={"X-Api-Token": "s3cret"}).status_code == 200
    assert cl.get("/api/widget", headers={"Authorization": "Bearer nope"}).status_code == 401
    r = cl.post("/api/presence", json={"who": "Alex", "home": False}, headers=h)
    assert r.status_code == 200 and r.get_json()["presence"]["people"] == {"Alex": False}
    assert cl.delete("/api/presence/Alex", headers=h).get_json()["presence"]["people"] == {}
    assert cl.post("/api/presence/auto", json={"enabled": "x"}, headers=h).status_code == 400
    assert cl.post("/api/notify/test", json={}, headers=h).status_code == 400

def test_weather_alert_text(env):
    c, f = wmake(env, [45, 40, 30, 28, 33, 40]); sink = with_notifier(c)
    c.run_automation(at(12)); c.notifier.drain()
    assert len(sink.sent) == 1 and sink.sent[0]["title"] == "Freeze: active"
    assert "70" in sink.sent[0]["message"] and "Zone 1" in sink.sent[0]["message"]
    f.temps = [40, 41, 42, 43, 44, 45]; c.weather.refresh_if_due(force=True)
    c.run_automation(at(12)); c.notifier.drain()
    assert sink.sent[-1]["title"] == "Freeze: cleared"


# ---- hardening fixes ------------------------------------------------------
def test_config_rules_not_frozen_by_state_save(env):
    cfg = {"weather": {"latitude": 30, "longitude": -91, "rules": [
        {"name": "A", "zones": [1], "when": {"forecast_low_below": 32}, "then": {"heat_floor": 70}}]},
        "automation": {"enabled": True}}
    c = make(env, cfg=cfg); c.poll_once(); c.set_away(True)      # any state save
    cfg["weather"]["rules"][0]["name"] = "B"; cfg["automation"]["enabled"] = False
    c2 = make(env, cfg=cfg)
    assert [r["name"] for r in c2.wrules] == ["B"] and c2.autonomy is False
    c2.set_weather_rules([dict(c2.wrules[0], name="UI")]); c2.set_autonomy(True)
    c3 = make(env, cfg=cfg)                                      # UI choices now stick
    assert [r["name"] for r in c3.wrules] == ["UI"] and c3.autonomy is True

def test_zone_api_requires_explicit_zone(env):
    c = make(env); c.poll_once(); app = m.create_app(c).test_client()
    assert app.post("/api/zone", json={"heat": 70}).status_code == 400
    assert app.post("/api/zone", json={"zone": "all", "heat": 70}).status_code == 200

def test_healthz_reports_panel_health(env):
    c = make(env); app = m.create_app(c).test_client()
    assert app.get("/healthz").status_code == 503                # never polled
    c.poll_once(); assert app.get("/healthz").status_code == 200
    c.last_ok = time.time() - 3600; assert app.get("/healthz").status_code == 503

def test_non_ascii_credentials_are_401_not_500(env, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "tok")
    app = m.create_app(make(env)).test_client()
    assert app.get("/api/status", headers={"Authorization": "Bearer t\xe9k"}).status_code == 401
    assert app.get("/api/status", headers={"Authorization": "Bearer tok"}).status_code == 200

def test_panel_busy_times_out_instead_of_hanging(env):
    p = m.Panel(MOCK, "/dev/null", "4", timeout=0.2)
    p.lock.acquire()
    with pytest.raises(m.PanelError, match="busy"): p.status()
    p.lock.release()

def test_refuses_writes_without_auth(env, monkeypatch):
    for k in ("WEB_USER", "WEB_PASS", "API_TOKEN", "MQTT_HOST", "PUSHOVER_TOKEN"): monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CZ2_CONNECT", "/dev/null"); monkeypatch.setenv("CZ2_ZONES", "4")
    monkeypatch.setenv("CZ2_BIN", MOCK); monkeypatch.setenv("READ_ONLY", "false")
    monkeypatch.setenv("STATE_PATH", str(env / "s.json")); monkeypatch.setenv("CONFIG_PATH", str(env / "none.yaml"))
    with pytest.raises(SystemExit, match="NO authentication|no authentication"): m.main()

def test_mqtt_setpoints_coalesced_into_one_write(env):
    c = make(env); c.poll_once()
    b = m.MqttBridge.__new__(m.MqttBridge)
    b.ctl, b.p = c, "czii"; b._pending, b._timers, b._pend_lock = {}, {}, __import__("threading").Lock()
    b._cache, b._sig, b._dyn = {}, None, set()
    b.c = type("C", (), {"publish": lambda *a, **k: None, "subscribe": lambda *a: None})()
    b._queue_setpoint(1, "heat", 71); b._queue_setpoint(1, "cool", 76)   # 68/74 -> 71/76 needs both
    time.sleep(1.5)
    z = c.status["zones"][0]; assert (z["heat_setpoint"], z["cool_setpoint"]) == (71, 76)

def test_concurrent_presence_and_poll_do_not_double_write(env):
    import threading
    c = make(env, cfg={"presence": {"enabled": True}}); c.poll_once(); c.autonomy = True
    c.presence = {"Alex": False}; calls = []
    orig = c.panel.set_zone; c.panel.set_zone = lambda *a, **k: (calls.append(a), time.sleep(0.2), orig(*a, **k))
    ts = [threading.Thread(target=c._auto_presence) for _ in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(calls) == 1 and c.away


# ---- documentation: every control has a (?) tip and every tip links to a real docs section ----
import re

STATIC = os.path.join(os.path.dirname(os.path.dirname(__file__)), "app", "static")

def _read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()

def _help_map():
    src = _read("index.html")
    body = src[src.index("const HELP = {"):src.index("const hp = ")]
    return dict(re.findall(r'^\s{2}(\w+): \[".*?", "([\w-]+)"\],?$', body, re.M))

# Every <input>/<select>/<button> that has an id, and the help key that explains it.
# Add the control here (and a HELP entry + docs section) when you add a control.
CONTROL_HELP = {
    "autonomy": "auto", "darkmode": "theme", "away": "away", "pres_auto": "pres_auto", "push_test": "push_test",
    "b_z": "b_z", "b_h": "b_h", "b_c": "b_c", "b_m": "b_m", "b_go": "bulk",
    "addrule": "rule_add", "rl_name": "rl_name", "rl_lo": "rl_lo", "rl_hi": "rl_hi", "rl_ob": "rl_ob", "rl_oa": "rl_oa",
    "rl_look": "rl_look", "rl_margin": "rl_margin", "rl_floor": "rl_floor", "rl_cap": "rl_cap", "rl_save": "rl_save", "rl_del": "rl_save",
    "w_lat": "w_loc", "w_lon": "w_loc", "w_set": "w_loc", "w_geo": "w_loc", "w_refresh": "w_refresh",
    "sc_zone": "sc_zone", "sc_reload": "sc_reload", "sc_start": "sc_start", "sc_heat": "sc_heat", "sc_cool": "sc_cool",
    "sc_out": "sc_out", "sc_allz": "sc_allz", "sc_save": "sc_save",
    "s_mode": "s_mode", "s_fan": "s_fan", "s_all": "s_all", "s_apply": "s_apply",
    "t_sync": "t_sync", "t_day": "t_set", "t_time": "t_set", "t_set": "t_set",
    "scn_new": "scn_edit", "scn_name": "scn_name", "scn_mode": "scn_mode", "scn_for": "scn_for", "scn_save": "scn_save", "scn_del": "scn_save",
    "h_zall": "h_zone", "h_znone": "h_zone", "h_out": "h_out", "h_days": "h_days", "e_open": "e_open", "e_price": "e_price", "e_peak_s": "e_peak_s",
    "e_peak_e": "e_peak_e", "e_peak_p": "e_peak_p", "e_kw_cool": "e_kw_cool", "e_kw_heat": "e_kw_heat", "e_kw_fan": "e_kw_fan",
    "e_aux_fuel": "e_aux_fuel", "e_kw_aux": "e_kw_aux", "e_therms": "e_therms", "e_price_therm": "e_price_therm", "e_save": "e_save",
    "f_reset": "f_reset", "h_export": "h_export",
    "ap_bg": "ap_bg", "ap_zone": "ap_zone", "ap_hol": "ap_hol", "ap_season": "ap_season", "ap_custom": "ap_custom", "ap_done": "ap_custom",
    "ap_theme": "ap_theme", "ap_c_cold": "ap_c", "ap_c_mild": "ap_c", "ap_c_hot": "ap_c", "ap_c_accent": "ap_c", "ap_reset": "ap_reset",
    "ap_o_cold": "ap_range", "ap_o_hot": "ap_range", "ap_i_cold": "ap_range", "ap_i_hot": "ap_range", "ap_deco": "ap_deco",
    "ap_preview": "ap_preview", "cs_pick": "cs_pick",
    "mk_close": "mock_panel", "mk_reset": "mk_reset",
    "r_dest": "r_dest", "r_table": "r_table", "r_row": "r_row", "r_read": "r_read", "r_all": "r_all", "r_data": "r_data", "r_do": "r_do",
}

def test_every_control_is_documented():
    src, helps = _read("index.html"), _help_map()
    ids = set(i for _, i in re.findall(r'<(input|select|button)\b[^>]*?\bid="([^"]+)"', src))
    assert ids - set(CONTROL_HELP) == set(), "controls with no help entry: %s" % sorted(ids - set(CONTROL_HELP))
    assert set(CONTROL_HELP) - ids == set(), "stale entries in CONTROL_HELP"
    for cid, key in CONTROL_HELP.items():
        assert key in helps, f"{cid}: no HELP entry {key!r}"

def test_help_keys_all_defined_and_used():
    src, helps = _read("index.html"), _help_map()
    used = set(re.findall(r'data-help="(\w+)"', src)) | set(re.findall(r'hp\("(\w+)"', src)) \
        | set(re.findall(r'pill\("\w+", "[^"]+", "(\w+)"\)', src))
    assert used - set(helps) == set(), "used but not defined: %s" % sorted(used - set(helps))
    assert set(helps) - used == set(), "defined but never shown: %s" % sorted(set(helps) - used)
    assert len(helps) > 50

def test_help_links_point_at_real_docs_sections():
    helps, docs = _help_map(), _read("docs.html")
    anchors = set(re.findall(r'\bid="([\w-]+)"', docs))
    missing = {k: a for k, a in helps.items() if a not in anchors}
    assert not missing, f"docs.html has no section for: {missing}"
    for a in re.findall(r'href="#([\w-]+)"', docs):
        assert a in anchors, f"docs.html links to missing #{a}"

def test_docs_page_is_served_and_needs_the_same_login(env, monkeypatch):
    monkeypatch.setenv("WEB_USER", "u"); monkeypatch.setenv("WEB_PASS", "p")
    c = make(env, read_only=True); c.poll_once()
    cl = m.create_app(c).test_client()
    assert cl.get("/docs").status_code == 401
    import base64
    r = cl.get("/docs", headers={"Authorization": "Basic " + base64.b64encode(b"u:p").decode()})
    assert r.status_code == 200 and b"Home comfort help" in r.data
