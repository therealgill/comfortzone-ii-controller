"""The pretend panel (MOCK_ONLY=true): same surface as the real Panel, a simulation, and an API
that exists only in mock mode."""
import os, sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import main as m
from app import mockpanel as mp
from app.errors import PanelError, ValidationError


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def panel(tmp_path, clock):
    return mp.MockPanel("Living,Beds,Office,Guest", str(tmp_path / "mock-panel.json"), clock=clock)


def make(panel, tmp_path, read_only=False):
    c = m.Controller(panel, {}, read_only, str(tmp_path / "state.json"), 30, True)
    c.last_write = 0
    return c


def hand_set(panel, **kw):
    """Hold everything still and set values by hand."""
    panel.patch(dict({"simulate": False}, **kw))


# ---- switching it on ------------------------------------------------------------------------
@pytest.mark.parametrize("val,on", [("true", True), ("TRUE", True), (" true ", True), ("false", False),
                                    ("", False), ("1", False), ("yes", False), ("on", False)])
def test_mock_mode_needs_exactly_true(monkeypatch, val, on):
    monkeypatch.setenv("MOCK_ONLY", val)
    assert m.mock_only() is on


def test_mock_mode_is_off_when_unset(monkeypatch):
    monkeypatch.delenv("MOCK_ONLY", raising=False)
    assert m.mock_only() is False


# ---- looks like a real panel to the controller --------------------------------------------------
def test_status_has_every_field_a_real_panel_reports(panel):
    st = panel.status()
    for k in ("system_mode", "effective_mode", "system_time", "outside_temp", "air_handler_temp", "reverse",
              "fan", "compressor", "aux_heat", "zone1_humidity", "all_mode", "fan_mode", "zones"):
        assert k in st, k
    assert len(st["zones"]) == 4
    z = st["zones"][0]
    for k in ("damper_position", "cool_setpoint", "heat_setpoint", "temperature", "temporary", "hold", "out"):
        assert k in z, k
    assert isinstance(z["temperature"], int) and isinstance(z["hold"], bool)


def test_controller_runs_on_the_mock_panel(panel, tmp_path):
    c = make(panel, tmp_path)
    assert c.poll_once()
    c.set_zone(2, heat=71, cool=78)
    z = c.snapshot()["status"]["zones"][1]
    assert (z["heat_setpoint"], z["cool_setpoint"]) == (71, 78)
    c.set_system(mode="cool", fan="always_on", all_zones=True)
    s = c.snapshot()["status"]
    assert (s["system_mode"], s["fan_mode"], s["all_mode"]) == ("Cool", "Always On", 1)
    assert c.snapshot()["zone_names"][0] == "Living" and c.snapshot()["mock"] is True


def test_panel_range_is_enforced_like_the_real_one(panel):
    with pytest.raises(PanelError):
        panel.set_zone([1], [("heat", 80)])
    with pytest.raises(PanelError):
        panel.set_zone([1], [("cool", 60)])
    with pytest.raises(PanelError):
        panel.set_zone([9], [("heat", 70)])


def test_schedules_round_trip(panel, tmp_path):
    c = make(panel, tmp_path)
    c.poll_once()
    assert c.get_schedules(refresh=True)[1]["mon"]["wake"]["start"] == "06:00"
    c.set_schedule(1, ["mon"], ["wake"], start="07:30", heat=66, cool=75)
    e = c.get_schedules(refresh=True)[1]["mon"]["wake"]
    assert (e["start"], e["heat"], e["cool"], e["out"]) == ("07:30", 66, 75, False)
    c.set_schedule(1, ["mon"], ["wake"], out=True)
    e = c.get_schedules(refresh=True)[1]["mon"]["wake"]
    assert e["out"] is True and e["heat"] is None
    assert c.get_schedules()[2]["mon"]["wake"]["start"] == "06:00"


