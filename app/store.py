"""History, runtime and cost accounting (SQLite, standard library only).

Three kinds of data:
  * samples every few minutes (zone temperatures and setpoints, outside
    temperature, equipment state, room sensors) for the charts,
  * runtime in seconds per hour per equipment kind, accumulated on every poll,
    so cost and "hours run today" stay accurate however often samples are kept,
  * a few counters (blower hours since the filter was changed).
Everything is an estimate of what the *panel reports*, not a meter reading.
"""
import datetime as dt
import sqlite3
import threading
import time

KINDS = ("cool", "heat", "aux", "fan")      # equipment kinds that accumulate runtime


def run_mode(st):
    """'cool' or 'heat' for a running compressor. Auto is resolved by whichever
    zone is further outside its comfort range."""
    m = str(st.get("effective_mode") or st.get("system_mode") or "")
    if m == "Cool":
        return "cool"
    if m in ("Heat", "E Heat"):
        return "heat"
    hot = cold = -999.0
    for z in st.get("zones") or []:
        try:
            hot = max(hot, float(z["temperature"]) - float(z["cool_setpoint"]))
            cold = max(cold, float(z["heat_setpoint"]) - float(z["temperature"]))
        except (KeyError, TypeError, ValueError):
            continue
    return "cool" if hot >= cold else "heat"


def zone_actions(st):
    """What each zone is getting right now: 'cooling', 'heating' (including backup heat), 'fan'
    (air moving, no conditioning), 'idle', or 'off'. A zone only gets conditioned air while the
    equipment runs AND its own vents are open; vents often sit open while the system is idle."""
    kinds = run_kinds(st)
    eq = "heat" if "aux" in kinds else "cool" if "cool" in kinds else \
         "heat" if "heat" in kinds else "fan" if "fan" in kinds else "idle"
    off = str(st.get("system_mode")) == "Off"
    out = []
    for z in st.get("zones") or []:
        try:
            closed = float(z.get("damper_position")) <= 0
        except (TypeError, ValueError):
            closed = False
        if off:
            out.append("off")
        elif closed or eq == "idle":
            out.append("idle")
        else:
            out.append({"cool": "cooling", "heat": "heating", "fan": "fan"}[eq])
    return out


def run_kinds(st):
    """Which equipment kinds are running right now, from a panel status."""
    out = []
    if st.get("compressor"):
        out.append(run_mode(st))
    if st.get("aux_heat"):
        out.append("aux")
    if st.get("fan"):
        out.append("fan")
    return out


def primary_kind(st):
    """One label for the chart shading: cool, heat, aux or ''."""
    k = [x for x in run_kinds(st) if x != "fan"]
    return "aux" if "aux" in k else (k[0] if k else "")


