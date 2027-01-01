"""Features layered on the core controller: room sensors and occupancy, timed
holds, scenes and health checks. Each class gets the Controller and only uses
its public methods (set_zone, event, alert, ...), so the locking rules in
main.py still hold."""
import collections
import datetime as dt
import logging
import re
import threading
import time

from .errors import PanelError, ReadOnlyError, ValidationError

log = logging.getLogger("czii")
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

_TRUE = {"on", "true", "1", "yes", "home", "occupied", "detected", "motion", "open"}
_FALSE = {"off", "false", "0", "no", "not_home", "away", "clear", "vacant", "none", "closed"}


def parse_bool(v):
    """ON/OFF, home/not_home, true/false, 1/0 ... -> bool; ValueError otherwise."""
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    raise ValueError(f"not a yes/no value: {v!r}")


def slug(s):
    return re.sub(r"[^a-z0-9_]+", "_", str(s).strip().lower()).strip("_")[:40]


def sensor_id(raw):
    s = slug(raw)
    if not s:
        raise ValueError("sensor id must contain letters or digits")
    return s


# --------------------------------------------------------------------------
# Room sensors and occupancy (fed by Home Assistant, e.g. ThermoPro BLE sensors)
# --------------------------------------------------------------------------
class RoomSensors:
    STALE_S = 1800            # a reading older than this is ignored by rules
    MAX = 32

    def __init__(self, cfg=None):
        self.lock = threading.Lock()
        self.meta, self.data = {}, {}
        for item in cfg or []:
            try:
                sid = sensor_id(item["id"])
                zone = item.get("zone")
                self.meta[sid] = {"name": str(item.get("name") or sid)[:40],
                                  "zone": int(zone) if zone not in (None, "") else None}
            except Exception as e:  # noqa: BLE001 - config errors must not stop startup
                log.error("ignoring room_sensors entry %r: %s", item, e)

    def update(self, sid, temp=None, humidity=None, occupied=None, now=None):
        sid = sensor_id(sid)
        now = now or time.time()
        if temp is not None:
            temp = float(temp)
            if not -60 <= temp <= 160:
                raise ValueError("temperature out of range")
        if humidity is not None:
            humidity = float(humidity)
            if not 0 <= humidity <= 100:
                raise ValueError("humidity must be 0-100")
        with self.lock:
            if sid not in self.meta and sid not in self.data and len(self.data) >= self.MAX:
                raise ValueError("too many sensors")
            d = self.data.setdefault(sid, {})
            if temp is not None:
                d["temp"], d["ts"] = temp, now
            if humidity is not None:
                d["humidity"], d["hts"] = humidity, now
            if occupied is not None:
                occ = parse_bool(occupied)
                if d.get("occupied") is not occ:
                    d["changed"] = now
                d["occupied"] = occ
                d["ots"] = now
        return sid

    def reading(self, sid, now=None):
        now = now or time.time()
        with self.lock:
            d = self.data.get(sid) or {}
            return d["temp"] if "temp" in d and now - d["ts"] <= self.STALE_S else None

    def is_occupied(self, sid):
        with self.lock:
            return bool((self.data.get(sid) or {}).get("occupied"))

    def vacant_minutes(self, sid, now=None):
        """Minutes since the sensor last reported empty, or None if unknown/occupied."""
        now = now or time.time()
        with self.lock:
            d = self.data.get(sid) or {}
            if d.get("occupied") is False:
                return (now - d["changed"]) / 60.0
        return None

    def for_zone(self, zone):
        return [s for s, m in self.meta.items() if m["zone"] == zone]

    def history_rows(self, now=None):
        """(id, temp, humidity) of fresh readings, for the history log."""
        now = now or time.time()
        with self.lock:
            return [(s, d["temp"], d.get("humidity")) for s, d in self.data.items()
                    if "temp" in d and now - d["ts"] <= self.STALE_S]

    def snapshot(self, now=None):
        now = now or time.time()
        with self.lock:
            out = []
            for sid in sorted(set(self.meta) | set(self.data)):
                d, m = self.data.get(sid, {}), self.meta.get(sid, {})
                fresh = "ts" in d and now - d["ts"] <= self.STALE_S
                out.append({"id": sid, "name": m.get("name", sid), "zone": m.get("zone"),
                            "temp": d.get("temp") if fresh else None,
                            "humidity": d.get("humidity") if "hts" in d and now - d["hts"] <= self.STALE_S else None,
                            "occupied": d.get("occupied"),
                            "vacant_minutes": round((now - d["changed"]) / 60.0, 1) if d.get("occupied") is False else None,
                            "age": round(now - d["ts"]) if "ts" in d else None, "stale": not fresh})
            return out