def test_raw_rows_are_remembered(panel):
    assert panel.read_row(1, 2, 3).strip() == "0.0.0.0.0.0.0.0"
    panel.write_row(1, 2, 3, [4, 12, 30])
    assert panel.read_row(1, 2, 3).strip() == "4.12.30"
    assert "1.2.3 = 4.12.30" in panel.read_all()
    assert "1.2.3" in panel.read_all(1, 2) and "1.2.3" not in panel.read_all(9, 9)


def test_clock_offset_and_set_time(panel, clock):
    base = panel.panel_time()
    panel.patch({"clock_offset_min": 90})
    assert panel.panel_time() != base
    panel.sync_time()
    assert panel.panel_time() == base
    panel.set_time("wed", "13:05")
    assert panel.panel_time() == "Wed 1:05pm" or panel.s["clock_offset_min"] in (-1440, 1440)


# ---- the window: validation ------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [
    {"system_mode": "Turbo"}, {"fan_mode": "Loud"}, {"outside_temp": 500}, {"outside_temp": "hot"},
    {"zone1_humidity": 101}, {"compressor": "maybe"}, {"sim_speed": 0}, {"delay_ms": -1}, {"nonsense": 1},
    {"zones": "no"}, {"zones": [{}] * 5}, {"zones": [{"heat_setpoint": 99}]}, {"zones": [{"cool_setpoint": 10}]},
    {"zones": [{"damper_position": 101}]}, {"zones": [{"bogus": 1}]}, {"zones": [{"hold": "x"}]},
    {"clock_offset_min": 5000}, {"outside_temp": True},
])
def test_bad_values_are_refused_and_change_nothing(panel, bad):
    before = panel.state()["values"]
    with pytest.raises(ValidationError):
        panel.patch(bad)
    assert panel.state()["values"] == before


def test_a_patch_is_all_or_nothing(panel):
    before = panel.state()["values"]
    with pytest.raises(ValidationError):
        panel.patch({"zone1_humidity": 55, "zones": [{"heat_setpoint": 12}]})
    assert panel.state()["values"] == before


def test_every_panel_value_can_be_set(panel):
    hand_set(panel, system_mode="E Heat", effective_mode="Heat", fan_mode="Always On", outside_temp=-5,
             air_handler_temp=120, zone1_humidity=77, clock_offset_min=-30, reverse=True, fan=True,
             compressor=True, aux_heat=True, all_mode=True,
             zones=[{"temperature": 61.5, "heat_setpoint": 55, "cool_setpoint": 99, "damper_position": 40,
                     "temporary": True, "hold": True, "out": True}])
    st = panel.status()
    assert (st["system_mode"], st["effective_mode"], st["fan_mode"]) == ("E Heat", "Heat", "Always On")
    assert (st["outside_temp"], st["air_handler_temp"], st["zone1_humidity"]) == (-5, 120, 77)
    assert (st["reverse"], st["fan"], st["compressor"], st["aux_heat"], st["all_mode"]) == (1, 1, 1, 1, 1)
    z = st["zones"][0]
    assert (z["temperature"], z["heat_setpoint"], z["cool_setpoint"], z["damper_position"]) == (62, 55, 99, 40)
    assert z["temporary"] is True and z["hold"] is True and z["out"] is True


def test_no_outdoor_sensor_reports_minus_one(panel, tmp_path):
    hand_set(panel, outside_temp=None)
    assert panel.status()["outside_temp"] == -1
    c = make(panel, tmp_path)
    c.poll_once()
    assert c.snapshot()["status"]["outside_source"] in ("none", "weather")


def test_invalid_heat_cool_pair_is_allowed_so_it_can_be_tested(panel):
    hand_set(panel, zones=[{"heat_setpoint": 74, "cool_setpoint": 64}])
    z = panel.status()["zones"][0]
    assert z["heat_setpoint"] > z["cool_setpoint"]


