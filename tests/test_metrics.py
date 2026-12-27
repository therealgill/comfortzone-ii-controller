"""Prometheus /metrics: valid text format, the right numbers, same login as the rest."""
import base64, os, re, sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import main as m
from app import metrics
from app import mockpanel as mp


@pytest.fixture
def ctl(tmp_path):
    panel = mp.MockPanel("Living Room,Kids \"Room\",Office,Guest", str(tmp_path / "p.json"))
    panel.patch({"simulate": False, "system_mode": "Heat", "effective_mode": "Heat", "outside_temp": 31,
                 "zone1_humidity": 44, "air_handler_temp": 101, "compressor": True, "fan": True,
                 "zones": [{"temperature": 66, "heat_setpoint": 70, "cool_setpoint": 78, "damper_position": 100},
                           {"temperature": 71, "hold": True}]})
    c = m.Controller(panel, {}, False, str(tmp_path / "state.json"), 30)
    c.last_write = 0
    return c


SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(?:[a-zA-Z_][a-zA-Z0-9_]*="(?:[^"\\]|\\.)*"(?:,|(?=\})))*\})? (-?\d+(?:\.\d+)?(?:e[+-]?\d+)?|NaN|[+-]Inf)$')


def parse(text):
    """Strict-enough parser: every sample sits under a HELP+TYPE of its family, no duplicate series."""
    assert text.endswith("\n")
    fams, series, cur = {}, set(), None
    for line in text.splitlines():
        if line.startswith("# HELP "):
            cur = line.split(" ", 3)[2]
            assert cur not in fams, f"family {cur} twice"
            fams[cur] = {"type": None, "samples": []}
        elif line.startswith("# TYPE "):
            _, _, name, kind = line.split(" ", 3)
            assert name == cur and kind in ("gauge", "counter")
            fams[cur]["type"] = kind
        else:
            mm = SAMPLE.match(line)
            assert mm, f"bad sample line: {line!r}"
            assert mm.group(1) == cur, f"{mm.group(1)} outside its family {cur}"
            assert line.rsplit(" ", 1)[0] not in series, f"duplicate series {line}"
            series.add(line.rsplit(" ", 1)[0])
            labels = dict(re.findall(r'([a-zA-Z_]\w*)="((?:[^"\\]|\\.)*)"', mm.group(2) or ""))
            fams[cur]["samples"].append((labels, float(mm.group(3))))
    assert all(f["type"] for f in fams.values())
    return fams


def val(fams, fam, /, **labels):
    for lab, v in fams[fam]["samples"]:
        if all(lab.get(k) == str(x) for k, x in labels.items()):
            return v
    raise AssertionError(f"{fam}{labels} not found")


def test_output_is_valid_exposition_text(ctl):
    ctl.poll_once()
    fams = parse(metrics.render(ctl))
    assert len(fams) > 30 and all(n.startswith("czii_") for n in fams)


def test_values_match_the_panel(ctl):
    ctl.poll_once()
    f = parse(metrics.render(ctl))
    assert val(f, "czii_panel_up") == 1
    assert val(f, "czii_outdoor_temperature_fahrenheit", source="panel") == 31
    assert val(f, "czii_indoor_humidity_percent") == 44 and val(f, "czii_air_handler_temperature_fahrenheit") == 101
    assert val(f, "czii_compressor_running") == 1 and val(f, "czii_fan_running") == 1 and val(f, "czii_aux_heat_running") == 0
    assert val(f, "czii_system_mode_info", mode="Heat", running="Heat", fan="Auto") == 1
    assert val(f, "czii_zone_temperature_fahrenheit", zone=1, name="Living Room") == 66
    assert val(f, "czii_zone_heat_setpoint_fahrenheit", zone=1) == 70 and val(f, "czii_zone_cool_setpoint_fahrenheit", zone=1) == 78
    assert val(f, "czii_zone_vents_open_percent", zone=1) == 100 and val(f, "czii_zone_hold", zone=2) == 1
    assert len(f["czii_zone_temperature_fahrenheit"]["samples"]) == 4
    assert val(f, "czii_zone_action", zone=1, action="heating") == 1
    assert val(f, "czii_read_only") == 0 and val(f, "czii_info", mock="true") == 1


def test_label_values_are_escaped(ctl):
    ctl.poll_once()
    text = metrics.render(ctl)
    assert 'name="Kids \\"Room\\""' in text
    parse(text)


def test_no_panel_data_yet_still_renders(ctl):
    f = parse(metrics.render(ctl))                      # nothing polled
    assert val(f, "czii_panel_up") == 0
    assert f["czii_zone_temperature_fahrenheit"]["samples"] == []