# --------------------------------------------------------------------------
# Timed holds
# --------------------------------------------------------------------------
class HoldTimers:
    MAX_MINUTES = 1440

    def __init__(self, ctl, saved=None):
        self.ctl = ctl
        self.lock = threading.Lock()
        self.t = {}
        for z, until in (saved or {}).items():
            try:
                self.t[int(z)] = float(until)
            except (TypeError, ValueError):
                pass

    def set(self, zones, minutes, now=None):
        until = (now or time.time()) + minutes * 60
        with self.lock:
            for z in zones:
                self.t[z] = until

    def cancel(self, zones):
        with self.lock:
            changed = any(self.t.pop(z, None) is not None for z in zones)
        return changed

    def remaining(self, now=None):
        now = now or time.time()
        with self.lock:
            return {str(z): max(0, int(u - now)) for z, u in self.t.items()}

    def to_state(self):
        with self.lock:
            return {str(z): u for z, u in self.t.items()}

    def tick(self, now=None):
        """End holds whose time is up. Runs even when autonomy is off, because
        a person asked for the timer."""
        ctl, now = self.ctl, now or time.time()
        with self.lock:
            due = [z for z, u in self.t.items() if u <= now]
        if not due:
            return
        if ctl.read_only or ctl.status is None or ctl.is_stale():
            return
        zs = ctl.status.get("zones") or []
        drop = [z for z in due if z in ctl.wx_owned or not (0 < z <= len(zs) and zs[z - 1].get("hold"))]
        if drop:                    # a weather rule took over, or someone already released it
            self.cancel(drop)
            ctl._save_state()
        end = [z for z in due if z not in drop]
        if not end:
            return
        try:
            ctl.set_zone(end, mode="resume", source="timer")      # also clears the timers
        except (ReadOnlyError, ValidationError, PanelError) as e:
            ctl.event("timer", f"could not end the timed hold on zone(s) {end}: {e}")
            return
        names = [ctl.panel.zone_names[z - 1] for z in end if 0 < z <= len(ctl.panel.zone_names)]
        ctl.alert("hold", "Timed hold ended", f"{', '.join(names)} back on the schedule.",
                  kind="timer_ended")


# --------------------------------------------------------------------------
# Scenes
# --------------------------------------------------------------------------
class Scenes:
    MAX = 12

    def __init__(self, ctl, raw=None):
        self.ctl = ctl
        self.items = []
        try:
            self.items = self.normalize(raw or [])
        except ValidationError as e:
            log.error("ignoring scenes: %s", e)

    def normalize(self, raw):
        ctl = self.ctl
        if not isinstance(raw, list):
            raise ValidationError("scenes must be a list")
        if len(raw) > self.MAX:
            raise ValidationError(f"at most {self.MAX} scenes")
        L, n, seen, out = ctl.limits, ctl.panel.zone_count, set(), []
        for s in raw:
            if not isinstance(s, dict):
                raise ValidationError("each scene must be an object")
            name = str(s.get("name") or "").strip()
            if not 1 <= len(name) <= 40:
                raise ValidationError("a scene needs a name of 1-40 characters")
            if name.lower() in seen:
                raise ValidationError(f"two scenes are called {name!r}")
            seen.add(name.lower())
            mode = s.get("mode") or "hold"
            if mode not in ("temp", "hold"):
                raise ValidationError("scene mode must be temp or hold")
            mins = s.get("for_minutes")
            if mins in (None, "", 0):
                mins = None
            else:
                mins = ctl._int("for_minutes", mins)
                if not 1 <= mins <= HoldTimers.MAX_MINUTES:
                    raise ValidationError("hold time must be 1-1440 minutes")
                if mode != "hold":
                    raise ValidationError("a timed scene must use hold")
            zones = {}
            raw_z = s.get("zones")
            if not isinstance(raw_z, dict) or not raw_z:
                raise ValidationError(f"scene {name!r} has no zones")
            for k, v in raw_z.items():
                z = ctl._int("zone", k)
                if not 1 <= z <= n:
                    raise ValidationError(f"zone must be 1-{n}")
                if not isinstance(v, dict):
                    raise ValidationError("each zone needs heat and/or cool")
                h = None if v.get("heat") in (None, "") else ctl._int("heat", v["heat"])
                c = None if v.get("cool") in (None, "") else ctl._int("cool", v["cool"])
                if h is None and c is None:
                    raise ValidationError(f"zone {z} in {name!r} needs a heat or cool setpoint")
                if h is not None and not L["heat_min"] <= h <= L["heat_max"]:
                    raise ValidationError(f"heat must be {L['heat_min']}-{L['heat_max']}")
                if c is not None and not L["cool_min"] <= c <= L["cool_max"]:
                    raise ValidationError(f"cool must be {L['cool_min']}-{L['cool_max']}")
                if h is not None and c is not None and c - h < L["min_gap"]:
                    raise ValidationError(f"cool must be at least {L['min_gap']} above heat")
                zones[z] = {k2: x for k2, x in (("heat", h), ("cool", c)) if x is not None}
            out.append({"name": name, "mode": mode, "for_minutes": mins, "zones": zones})
        return out

    def to_state(self):
        return [{**s, "zones": {str(z): v for z, v in s["zones"].items()}} for s in self.items]

    def names(self):
        return [s["name"] for s in self.items]

    def apply(self, name, source="api"):
        ctl = self.ctl
        sc = next((s for s in self.items if s["name"].lower() == str(name).strip().lower()), None)
        if sc is None:
            raise ValidationError(f"no scene called {name!r}")
        if ctl.read_only:
            raise ReadOnlyError("controller is in read-only mode")
        if ctl.away:
            raise ValidationError("Away is on. Turn Away off first, then apply the scene.")
        groups = {}
        for z, v in sc["zones"].items():
            groups.setdefault((v.get("heat"), v.get("cool")), []).append(z)
        with ctl.op_lock:
            for (h, c), zs in groups.items():
                ctl.set_zone(sorted(zs), h, c, sc["mode"], source=f"scene:{sc['name']}",
                             for_minutes=sc["for_minutes"])
        ctl.last_scene = sc["name"]
        ctl.event(source, f"scene {sc['name']!r} applied")
        ctl.alert("scene", f"Scene: {sc['name']}", "Applied.", kind="scene_applied", push=False)
        return sc