# ---- problems to test ---------------------------------------------------------------------------------
def test_unreachable_panel_fails_reads_and_the_controller_notices(panel, tmp_path):
    c = make(panel, tmp_path)
    assert c.poll_once()
    panel.patch({"unreachable": True})
    assert c.poll_once() is False and "serial timeout" in c.last_error
    for _ in range(2):
        c.poll_once()
    assert c.panel_down is True
    panel.patch({"unreachable": False})
    assert c.poll_once() and c.panel_down is False


def test_reject_commands_still_allows_reads(panel, tmp_path):
    c = make(panel, tmp_path)
    c.poll_once()
    panel.patch({"fail_writes": True})
    assert panel.status()
    with pytest.raises(PanelError):
        c.set_zone(1, heat=70)
    panel.patch({"fail_writes": False})
    c.set_zone(1, heat=70)


def test_delay_slows_each_command(panel, monkeypatch):
    slept = []
    monkeypatch.setattr(mp.time, "sleep", slept.append)
    panel.patch({"delay_ms": 1500})
    panel.status()
    assert slept == [1.5]


# ---- the simulation -------------------------------------------------------------------------------------
def sim(panel, **kw):
    panel.patch(dict({"simulate": True, "sim_speed": 60, "outside_temp": 70}, **kw))


def run(panel, clock, minutes, step=0.5):
    for _ in range(int(minutes / step)):
        clock.advance(step * 60)
        panel.status()


def test_a_cold_zone_calls_for_heat_and_warms_up(panel, clock):
    sim(panel, system_mode="Heat", zones=[{"temperature": 60, "heat_setpoint": 70, "cool_setpoint": 80}])
    st = panel.status()
    z = st["zones"][0]
    assert st["compressor"] == 1 and st["fan"] == 1 and st["effective_mode"] == "Heat" and z["damper_position"] == 100
    run(panel, clock, 30)
    assert panel.status()["zones"][0]["temperature"] > 60
    run(panel, clock, 600)
    st = panel.status()
    assert st["zones"][0]["temperature"] >= 70
    assert st["compressor"] == 0 and st["effective_mode"] == "Heat"       # idle again, mode unchanged


def test_a_warm_zone_calls_for_cooling(panel, clock):
    sim(panel, system_mode="Cool", zones=[{"temperature": 82, "heat_setpoint": 68, "cool_setpoint": 76}])
    st = panel.status()
    assert st["compressor"] == 1 and st["reverse"] == 1 and st["effective_mode"] == "Cool"
    assert st["air_handler_temp"] < 60
    run(panel, clock, 120)
    assert panel.status()["zones"][0]["temperature"] < 82


def test_off_never_runs_equipment(panel, clock):
    sim(panel, system_mode="Off", zones=[{"temperature": 50, "heat_setpoint": 70}])
    run(panel, clock, 60)
    st = panel.status()
    assert st["compressor"] == 0 and st["fan"] == 0 and st["zones"][0]["damper_position"] == 0


def test_e_heat_uses_backup_heat_and_no_compressor(panel):
    sim(panel, system_mode="E Heat", zones=[{"temperature": 60, "heat_setpoint": 70}])
    st = panel.status()
    assert st["aux_heat"] == 1 and st["compressor"] == 0 and st["effective_mode"] == "E Heat"


def test_far_below_setpoint_adds_backup_heat_in_heat_mode(panel):
    sim(panel, system_mode="Heat", zones=[{"temperature": 60, "heat_setpoint": 70}])
    assert panel.status()["aux_heat"] == 1
    sim(panel, system_mode="Heat", zones=[{"temperature": 69, "heat_setpoint": 70}])
    assert panel.status()["aux_heat"] == 0


def test_all_mode_follows_zone_one(panel):
    sim(panel, system_mode="Heat", all_mode=True,
        zones=[{"temperature": 60, "heat_setpoint": 70}, {"temperature": 60, "heat_setpoint": 55}])
    st = panel.status()
    assert st["zones"][1]["damper_position"] == 100          # zone 2 follows zone 1's setpoint