class History:
    def __init__(self, path=":memory:", days=90):
        self.days = max(1, int(days))
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        with self.lock:
            for sql in (
                "CREATE TABLE IF NOT EXISTS zone(ts INTEGER, zone INTEGER, temp REAL, heat INTEGER, cool INTEGER, damper INTEGER)",
                "CREATE INDEX IF NOT EXISTS zone_i ON zone(zone, ts)",
                "CREATE TABLE IF NOT EXISTS sysm(ts INTEGER, outside REAL, mode TEXT, kind TEXT, hum REAL)",
                "CREATE INDEX IF NOT EXISTS sysm_i ON sysm(ts)",
                "CREATE TABLE IF NOT EXISTS room(ts INTEGER, sensor TEXT, temp REAL, hum REAL)",
                "CREATE INDEX IF NOT EXISTS room_i ON room(sensor, ts)",
                "CREATE TABLE IF NOT EXISTS runtime(hour INTEGER, key TEXT, seconds REAL, PRIMARY KEY(hour, key))",
                "CREATE TABLE IF NOT EXISTS counters(key TEXT PRIMARY KEY, value REAL)",
            ):
                self.db.execute(sql)
        self._pruned = 0

    # -- writing ----------------------------------------------------------------
    def sample(self, ts, st, rooms=()):
        ts = int(ts)
        with self.lock:
            self.db.execute("BEGIN")
            try:
                for i, z in enumerate(st.get("zones") or [], start=1):
                    self.db.execute("INSERT INTO zone VALUES(?,?,?,?,?,?)",
                                    (ts, i, z.get("temperature"), z.get("heat_setpoint"),
                                     z.get("cool_setpoint"), z.get("damper_position")))
                self.db.execute("INSERT INTO sysm VALUES(?,?,?,?,?)",
                                (ts, st.get("outside_temp"), st.get("system_mode"), primary_kind(st),
                                 st.get("zone1_humidity")))
                for sid, temp, hum in rooms:
                    self.db.execute("INSERT INTO room VALUES(?,?,?,?)", (ts, sid, temp, hum))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
        if ts - self._pruned > 6 * 3600:
            self.prune(ts)

    def add_runtime(self, ts, seconds, kinds):
        hour = int(ts) // 3600 * 3600
        with self.lock:
            for k in kinds:
                self.db.execute("INSERT INTO runtime VALUES(?,?,?) ON CONFLICT(hour,key) "
                                "DO UPDATE SET seconds = seconds + excluded.seconds", (hour, k, float(seconds)))

    def counter_add(self, key, v):
        with self.lock:
            self.db.execute("INSERT INTO counters VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value = value + excluded.value",
                            (key, float(v)))

    def counter(self, key):
        with self.lock:
            r = self.db.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()
        return float(r[0]) if r else 0.0

    def counter_set(self, key, v):
        with self.lock:
            self.db.execute("INSERT INTO counters VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (key, float(v)))

    def prune(self, now=None):
        now = int(now or time.time())
        self._pruned = now
        cut = now - self.days * 86400
        with self.lock:
            for t in ("zone", "sysm", "room"):
                self.db.execute(f"DELETE FROM {t} WHERE ts < ?", (cut,))
            self.db.execute("DELETE FROM runtime WHERE hour < ?", (now - 400 * 86400,))

    # -- reading ----------------------------------------------------------------
    NO_SENSOR = -1      # saved by versions before 2.0 when the panel had no outdoor sensor

    @classmethod
    def _outdoor(cls, v):
        return None if v is None or v == cls.NO_SENSOR else v

    @staticmethod
    def _thin(rows, limit):
        if len(rows) <= limit:
            return rows
        step = len(rows) / float(limit)
        return [rows[int(i * step)] for i in range(limit)] + [rows[-1]]

    def series(self, zone, since, until=None, sensors=(), limit=400):
        until = int(until or time.time())
        since = int(since)
        with self.lock:
            z = self.db.execute("SELECT ts,temp,heat,cool,damper FROM zone WHERE zone=? AND ts BETWEEN ? AND ? ORDER BY ts",
                                (zone, since, until)).fetchall()
            s = self.db.execute("SELECT ts,outside,kind FROM sysm WHERE ts BETWEEN ? AND ? ORDER BY ts",
                                (since, until)).fetchall()
            rooms = {sid: self.db.execute("SELECT ts,temp FROM room WHERE sensor=? AND ts BETWEEN ? AND ? ORDER BY ts",
                                          (sid, since, until)).fetchall() for sid in sensors}
        runs, cur = [], None                       # equipment shading: [start, end, kind]
        for ts, _o, kind in s:
            if cur and (kind != cur[2] or ts - cur[1] > 900):
                runs.append(cur)
                cur = None
            if kind:
                if cur is None:
                    cur = [ts, ts, kind]
                else:
                    cur[1] = ts
        if cur:
            runs.append(cur)
        return {"zone": [list(r) for r in self._thin(z, limit)],
                "outside": [[r[0], r[1]] for r in self._thin([r for r in s if self._outdoor(r[1]) is not None], limit)],
                "rooms": {k: [list(r) for r in self._thin(v, limit)] for k, v in rooms.items()},
                "runs": runs}

    def export_points(self, zones, since, until=None, sensors=()):
        """Every saved sample (no thinning) for the given zones, one row per zone per sample, with the
        system-wide values taken at the same moment and the readings of the given room sensors.
        Returns (rows, runs) where rows are dicts."""
        until = int(until or time.time())
        since = int(since)
        zones = [int(z) for z in zones]
        marks = ",".join("?" * len(zones))
        with self.lock:
            z = self.db.execute(
                f"SELECT z.ts,z.zone,z.temp,z.heat,z.cool,z.damper,s.outside,s.mode,s.kind,s.hum FROM zone z "
                f"LEFT JOIN sysm s ON s.ts=z.ts WHERE z.zone IN ({marks}) AND z.ts BETWEEN ? AND ? ORDER BY z.ts,z.zone",
                (*zones, since, until)).fetchall()
            rooms = {sid: {r[0]: (r[1], r[2]) for r in self.db.execute(
                "SELECT ts,temp,hum FROM room WHERE sensor=? AND ts BETWEEN ? AND ?", (sid, since, until))}
                for sid in sensors}
            sysm = self.db.execute("SELECT ts,kind FROM sysm WHERE ts BETWEEN ? AND ? ORDER BY ts", (since, until)).fetchall()
        rows = []
        for ts, zone, temp, heat, cool, damper, outside, mode, kind, hum in z:
            row = {"ts": ts, "zone": zone, "temp": temp, "heat": heat, "cool": cool, "vents": damper,
                   "outdoor": self._outdoor(outside), "mode": mode, "equipment": kind, "humidity": hum, "rooms": {}}
            for sid, m in rooms.items():
                if ts in m:
                    row["rooms"][sid] = {"temp": m[ts][0], "humidity": m[ts][1]}
            rows.append(row)
        runs, cur = [], None
        for ts, kind in sysm:
            if cur and (kind != cur[2] or ts - cur[1] > 900):
                runs.append(cur)
                cur = None
            if kind:
                if cur is None:
                    cur = [ts, ts, kind]
                else:
                    cur[1] = ts
        if cur:
            runs.append(cur)
        return rows, runs

    def runtime_rows(self, since, until=None):
        with self.lock:
            return self.db.execute("SELECT hour,key,seconds FROM runtime WHERE hour BETWEEN ? AND ? ORDER BY hour",
                                   (int(since) // 3600 * 3600, int(until or time.time()))).fetchall()


# --------------------------------------------------------------------------
# Cost estimate
# --------------------------------------------------------------------------
ENERGY_FIELDS = ("price_kwh", "peak_price", "kw_cool", "kw_heat", "kw_fan", "kw_aux", "therms_aux", "price_therm")
ENERGY_DEFAULT = {"price_kwh": None, "peak_start": None, "peak_end": None, "peak_price": None,
                  "kw_cool": None, "kw_heat": None, "kw_fan": None,
                  "aux_fuel": "gas", "kw_aux": None, "therms_aux": None, "price_therm": None}


def _hhmm(v):
    try:
        h, m = str(v).split(":")
        h, m = int(h), int(m)
    except ValueError:
        raise ValueError("times look like 15:00")
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError("times look like 15:00")
    return h * 60 + m


class Energy:
    """Turns runtime hours into an estimated cost from settings the owner
    enters. With nothing entered it still reports hours."""

    def __init__(self, raw=None):
        self.s = dict(ENERGY_DEFAULT)
        try:
            self.s.update(self.normalize(raw or {}))
        except ValueError:
            pass

    @staticmethod
    def normalize(raw):
        if not isinstance(raw, dict):
            raise ValueError("settings must be an object")
        out = {}
        for k in ENERGY_FIELDS:
            v = raw.get(k)
            if v is None or v == "":
                out[k] = None
                continue
            if isinstance(v, bool):
                raise ValueError(f"{k} must be a number")
            try:
                f = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{k} must be a number")
            if not 0 <= f <= 10000:
                raise ValueError(f"{k} must be between 0 and 10000")
            out[k] = f
        for k in ("peak_start", "peak_end"):
            v = raw.get(k)
            if v in (None, ""):
                out[k] = None
            else:
                _hhmm(v)
                out[k] = str(v)
        if (out["peak_start"] is None) != (out["peak_end"] is None):
            raise ValueError("set both peak start and peak end, or neither")
        if out["peak_start"] and out["peak_price"] is None:
            raise ValueError("a peak window needs a peak price")
        fuel = str(raw.get("aux_fuel") or "gas").lower()
        if fuel not in ("gas", "electric"):
            raise ValueError("backup heat fuel must be gas or electric")
        out["aux_fuel"] = fuel
        return out

    def price(self, hour_ts):
        s = self.s
        if s["peak_start"] and s["peak_price"] is not None:
            t = dt.datetime.fromtimestamp(hour_ts)
            m = t.hour * 60 + t.minute
            a, b = _hhmm(s["peak_start"]), _hhmm(s["peak_end"])
            if (a <= m < b) if a <= b else (m >= a or m < b):
                return s["peak_price"]
        return s["price_kwh"]

    def summarize(self, rows):
        """rows: (hour, key, seconds). -> {"days": [...], "total": {...}}"""
        s = self.s
        days = {}
        for hour, key, sec in rows:
            day = dt.datetime.fromtimestamp(hour).strftime("%Y-%m-%d")
            d = days.setdefault(day, {"day": day, "cool_h": 0.0, "heat_h": 0.0, "aux_h": 0.0, "fan_h": 0.0,
                                      "kwh": 0.0, "cost": 0.0, "partial": False})
            h = sec / 3600.0
            if key in ("cool", "heat", "aux", "fan"):
                d[key + "_h"] += h
            kw = {"cool": s["kw_cool"], "heat": s["kw_heat"], "fan": s["kw_fan"],
                  "aux": s["kw_aux"] if s["aux_fuel"] == "electric" else None}.get(key)
            p = self.price(hour)
            if key == "aux" and s["aux_fuel"] == "gas":
                if s["therms_aux"] is None or s["price_therm"] is None:
                    d["partial"] = True
                else:
                    d["cost"] += h * s["therms_aux"] * s["price_therm"]
                continue
            if kw is None or p is None:
                d["partial"] = True
                continue
            d["kwh"] += h * kw
            d["cost"] += h * kw * p
        out = [days[k] for k in sorted(days)]
        tot = {"cool_h": 0.0, "heat_h": 0.0, "aux_h": 0.0, "fan_h": 0.0, "kwh": 0.0, "cost": 0.0, "partial": False}
        for d in out:
            for k in tot:
                tot[k] = (tot[k] or d[k]) if k == "partial" else tot[k] + d[k]
            for k in ("cool_h", "heat_h", "aux_h", "fan_h", "kwh", "cost"):
                d[k] = round(d[k], 3)
        for k in ("cool_h", "heat_h", "aux_h", "fan_h", "kwh", "cost"):
            tot[k] = round(tot[k], 3)
        configured = any(s[k] is not None for k in ("kw_cool", "kw_heat", "kw_fan", "kw_aux", "therms_aux")) \
            and (s["price_kwh"] is not None or s["peak_price"] is not None or s["price_therm"] is not None)
        return {"days": out, "total": tot, "configured": configured, "settings": dict(s)}