# --------------------------------------------------------------------------
# Health checks
# --------------------------------------------------------------------------
_CLOCK = re.compile(r"^\s*([A-Za-z]{3})\w*\s+(\d{1,2}):(\d{2})\s*([apAP])[mM]?\s*$")


def clock_drift_minutes(panel_time, now):
    """Panel clock minus server clock, in minutes, or None if unparseable."""
    m = _CLOCK.match(panel_time or "")
    if not m or m.group(1).lower() not in DAYS:
        return None
    h = int(m.group(2)) % 12 + (12 if m.group(4).lower() == "p" else 0)
    panel = DAYS.index(m.group(1).lower()) * 1440 + h * 60 + int(m.group(3))
    here = now.weekday() * 1440 + now.hour * 60 + now.minute
    return (panel - here + 5040) % 10080 - 5040


class Health:
    DEFAULTS = {"off_range_f": 3.0, "off_range_minutes": 120, "closed_damper_minutes": 45,
                "short_cycle_count": 5, "long_run_hours": 10.0, "clock_drift_minutes": 5,
                "clock_autosync": False, "filter_hours": 800.0}
    TITLES = {"offrange": "A zone is not reaching its setpoint", "damper": "A zone is calling but its vents are closed",
              "cycling": "The compressor is short-cycling", "longrun": "The compressor has run non-stop for hours",
              "clock": "The panel clock is wrong", "filter": "Time to change the air filter"}

    def __init__(self, ctl, cfg=None):
        self.ctl = ctl
        c = dict(self.DEFAULTS)
        for k, v in (cfg or {}).items():
            if k in c:
                try:
                    c[k] = bool(v) if isinstance(c[k], bool) else type(c[k])(v)
                except (TypeError, ValueError):
                    log.error("bad health.%s: %r", k, v)
        self.cfg = c
        self.issues = {}
        self._since, self._sp = {}, {}
        self._comp, self._run_since, self._ons = None, None, collections.deque()
        self._last_sync = 0.0

    # -- raising and clearing -------------------------------------------------
    def _raise(self, key, kind, msg, zone=None):
        if key in self.issues:
            self.issues[key]["msg"] = msg
            return
        self.issues[key] = {"id": key, "kind": kind, "zone": zone, "msg": msg,
                            "title": self.TITLES[kind], "since": time.time()}
        self.ctl.event("health", msg)
        self.ctl.alert("health", "HVAC: " + self.TITLES[kind], msg, kind="health_issue")

    def _clear(self, key):
        it = self.issues.pop(key, None)
        if it:
            self.ctl.event("health", "resolved: " + it["title"].lower() + (f" ({it['msg']})" if it["msg"] else ""))
            self.ctl.alert("health", "HVAC: resolved", it["title"], kind="health_cleared", push=False)

    def _cond(self, key, kind, bad, msg, since_minutes, now, zone=None):
        """Raise `key` once `bad` has held for `since_minutes`; clear it when it stops."""
        if bad:
            since = self._since.setdefault(key, now)
            if now - since >= since_minutes * 60:
                self._raise(key, kind, msg, zone)
        else:
            self._since.pop(key, None)
            self._clear(key)

    # -- checks run on every good poll ------------------------------------------
    def check(self, st, now=None):
        now = now or time.time()
        c, mode = self.cfg, str(st.get("system_mode"))
        names = self.ctl.panel.zone_names
        for i, z in enumerate(st.get("zones") or [], start=1):
            try:
                t, h, cl = float(z["temperature"]), float(z["heat_setpoint"]), float(z["cool_setpoint"])
            except (KeyError, TypeError, ValueError):
                continue
            nm = names[i - 1] if i <= len(names) else f"Zone {i}"
            if z.get("out"):        # switched Out on purpose: the panel is not conditioning it, so nothing is "wrong"
                for k in (f"offrange:{i}", f"damper:{i}"):
                    self._since.pop(k, None)
                    self._clear(k)
                self._sp.pop(i, None)
                continue
            if self._sp.get(i) != (h, cl):            # setpoints just changed: give it time
                self._sp[i] = (h, cl)
                for k in (f"offrange:{i}", f"damper:{i}"):
                    self._since.pop(k, None)
            x = c["off_range_f"]
            low = mode in ("Heat", "E Heat", "Auto") and t < h - x
            high = mode in ("Cool", "Auto") and t > cl + x
            # once raised, stay raised until it is back within one degree of the limit
            held = f"offrange:{i}" in self.issues and ((mode in ("Heat", "E Heat", "Auto") and t < h - 1) or
                                                       (mode in ("Cool", "Auto") and t > cl + 1))
            self._cond(f"offrange:{i}", "offrange", low or high or held,
                       f"{nm} is {t:.0f}° but is set for {h:.0f}–{cl:.0f}°.", c["off_range_minutes"], now, i)
            calling = (mode in ("Heat", "E Heat", "Auto") and t < h - 2) or (mode in ("Cool", "Auto") and t > cl + 2)
            try: damper = float(z.get("damper_position"))        # the panel reports it as text, e.g. "60"
            except (TypeError, ValueError): damper = None
            self._cond(f"damper:{i}", "damper", bool(calling and damper is not None and damper <= 5),
                       f"{nm} needs {'heat' if t < h else 'cooling'} but its vents are {damper:.0f}% open." if damper is not None else "",
                       c["closed_damper_minutes"], now, i)
        comp = bool(st.get("compressor"))
        if comp and self._comp is False:
            self._ons.append(now)
        self._comp = comp
        while self._ons and now - self._ons[0] > 3600:
            self._ons.popleft()
        if len(self._ons) >= c["short_cycle_count"]:
            self._raise("cycling", "cycling", f"The compressor started {len(self._ons)} times in the last hour.")
        else:
            self._clear("cycling")
        self._run_since = (self._run_since or now) if comp else None
        if self._run_since and now - self._run_since >= c["long_run_hours"] * 3600:
            self._raise("longrun", "longrun", f"The compressor has been running for {(now - self._run_since) / 3600:.0f} hours.")
        else:
            self._clear("longrun")
        drift = clock_drift_minutes(st.get("system_time"), dt.datetime.fromtimestamp(now))
        self._cond("clock", "clock", drift is not None and abs(drift) >= c["clock_drift_minutes"],
                   f"The panel clock is {abs(drift or 0)} minutes {'ahead' if (drift or 0) > 0 else 'behind'}.", 15, now)
        hours = self.ctl.history.counter("filter_fan_s") / 3600.0
        if hours >= c["filter_hours"]:
            self._raise("filter", "filter", f"The blower has run {hours:.0f} hours since the filter was last changed.")
        else:
            self._clear("filter")

    def automation(self, now=None):
        """Optional automatic clock fix (config: health.clock_autosync)."""
        now = now or time.time()
        if self.cfg["clock_autosync"] and "clock" in self.issues and now - self._last_sync > 6 * 3600 \
                and not self.ctl.read_only:
            self._last_sync = now
            try:
                self.ctl.sync_time(source="auto:clock")
            except (ReadOnlyError, ValidationError, PanelError) as e:
                self.ctl.event("health", f"could not fix the panel clock: {e}")

    def filter_reset(self):
        self.ctl.history.counter_set("filter_fan_s", 0)
        self._clear("filter")
        self.ctl.event("api", "filter changed: blower hours reset")

    def snapshot(self):
        return {"issues": sorted(self.issues.values(), key=lambda i: i["since"]),
                "filter": {"hours": round(self.ctl.history.counter("filter_fan_s") / 3600.0, 1),
                           "limit": self.cfg["filter_hours"]},
                "settings": dict(self.cfg)}