def test_out_zone_is_left_alone(panel):
    sim(panel, system_mode="Heat", zones=[{"temperature": 60, "heat_setpoint": 70, "out": True}])
    assert panel.status()["zones"][0]["damper_position"] == 0


def test_fan_always_on_runs_the_blower_when_idle(panel):
    sim(panel, system_mode="Auto", fan_mode="Always On",
        zones=[{"temperature": 72, "heat_setpoint": 68, "cool_setpoint": 76}] * 4)
    st = panel.status()
    assert st["fan"] == 1 and st["compressor"] == 0


def test_rooms_drift_toward_the_outdoor_temperature(panel, clock):
    sim(panel, system_mode="Off", outside_temp=40,
        zones=[{"temperature": 70, "heat_setpoint": 55, "cool_setpoint": 99}])
    run(panel, clock, 10)                      # 10 real minutes at x60 = 10 hours of house time
    t = panel.status()["zones"][0]["temperature"]
    assert 40 < t < 70


def test_simulation_off_holds_every_value(panel, clock):
    hand_set(panel, system_mode="Heat", zones=[{"temperature": 55.0, "heat_setpoint": 70}], compressor=False)
    run(panel, clock, 600)
    st = panel.status()
    assert st["zones"][0]["temperature"] == 55 and st["compressor"] == 0


def test_no_jump_after_the_simulation_was_off(panel, clock):
    hand_set(panel, system_mode="Off", outside_temp=20, zones=[{"temperature": 70}])
    clock.advance(36000)
    panel.patch({"simulate": True, "sim_speed": 600})
    assert panel.status()["zones"][0]["temperature"] == 70


# ---- saved between restarts -------------------------------------------------------------------------------
def test_state_survives_a_restart(tmp_path, clock):
    f = str(tmp_path / "p.json")
    a = mp.MockPanel("3", f, clock=clock)
    a.patch({"simulate": False, "zone1_humidity": 61, "zones": [{"heat_setpoint": 60}]})
    a.set_system([("mode", "cool")])
    b = mp.MockPanel("3", f, clock=clock)
    st = b.status()
    assert st["zone1_humidity"] == 61 and st["system_mode"] == "Cool" and st["zones"][0]["heat_setpoint"] == 60


def test_a_damaged_save_file_falls_back_to_defaults(tmp_path, clock):
    f = tmp_path / "p.json"
    f.write_text("{not json")
    assert mp.MockPanel("2", str(f), clock=clock).status()["zones"][0]["heat_setpoint"] == 68


def test_a_save_file_for_a_different_zone_count_is_tolerated(tmp_path, clock):
    f = str(tmp_path / "p.json")
    mp.MockPanel("6", f, clock=clock).patch({"zones": [{}] * 5 + [{"heat_setpoint": 60}]})
    st = mp.MockPanel("2", f, clock=clock).status()
    assert len(st["zones"]) == 2


def test_reset_restores_defaults(panel):
    panel.patch({"simulate": False, "zone1_humidity": 90, "zones": [{"heat_setpoint": 56}]})
    panel.set_schedule([1], ["mon"], ["wake"], [("start", "05:00")])
    st = panel.reset()
    assert st["values"]["zone1_humidity"] == 40 and st["values"]["simulate"] is True
    assert panel.show_schedules()[1]["mon"]["wake"]["start"] == "06:00"


# ---- the web API exists only in mock mode ------------------------------------------------------------------
def test_api_is_a_404_for_a_real_panel(tmp_path):
    from tests.test_app import MOCK
    os.environ["MOCK_STATE"] = str(tmp_path / "x.json")
    c = m.Controller(m.Panel(MOCK, "/dev/null", "4"), {}, False, str(tmp_path / "state.json"), 30)
    cl = m.create_app(c).test_client()
    assert cl.get("/api/mock").status_code == 404
    assert cl.post("/api/mock", json={"zone1_humidity": 50}).status_code == 404
    assert cl.post("/api/mock/reset", json={}).status_code == 404
    c.poll_once()
    assert c.snapshot()["mock"] is False