def test_a_panel_that_stops_answering_shows_up(ctl):
    ctl.poll_once()
    ctl.panel.patch({"unreachable": True})
    ctl.poll_once(); ctl.poll_once()
    f = parse(metrics.render(ctl))
    assert val(f, "czii_polls_total", result="ok") == 1 and val(f, "czii_polls_total", result="error") == 2


def test_run_time_counter_only_grows(ctl):
    ctl.poll_once()
    ctl._last_rt = ctl._last_rt - 20                    # pretend the last read was 20 s ago
    ctl.poll_once()
    f = parse(metrics.render(ctl))
    assert val(f, "czii_equipment_run_seconds_total", kind="fan") >= 19
    assert val(f, "czii_equipment_run_seconds_total", kind="aux") == 0
    assert f["czii_equipment_run_seconds_total"]["type"] == "counter"


def test_no_outdoor_sensor_means_no_outdoor_series_value(ctl):
    ctl.panel.patch({"outside_temp": None})
    ctl.poll_once()
    f = parse(metrics.render(ctl))
    assert f["czii_outdoor_temperature_fahrenheit"]["samples"] == []


def test_room_sensors_presence_and_health(ctl):
    ctl.poll_once()
    ctl.update_sensor("bedroom", temp=68.5, humidity=40, occupied=True)
    ctl.set_presence("Alex", True)
    ctl.history.counter_add("filter_fan_s", 7200)
    f = parse(metrics.render(ctl))
    assert val(f, "czii_room_sensor_temperature_fahrenheit", sensor="bedroom") == 68.5
    assert val(f, "czii_room_sensor_occupied", sensor="bedroom") == 1
    assert val(f, "czii_person_home", person="Alex") == 1
    assert val(f, "czii_filter_blower_hours") == 2


def test_endpoint_content_type_and_login(ctl, monkeypatch):
    ctl.poll_once()
    cl = m.create_app(ctl).test_client()
    r = cl.get("/metrics")
    assert r.status_code == 200 and r.headers["Content-Type"] == "text/plain; version=0.0.4; charset=utf-8"
    assert r.headers["Cache-Control"] == "no-store"
    monkeypatch.setenv("WEB_USER", "u"); monkeypatch.setenv("WEB_PASS", "p"); monkeypatch.setenv("API_TOKEN", "tok")
    cl = m.create_app(ctl).test_client()
    assert cl.get("/metrics").status_code == 401
    basic = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
    assert cl.get("/metrics", headers=basic).status_code == 200
    assert cl.get("/metrics", headers={"Authorization": "Bearer tok"}).status_code == 200


def test_a_scrape_never_talks_to_the_panel(ctl, monkeypatch):
    ctl.poll_once()
    def boom(*a, **k): raise AssertionError("panel touched")
    for fn in ("status", "show_schedules", "read_all", "read_row"):
        monkeypatch.setattr(ctl.panel, fn, boom)
    assert m.create_app(ctl).test_client().get("/metrics").status_code == 200


# ---- the files that ship alongside ------------------------------------------------------------------------
ROOT = os.path.dirname(os.path.dirname(__file__))


def _exported(ctl):
    ctl.poll_once()
    ctl.update_sensor("bed", temp=68, humidity=40, occupied=True)
    ctl.set_presence("Alex", True)
    return set(parse(metrics.render(ctl)))


def test_the_help_page_lists_every_metric(ctl):
    docs = open(os.path.join(ROOT, "app", "static", "docs.html"), encoding="utf-8").read()
    missing = sorted(n for n in _exported(ctl) if n not in docs)
    assert not missing, f"docs.html does not mention: {missing}"
    assert 'id="prometheus"' in docs and 'id="metrics-list"' in docs


def test_the_grafana_dashboard_only_uses_metrics_that_exist(ctl):
    import json
    raw = open(os.path.join(ROOT, "docs", "grafana", "czii-dashboard.json"), encoding="utf-8").read()
    dash = json.loads(raw)
    used = set(re.findall(r"czii_[a-z0-9_]+", raw))
    assert used and used <= _exported(ctl), sorted(used - _exported(ctl))
    assert dash["panels"] and all(p["datasource"]["uid"] == "${DS}" for p in dash["panels"])
    assert len({p["id"] for p in dash["panels"]}) == len(dash["panels"])


def test_readme_points_at_the_dashboard_and_docs():
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    assert "docs/grafana/czii-dashboard.json" in readme and "/docs#prometheus" in readme
