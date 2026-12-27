"""ComfortZone II controller.

Wraps the cz2 Perl script by Ron Isaacson (https://github.com/ronisaacson/cz2, MIT License), which does
all the talking to the panel over a serial or TCP link to its RS-485 bus, with:
  * a polling loop that caches panel status,
  * validated, rate-limited writes (read-only unless READ_ONLY=false),
  * an automation engine (away mode, hold timeout, edge-triggered rules),
  * a small web UI / JSON API,
  * an optional MQTT bridge with Home Assistant discovery.
"""
import datetime as dt
import hmac
import html
import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections import deque

import yaml
from flask import Flask, Response, jsonify, request, send_from_directory

from . import changelogview
from . import exporters
from . import features as fx
from . import metrics
from . import mockpanel
from . import store
from .errors import PanelError, ReadOnlyError, ValidationError

log = logging.getLogger("czii")

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SYSTEM_MODES = ["heat", "cool", "auto", "eheat", "off"]
FAN_MODES = ["auto", "always_on"]
ZONE_MODES = ["temp", "hold", "resume"]

# The panel firmware (via cz2) only accepts these ranges; our limits are
# always clamped inside them.
PANEL_HEAT = (55, 74)
PANEL_COOL = (64, 99)


def env_bool(name, default):
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def mock_only():
    """Mock mode (a pretend panel, no hardware) is on only when MOCK_ONLY is exactly "true"."""
    return os.environ.get("MOCK_ONLY", "").strip().lower() == "true"


def parse_hhmm(v):
    """'7:05' / '07:05' / '22:30' -> datetime.time, or None if invalid."""
    m_ = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(v))
    if not m_:
        return None
    h, mi = int(m_.group(1)), int(m_.group(2))
    return dt.time(h, mi) if h < 24 and mi < 60 else None


def parse_zone_spec(spec):
    spec = str(spec).strip()
    if spec.isdigit():
        n = int(spec)
        return n, [f"Zone {i}" for i in range(1, n + 1)]
    names = [s.strip() for s in spec.split(",") if s.strip()]
    return len(names), names