@pytest.fixture
def client(panel, tmp_path):
    c = make(panel, tmp_path)
    c.poll_once()
    return c, m.create_app(c).test_client()


def test_api_get_returns_values_and_limits(client):
    c, cl = client
    d = cl.get("/api/mock").get_json()
    assert d["values"]["system_mode"] == "Auto" and d["zone_names"][0] == "Living"
    assert d["limits"]["heat_setpoint"] == [55, 74] and "Heat" in d["modes"] and d["panel_time"]


def test_api_change_shows_up_in_the_app_straight_away(client):
    c, cl = client
    cl.post("/api/mock", json={"simulate": False})
    r = cl.post("/api/mock", json={"zone1_humidity": 66, "zones": [{"temperature": 64}]})
    assert r.status_code == 200 and r.get_json()["values"]["zone1_humidity"] == 66
    s = cl.get("/api/status").get_json()
    assert s["status"]["zone1_humidity"] == 66 and s["status"]["zones"][0]["temperature"] == 64 and s["mock"] is True


def test_api_refuses_bad_input_with_400(client):
    c, cl = client
    r = cl.post("/api/mock", json={"zones": [{"heat_setpoint": 99}]})
    assert r.status_code == 400 and "heat setpoint" in r.get_json()["error"]
    assert cl.post("/api/mock", data="x").status_code == 400


def test_api_reset(client):
    c, cl = client
    cl.post("/api/mock", json={"simulate": False, "zone1_humidity": 90})
    r = cl.post("/api/mock/reset", json={})
    assert r.get_json()["values"]["zone1_humidity"] == 40


def test_api_needs_the_same_login(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("WEB_USER", "u")
    monkeypatch.setenv("WEB_PASS", "p")
    cl = m.create_app(c).test_client()
    assert cl.get("/api/mock").status_code == 401
    assert cl.post("/api/mock", json={"zone1_humidity": 50}).status_code == 401


def test_unreachable_via_the_api_shows_as_a_stale_panel(client):
    c, cl = client
    r = cl.post("/api/mock", json={"unreachable": True})
    assert r.status_code == 200
    assert c.last_error and "serial timeout" in c.last_error


# ---- shipped files mention it -------------------------------------------------------------------------------
ROOT = os.path.dirname(os.path.dirname(__file__))


def _read(*p):
    with open(os.path.join(ROOT, *p)) as f:
        return f.read()


def test_mock_only_is_in_the_template_readme_docs_and_compose_example():
    import xml.etree.ElementTree as ET
    cfg = {c.get("Target"): c for c in ET.parse(os.path.join(ROOT, "templates", "czii-controller.xml")).getroot().iter("Config")}
    assert cfg["MOCK_ONLY"].get("Default") == "false" and cfg["MOCK_ONLY"].text == "false"
    assert cfg["MOCK_ONLY"].get("Type") == "Variable"
    assert "MOCK_ONLY" in _read("README.md") and "MOCK_ONLY" in _read("docker-compose.example.yml")
    docs = _read("app", "static", "docs.html")
    assert 'id="mock-panel"' in docs and "<td>MOCK_ONLY</td>" in docs


def test_the_window_and_its_links_are_in_the_page_only_behind_the_snapshot_flag():
    src = _read("app", "static", "index.html")
    assert 'id="mk_dlg"' in src and src.count('class="ver mklink"') == 1 and src.count("mkfoot") >= 2
    assert "a.hidden = !snap.mock" in src          # hidden unless the server says it is mock mode


def test_mock_panel_module_does_not_touch_hardware():
    src = _read("app", "mockpanel.py")
    assert "subprocess" not in src and "import serial" not in src and "/dev/tty" not in src
