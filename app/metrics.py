"""Prometheus metrics (text exposition format 0.0.4), for graphing in Grafana.

Everything comes from the controller's cached state: a scrape never talks to the panel, so it
cannot slow down or collide with the polling loop on the RS-485 bus. Hand-written on purpose, so
no extra package is needed.
"""
import math

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _esc(v):
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _num(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    f = float(v)
    if math.isnan(f):
        return "NaN"
    if math.isinf(f):
        return "+Inf" if f > 0 else "-Inf"
    return repr(int(f)) if f == int(f) and abs(f) < 1e15 else repr(f)


class _Out:
    def __init__(self):
        self.lines = []
        self.seen = set()

    def family(self, metric, kind, help_, /):
        assert metric not in self.seen, metric
        self.seen.add(metric)
        self.lines.append(f"# HELP {metric} {help_.replace(chr(10), ' ')}")
        self.lines.append(f"# TYPE {metric} {kind}")
        return metric

    def sample(self, metric, value, /, **labels):
        if value is None:
            return
        try:
            v = _num(value)
        except (TypeError, ValueError):
            return
        lab = ",".join(f'{k}="{_esc(x)}"' for k, x in labels.items())
        self.lines.append(f"{metric}{{{lab}}} {v}" if lab else f"{metric} {v}")

    def gauge(self, metric, help_, value, /, **labels):
        self.family(metric, "gauge", help_)
        self.sample(metric, value, **labels)

    def text(self):
        return "\n".join(self.lines) + "\n"


def render(ctl):
    """The metrics page for a Controller, as text."""
    snap = ctl.snapshot()
    st = snap.get("status") or {}
    o = _Out()

    o.gauge("czii_info", "Controller version (1 while running). Label mock is true when MOCK_ONLY is on.", 1,
            version=snap.get("version", ""), mock=str(bool(snap.get("mock"))).lower())
    o.gauge("czii_panel_up", "1 when the panel answered recently, 0 when the data is stale or it never answered.",
            0 if snap.get("stale") else 1)
    o.gauge("czii_last_poll_timestamp_seconds", "Unix time of the last successful panel read.", snap.get("last_ok"))
    o.gauge("czii_last_poll_duration_seconds", "How long the last panel read took.", getattr(ctl, "last_poll_seconds", None))
    o.family("czii_polls_total", "counter", "Panel reads since the controller started, by result.")
    o.sample("czii_polls_total", getattr(ctl, "poll_ok_total", 0), result="ok")
    o.sample("czii_polls_total", getattr(ctl, "poll_fail_total", 0), result="error")
    o.gauge("czii_read_only", "1 when the controller refuses to write to the panel.", snap.get("read_only"))
    o.gauge("czii_away", "1 when Away mode is on.", snap.get("away"))
    o.gauge("czii_autonomy", "1 when the master Auto switch (automatic control) is on.", snap.get("autonomy"))

    o.gauge("czii_outdoor_temperature_fahrenheit", "Outdoor temperature, from the panel sensor or the forecast location.",
            st.get("outside_temp"), source=st.get("outside_source") or "none")
    o.gauge("czii_indoor_humidity_percent", "Indoor humidity reported by the panel.", st.get("zone1_humidity"))
    o.gauge("czii_air_handler_temperature_fahrenheit", "Air handler temperature reported by the panel.",
            st.get("air_handler_temp"))
    o.gauge("czii_system_mode_info", "The system mode, the mode it is running as and the fan setting (value is always 1).",
            1 if st else None, mode=st.get("system_mode") or "", running=st.get("effective_mode") or "",
            fan=st.get("fan_mode") or "")
    for name, key, help_ in (("czii_compressor_running", "compressor", "1 while the compressor runs."),
                             ("czii_aux_heat_running", "aux_heat", "1 while backup heat runs."),
                             ("czii_reversing_valve", "reverse", "1 when the reversing valve is energized."),
                             ("czii_fan_running", "fan", "1 while the blower runs."),
                             ("czii_all_mode", "all_mode", "1 when zone 1's settings rule every zone (ALL).")):
        o.gauge(name, help_, st.get(key))

    names = snap.get("zone_names") or []
    acts = snap.get("zone_actions") or []
    zones = st.get("zones") or []
    zone_metrics = (
        ("czii_zone_temperature_fahrenheit", "temperature", "Room temperature of the zone."),
        ("czii_zone_heat_setpoint_fahrenheit", "heat_setpoint", "Heat setpoint of the zone."),
        ("czii_zone_cool_setpoint_fahrenheit", "cool_setpoint", "Cool setpoint of the zone."),
        ("czii_zone_vents_open_percent", "damper_position", "How open the zone's vents are."),
        ("czii_zone_hold", "hold", "1 when the zone is on hold."),
        ("czii_zone_temporary_hold", "temporary", "1 when the zone is on a temporary hold (until the next schedule change)."),
        ("czii_zone_out", "out", "1 when the zone is set to Out."),
    )
    for name, key, help_ in zone_metrics:
        o.family(name, "gauge", help_)
        for i, z in enumerate(zones):
            o.sample(name, z.get(key), zone=i + 1, name=names[i] if i < len(names) else f"Zone {i + 1}")
    o.family("czii_zone_action", "gauge", "What the zone is getting now: 1 for its current action (cooling, heating, fan, idle, off).")
    for i, a in enumerate(acts):
        o.sample("czii_zone_action", 1, zone=i + 1, name=names[i] if i < len(names) else f"Zone {i + 1}", action=a)

    o.family("czii_equipment_run_seconds_total", "counter",
             "Seconds each kind of equipment has run since the controller started (cool, heat, aux, fan).")
    for kind, secs in sorted((getattr(ctl, "run_seconds", None) or {}).items()):
        o.sample("czii_equipment_run_seconds_total", secs, kind=kind)

    h = snap.get("health") or {}
    f = h.get("filter") or {}
    o.gauge("czii_filter_blower_hours", "Hours the blower has run since the filter was last reset.", f.get("hours"))
    o.gauge("czii_filter_limit_hours", "Blower hours after which the filter reminder appears.", f.get("limit"))
    o.family("czii_health_issue", "gauge", "1 for each open item on the Needs attention list.")
    for it in h.get("issues") or []:
        o.sample("czii_health_issue", 1, kind=it.get("kind", ""), zone=it.get("zone") or "")

    sensors = snap.get("sensors") or []
    for metric, key, help_ in (("czii_room_sensor_temperature_fahrenheit", "temp", "Temperature from a room sensor (fresh readings only)."),
                               ("czii_room_sensor_humidity_percent", "humidity", "Humidity from a room sensor (fresh readings only)."),
                               ("czii_room_sensor_occupied", "occupied", "1 when a room sensor reports the room occupied.")):
        o.family(metric, "gauge", help_)             # all of a family's samples must sit together
        for s in sensors:
            o.sample(metric, s.get(key), sensor=s.get("id", ""), name=s.get("name", ""), zone=s.get("zone") or "")

    p = snap.get("presence") or {}
    o.family("czii_person_home", "gauge", "1 when a person is reported home, 0 when away.")
    for who, home in sorted((p.get("people") or {}).items()):
        o.sample("czii_person_home", home, person=who)

    wx = snap.get("weather") or {}
    o.gauge("czii_forecast_temperature_fahrenheit", "Current temperature at the forecast location.", wx.get("current"))
    o.gauge("czii_forecast_low_24h_fahrenheit", "Lowest forecast temperature in the next 24 hours.", wx.get("low_24h"))
    o.gauge("czii_forecast_high_24h_fahrenheit", "Highest forecast temperature in the next 24 hours.", wx.get("high_24h"))
    o.family("czii_weather_rule_active", "gauge", "1 while a weather rule is overriding its zones.")
    for r in wx.get("rules") or []:
        o.sample("czii_weather_rule_active", r.get("active"), rule=r.get("name", ""))
    return o.text()