# --------------------------------------------------------------------------
# Panel (cz2 wrapper)
# --------------------------------------------------------------------------
class Panel:
    def __init__(self, cz2_bin, connect, zones_spec, bus_id=None, timeout=90):
        self.bin = cz2_bin
        self.timeout = timeout
        self.lock = threading.Lock()
        self.zone_count, self.zone_names = parse_zone_spec(zones_spec)
        self.env = dict(os.environ)
        self.env["CZ2_CONNECT"] = connect
        self.env["CZ2_ZONES"] = str(zones_spec)
        if bus_id:
            self.env["CZ2_ID"] = str(bus_id)

    def _run(self, *args):
        cmd = [self.bin, *[str(a) for a in args]]
        # Don't let callers pile up behind a stuck panel: give up waiting for
        # the bus after one timeout period so web threads stay free.
        if not self.lock.acquire(timeout=self.timeout):
            raise PanelError(f"cz2 {args[0]}: panel busy (another command is still running)")
        try:
            p = subprocess.run(cmd, env=self.env, capture_output=True,
                               text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise PanelError(f"cz2 {args[0]} timed out after {self.timeout}s")
        except OSError as e:
            raise PanelError(f"cannot run cz2: {e}")
        finally:
            self.lock.release()
        if p.returncode != 0:
            raise PanelError(f"cz2 {args[0]} failed: {(p.stderr or p.stdout).strip()[:300]}")
        return p.stdout

    def status(self):
        out = self._run("status_data")
        try:
            data = json.loads(out)
        except json.JSONDecodeError as e:
            raise PanelError(f"bad status JSON: {e}")
        data.pop("raw", None)
        for z in data.get("zones", []):
            for k in ("temporary", "hold", "out"):
                z[k] = bool(z.get(k))
        data["all_mode"] = int(data.get("all_mode") or 0)
        return data

    def set_zone(self, zones, kv):
        spec = ",".join(str(z) for z in zones)
        self._run("set_zone", spec, *[f"{k}={v}" for k, v in kv])

    def set_system(self, kv):
        self._run("set_system", *[f"{k}={v}" for k, v in kv])

    def set_time(self, day, hhmm):
        self._run("set_time", day, hhmm)

    def sync_time(self):
        self._run("sync_time")

    def show_schedules(self):
        return parse_schedules(self._run("show_schedules"))

    def set_schedule(self, zones, days, programs, kv):
        """kv items are (key, value); value None means a bare flag (e.g. out)."""
        args = [",".join(map(str, zones)), ",".join(days), ",".join(programs)]
        args += [k if v is None else f"{k}={v}" for k, v in kv]
        self._run("set_schedule", *args)

    def read_all(self, dest=None, table=None):
        if dest is None:
            return self._run("read_all")
        return self._run("read_all", dest, table)

    def read_row(self, dest, table, row):
        return self._run("read", dest, table, row)

    def write_row(self, dest, table, row, data):
        self._run("write", dest, table, row, ".".join(str(b) for b in data))


def parse_schedules(text):
    """Turn cz2's show_schedules table into
    {zone: {day: {program: {start, heat, cool, out}}}}."""
    programs = ["wake", "day", "eve", "sleep"]
    out = {}
    for line in text.splitlines():
        if "|" not in line or line.lstrip().startswith(("Zone", "-", "WAKE")):
            continue
        parts = line.split("|")
        head = parts[0].split()
        if len(parts) != 5 or len(head) != 2 or not head[0].isdigit():
            continue
        zone, day = int(head[0]), head[1].lower()
        entry = {}
        for name, seg in zip(programs, parts[1:]):
            f = seg.split()
            if len(f) != 3 or ":" not in f[0]:
                raise PanelError(f"cannot parse schedule line: {line!r}")
            hh, mm = f[0].split(":")
            is_out = f[1] == "OUT"
            entry[name] = {
                "start": f"{int(hh):02d}:{int(mm):02d}",
                "cool": None if is_out else int(f[1].rstrip("°")),
                "heat": None if is_out else int(f[2].rstrip("°")),
                "out": is_out,
            }
        out.setdefault(zone, {})[day] = entry
    if not out:
        raise PanelError("no schedule rows found in cz2 output")
    return out


# --------------------------------------------------------------------------
# Weather (Open-Meteo: free, no API key)
# --------------------------------------------------------------------------
def _read_version():
    try:
        with open(os.path.join(os.path.dirname(__file__), "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or "0.0"
    except OSError:
        return "0.0"


APP_VERSION = _read_version()
DEFAULT_TITLE = "Home comfort"


def app_title():
    """The name shown in the header, tab title, help page and install name. Set APP_TITLE to change
    it. Control characters are dropped and it is cut to 40 characters, so a stray value cannot break a page."""
    t = " ".join("".join(ch for ch in (os.environ.get("APP_TITLE") or "") if ch.isprintable()).split())[:40].strip()
    return t or DEFAULT_TITLE


def _titled(text, escape):
    """Put the configured title in place of the default one in a page that ships with it."""
    t = app_title()
    return text if t == DEFAULT_TITLE else text.replace(DEFAULT_TITLE, escape(t))


class WeatherService:
    URL = "https://api.open-meteo.com/v1/forecast"

    def __init__(self, lat, lon, refresh_minutes=30, max_age_hours=6, fetcher=None):
        self.lat, self.lon = float(lat), float(lon)
        self.refresh_s = max(5, float(refresh_minutes)) * 60
        self.max_age = float(max_age_hours) * 3600
        self.fetcher = fetcher or self._fetch
        self.hourly = []          # [(epoch_seconds, temp_F)]
        self.observed = None      # (epoch_seconds, temp_F): the model's current reading, newer than the hourly grid
        self.updated = None
        self.error = None
        self.next_try = 0

    def _fetch(self):
        q = urllib.parse.urlencode({
            "latitude": self.lat, "longitude": self.lon, "hourly": "temperature_2m", "current": "temperature_2m",
            "temperature_unit": "fahrenheit", "timeformat": "unixtime",
            "past_hours": 1, "forecast_days": 3, "timezone": "GMT"})
        with urllib.request.urlopen(f"{self.URL}?{q}", timeout=10) as r:
            d = json.load(r)
        try:
            c = d["current"]
            self.observed = (int(c["time"]), float(c["temperature_2m"]))
        except (KeyError, TypeError, ValueError):
            self.observed = None
        return [(int(t), float(v)) for t, v in zip(d["hourly"]["time"], d["hourly"]["temperature_2m"])
                if v is not None]

    def refresh_if_due(self, now=None, force=False):
        now = now or time.time()
        if not force and now < self.next_try:
            return
        try:
            data = self.fetcher()
            if not data:
                raise ValueError("empty forecast")
            self.hourly, self.updated, self.error = data, now, None
            self.next_try = now + self.refresh_s
        except Exception as e:  # noqa: BLE001 - network/format problems must not crash the loop
            self.error = str(e)[:200]
            self.next_try = now + 300
            log.warning("forecast fetch failed: %s", self.error)

    def fresh(self, now=None):
        now = now or time.time()
        return self.updated is not None and now - self.updated <= self.max_age

    def window(self, hours, now=None):
        now = now or time.time()
        return [v for t, v in self.hourly if now - 3600 < t <= now + hours * 3600]

    def current(self, now=None):
        now = now or time.time()
        if self.observed and abs(now - self.observed[0]) <= 3 * 3600:
            return self.observed[1]          # the real "right now" reading when we have one
        if not self.hourly:
            return None
        return min(self.hourly, key=lambda tv: abs(tv[0] - now))[1]


WX_CONDS = {"forecast_low_below", "forecast_high_above", "outdoor_below", "outdoor_above"}


# --------------------------------------------------------------------------
# Controller: state, validation, automation
# --------------------------------------------------------------------------
ALERT_CATEGORIES = ("weather", "panel", "presence", "away", "autonomy", "hold", "health")


class Notifier:
    """Pushover push alerts. Sending happens on a background thread so a slow
    or unreachable network never blocks the controller. Failures are logged and
    dropped (alerts are best-effort)."""
    URL = "https://api.pushover.net/1/messages.json"

    def __init__(self, token, user, device=None, categories=None, sender=None):
        self.token, self.user, self.device = token, user, device
        self.categories = set(categories) if categories else set(ALERT_CATEGORIES)
        self.sender = sender or self._post
        self.q = queue.Queue(maxsize=50)
        self.last_error = None
        self.sent = 0
        threading.Thread(target=self._run, daemon=True).start()

    def wants(self, category):
        return category in self.categories

    def send(self, category, title, message, priority=0, force=False):
        if not (force or self.wants(category)):
            return False
        payload = {"token": self.token, "user": self.user, "title": title[:250],
                   "message": message[:1000] or "-", "priority": max(-1, min(1, int(priority)))}
        if self.device:
            payload["device"] = self.device
        try:
            self.q.put_nowait(payload)
            return True
        except queue.Full:
            log.warning("alert queue full; dropping %r", title)
            return False

    def _post(self, payload):
        data = urllib.parse.urlencode(payload).encode()
        with urllib.request.urlopen(urllib.request.Request(self.URL, data=data), timeout=10) as r:
            r.read()

    def _run(self):
        while True:
            payload = self.q.get()
            try:
                self.sender(payload)
                self.sent += 1
                self.last_error = None
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)
                log.warning("pushover send failed: %s", e)

    def drain(self, timeout=2.0):
        """Wait until queued alerts are sent (for tests)."""
        end = time.time() + timeout
        while time.time() < end and not self.q.empty():
            time.sleep(0.01)
        time.sleep(0.05)


def _eq(a, b):
    """Constant-time compare that tolerates non-ASCII input."""
    return hmac.compare_digest(str(a).encode("utf-8", "replace"), str(b).encode("utf-8", "replace"))


def _and(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else "no zones"


_PERSON = re.compile(r"^[A-Za-z0-9 _.\-]{1,32}$")


class Controller:
    def __init__(self, panel, cfg, read_only, state_path, poll_seconds=30, allow_raw_write=False,
                 weather=None):
        self.panel = panel
        self.read_only = read_only
        self.allow_raw_write = allow_raw_write
        self.schedules = None
        self.schedules_ts = None
        self.state_path = state_path
        self.poll_seconds = max(5, int(poll_seconds))
        self.state_lock = threading.Lock()
        self.cmd_lock = threading.Lock()
        # Serializes automation and anything that changes automation state
        # (away, presence, weather ownership) between the poll thread and web
        # threads. Order: op_lock -> cmd_lock -> panel lock; state_lock is a
        # short leaf lock and never held across a panel call.
        self.op_lock = threading.RLock()
        self.last_write = 0.0
        self.status = None
        self.last_ok = None
        self.last_error = None
        self.events = deque(maxlen=100)
        self.hold_since = {}
        self.rule_state = {}
        self.listeners = []          # callbacks run after each successful poll
        self.recent_writes = {}      # zone -> {field: (value, time written)}, see _remember_writes
        src = str(((cfg or {}).get("outdoor") or {}).get("source", "auto")).lower()
        self.outdoor_source = src if src in ("auto", "panel", "weather") else "auto"
        self._verifying = threading.Lock()
        self.verify_async = os.environ.get("CZ2_VERIFY_ASYNC", "1") != "0"
        self.notifier = None
        self.fail_count = 0
        self.panel_down = False
        # Counters for /metrics (they start at 0 whenever the controller starts)
        self.poll_ok_total = self.poll_fail_total = 0
        self.last_poll_seconds = None
        self.run_seconds = {k: 0.0 for k in store.KINDS}

        lim = (cfg or {}).get("limits") or {}
        self.limits = {
            "heat_min": max(PANEL_HEAT[0], int(lim.get("heat_min", 60))),
            "heat_max": min(PANEL_HEAT[1], int(lim.get("heat_max", 74))),
            "cool_min": max(PANEL_COOL[0], int(lim.get("cool_min", 68))),
            "cool_max": min(PANEL_COOL[1], int(lim.get("cool_max", 82))),
            "min_gap": max(0, int(lim.get("min_gap", 3))),
        }
        auto = (cfg or {}).get("automation") or {}
        saved = self._load_state()
        self.hold_max_hours = float(auto.get("hold_max_hours", 0) or 0)
        away = auto.get("away") or {}
        self.away_heat = int(away.get("heat", 62))
        self.away_cool = int(away.get("cool", 80))
        self.rules = self._load_rules(auto.get("rules") or [])
        # Master autonomy switch: gates every automatic action (rules, hold
        # timeout, and later the weather logic). Persisted; config sets the default.
        # Only values a person chose (UI/API) are persisted; everything else
        # keeps following config.yaml, so editing the file still works.
        self._autonomy_user = "autonomy" in saved
        self.autonomy = bool(saved.get("autonomy", auto.get("enabled", True)))
        self.away = bool(saved.get("away", False))
        # Presence: who is home, reported by phones. Everyone away => Away mode,
        # anyone home => back (only if presence is what turned Away on).
        pcfg = (cfg or {}).get("presence") or {}
        self.presence = {str(k): bool(v) for k, v in (saved.get("presence") or {}).items()}
        self.presence_auto = bool(saved.get("presence_auto", pcfg.get("enabled", False)))
        self.away_by_presence = bool(saved.get("away_by_presence", False))

        # Weather overrides: zones we have pushed above a heat floor / below a
        # cool cap (zone -> (heat, cool) as we left them), so we can hand them
        # back to the schedule and notice when a person has taken over.
        wcfg = dict(cfg.get("weather") or {}) if cfg else {}
        self.weather_cfg = wcfg
        self.wx_owned = {int(k): tuple(v) for k, v in (saved.get("wx_owned") or {}).items()}
        self.wx_manual = set()
        self.wx_state = {}
        self._wx_notes = {}
        raw_wrules = saved.get("weather_rules")
        self._wrules_user = raw_wrules is not None
        if raw_wrules is None:
            raw_wrules = wcfg.get("rules") or []
        self.wrules = self._load_wrules(raw_wrules)
        self._loc_user = bool(saved.get("weather_location"))
        self.weather = weather
        if self.weather is None:
            loc = self._resolve_location(saved)
            if loc:
                self.weather = WeatherService(loc[0], loc[1], wcfg.get("refresh_minutes", 30),
                                              wcfg.get("max_age_hours", 6))
        self._weather_loc_saved = saved.get("weather_location")

        # Layered features (features.py / store.py)
        self.event_listeners = []     # callbacks(kind, category, title, msg): Home Assistant events
        self.last_scene = None
        hcfg = (cfg or {}).get("history") or {}
        hpath = os.environ.get("HISTORY_PATH") or os.path.join(os.path.dirname(state_path) or ".", "history.db")
        self.history = store.History(hpath, hcfg.get("days", 90))
        self.sample_seconds = max(30, int(hcfg.get("sample_seconds", 300)))
        self._last_sample, self._last_rt = 0.0, None
        self.sensors = fx.RoomSensors((cfg or {}).get("room_sensors"))
        self.timers = fx.HoldTimers(self, saved.get("hold_timers"))
        raw_sc = saved.get("scenes")
        self._scenes_user = raw_sc is not None
        self.scenes = fx.Scenes(self, raw_sc if raw_sc is not None else (cfg or {}).get("scenes"))
        raw_en = saved.get("energy")
        self._energy_user = raw_en is not None
        self.energy = store.Energy(raw_en if raw_en is not None else (cfg or {}).get("energy"))
        self.health = fx.Health(self, (cfg or {}).get("health"))

    # -- persistence / events ---------------------------------------------
    def _load_state(self):
        try:
            with open(self.state_path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save_state(self):
        try:
            tmp = self.state_path + ".tmp"
            with open(tmp, "w") as f:
                data = {
                    "away": self.away,
                    "presence": dict(self.presence), "presence_auto": self.presence_auto,
                    "away_by_presence": self.away_by_presence,
                    "wx_owned": {str(z): list(v) for z, v in list(self.wx_owned.items())},
                }
                data["hold_timers"] = self.timers.to_state()
                if self._scenes_user:
                    data["scenes"] = self.scenes.to_state()
                if self._energy_user:
                    data["energy"] = dict(self.energy.s)
                if self._autonomy_user:
                    data["autonomy"] = self.autonomy
                if self._wrules_user:
                    data["weather_rules"] = self.wrules
                if self._loc_user and self.weather:
                    data["weather_location"] = [self.weather.lat, self.weather.lon]
                json.dump(data, f)
            os.replace(tmp, self.state_path)
        except OSError as e:
            log.warning("could not save state: %s", e)

    def alert(self, category, title, msg, priority=0, kind=None, push=True):
        """Push a phone alert (Pushover) and tell Home Assistant. `kind` is the
        finer-grained event name Home Assistant sees (defaults to the category)."""
        if push and self.notifier:
            self.notifier.send(category, title, msg, priority)
        for cb in list(self.event_listeners):
            try:
                cb(kind or category, category, title, msg)
            except Exception:  # noqa: BLE001
                log.exception("event listener failed")

    def event(self, source, msg):
        log.info("[%s] %s", source, msg)
        self.events.appendleft({"ts": int(time.time()), "source": source, "msg": msg})

    # -- rule loading -------------------------------------------------------
    def _load_rules(self, raw):
        rules = []
        for i, r in enumerate(raw):
            try:
                name = str(r["name"])
                when = dict(r.get("when") or {})
                then = dict(r["then"])
                unknown = set(when) - {"days", "between", "outdoor_below", "outdoor_above", "away",
                                       "occupied", "vacant_for", "room_below", "room_above"}
                if unknown:
                    raise ValueError(f"unknown condition(s) {sorted(unknown)}")
                if not when:
                    raise ValueError("rule has no conditions")
                if "days" in when:
                    when["days"] = [str(d).lower()[:3] for d in when["days"]]
                    bad = [d for d in when["days"] if d not in DAYS]
                    if bad:
                        raise ValueError(f"bad day(s) {bad}")
                if "between" in when:
                    a, b = (parse_hhmm(x) for x in when["between"])
                    if a is None or b is None:
                        raise ValueError('between needs two quoted "HH:MM" times')
                    when["between"] = (a, b)
                if "occupied" in when:
                    when["occupied"] = fx.sensor_id(when["occupied"])
                if "vacant_for" in when:
                    v = when["vacant_for"]
                    when["vacant_for"] = (fx.sensor_id(v["sensor"]), float(v.get("minutes", 30)))
                for k in ("room_below", "room_above"):
                    if k in when:
                        when[k] = (fx.sensor_id(when[k]["sensor"]), float(when[k]["temp"]))
                then.setdefault("zones", "all")
                then.setdefault("mode", "temp")
                if then["mode"] not in ZONE_MODES:
                    raise ValueError("then.mode must be temp, hold or resume")
                self._zones_arg(then["zones"])  # validates
                rules.append({"name": name, "when": when, "then": then,
                              "resume_on_exit": bool(r.get("resume_on_exit", False))})
            except Exception as e:  # noqa: BLE001 - config errors must not crash startup
                log.error("ignoring automation rule #%d: %s", i + 1, e)
        return rules

    # -- weather rules ------------------------------------------------------
    def _resolve_location(self, saved):
        loc = saved.get("weather_location")
        if not loc:
            lat, lon = os.environ.get("WEATHER_LAT"), os.environ.get("WEATHER_LON")
            if not (lat and lon):
                lat, lon = self.weather_cfg.get("latitude"), self.weather_cfg.get("longitude")
            loc = [lat, lon] if lat is not None and lon is not None else None
        try:
            return (float(loc[0]), float(loc[1])) if loc else None
        except (TypeError, ValueError):
            log.error("bad weather location %r", loc)
            return None

    def _normalize_wrule(self, raw, idx):
        if not isinstance(raw, dict):
            raise ValidationError("rule must be an object")
        name = str(raw.get("name") or f"Rule {idx + 1}").strip()[:60]
        when_in = dict(raw.get("when") or {})
        unknown = set(when_in) - WX_CONDS - {"lookahead_hours", "margin"}
        if unknown:
            raise ValidationError(f"unknown condition(s) {sorted(unknown)}")
        when = {}
        for k, v in when_in.items():
            if v is None or v == "":
                continue
            try:
                when[k] = float(v)
            except (TypeError, ValueError):
                raise ValidationError(f"{k} must be a number")
        if not (set(when) & WX_CONDS):
            raise ValidationError("pick at least one trigger")
        when.setdefault("lookahead_hours", 12.0)
        when.setdefault("margin", 3.0)
        if not 1 <= when["lookahead_hours"] <= 48:
            raise ValidationError("lookahead_hours must be 1-48")
        if not 0 <= when["margin"] <= 15:
            raise ValidationError("margin must be 0-15")
        then_in = dict(raw.get("then") or {})
        then = {}
        for k in ("heat_floor", "cool_cap"):
            v = then_in.get(k)
            if v is not None and v != "":
                then[k] = self._int(k, v)
        if not then:
            raise ValidationError("set a heat floor and/or a cool cap")
        L = self.limits
        if "heat_floor" in then and not L["heat_min"] <= then["heat_floor"] <= L["heat_max"]:
            raise ValidationError(f"heat floor must be {L['heat_min']}-{L['heat_max']}")
        if "cool_cap" in then and not L["cool_min"] <= then["cool_cap"] <= L["cool_max"]:
            raise ValidationError(f"cool cap must be {L['cool_min']}-{L['cool_max']}")
        return {"name": name, "enabled": bool(raw.get("enabled", True)),
                "zones": self._zones_arg(raw.get("zones", "all")), "when": when, "then": then}

    def _load_wrules(self, raw):
        rules, seen = [], set()
        for i, r in enumerate(raw):
            try:
                n = self._normalize_wrule(r, i)
                if n["name"] in seen:
                    raise ValidationError(f"duplicate rule name {n['name']!r}")
                seen.add(n["name"])
                rules.append(n)
            except ValidationError as e:
                log.error("ignoring weather rule #%d: %s", i + 1, e)
        return rules

    def set_weather_rules(self, raw):
        """Replace the whole rule list (from the UI). Strict: reject on any error."""
        if not isinstance(raw, list) or len(raw) > 20:
            raise ValidationError("rules must be a list of at most 20")
        rules, seen = [], set()
        for i, r in enumerate(raw):
            try:
                n = self._normalize_wrule(r, i)
            except ValidationError as e:
                raise ValidationError(f"rule {i + 1}: {e}")
            if n["name"] in seen:
                raise ValidationError(f"duplicate rule name {n['name']!r}")
            seen.add(n["name"])
            rules.append(n)
        with self.op_lock:
            self.wrules = rules
            self._wrules_user = True
            self.wx_state = {k: v for k, v in self.wx_state.items() if k in seen}
            self._save_state()
        self.event("api", f"weather rules saved ({len(rules)})")

    def set_weather_location(self, lat, lon):
        try:
            lat, lon = float(lat), float(lon)
        except (TypeError, ValueError):
            raise ValidationError("latitude and longitude must be numbers")
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValidationError("latitude/longitude out of range")
        w = self.weather_cfg
        wx = WeatherService(lat, lon, w.get("refresh_minutes", 30), w.get("max_age_hours", 6))
        wx.refresh_if_due(force=True)          # network call: keep it outside the lock
        with self.op_lock:
            self.weather = wx
            self._loc_user = True
            self._save_state()
        self.event("api", f"weather location set to {lat:.3f}, {lon:.3f}")

    def refresh_weather(self):
        if self.weather:
            self.weather.refresh_if_due(force=True)

    # -- polling ------------------------------------------------------------
    def poll_once(self):
        started = time.time()
        try:
            st = self.panel.status()
        except PanelError as e:
            with self.state_lock:
                self.last_error = str(e)
            log.warning("poll failed: %s", e)
            self.fail_count += 1
            self.poll_fail_total += 1
            if self.fail_count == 3 and not self.panel_down:
                self.panel_down = True
                self.event("panel", f"panel not answering: {e}")
                self.alert("panel", "HVAC panel unreachable",
                           "The controller can't talk to the thermostat panel. Automation is paused. "
                           f"Last error: {e}", priority=1, kind="panel_lost")
            return False
        now = time.time()
        self._fill_outdoor(st)
        with self.state_lock:
            self._apply_recent_writes(st, started, now)
            self.status = st
            self.last_ok = now
            self.last_error = None
            self.fail_count = 0
            self.poll_ok_total += 1
            self.last_poll_seconds = round(now - started, 2)
            if self.panel_down:
                self.panel_down = False
                self.event("panel", "panel is answering again")
                self.alert("panel", "HVAC panel back online", "The controller can talk to the panel again.",
                               kind="panel_recovered")
            for i, z in enumerate(st.get("zones", []), start=1):
                if z.get("hold"):
                    self.hold_since.setdefault(i, now)
                else:
                    self.hold_since.pop(i, None)
        try:
            self._record(st, now)
        except Exception:  # noqa: BLE001 - history problems must never stop polling
            log.exception("history/health update failed")
        for cb in self.listeners:
            try:
                cb()
            except Exception:  # noqa: BLE001
                log.exception("listener failed")
        return True

    NO_SENSOR = -1           # what the panel reports for outside_temp when no outdoor sensor is wired

    def _fill_outdoor(self, st):
        """Make st["outside_temp"] always mean "the outdoor temperature", and say where it came from
        in st["outside_source"] ("panel", "weather" or "none"). With no sensor on the panel (it
        reports -1) the current temperature at the forecast location is used instead, so the page,
        history, rules, widgets and Home Assistant all see one consistent value."""
        raw = st.get("outside_temp")
        try:
            panel = float(raw)
        except (TypeError, ValueError):
            panel = None
        has_panel = panel is not None and panel != self.NO_SENSOR
        st["outside_panel"] = raw
        if self.outdoor_source == "panel" or (self.outdoor_source == "auto" and has_panel):
            st["outside_source"] = "panel" if panel is not None else "none"
            if panel is None:
                st["outside_temp"] = None
            return
        wx = self.weather
        t = wx.current() if wx is not None and wx.fresh() else None
        if t is None:
            st["outside_temp"], st["outside_source"] = None, "none"
        else:
            st["outside_temp"], st["outside_source"] = int(round(t)), "weather"

    WRITE_FIELDS = {"heat": ("heat_setpoint", int), "cool": ("cool_setpoint", int),
                    "temp": ("temporary", lambda v: v == "on"), "hold": ("hold", lambda v: v == "on"),
                    "out": ("out", lambda v: v == "on")}

    def _remember_writes(self, zones, kv, when):
        """Show a zone write straight away. A panel read takes 10-20 s, and one that started
        before the write would otherwise publish the old values and make the display flicker
        back. state_lock must not be held."""
        with self.state_lock:
            for n in zones:
                for k, v in kv:
                    field, conv = self.WRITE_FIELDS.get(k, (None, None))
                    if field:
                        self.recent_writes.setdefault(n, {})[field] = (conv(v), when)
            if self.status:
                self._overlay(self.status)

    def _overlay(self, st):
        for n, fields in self.recent_writes.items():
            zs = st.get("zones") or []
            if 1 <= n <= len(zs):
                for field, (v, _) in fields.items():
                    zs[n - 1][field] = v

    def _apply_recent_writes(self, st, started, now):
        """Called with state_lock held for a read that began at `started`. Writes finished
        before that are already in the data, so forget them. Newer ones are not, so keep them
        on top (for at most two minutes, in case a write never took effect)."""
        for n in list(self.recent_writes):
            fields = self.recent_writes[n]
            for field in list(fields):
                if fields[field][1] < started or now - fields[field][1] > 120:
                    del fields[field]
            if not fields:
                del self.recent_writes[n]
        self._overlay(st)

    def _verify_soon(self):
        """Re-read the panel after a write without making the caller wait for it."""
        if self.verify_async:
            if not self._verifying.acquire(blocking=False):
                return
            def run():
                try:
                    self.poll_once()
                except Exception:  # noqa: BLE001
                    log.exception("verify poll failed")
                finally:
                    self._verifying.release()
            threading.Thread(target=run, daemon=True, name="verify-poll").start()
        else:
            self.poll_once()

    def _record(self, st, now):
        """Runtime accounting, chart samples and health checks, once per good poll."""
        if self._last_rt is not None:
            secs = min(now - self._last_rt, self.poll_seconds * 2 + 5)
            kinds = store.run_kinds(st)
            if secs > 0 and kinds:
                self.history.add_runtime(now, secs, kinds)
                for k in kinds:
                    self.run_seconds[k] = self.run_seconds.get(k, 0.0) + secs
                if "fan" in kinds:
                    self.history.counter_add("filter_fan_s", secs)
        self._last_rt = now
        if now - self._last_sample >= self.sample_seconds:
            self._last_sample = now
            self.history.sample(now, st, self.sensors.history_rows(now))
        self.health.check(st, now)

    def is_stale(self):
        return self.last_ok is None or (time.time() - self.last_ok) > self.poll_seconds * 3 + 30

    # -- validation helpers -------------------------------------------------
    def _zones_arg(self, zones):
        n = self.panel.zone_count
        if zones in ("all", "ALL", None):
            return list(range(1, n + 1))
        if isinstance(zones, str) and "," in zones:
            zones = [z.strip() for z in zones.split(",")]       # "1,3,4": several zones
        elif isinstance(zones, (int, str)) and not isinstance(zones, bool):
            zones = [zones]
        out = []
        for z in zones:
            if isinstance(z, bool) or not str(z).strip().isdigit():
                raise ValidationError(f"bad zone {z!r}")
            z = int(z)
            if not 1 <= z <= n:
                raise ValidationError(f"zone must be 1-{n}")
            if z not in out:
                out.append(z)
        if not out:
            raise ValidationError("no zones given")
        return out

    @staticmethod
    def _int(name, v):
        if isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit())):
            raise ValidationError(f"{name} must be a whole number")
        return int(v)

    def _check_setpoints(self, zones, heat, cool):
        L = self.limits
        if heat is not None and not L["heat_min"] <= heat <= L["heat_max"]:
            raise ValidationError(f"heat must be {L['heat_min']}-{L['heat_max']}")
        if cool is not None and not L["cool_min"] <= cool <= L["cool_max"]:
            raise ValidationError(f"cool must be {L['cool_min']}-{L['cool_max']}")
        if heat is None and cool is None:
            return
        st = self.status
        for z in zones:
            zs = (st or {}).get("zones") or []
            cur = zs[z - 1] if 0 < z <= len(zs) else {}
            h = heat if heat is not None else cur.get("heat_setpoint")
            c = cool if cool is not None else cur.get("cool_setpoint")
            if h is None or c is None:
                raise ValidationError("no current status yet; send both heat and cool")
            if c - h < L["min_gap"]:
                raise ValidationError(f"cool must be at least {L['min_gap']} above heat (zone {z}: {h}/{c})")

    def _pace(self):
        wait = 1.0 - (time.time() - self.last_write)
        if wait > 0:
            time.sleep(wait)

    # -- writes ---------------------------------------------------------------
    def set_zone(self, zones, heat=None, cool=None, mode=None, source="api",
                 temp=None, hold=None, out=None, for_minutes=None):
        if self.read_only:
            raise ReadOnlyError("controller is in read-only mode")
        zones = self._zones_arg(zones)
        heat = None if heat is None else self._int("heat", heat)
        cool = None if cool is None else self._int("cool", cool)
        if mode is not None and mode not in ZONE_MODES:
            raise ValidationError("mode must be temp, hold or resume")
        if mode == "resume" and (heat is not None or cool is not None):
            raise ValidationError("resume cannot be combined with setpoints")
        flags = {}
        for name, v in (("temp", temp), ("hold", hold), ("out", out)):
            if v is not None:
                if not isinstance(v, bool):
                    raise ValidationError(f"{name} must be true or false")
                flags[name] = "on" if v else "off"
        mins = None
        if for_minutes is not None:
            mins = self._int("for_minutes", for_minutes)
            if not 1 <= mins <= fx.HoldTimers.MAX_MINUTES:
                raise ValidationError("for_minutes must be 1-1440")
            if mode in ("temp", "resume") or flags.get("hold") == "off":
                raise ValidationError("a timed hold needs hold, not temp or resume")
            if mode is None:
                mode = "hold"
        if heat is None and cool is None and mode is None and not flags:
            raise ValidationError("nothing to change")
        if (heat is not None or cool is not None) and mode is None and not ({"temp", "hold"} & set(flags)):
            mode = "temp"   # the panel reverts setpoints unless temp/hold is on
        self._check_setpoints(zones, heat, cool)

        kv = []
        if heat is not None:
            kv.append(("heat", heat))
        if cool is not None:
            kv.append(("cool", cool))
        if mode == "temp":
            kv += [("temp", "on"), ("hold", "off")]
        elif mode == "hold":
            kv += [("hold", "on"), ("temp", "off")]
        elif mode == "resume":
            kv += [("temp", "off"), ("hold", "off"), ("out", "off")]   # back on the schedule means all three
        for name, v in flags.items():          # explicit flags win over mode
            kv = [(k, x) for k, x in kv if k != name] + [(name, v)]

        with self.cmd_lock:
            self._pace()
            try:
                self.panel.set_zone(zones, kv)
            finally:
                self.last_write = time.time()
        self._remember_writes(zones, kv, self.last_write)
        self.event(source, f"zone {','.join(map(str, zones))}: " + " ".join(f"{k}={v}" for k, v in kv)
                   + (f" for {mins} min" if mins else ""))
        if mins:
            self.timers.set(zones, mins)
            self._save_state()
        elif self.timers.cancel(zones):      # any other change to a timed zone ends its timer
            self._save_state()
        self._verify_soon()

    def set_system(self, mode=None, fan=None, source="api", all_zones=None):
        if self.read_only:
            raise ReadOnlyError("controller is in read-only mode")
        kv = []
        if mode is not None:
            if mode not in SYSTEM_MODES:
                raise ValidationError(f"mode must be one of {SYSTEM_MODES}")
            kv.append(("mode", mode))
        if fan is not None:
            if fan not in FAN_MODES:
                raise ValidationError(f"fan must be one of {FAN_MODES}")
            kv.append(("fan", fan))
        if all_zones is not None:
            if not isinstance(all_zones, bool):
                raise ValidationError("all must be true or false")
            kv.append(("all", "on" if all_zones else "off"))
        if not kv:
            raise ValidationError("nothing to change")
        with self.cmd_lock:
            self._pace()
            try:
                self.panel.set_system(kv)
            finally:
                self.last_write = time.time()
        self.event(source, "system: " + " ".join(f"{k}={v}" for k, v in kv))
        self.poll_once()

    def set_away(self, on, source="api"):
        if self.read_only:
            raise ReadOnlyError("controller is in read-only mode")
        on = bool(on)
        with self.op_lock:
            if on:
                self.set_zone("all", self.away_heat, self.away_cool, "hold", source=source)
            else:
                self.set_zone("all", mode="resume", source=source)
            self.away = on
            if source != "presence":
                self.away_by_presence = False
            self._save_state()
        self.event(source, f"away {'ON' if on else 'off'}")
        self.alert("away", "Away mode " + ("on" if on else "off"),
                   {"presence": "Everyone has left." if on else "Someone is home; back on the schedule."}
                   .get(source, f"Changed by {source}."),
                   kind="away_on" if on else "away_off", push=source != "api")

    def set_autonomy(self, on, source="api"):
        """Master switch for all automatic behaviour. Allowed even in read-only
        mode, because it only gates what the controller *may* do."""
        with self.op_lock:
            self.autonomy = bool(on)
            self._autonomy_user = True
            self._save_state()
        self.event(source, f"autonomy {'ON' if self.autonomy else 'OFF'}")
        self.alert("autonomy", "Automatic control " + ("on" if self.autonomy else "off"), f"Changed by {source}.",
                   kind="autonomy_changed", push=source != "api")

    # -- presence ----------------------------------------------------------------
    def set_presence(self, who, home, source="api"):
        who = str(who or "").strip()
        if not _PERSON.match(who):
            raise ValidationError("'who' must be 1-32 letters, digits, spaces, . _ -")
        if not isinstance(home, bool):
            raise ValidationError("'home' must be true or false")
        with self.state_lock:
            changed = self.presence.get(who) != home
            self.presence[who] = home
        self._save_state()
        if changed:
            self.event("presence", f"{who} is {'home' if home else 'away'}")
            self.alert("presence", f"{who} {'arrived home' if home else 'left home'}",
                       "Presence control is on." if self.presence_auto else "Presence control is off; nothing changed.",
                       kind="presence_changed")
        self._auto_presence()

    def forget_person(self, who):
        with self.state_lock:
            if who not in self.presence:
                raise ValidationError(f"unknown person {who!r}")
            del self.presence[who]
        self._save_state()
        self.event("presence", f"{who} removed")
        self._auto_presence()

    def set_presence_auto(self, on):
        self.presence_auto = bool(on)
        self._save_state()
        self.event("api", f"presence control {'ON' if self.presence_auto else 'OFF'}")
        self._auto_presence()

    def _auto_presence(self):
        """Level-triggered: keeps trying until the panel accepts the change."""
        with self.op_lock:
            if not (self.presence_auto and self.autonomy and self.presence) or self.read_only:
                return
            anyone_home = any(self.presence.values())
            try:
                if not anyone_home and not self.away:
                    self.set_away(True, source="presence")
                    self.away_by_presence = True
                    self._save_state()
                elif anyone_home and self.away and self.away_by_presence:
                    self.set_away(False, source="presence")
                    self.away_by_presence = False
                    self._save_state()
            except (ReadOnlyError, ValidationError, PanelError) as e:
                self._wx_note("presence", f"presence change not applied yet: {e}")

    @staticmethod
    def _hhmm(v):
        t = parse_hhmm(v)
        if t is None:
            raise ValidationError("time must look like 14:30")
        return f"{t.hour}:{t.minute:02d}"

    def set_time(self, day, hhmm, source="api"):
        if self.read_only:
            raise ReadOnlyError("controller is in read-only mode")
        day = str(day).lower()[:3]
        if day not in ("sun", "mon", "tue", "wed", "thu", "fri", "sat"):
            raise ValidationError("bad day")
        t = self._hhmm(hhmm)
        with self.cmd_lock:
            self._pace()
            try:
                self.panel.set_time(day, t)
            finally:
                self.last_write = time.time()
        self.event(source, f"clock set to {day} {t}")
        self.poll_once()

    def sync_time(self, source="api"):
        if self.read_only:
            raise ReadOnlyError("controller is in read-only mode")
        with self.cmd_lock:
            self._pace()
            try:
                self.panel.sync_time()
            finally:
                self.last_write = time.time()
        self.event(source, "clock synced to this host's time")
        self.poll_once()

    def get_schedules(self, refresh=False):
        if refresh or self.schedules is None or time.time() - self.schedules_ts > 300:
            with self.cmd_lock:
                self.schedules = self.panel.show_schedules()
                self.schedules_ts = time.time()
        return self.schedules

    def set_schedule(self, zones, days, programs, start=None, heat=None, cool=None,
                     out=None, source="api"):
        if self.read_only:
            raise ReadOnlyError("controller is in read-only mode")
        zones = self._zones_arg(zones)
        names = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
        if days in ("all", None):
            days = names
        days = [str(d).lower()[:3] for d in ([days] if isinstance(days, str) else days)]
        if not days or any(d not in names for d in days):
            raise ValidationError("bad day list")
        progs = ["wake", "day", "eve", "sleep"]
        if programs in ("all", None):
            programs = progs
        programs = [str(p).lower() for p in ([programs] if isinstance(programs, str) else programs)]
        if not programs or any(p not in progs for p in programs):
            raise ValidationError("programs must be wake, day, eve and/or sleep")
        heat = None if heat is None else self._int("heat", heat)
        cool = None if cool is None else self._int("cool", cool)
        if out is not None and not isinstance(out, bool):
            raise ValidationError("out must be true or false")
        if out and (heat is not None or cool is not None):
            raise ValidationError("a period cannot be OUT and also have setpoints")
        if start is None and heat is None and cool is None and not out:
            raise ValidationError("nothing to change")
        L = self.limits
        if heat is not None and not L["heat_min"] <= heat <= L["heat_max"]:
            raise ValidationError(f"heat must be {L['heat_min']}-{L['heat_max']}")
        if cool is not None and not L["cool_min"] <= cool <= L["cool_max"]:
            raise ValidationError(f"cool must be {L['cool_min']}-{L['cool_max']}")
        if heat is not None and cool is not None and cool - heat < L["min_gap"]:
            raise ValidationError(f"cool must be at least {L['min_gap']} above heat")
        if (heat is None) != (cool is None) and not out:
            # A one-sided change could invert the pair for some periods; check
            # against what is stored now.
            cur = self.get_schedules(refresh=True)
            for z in zones:
                for d in days:
                    for p in programs:
                        c = cur[z][d][p]
                        h2 = heat if heat is not None else c["heat"]
                        c2 = cool if cool is not None else c["cool"]
                        if h2 is not None and c2 is not None and c2 - h2 < L["min_gap"]:
                            raise ValidationError(
                                f"zone {z} {d} {p}: would leave heat {h2} / cool {c2}")
        kv = []
        if start is not None:
            kv.append(("start", self._hhmm(start)))
        if heat is not None:
            kv.append(("heat", heat))
        if cool is not None:
            kv.append(("cool", cool))
        if out:
            kv.append(("out", None))
        with self.cmd_lock:
            self._pace()
            try:
                self.panel.set_schedule(zones, days, programs, kv)
            finally:
                self.last_write = time.time()
        self.schedules = None
        self.event(source, f"schedule zones={zones} days={days} programs={programs} "
                           + " ".join(k if v is None else f"{k}={v}" for k, v in kv))

    # -- raw table access (diagnostics) -------------------------------------------
    def raw_read(self, dest, table, row=None):
        dest, table = self._int("dest", dest), self._int("table", table)
        with self.cmd_lock:
            if row is None:
                return self.panel.read_all(dest, table)
            return self.panel.read_row(dest, table, self._int("row", row))

    def raw_read_all(self):
        with self.cmd_lock:
            return self.panel.read_all()

    def raw_write(self, dest, table, row, data, source="api"):
        if self.read_only:
            raise ReadOnlyError("controller is in read-only mode")
        if not self.allow_raw_write:
            raise ReadOnlyError("raw writes are disabled (set ALLOW_RAW_WRITE=true to enable)")
        dest, table, row = self._int("dest", dest), self._int("table", table), self._int("row", row)
        if not isinstance(data, list) or not data:
            raise ValidationError("data must be a list of bytes")
        data = [self._int("byte", b) for b in data]
        if any(b > 255 for b in data):
            raise ValidationError("bytes must be 0-255")
        with self.cmd_lock:
            self._pace()
            try:
                self.panel.write_row(dest, table, row, data)
            finally:
                self.last_write = time.time()
        self.schedules = None
        self.event(source, f"RAW write {dest}.{table}.{row} = {'.'.join(map(str, data))}")
        self.poll_once()

    # -- scenes, sensors, history, energy ------------------------------------------
    def set_scenes(self, raw):
        items = self.scenes.normalize(raw)
        with self.op_lock:
            self.scenes.items = items
            self._scenes_user = True
            self._save_state()
        self.event("api", f"scenes saved ({len(items)})")

    def apply_scene(self, name, source="api"):
        return self.scenes.apply(name, source)

    def update_sensor(self, sid, temp=None, humidity=None, occupied=None):
        try:
            return self.sensors.update(sid, temp, humidity, occupied)
        except (TypeError, ValueError) as e:
            raise ValidationError(f"bad sensor reading: {e}")

    def set_energy(self, raw):
        try:
            s = store.Energy.normalize(raw)
        except ValueError as e:
            raise ValidationError(str(e))
        self.energy.s = {**store.ENERGY_DEFAULT, **s}
        self._energy_user = True
        self._save_state()
        self.event("api", "cost estimate settings saved")

    def history_series(self, hours, zone):
        hours = max(1, min(int(hours), 24 * 30))
        z = self._zones_arg(zone)[0]
        sensors = self.sensors.for_zone(z)
        out = self.history.series(z, time.time() - hours * 3600, sensors=sensors)
        out["sensors"] = {sid: self.sensors.meta[sid]["name"] for sid in sensors}
        out["hours"], out["zone_n"] = hours, z
        return out

    def export_history(self, hours, zone):
        """Full-resolution history for download. zone is a zone number, a list such as "1,3", or "all"."""
        hours = max(1, min(int(hours), 24 * 90))
        names = self.panel.zone_names
        zones = list(range(1, len(names) + 1)) if str(zone).lower() == "all" else sorted(self._zones_arg(zone))
        sensors = []
        for z in zones:
            sensors += [s for s in self.sensors.for_zone(z) if s not in sensors]
        until = time.time()
        rows, runs = self.history.export_points(zones, until - hours * 3600, until, sensors)
        tz = lambda ts: dt.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")
        return {
            "meta": {"exported_at": tz(until), "hours": hours, "unit": "degrees Fahrenheit",
                     "zones": [{"n": z, "name": names[z - 1]} for z in zones],
                     "room_sensors": {s: self.sensors.meta[s]["name"] for s in sensors},
                     "outdoor_note": "outdoor is the panel sensor when one is connected, otherwise the forecast location's temperature",
                     "samples": len(rows)},
            "columns": ["time", "epoch", "zone", "zone_name", "temperature", "heat_setpoint", "cool_setpoint",
                        "vents_percent", "outdoor", "system_mode", "equipment", "indoor_humidity_percent"],
            "points": [{"time": tz(r["ts"]), "epoch": r["ts"], "zone": r["zone"], "zone_name": names[r["zone"] - 1],
                        "temperature": r["temp"], "heat_setpoint": r["heat"], "cool_setpoint": r["cool"],
                        "vents_percent": r["vents"], "outdoor": r["outdoor"], "system_mode": r["mode"],
                        "equipment": r["equipment"], "indoor_humidity_percent": r["humidity"],
                        "room_sensors": r["rooms"]} for r in rows],
            "equipment_runs": [{"start": tz(a), "end": tz(b), "kind": k} for a, b, k in runs],
        }

    def runtime_summary(self, days=14, since_midnight=False):
        days = max(1, min(int(days), 90))
        first = dt.datetime.combine(dt.date.today() - dt.timedelta(days=days - 1), dt.time())
        out = self.energy.summarize(self.history.runtime_rows(first.timestamp()))
        have = {d["day"]: d for d in out["days"]}
        out["days"] = [have.get((first + dt.timedelta(days=i)).strftime("%Y-%m-%d"),
                                {"day": (first + dt.timedelta(days=i)).strftime("%Y-%m-%d"), "cool_h": 0, "heat_h": 0,
                                 "aux_h": 0, "fan_h": 0, "kwh": 0, "cost": 0, "partial": False})
                       for i in range(days)]
        return out

    # -- automation -------------------------------------------------------------
    def _matches(self, when, now, outdoor):
        if "days" in when and DAYS[now.weekday()] not in when["days"]:
            return False
        if "between" in when:
            a, b = when["between"]
            t = now.time()
            inside = (a <= t < b) if a <= b else (t >= a or t < b)
            if not inside:
                return False
        if "outdoor_below" in when and not (outdoor is not None and outdoor < float(when["outdoor_below"])):
            return False
        if "outdoor_above" in when and not (outdoor is not None and outdoor > float(when["outdoor_above"])):
            return False
        if "away" in when and bool(when["away"]) != self.away:
            return False
        ts = now.timestamp()
        if "occupied" in when and not self.sensors.is_occupied(when["occupied"]):
            return False
        if "vacant_for" in when:
            sid, mins = when["vacant_for"]
            v = self.sensors.vacant_minutes(sid, ts)
            if v is None or v < mins:
                return False
        if "room_below" in when:
            sid, t = when["room_below"]
            r = self.sensors.reading(sid, ts)
            if r is None or not r < t:
                return False
        if "room_above" in when:
            sid, t = when["room_above"]
            r = self.sensors.reading(sid, ts)
            if r is None or not r > t:
                return False
        return True

    def run_automation(self, now=None):
        """Everything automatic runs from here, behind the autonomy switch.
        New autonomous behaviour (e.g. weather-driven overrides) should be
        another step below, so the one switch always governs it."""
        with self.op_lock:
            if self.status is None or self.is_stale():
                return
            self.timers.tick()
            now = now or dt.datetime.now()
            try:
                outdoor = float(self.status.get("outside_temp"))
            except (TypeError, ValueError):
                outdoor = None
            if not self.autonomy:
                # Keep rule edge-state current so switching autonomy back on does
                # not fire a burst of stale transitions.
                for r in self.rules:
                    self.rule_state[r["name"]] = False if self.away else self._matches(r["when"], now, outdoor)
                return
            self._auto_presence()
            self._auto_weather(outdoor)
            self._auto_hold_timeout()
            self._auto_rules(now, outdoor)
            self.health.automation()

    # -- weather overrides ------------------------------------------------------
    def _wx_note(self, key, msg):
        """Log a message once until it changes (avoids spamming every poll)."""
        if self._wx_notes.get(key) != msg:
            self._wx_notes[key] = msg
            self.event("weather", msg)

    def _wx_eval(self, r, outdoor, was_active):
        """Return (active, reason). Hysteresis: once active, a rule stays on until
        the trigger has cleared by `margin` degrees."""
        w, wx = r["when"], self.weather
        look, m = w["lookahead_hours"], w["margin"]
        temps = wx.window(look)
        cur = outdoor if outdoor is not None else wx.current()
        needs_fc = "forecast_low_below" in w or "forecast_high_above" in w
        if needs_fc and not temps:
            return was_active, "no forecast data"
        conds, why = [], []
        if "forecast_low_below" in w:
            lo, t = min(temps), w["forecast_low_below"]
            conds.append(lo < t + (m if was_active else 0)); why.append(f"The forecast low is {lo:.0f}° in the next {look:g} hours (starts below {t:.0f}°)")
        if "forecast_high_above" in w:
            hi, t = max(temps), w["forecast_high_above"]
            conds.append(hi > t - (m if was_active else 0)); why.append(f"The forecast high is {hi:.0f}° in the next {look:g} hours (starts above {t:.0f}°)")
        if "outdoor_below" in w:
            t = w["outdoor_below"]
            conds.append(cur is not None and cur < t + (m if was_active else 0)); why.append(f"It is {cur if cur is None else round(cur)}° outside (starts below {t:.0f}°)")
        if "outdoor_above" in w:
            t = w["outdoor_above"]
            conds.append(cur is not None and cur > t - (m if was_active else 0)); why.append(f"It is {cur if cur is None else round(cur)}° outside (starts above {t:.0f}°)")
        return all(conds), "; ".join(why)

    def _auto_weather(self, outdoor):
        wx = self.weather
        if wx is None or (not self.wrules and not self.wx_owned):
            return
        if self.status.get("all_mode"):
            self._wx_note("all_mode", "ALL mode is on (zone 1 rules every zone): weather overrides paused")
            return
        self._wx_notes.pop("all_mode", None)
        now = time.time()
        if not wx.fresh(now):
            self._wx_note("stale", "forecast is stale or unavailable: leaving zones as they are")
            for r in self.wrules:
                self.wx_state.setdefault(r["name"], {"active": False, "reason": "no fresh forecast"})
            return
        self._wx_notes.pop("stale", None)

        targets = {}
        for r in self.wrules:
            was = self.wx_state.get(r["name"], {}).get("active", False)
            if not r["enabled"]:
                self.wx_state[r["name"]] = {"active": False, "reason": "rule disabled"}
                continue
            active, reason = self._wx_eval(r, outdoor, was)
            self.wx_state[r["name"]] = {"active": active, "reason": reason}
            if active != was:
                self.event("weather", f"{r['name']}: {'ACTIVE' if active else 'cleared'} ({reason})")
                names = [self.panel.zone_names[z - 1] for z in r["zones"] if 0 < z <= len(self.panel.zone_names)]
                what = []
                if "heat_floor" in r["then"]:
                    what.append(f"heat at {r['then']['heat_floor']}° or higher")
                if "cool_cap" in r["then"]:
                    what.append(f"cooling at {r['then']['cool_cap']}° or lower")
                self.alert("weather", f"{r['name']}: {'active' if active else 'cleared'}",
                           f"{reason}. " + (f"Keeping {_and(names)} with {' and '.join(what)}." if active
                                            else f"{', '.join(names)} back on schedule."),
                           kind="weather_active" if active else "weather_cleared")
            if active:
                for z in r["zones"]:
                    t = targets.setdefault(z, {"floor": None, "cap": None})
                    if "heat_floor" in r["then"]:
                        t["floor"] = max(t["floor"] or 0, r["then"]["heat_floor"])
                    if "cool_cap" in r["then"]:
                        t["cap"] = min(t["cap"] or 999, r["then"]["cool_cap"])

        gap = self.limits["min_gap"]
        for z, t in sorted(targets.items()):
            if z in self.wx_manual:
                continue
            cur = self.status["zones"][z - 1]
            h, c = cur["heat_setpoint"], cur["cool_setpoint"]
            own = self.wx_owned.get(z)
            if own is not None and not (cur["hold"] and (h, c) == own):
                self.wx_manual.add(z)
                self.event("weather", f"zone {z} was changed by hand: leaving it alone until the rule clears")
                continue
            nh = max(h, t["floor"]) if t["floor"] else h
            nc = min(c, t["cap"]) if t["cap"] else c
            nc = max(nc, nh + gap)                       # heat floor wins over cool cap
            if (nh, nc) == (h, c):
                continue
            try:
                self.set_zone([z], heat=nh if nh != h else None, cool=nc if nc != c else None,
                              mode="hold", source="weather")
                self.wx_owned[z] = (nh, nc)
                self._save_state()
                self._wx_notes.pop(f"err{z}", None)
            except (ReadOnlyError, ValidationError, PanelError) as e:
                self._wx_note(f"err{z}", f"zone {z}: could not apply {nh}/{nc}: {e}")

        # hand zones back when no active rule covers them any more
        released = [z for z in list(self.wx_owned) if z not in targets]
        resume = [z for z in released if z not in self.wx_manual]
        if resume:
            try:
                self.set_zone(resume, mode="resume", source="weather")
            except (ReadOnlyError, ValidationError, PanelError) as e:
                self._wx_note("release", f"could not release zones {resume}: {e}")
                resume = []
            else:
                self._wx_notes.pop("release", None)
        for z in released:
            if z in resume or z in self.wx_manual:
                self.wx_owned.pop(z, None)
        self.wx_manual &= set(targets)
        if released:
            self._save_state()

    def _auto_hold_timeout(self):
        # release HOLD that has been on too long (never while Away)
        if self.hold_max_hours and not self.away and not self.status.get("all_mode"):
            limit = self.hold_max_hours * 3600
            expired = [z for z, since in list(self.hold_since.items())
                       if time.time() - since > limit and z not in self.wx_owned]
            if expired:
                try:
                    self.set_zone(expired, mode="resume", source="auto:hold-timeout")
                    self.alert("hold", "Hold released",
                               f"Zones {', '.join(map(str, expired))} were held over {self.hold_max_hours:g} h; "
                               "back on schedule.", kind="hold_released")
                except (ReadOnlyError, ValidationError, PanelError) as e:
                    self.event("auto:hold-timeout", f"skipped: {e}")

    def _auto_rules(self, now, outdoor):
        # edge-triggered rules
        for r in self.rules:
            active = False if self.away else self._matches(r["when"], now, outdoor)
            prev = self.rule_state.get(r["name"])
            self.rule_state[r["name"]] = active
            if prev is None or prev == active or self.away:
                continue                      # first sight, no change, or Away overrides
            t = r["then"]
            zs = [z for z in self._zones_arg(t["zones"]) if z not in self.wx_owned]
            if not zs:
                continue                      # all targeted zones are held by a weather override
            try:
                if active:
                    self.set_zone(zs, t.get("heat"), t.get("cool"), t["mode"],
                                  source=f"rule:{r['name']}")
                elif r["resume_on_exit"]:
                    self.set_zone(zs, mode="resume", source=f"rule:{r['name']} (end)")
            except (ReadOnlyError, ValidationError, PanelError) as e:
                self.event(f"rule:{r['name']}", f"skipped: {e}")

    def weather_snapshot(self):
        wx, now = self.weather, time.time()
        out = {"configured": wx is not None, "rules": []}
        if wx is not None:
            win = wx.window(24, now)
            out.update({
                "latitude": wx.lat, "longitude": wx.lon, "updated": wx.updated, "error": wx.error,
                "fresh": wx.fresh(now), "current": wx.current(now),
                "low_24h": min(win) if win else None, "high_24h": max(win) if win else None,
                "hourly": [[t, v] for t, v in wx.hourly if now - 3600 < t <= now + 48 * 3600],
            })
        for r in list(self.wrules):
            st = self.wx_state.get(r["name"], {})
            out["rules"].append({**r, "active": bool(st.get("active")), "reason": st.get("reason", "")})
        out["owned"] = {str(z): list(v) for z, v in list(self.wx_owned.items())}
        out["manual"] = sorted(list(self.wx_manual))
        return out

    # -- snapshot for API / MQTT --------------------------------------------------
    def snapshot(self):
        with self.state_lock:
            return {
                "version": APP_VERSION,
                "mock": bool(getattr(self.panel, "is_mock", False)),
                "status": self.status,
                "zone_actions": store.zone_actions(self.status) if self.status else [],
                "zone_names": self.panel.zone_names,
                "read_only": self.read_only,
                "away": self.away,
                "autonomy": self.autonomy,
                "allow_raw_write": self.allow_raw_write,
                "stale": self.is_stale(),
                "last_ok": self.last_ok,
                "last_error": self.last_error,
                "limits": self.limits,
                "away_setpoints": {"heat": self.away_heat, "cool": self.away_cool},
                "automation": {
                    "enabled": self.autonomy,
                    "hold_max_hours": self.hold_max_hours,
                    "rules": [{"name": r["name"], "active": bool(self.rule_state.get(r["name"]))}
                              for r in self.rules],
                },
                "events": list(self.events)[:30],
                "weather": self.weather_snapshot(),
                "poll_seconds": self.poll_seconds,
                "sensors": self.sensors.snapshot(),
                "scenes": self.scenes.to_state(), "last_scene": self.last_scene,
                "timers": self.timers.remaining(),
                "health": self.health.snapshot(),
                "presence": {"auto": self.presence_auto, "people": dict(self.presence),
                             "by_presence": self.away_by_presence},
                "notifications": {"configured": self.notifier is not None,
                                  "categories": sorted(self.notifier.categories) if self.notifier else [],
                                  "last_error": self.notifier.last_error if self.notifier else None},
            }

    def widget(self, zones=None):
        """Small payload for home-screen widgets and shortcuts."""
        with self.state_lock:
            st = self.status or {}
            names = self.panel.zone_names
            want = zones or list(range(1, len(names) + 1))
            out = []
            for z in want:
                if not 1 <= z <= len(st.get("zones", [])):
                    continue
                zz = st["zones"][z - 1]
                out.append({"n": z, "name": names[z - 1], "temp": zz.get("temperature"),
                            "heat": zz.get("heat_setpoint"), "cool": zz.get("cool_setpoint"),
                            "hold": bool(zz.get("hold")), "out": bool(zz.get("out")),
                            "wx": z in list(self.wx_owned)})
            return {"ts": int(time.time()), "stale": self.is_stale(), "mode": st.get("effective_mode"),
                    "outside": st.get("outside_temp"), "outside_source": st.get("outside_source"), "away": self.away, "autonomy": self.autonomy,
                    "read_only": self.read_only, "zones": out,
                    "active_rules": [n for n, v in list(self.wx_state.items()) if v.get("active")]}


# --------------------------------------------------------------------------
# MQTT bridge (optional)
# --------------------------------------------------------------------------
HA_TO_CZ = {"off": "off", "heat": "heat", "cool": "cool", "heat_cool": "auto"}
CZ_TO_HA = {"Off": "off", "Heat": "heat", "E Heat": "heat", "Cool": "cool", "Auto": "heat_cool"}
CZ_TO_NAME = {"Off": "off", "Heat": "heat", "E Heat": "eheat", "Cool": "cool", "Auto": "auto"}


EVENT_TYPES = ["weather_active", "weather_cleared", "panel_lost", "panel_recovered", "presence_changed",
               "away_on", "away_off", "autonomy_changed", "hold_released", "timer_ended", "scene_applied",
               "health_issue", "health_cleared"]


class MqttBridge:
    """Publishes state and accepts commands, with Home Assistant discovery.

    Topics under <prefix>/ (default czii/):
      state (retained):  zone/<n>/{temp,heat,cool,damper,action,preset}, system/mode, away, autonomy, outdoor_temp,
                         humidity, equipment, compressor, aux, reverse, fan, panel_ok, problem, scene, ...
      commands:          zone/<n>/{heat,cool}/set, zone/<n>/hold_for/set (minutes, 0 = release),
                         zone/<n>/preset/set (temporary|hold|out|none), system/mode/set, away/set, autonomy/set,
                         scene/set (a scene name), filter/reset, presence/<who>/set (home|not_home),
                         sensor/<id>/{temp,humidity} and occupancy/<id>/set (ON|OFF) from Home Assistant
      events (not retained): event  {"event_type": ..., "title": ..., "message": ...}
    """

    def __init__(self, ctl, host, port=1883, user=None, password=None, prefix="czii"):
        import paho.mqtt.client as mqtt
        self.ctl = ctl
        self._pending, self._timers, self._pend_lock = {}, {}, threading.Lock()
        self.p = prefix.strip("/")
        self.dev = {"identifiers": [f"{self.p}_controller"], "name": "ComfortZone II", "manufacturer": "Carrier"}
        self._cache, self._sig, self._dyn = {}, None, set()
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{self.p}-controller")
        if user:
            self.c.username_pw_set(user, password)
        self.c.will_set(f"{self.p}/availability", "offline", retain=True)
        self.c.on_connect = self._on_connect
        self.c.on_message = self._on_message
        self.c.connect_async(host, int(port), keepalive=60)
        self.c.loop_start()
        ctl.listeners.append(self.publish_state)
        ctl.event_listeners.append(self.publish_event)

    def _pub(self, topic, payload, retain=True):
        self.c.publish(topic, payload, retain=retain)

    def _state(self, topic, payload):
        """Publish a state value only when it changed (the cache is cleared on reconnect)."""
        if payload is None:
            return
        payload = str(payload)
        if self._cache.get(topic) != payload:
            self._cache[topic] = payload
            self._pub(topic, payload)

    def _on_connect(self, client, userdata, flags, rc, props=None):
        if getattr(rc, "is_failure", False):
            log.error("MQTT connect failed: %s", rc)
            return
        log.info("MQTT connected")
        self._cache.clear()
        self._sig = None
        self._pub(f"{self.p}/availability", "online")
        client.subscribe(f"{self.p}/#")
        self._discovery()
        self.publish_state()

    # -- discovery ---------------------------------------------------------------
    def _ent(self, comp, oid, name, **kw):
        """Publish one discovery config; returns its topic."""
        topic = f"homeassistant/{comp}/{self.p}_{oid}/config"
        cfg = {"name": name, "unique_id": f"{self.p}_{oid}", "device": self.dev,
               "availability_topic": f"{self.p}/availability", **kw}
        self._pub(topic, json.dumps(cfg))
        return topic

    def _discovery(self):
        ctl, p = self.ctl, self.p
        L = ctl.limits
        for i, name in enumerate(ctl.panel.zone_names, start=1):
            self._ent("climate", f"zone{i}", name,
                      temperature_unit="F", precision=1.0, temp_step=1,
                      min_temp=L["heat_min"], max_temp=L["cool_max"],
                      current_temperature_topic=f"{p}/zone/{i}/temp",
                      temperature_low_state_topic=f"{p}/zone/{i}/heat",
                      temperature_low_command_topic=f"{p}/zone/{i}/heat/set",
                      temperature_high_state_topic=f"{p}/zone/{i}/cool",
                      temperature_high_command_topic=f"{p}/zone/{i}/cool/set",
                      # Mode is system-wide, so it is a separate select entity below
                      # instead of a per-zone control that would change every zone.
                      mode_state_topic=f"{p}/system/mode", modes=["off", "heat", "cool", "heat_cool"],
                      action_topic=f"{p}/zone/{i}/action",
                      preset_modes=["temporary", "hold", "out"],
                      preset_mode_state_topic=f"{p}/zone/{i}/preset",
                      preset_mode_command_topic=f"{p}/zone/{i}/preset/set")
            self._ent("sensor", f"zone{i}_vents", f"{name} vents", state_topic=f"{p}/zone/{i}/damper",
                      unit_of_measurement="%", state_class="measurement", icon="mdi:air-filter")
        self._ent("select", "system_mode", "System mode", state_topic=f"{p}/system/mode_name",
                  command_topic=f"{p}/system/mode/set", options=["heat", "cool", "auto", "eheat", "off"])
        self._ent("switch", "away", "Away mode", state_topic=f"{p}/away", command_topic=f"{p}/away/set")
        self._ent("switch", "autonomy", "Autonomous control", state_topic=f"{p}/autonomy",
                  command_topic=f"{p}/autonomy/set")
        self._ent("sensor", "outdoor", "Outdoor temperature", state_topic=f"{p}/outdoor_temp",
                  unit_of_measurement="°F", device_class="temperature")
        self._ent("sensor", "humidity", "Indoor humidity", state_topic=f"{p}/humidity",
                  unit_of_measurement="%", device_class="humidity", state_class="measurement")
        self._ent("sensor", "equipment", "Equipment", state_topic=f"{p}/equipment", icon="mdi:hvac")
        for oid, name, dc in (("compressor", "Compressor", "running"), ("aux", "Backup heat", "running"),
                              ("reverse", "Reversing valve", None), ("fan", "Blower fan", "running")):
            kw = {"device_class": dc} if dc else {}
            self._ent("binary_sensor", oid, name, state_topic=f"{p}/{oid}", **kw)
        self._ent("binary_sensor", "panel_ok", "Panel reachable", state_topic=f"{p}/panel_ok",
                  device_class="connectivity")
        self._ent("binary_sensor", "problem", "Needs attention", state_topic=f"{p}/problem",
                  json_attributes_topic=f"{p}/problem/attrs", device_class="problem")
        self._ent("sensor", "forecast_low", "Forecast low (24 h)", state_topic=f"{p}/forecast/low",
                  unit_of_measurement="°F", device_class="temperature")
        self._ent("sensor", "forecast_high", "Forecast high (24 h)", state_topic=f"{p}/forecast/high",
                  unit_of_measurement="°F", device_class="temperature")
        for oid, name in (("cool_h", "Cooling run time today"), ("heat_h", "Heating run time today"),
                          ("aux_h", "Backup heat run time today"), ("fan_h", "Blower run time today")):
            self._ent("sensor", f"rt_{oid}", name, state_topic=f"{p}/runtime/{oid}", unit_of_measurement="h",
                      device_class="duration", state_class="total_increasing")
        self._ent("sensor", "kwh_today", "Estimated energy today", state_topic=f"{p}/runtime/kwh",
                  unit_of_measurement="kWh", device_class="energy", state_class="total_increasing")
        self._ent("sensor", "cost_today", "Estimated cost today", state_topic=f"{p}/runtime/cost",
                  unit_of_measurement="USD", device_class="monetary", state_class="total")
        self._ent("sensor", "filter_hours", "Filter blower hours", state_topic=f"{p}/filter/hours",
                  unit_of_measurement="h", state_class="measurement", icon="mdi:air-filter")
        self._ent("button", "filter_reset", "Filter changed", command_topic=f"{p}/filter/reset",
                  payload_press="PRESS", icon="mdi:air-filter")
        self._ent("event", "events", "Controller events", state_topic=f"{p}/event", event_types=EVENT_TYPES)

    def _discovery_dynamic(self):
        """Entities that depend on the rule, scene and people lists."""
        ctl, p = self.ctl, self.p
        topics = set()
        for i, r in enumerate(list(ctl.wrules), start=1):
            topics.add(self._ent("binary_sensor", f"rule{i}", f"Weather rule: {r['name']}",
                                 state_topic=f"{p}/rule/{i}", icon="mdi:weather-snowy-heavy"))
        names = ctl.scenes.names()
        if names:
            topics.add(self._ent("select", "scene", "Scene", state_topic=f"{p}/scene",
                                 command_topic=f"{p}/scene/set", options=names))
        for who in list(ctl.presence):
            topics.add(self._ent("binary_sensor", f"person_{fx.slug(who)}", f"{who} home",
                                 state_topic=f"{p}/presence/{fx.slug(who)}/state", device_class="presence"))
        for gone in self._dyn - topics:
            self._pub(gone, "")                    # an empty config removes the entity
        self._dyn = topics

    # -- state ---------------------------------------------------------------------
    def publish_event(self, kind, category, title, msg):
        self.c.publish(f"{self.p}/event", json.dumps({"event_type": kind, "category": category, "title": title,
                                                      "message": msg, "ts": int(time.time())}), retain=False)

    @staticmethod
    def _onoff(v):
        return "ON" if v else "OFF"

    def publish_state(self):
        ctl, p = self.ctl, self.p
        snap = ctl.snapshot()
        st = snap["status"]
        self._state(f"{p}/panel_ok", self._onoff(not snap["stale"]))
        sig = (tuple(r["name"] for r in snap["weather"]["rules"]), tuple(ctl.scenes.names()),
               tuple(sorted(snap["presence"]["people"])))
        if sig != self._sig:
            self._sig = sig
            self._discovery_dynamic()
        h = snap["health"]
        self._state(f"{p}/problem", self._onoff(bool(h["issues"])))
        self._state(f"{p}/problem/attrs", json.dumps({"issues": [i["msg"] for i in h["issues"]],
                                                       "count": len(h["issues"])}))
        self._state(f"{p}/filter/hours", h["filter"]["hours"])
        self._state(f"{p}/scene", snap["last_scene"] or "")
        for i, r in enumerate(snap["weather"]["rules"], start=1):
            self._state(f"{p}/rule/{i}", self._onoff(r["active"]))
        for who, home in snap["presence"]["people"].items():
            self._state(f"{p}/presence/{fx.slug(who)}/state", self._onoff(home))
        w = snap["weather"]
        if w.get("low_24h") is not None:
            self._state(f"{p}/forecast/low", round(w["low_24h"], 1))
            self._state(f"{p}/forecast/high", round(w["high_24h"], 1))
        self._state(f"{p}/away", self._onoff(snap["away"]))
        self._state(f"{p}/autonomy", self._onoff(snap["autonomy"]))
        if not st:
            return
        self._state(f"{p}/system/mode", CZ_TO_HA.get(st.get("system_mode"), "off"))
        self._state(f"{p}/system/mode_name", CZ_TO_NAME.get(st.get("system_mode"), "off"))
        if st.get("outside_temp") is not None:
            self._state(f"{p}/outdoor_temp", st["outside_temp"])
        if st.get("zone1_humidity") is not None:
            self._state(f"{p}/humidity", st["zone1_humidity"])
        kinds = store.run_kinds(st)
        self._state(f"{p}/compressor", self._onoff(st.get("compressor")))
        self._state(f"{p}/aux", self._onoff(st.get("aux_heat")))
        self._state(f"{p}/reverse", self._onoff(st.get("reverse")))
        self._state(f"{p}/fan", self._onoff(st.get("fan")))
        eq = "backup heat" if "aux" in kinds else "cooling" if "cool" in kinds else \
            "heating" if "heat" in kinds else "fan only" if "fan" in kinds else "idle"
        self._state(f"{p}/equipment", eq)
        actions = store.zone_actions(st)
        for i, z in enumerate(st.get("zones", []), start=1):
            self._state(f"{p}/zone/{i}/temp", z.get("temperature"))
            self._state(f"{p}/zone/{i}/heat", z.get("heat_setpoint"))
            self._state(f"{p}/zone/{i}/cool", z.get("cool_setpoint"))
            self._state(f"{p}/zone/{i}/damper", z.get("damper_position"))
            self._state(f"{p}/zone/{i}/action", actions[i - 1] if i <= len(actions) else "idle")
            self._state(f"{p}/zone/{i}/preset", "out" if z.get("out") else "hold" if z.get("hold")
                        else "temporary" if z.get("temporary") else "none")
        try:
            rt = ctl.runtime_summary(1)
        except Exception:  # noqa: BLE001
            return
        t = rt["total"]
        for k in ("cool_h", "heat_h", "aux_h", "fan_h"):
            self._state(f"{p}/runtime/{k}", round(t[k], 2))
        if rt["configured"]:
            self._state(f"{p}/runtime/kwh", round(t["kwh"], 2))
            self._state(f"{p}/runtime/cost", round(t["cost"], 2))

    # -- commands --------------------------------------------------------------------
    def _echo(self, topic, value):
        """Show a requested change in Home Assistant at once. The panel write can take many seconds
        (it waits for a read in progress), and until then Home Assistant would snap the control
        back to the old value. A rejected or failed change is corrected by _settle()."""
        if not self.ctl.read_only:
            self._state(topic, value)

    def _settle(self):
        """After a command: publish what the controller now believes, which also undoes an echo
        for a change that was refused."""
        try:
            self.publish_state()
        except Exception:  # noqa: BLE001
            log.exception("MQTT state refresh failed")

    def _queue_setpoint(self, zone, key, value):
        """Home Assistant sends the low and high setpoints as two messages.
        Collect them briefly and write once, so the heat/cool gap check sees
        the pair rather than one new value against one stale one."""
        self._echo(f"{self.p}/zone/{zone}/{key}", value)
        with self._pend_lock:
            self._pending.setdefault(zone, {})[key] = value
            if zone in self._timers:
                self._timers[zone].cancel()
            t = threading.Timer(0.8, self._flush_setpoints, args=(zone,))
            t.daemon = True
            self._timers[zone] = t
            t.start()

    def _flush_setpoints(self, zone):
        with self._pend_lock:
            kv = self._pending.pop(zone, {})
            self._timers.pop(zone, None)
        try:
            self.ctl.set_zone(zone, **kv, source="mqtt")
        except (ValueError, ReadOnlyError, ValidationError, PanelError) as e:
            self.ctl.event("mqtt", f"rejected zone {zone} {kv}: {e}")
        finally:
            self._settle()

    PRESETS = {"temporary": dict(temp=True), "hold": dict(hold=True), "out": dict(out=True),
               "none": dict(mode="resume", out=False)}

    def _on_message(self, client, userdata, msg):
        t, v = msg.topic, msg.payload.decode(errors="replace").strip()
        parts = t[len(self.p) + 1:].split("/")
        # Retained commands are ignored on purpose (a broker restart must not replay them);
        # sensor readings are state, so a retained one is fine.
        if msg.retain and parts[0] not in ("sensor", "occupancy"):
            return
        ctl = self.ctl
        p = self.p
        settle = parts[0] in ("system", "autonomy", "away", "scene") or \
            (len(parts) == 4 and parts[0] == "zone" and parts[2] in ("hold_for", "preset"))
        try:
            if parts == ["system", "mode", "set"]:
                if v in CZ_TO_HA.values():
                    self._echo(f"{p}/system/mode", v)
                ctl.set_system(mode=HA_TO_CZ.get(v, v), source="mqtt")
            elif parts == ["autonomy", "set"]:
                self._echo(f"{p}/autonomy", self._onoff(v.upper() == "ON"))
                ctl.set_autonomy(v.upper() == "ON", source="mqtt")
            elif parts == ["away", "set"]:
                self._echo(f"{p}/away", self._onoff(v.upper() == "ON"))
                ctl.set_away(v.upper() == "ON", source="mqtt")
            elif parts == ["scene", "set"]:
                ctl.apply_scene(v, source="mqtt")
            elif parts == ["filter", "reset"]:
                ctl.health.filter_reset()
            elif len(parts) == 3 and parts[0] == "presence" and parts[2] == "set":
                ctl.set_presence(parts[1], fx.parse_bool(v), source="mqtt")
            elif len(parts) == 3 and parts[0] == "sensor" and parts[2] in ("temp", "humidity"):
                ctl.update_sensor(parts[1], **{("temp" if parts[2] == "temp" else "humidity"): float(v)})
            elif len(parts) == 3 and parts[0] == "occupancy" and parts[2] == "set":
                ctl.update_sensor(parts[1], occupied=fx.parse_bool(v))
            elif len(parts) == 4 and parts[0] == "zone" and parts[3] == "set" and parts[2] in ("heat", "cool"):
                self._queue_setpoint(int(parts[1]), parts[2], int(float(v)))
            elif len(parts) == 4 and parts[0] == "zone" and parts[2:] == ["hold_for", "set"]:
                release = v.lower() in ("0", "off", "cancel", "none", "")
                self._echo(f"{p}/zone/{int(parts[1])}/preset", "none" if release else "hold")
                if release:
                    ctl.set_zone(int(parts[1]), mode="resume", source="mqtt")
                else:
                    ctl.set_zone(int(parts[1]), mode="hold", for_minutes=int(float(v)), source="mqtt")
            elif len(parts) == 4 and parts[0] == "zone" and parts[2:] == ["preset", "set"]:
                kw = self.PRESETS[v.lower()]
                self._echo(f"{p}/zone/{int(parts[1])}/preset", v.lower())
                ctl.set_zone(int(parts[1]), source="mqtt", **kw)
        except (KeyError, ValueError, ReadOnlyError, ValidationError, PanelError) as e:
            ctl.event("mqtt", f"rejected {t}={v}: {e}")
        finally:
            if settle:
                self._settle()


# --------------------------------------------------------------------------
# Web app
# --------------------------------------------------------------------------
def create_app(ctl):
    app = Flask(__name__, static_folder=None)
    user, pw = os.environ.get("WEB_USER"), os.environ.get("WEB_PASS")
    token = os.environ.get("API_TOKEN")

    @app.before_request
    def _auth():
        if request.path == "/healthz" or not ((user and pw) or token):
            return None
        if token:
            h = request.headers.get("Authorization", "")
            t = h[7:] if h.lower().startswith("bearer ") else request.headers.get("X-Api-Token", "")
            if t and _eq(t, token):
                return None
        if not (user and pw):
            return Response("token required", 401)
        a = request.authorization
        if a and _eq(a.username or "", user) and _eq(a.password or "", pw):
            return None
        return Response("auth required", 401, {"WWW-Authenticate": 'Basic realm="HVAC"'})

    def body():
        if not request.is_json:
            raise ValidationError("send JSON (Content-Type: application/json)")
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            raise ValidationError("bad JSON body")
        return d

    @app.errorhandler(ValidationError)
    def _bad(e):
        return jsonify(error=str(e)), 400

    @app.errorhandler(ReadOnlyError)
    def _ro(e):
        return jsonify(error=str(e)), 403

    @app.errorhandler(PanelError)
    def _pe(e):
        return jsonify(error=str(e)), 502

    @app.get("/favicon.ico")
    def favicon():
        return "", 204

    @app.get("/healthz")
    def healthz():
        # Unhealthy when the panel hasn't answered for a long while, so a
        # wiring/adapter problem shows up in `docker ps`, not just the log.
        stale = ctl.last_ok is None or time.time() - ctl.last_ok > max(300, ctl.poll_seconds * 6)
        return jsonify(ok=not stale, panel_ok=not stale, last_error=ctl.last_error), (503 if stale else 200)

    def _page(name):
        with open(os.path.join(os.path.dirname(__file__), "static", name), encoding="utf-8") as f:
            body = _titled(f.read(), html.escape)
        return Response(body, mimetype="text/html", headers={"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"})

    @app.get("/assets/<path:name>")
    def assets(name):
        if name == "manifest.webmanifest":
            with open(os.path.join(os.path.dirname(__file__), "static", name), encoding="utf-8") as f:
                m = json.load(f)
            m["name"] = app_title(); m["short_name"] = app_title()[:12].strip()
            return Response(json.dumps(m), mimetype="application/manifest+json", headers={"Cache-Control": "no-cache"})
        return send_from_directory(os.path.join(os.path.dirname(__file__), "static"), name,
                                   max_age=3600)

    @app.get("/changelog")
    def changelog_page():
        base = os.path.dirname(__file__)
        try:
            with open(os.path.join(os.path.dirname(base), "CHANGELOG.md"), encoding="utf-8") as f:
                md = f.read()
            with open(os.path.join(base, "static", "index.html"), encoding="utf-8") as f:
                index_html = f.read()
        except OSError:
            return jsonify({"error": "no changelog in this build"}), 404
        return Response(_titled(changelogview.render_page(md, APP_VERSION, index_html), html.escape), mimetype="text/html",
                        headers={"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"})

    @app.get("/changelog.md")
    def changelog():
        root = os.path.dirname(os.path.dirname(__file__))
        try:
            with open(os.path.join(root, "CHANGELOG.md"), encoding="utf-8") as f:
                return Response(f.read(), mimetype="text/markdown", headers={"Content-Type": "text/markdown; charset=utf-8"})
        except OSError:
            return jsonify({"error": "no changelog in this build"}), 404

    @app.get("/")
    def index():
        return _page("index.html")

    @app.get("/docs")
    def docs():
        # The long-form help that the (?) buttons in the UI link to.
        return _page("docs.html")

    @app.get("/ha/dashboard.yaml")
    def ha_dashboard():
        from . import ha
        return Response(ha.dashboard(ctl.panel.zone_names, scenes=bool(ctl.scenes.names())), mimetype="text/yaml")

    @app.get("/ha/blueprints/<name>.yaml")
    def ha_blueprint(name):
        from . import ha
        if name not in ha.blueprint_names():
            return jsonify(error="no such blueprint"), 404
        return send_from_directory(ha.BLUEPRINTS, name + ".yaml", mimetype="text/yaml")

    @app.get("/metrics")
    def prometheus_metrics():
        """Prometheus scrape target (same login as everything else). Reads cached state only."""
        return Response(metrics.render(ctl), content_type=metrics.CONTENT_TYPE, headers={"Cache-Control": "no-store"})

    @app.get("/api/status")
    def api_status():
        return jsonify(ctl.snapshot())

    @app.post("/api/refresh")
    def api_refresh():
        ctl.poll_once()
        return jsonify(ctl.snapshot())

    @app.post("/api/zone")
    def api_zone():
        d = body()
        if "zone" not in d:
            raise ValidationError("missing 'zone' (use \"all\" to change every zone)")
        ctl.set_zone(d["zone"], d.get("heat"), d.get("cool"), d.get("mode"),
                     temp=d.get("temp"), hold=d.get("hold"), out=d.get("out"),
                     for_minutes=d.get("for_minutes"))
        return jsonify(ctl.snapshot())

    if getattr(ctl.panel, "is_mock", False):
        # Only exists in mock mode (MOCK_ONLY=true). Everywhere else these paths are a plain 404.
        @app.get("/api/mock")
        def api_mock():
            return jsonify(ctl.panel.state())

        @app.post("/api/mock")
        def api_mock_set():
            st = ctl.panel.patch(body())
            ctl.poll_once()
            return jsonify(st)

        @app.post("/api/mock/reset")
        def api_mock_reset():
            st = ctl.panel.reset()
            ctl.schedules = None
            ctl.poll_once()
            return jsonify(st)

    @app.get("/api/history")
    def api_history():
        try:
            return jsonify(ctl.history_series(float(request.args.get("hours", 24)), request.args.get("zone", 1)))
        except ValueError:
            raise ValidationError("hours must be a number")

    @app.get("/api/history/export")
    def api_history_export():
        """Full-resolution download. ?format=json|csv|xlsx|pdf  ?zone=<n>|<n,n,...>|all  ?hours=<n>  ?dataset=chart|runtime (&days=)"""
        fmt = request.args.get("format", "json").lower()
        if fmt not in ("json", "csv", "xlsx", "pdf"):
            raise ValidationError("format must be json, csv, xlsx or pdf")
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        mimes = {"json": "application/json", "csv": "text/csv", "pdf": "application/pdf",
                 "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
        try:
            days = int(request.args.get("days", 14))
            if request.args.get("dataset", "chart") == "runtime":
                data = ctl.runtime_summary(days)
                name = f"comfortzone-runtime-{days}d-{stamp}"
                if fmt in ("xlsx", "pdf"):
                    empty = {"meta": {"exported_at": dt.datetime.now().isoformat(timespec="seconds"), "hours": days * 24,
                                      "zones": [], "room_sensors": {}}, "points": []}
                    body = exporters.history_xlsx(empty, data) if fmt == "xlsx" else exporters.history_pdf(empty, data)
                else:
                    body = exporters.runtime_csv(data) if fmt == "csv" else json.dumps(data, indent=2)
            else:
                hours = float(request.args.get("hours", 24))
                zone = request.args.get("zone", "1")
                data = ctl.export_history(hours, zone)
                zl = data["meta"]["zones"]
                label = "all-zones" if str(zone).lower() == "all" else exporters.slug(zl[0]["name"]) if len(zl) == 1 else "selected-zones"
                name = f"comfortzone-{label}-{int(data['meta']['hours'])}h-{stamp}"
                rt = ctl.runtime_summary(max(1, min(90, -(-int(data["meta"]["hours"]) // 24)))) if fmt in ("xlsx", "pdf") else None
                body = {"json": lambda: json.dumps(data, indent=2), "csv": lambda: exporters.history_csv(data),
                        "xlsx": lambda: exporters.history_xlsx(data, rt), "pdf": lambda: exporters.history_pdf(data, rt)}[fmt]()
        except ValueError:
            raise ValidationError("hours, days and zone must be numbers")
        return Response(body, mimetype=mimes[fmt],
                        headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"', "Cache-Control": "no-store"})

    @app.get("/api/runtime")
    def api_runtime():
        try:
            return jsonify(ctl.runtime_summary(int(request.args.get("days", 14))))
        except ValueError:
            raise ValidationError("days must be a whole number")

    @app.post("/api/energy")
    def api_energy():
        ctl.set_energy(body())
        return jsonify(ctl.runtime_summary(14))

    @app.post("/api/scenes")
    def api_scenes():
        d = body()
        ctl.set_scenes(d.get("scenes"))
        return jsonify(ctl.snapshot())

    @app.post("/api/scene/apply")
    def api_scene_apply():
        d = body()
        ctl.apply_scene(d.get("name"))
        return jsonify(ctl.snapshot())

    @app.post("/api/sensor")
    def api_sensor():
        d = body()
        if "id" not in d:
            raise ValidationError("missing 'id'")
        ctl.update_sensor(d["id"], d.get("temp"), d.get("humidity"), d.get("occupied"))
        return jsonify(sensors=ctl.sensors.snapshot())

    @app.post("/api/filter/reset")
    def api_filter_reset():
        body()
        ctl.health.filter_reset()
        return jsonify(ctl.snapshot())

    @app.post("/api/system")
    def api_system():
        d = body()
        ctl.set_system(d.get("mode"), d.get("fan"), all_zones=d.get("all"))
        return jsonify(ctl.snapshot())

    @app.post("/api/autonomy")
    def api_autonomy():
        d = body()
        if "autonomy" not in d:
            raise ValidationError("missing 'autonomy'")
        ctl.set_autonomy(d["autonomy"])
        return jsonify(ctl.snapshot())

    @app.post("/api/time")
    def api_time():
        d = body()
        if d.get("sync"):
            ctl.sync_time()
        else:
            ctl.set_time(d.get("day"), d.get("time"))
        return jsonify(ctl.snapshot())

    @app.get("/api/schedules")
    def api_schedules():
        return jsonify(schedules=ctl.get_schedules(refresh=request.args.get("refresh") == "1"))

    @app.post("/api/schedule")
    def api_schedule():
        d = body()
        ctl.set_schedule(d.get("zones", "all"), d.get("days", "all"), d.get("programs", "all"),
                         start=d.get("start"), heat=d.get("heat"), cool=d.get("cool"),
                         out=d.get("out"))
        return jsonify(schedules=ctl.get_schedules(refresh=True))

    @app.post("/api/weather/rules")
    def api_weather_rules():
        d = body()
        ctl.set_weather_rules(d.get("rules"))
        return jsonify(ctl.snapshot())

    @app.post("/api/weather/location")
    def api_weather_location():
        d = body()
        ctl.set_weather_location(d.get("latitude"), d.get("longitude"))
        return jsonify(ctl.snapshot())

    @app.post("/api/weather/refresh")
    def api_weather_refresh():
        ctl.refresh_weather()
        return jsonify(ctl.snapshot())

    @app.post("/api/raw/read")
    def api_raw_read():
        d = body()
        return jsonify(output=ctl.raw_read(d.get("dest"), d.get("table"), d.get("row")))

    @app.post("/api/raw/read_all")
    def api_raw_read_all():
        body()
        return jsonify(output=ctl.raw_read_all())

    @app.post("/api/raw/write")
    def api_raw_write():
        d = body()
        ctl.raw_write(d.get("dest"), d.get("table"), d.get("row"), d.get("data"))
        return jsonify(ok=True)

    @app.post("/api/away")
    def api_away():
        d = body()
        if "away" not in d:
            raise ValidationError("missing 'away'")
        ctl.set_away(d["away"])
        return jsonify(ctl.snapshot())

    @app.get("/api/widget")
    def api_widget():
        zs = request.args.get("zones", "")
        try:
            zones = [int(x) for x in zs.split(",") if x.strip()][:8] or None
        except ValueError:
            raise ValidationError("zones must be numbers like 1,2")
        return jsonify(ctl.widget(zones))

    @app.post("/api/presence")
    def api_presence():
        d = body()
        ctl.set_presence(d.get("who"), d.get("home"), source="api")
        return jsonify(ctl.snapshot())

    @app.delete("/api/presence/<who>")
    def api_presence_del(who):
        ctl.forget_person(who)
        return jsonify(ctl.snapshot())

    @app.post("/api/presence/auto")
    def api_presence_auto():
        d = body()
        if not isinstance(d.get("enabled"), bool):
            raise ValidationError("'enabled' must be true or false")
        ctl.set_presence_auto(d["enabled"])
        return jsonify(ctl.snapshot())

    @app.post("/api/notify/test")
    def api_notify_test():
        if not ctl.notifier:
            raise ValidationError("Pushover is not configured (set PUSHOVER_TOKEN and PUSHOVER_USER)")
        ctl.notifier.send("test", "HVAC controller", "Test alert. Pushover is working.", force=True)
        return jsonify(ok=True)

    return app


def poll_loop(ctl, stop):
    while not stop.is_set():
        try:
            if ctl.weather:
                ctl.weather.refresh_if_due()
            if ctl.poll_once():
                ctl.run_automation()
        except Exception:  # noqa: BLE001 - keep the loop alive
            log.exception("poll loop error")
        stop.wait(ctl.poll_seconds)


def load_config(path):
    try:
        with open(path) as f:
            return yaml.safe_load(f) or {}
    except FileNotFoundError:
        log.info("no config file at %s; using defaults", path)
        return {}


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    mock = mock_only()
    state_path = os.environ.get("STATE_PATH", "/data/state.json")
    if mock:
        # A pretend panel keeps its own state and history in a subfolder, so it can never mix with
        # (or overwrite) the data of a real installation that shares the same /data folder.
        mock_dir = os.path.join(os.path.dirname(state_path) or ".", "mock")
        os.makedirs(mock_dir, exist_ok=True)
        state_path = os.path.join(mock_dir, "state.json")
        os.environ["HISTORY_PATH"] = os.path.join(mock_dir, "history.db")
        panel = mockpanel.MockPanel(os.environ.get("CZ2_ZONES") or "Living Room,Bedrooms,Office,Guest",
                                    os.path.join(mock_dir, "mock-panel.json"))
        log.warning("MOCK_ONLY=true: using a pretend panel, no hardware is contacted (data in %s)", mock_dir)
    else:
        connect = os.environ.get("CZ2_CONNECT")
        zones = os.environ.get("CZ2_ZONES")
        if not connect or not zones:
            raise SystemExit("CZ2_CONNECT and CZ2_ZONES must be set")
        panel = Panel(os.environ.get("CZ2_BIN", "/opt/cz2/cz2"), connect, zones, os.environ.get("CZ2_ID"),
                      timeout=float(os.environ.get("CZ2_TIMEOUT", "90")))
    # Nothing real can be damaged in mock mode, so writes are on unless READ_ONLY is set explicitly.
    read_only = env_bool("READ_ONLY", not mock)
    ctl = Controller(panel, load_config(os.environ.get("CONFIG_PATH", "/config/config.yaml")),
                     read_only, state_path,
                     os.environ.get("POLL_SECONDS", 30),
                     env_bool("ALLOW_RAW_WRITE", False))
    if os.environ.get("PUSHOVER_TOKEN") and os.environ.get("PUSHOVER_USER"):
        ncfg = (load_config(os.environ.get("CONFIG_PATH", "/config/config.yaml")).get("notifications") or {})
        ctl.notifier = Notifier(os.environ["PUSHOVER_TOKEN"], os.environ["PUSHOVER_USER"],
                                os.environ.get("PUSHOVER_DEVICE"), ncfg.get("events"))
        log.info("pushover alerts on for: %s", ", ".join(sorted(ctl.notifier.categories)))
    has_auth = bool(os.environ.get("API_TOKEN") or (os.environ.get("WEB_USER") and os.environ.get("WEB_PASS")))
    if not has_auth and not read_only and not mock:
        if not env_bool("ALLOW_NO_AUTH", False):
            raise SystemExit("Refusing to start: READ_ONLY=false with no authentication. Set WEB_USER and "
                             "WEB_PASS (and/or API_TOKEN), or set ALLOW_NO_AUTH=true if the network is trusted.")
        log.warning("writes are enabled and the web UI/API has NO authentication (ALLOW_NO_AUTH=true)")
    if os.environ.get("API_TOKEN") and not (os.environ.get("WEB_USER") and os.environ.get("WEB_PASS")):
        log.warning("API_TOKEN is set without WEB_USER/WEB_PASS: the browser UI cannot sign in")
    log.info("starting: %d zones, read_only=%s, %d rule(s)", panel.zone_count, read_only, len(ctl.rules))
    if os.environ.get("MQTT_HOST"):
        if mock:
            log.warning("MQTT is on while MOCK_ONLY=true: the pretend panel's values are published under the "
                        "'%s' topic prefix. Clear MQTT_HOST, or change MQTT_PREFIX, to keep them out of Home "
                        "Assistant.", os.environ.get("MQTT_PREFIX", "czii"))
        MqttBridge(ctl, os.environ["MQTT_HOST"], os.environ.get("MQTT_PORT", 1883),
                   os.environ.get("MQTT_USER"), os.environ.get("MQTT_PASS"),
                   os.environ.get("MQTT_PREFIX", "czii"))
    stop = threading.Event()
    threading.Thread(target=poll_loop, args=(ctl, stop), daemon=True).start()
    from waitress import serve
    serve(create_app(ctl), host="0.0.0.0", port=int(os.environ.get("WEB_PORT", 8080)), threads=8)


if __name__ == "__main__":
    main()
