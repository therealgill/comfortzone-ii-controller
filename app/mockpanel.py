"""A pretend ComfortZone II panel, for trying the app without any hardware and for testing behaviours.

Only used when the container is started with MOCK_ONLY=true. It has the same methods as
main.Panel (status, set_zone, set_system, ...), but keeps its state in memory (saved to a JSON
file so it survives a restart) instead of talking to a serial port. Every value a real panel
reports can be changed through the "Mock panel" window in the web UI (/api/mock).

An optional simulation makes it behave like a house: rooms drift toward the outdoor
temperature, a zone that is too cold or too warm calls for heat or cooling, the equipment
runs, and the room warms or cools. Turn it off to hold every value exactly where you set it.
"""
import datetime as dt
import json
import os
import threading
import time

from .errors import PanelError, ValidationError

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]      # datetime.weekday() order
SCHED_DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
PROGRAMS = ["wake", "day", "eve", "sleep"]
SYSTEM_MODES = ["Heat", "Cool", "Auto", "E Heat", "Off"]
FAN_MODES = ["Auto", "Always On"]
MODE_KEY = {"heat": "Heat", "cool": "Cool", "auto": "Auto", "eheat": "E Heat", "off": "Off"}

# What the panel firmware accepts (same as main.PANEL_HEAT / PANEL_COOL, repeated here so this
# module does not import main).
HEAT_RANGE = (55, 74)
COOL_RANGE = (64, 99)

# Range of every value the Mock panel window can set: (low, high). The window reads these.
LIMITS = {
    "outside_temp": (-40, 130), "air_handler_temp": (-20, 200), "zone1_humidity": (0, 100),
    "clock_offset_min": (-1440, 1440), "sim_speed": (1, 600), "delay_ms": (0, 15000),
    "temperature": (0, 130), "heat_setpoint": HEAT_RANGE, "cool_setpoint": COOL_RANGE,
    "damper_position": (0, 100),
}
SYSTEM_FLAGS = ("reverse", "fan", "compressor", "aux_heat", "all_mode")
ZONE_FLAGS = ("temporary", "hold", "out")
# Values the simulation computes itself while it is switched on.
SIM_OWNED = ("effective_mode", "air_handler_temp", "reverse", "fan", "compressor", "aux_heat")
SIM_ZONE_OWNED = ("temperature", "damper_position")


def _flag(name, v):
    if isinstance(v, bool):
        return int(v)
    if v in (0, 1, "0", "1"):
        return int(v)
    raise ValidationError(f"{name} must be true or false")


def _num(name, v, lo, hi, kind=int):
    if isinstance(v, bool) or v is None:
        raise ValidationError(f"{name} must be a number")
    try:
        x = kind(v)
    except (TypeError, ValueError):
        raise ValidationError(f"{name} must be a number")
    if not lo <= x <= hi:
        raise ValidationError(f"{name} must be {lo} to {hi}")
    return x


def default_state(zone_count):
    zone = {"temperature": 70.0, "heat_setpoint": 68, "cool_setpoint": 76, "damper_position": 0,
            "temporary": 0, "hold": 0, "out": 0}
    sched = {}
    for z in range(1, zone_count + 1):
        for d in SCHED_DAYS:
            sched[f"{z}.{d}"] = {p: {"start": s, "heat": 68, "cool": 76, "out": False}
                                 for p, s in zip(PROGRAMS, ("06:00", "09:00", "17:00", "22:00"))}
    return {
        "system_mode": "Auto", "effective_mode": "Auto", "fan_mode": "Auto",
        "outside_temp": 55, "air_handler_temp": 70, "zone1_humidity": 40, "clock_offset_min": 0,
        "reverse": 0, "fan": 0, "compressor": 0, "aux_heat": 0, "all_mode": 0,
        "zones": [dict(zone, temperature=70.0 + i) for i in range(zone_count)],
        "sched": sched, "raw": {},
        # How the pretend panel behaves, rather than what it reports
        "simulate": True, "sim_speed": 10, "unreachable": False, "fail_writes": False, "delay_ms": 0,
    }


class MockPanel:
    """Drop-in for main.Panel."""

    is_mock = True

    def __init__(self, zones_spec, state_file=None, clock=time.time):
        from .main import parse_zone_spec            # late: main imports this module
        self.zone_count, self.zone_names = parse_zone_spec(zones_spec)
        self.timeout = 90
        self.lock = threading.RLock()
        self.clock = clock
        self.path = state_file
        self.s = self._load()
        self._last_t = self.clock()
        self._calls = {}                              # zone index -> "heat" / "cool" while calling
        self.log = []                                 # last panel commands, newest last

    # -- saved state ------------------------------------------------------------
    def _load(self):
        base = default_state(self.zone_count)
        try:
            with open(self.path) as f:
                saved = json.load(f)
        except (OSError, TypeError, ValueError):
            return base
        for k, v in saved.items():
            if k in base and k not in ("zones", "sched"):
                base[k] = v
        for i, z in enumerate(saved.get("zones") or []):
            if i < len(base["zones"]) and isinstance(z, dict):
                base["zones"][i].update({k: v for k, v in z.items() if k in base["zones"][i]})
        for k, v in (saved.get("sched") or {}).items():
            if k in base["sched"]:
                base["sched"][k] = v
        return base

    def _save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.s, f)
            os.replace(tmp, self.path)
        except OSError:
            pass                                      # a read-only /data must not break the mock

    # -- the pretend serial link --------------------------------------------------
    def _link(self, writing=False):
        """Everything a real panel call can fail on."""
        d = self.s["delay_ms"]
        if d:
            time.sleep(d / 1000.0)
        if self.s["unreachable"]:
            raise PanelError("cz2 status_data failed: serial timeout (mock panel set to unreachable)")
        if writing and self.s["fail_writes"]:
            raise PanelError("cz2 write failed: panel rejected the command (mock panel set to fail writes)")

    def _note(self, *args):
        self.log.append([int(self.clock()), *[str(a) for a in args]])
        del self.log[:-40]

    # -- clock ------------------------------------------------------------------------
    def panel_time(self):
        t = dt.datetime.fromtimestamp(self.clock()) + dt.timedelta(minutes=self.s["clock_offset_min"])
        h12 = t.hour % 12 or 12
        return f"{DAYS[t.weekday()].capitalize()} {h12}:{t.minute:02d}{'a' if t.hour < 12 else 'p'}m"

    # -- reading ----------------------------------------------------------------------
    def status(self):
        with self.lock:
            self._link()
            if self.s["simulate"]:
                self._step()
            else:
                self._last_t = self.clock()
            s = self.s
            out = {k: s[k] for k in ("system_mode", "effective_mode", "fan_mode", "outside_temp",
                                     "air_handler_temp", "zone1_humidity", *SYSTEM_FLAGS)}
            out["system_time"] = self.panel_time()
            out["zones"] = [dict(z, temperature=int(round(z["temperature"])),
                                 temporary=bool(z["temporary"]), hold=bool(z["hold"]), out=bool(z["out"]))
                            for z in s["zones"]]
            out["all_mode"] = int(s["all_mode"])
            return out

    def state(self):
        """Everything the Mock panel window shows, including the panel time and recent commands."""
        with self.lock:
            if self.s["simulate"]:
                self._step()
            return {"values": json.loads(json.dumps({k: v for k, v in self.s.items() if k not in ("sched", "raw")})),
                    "panel_time": self.panel_time(), "zone_names": self.zone_names, "limits": LIMITS,
                    "modes": SYSTEM_MODES, "fan_modes": FAN_MODES, "sim_owned": list(SIM_OWNED),
                    "sim_zone_owned": list(SIM_ZONE_OWNED), "log": list(self.log[-12:])}

    # -- the simulation -----------------------------------------------------------------
    def _step(self):
        s = self.s
        now = self.clock()
        mins = max(0.0, min((now - self._last_t) / 60.0 * s["sim_speed"], 240.0))
        self._last_t = now
        mode = s["system_mode"]
        heat_ok, cool_ok = mode in ("Heat", "E Heat", "Auto"), mode in ("Cool", "Auto")
        outside = 65.0 if s["outside_temp"] == -1 else float(s["outside_temp"])
        zones = s["zones"]
        worst = {"heat": 0.0, "cool": 0.0}
        for i, z in enumerate(zones):
            ref = zones[0] if s["all_mode"] else z
            t, heat, cool = z["temperature"], ref["heat_setpoint"], ref["cool_setpoint"]
            call = self._calls.get(i)
            if z["out"] or mode == "Off":
                call = None
            else:
                if call == "heat" and t >= heat + 1:
                    call = None
                if call == "cool" and t <= cool - 1:
                    call = None
                if call is None and heat_ok and t < heat:
                    call = "heat"
                elif call is None and cool_ok and t > cool:
                    call = "cool"
            if call:
                self._calls[i] = call
                worst[call] = max(worst[call], abs(t - (heat if call == "heat" else cool)))
            else:
                self._calls.pop(i, None)
        kind = None
        if self._calls:
            kind = "heat" if worst["heat"] >= worst["cool"] and "heat" in self._calls.values() else "cool"
            if kind not in self._calls.values():
                kind = next(iter(self._calls.values()))
        for i, z in enumerate(zones):
            serving = kind is not None and self._calls.get(i) == kind
            z["damper_position"] = 100 if serving else 0
            t = z["temperature"] + (outside - z["temperature"]) * 0.0015 * mins      # leaks to outdoors
            if serving:
                t += (1 / 6.0 if kind == "heat" else -1 / 8.0) * mins              # the equipment
            z["temperature"] = round(min(max(t, LIMITS["temperature"][0]), LIMITS["temperature"][1]), 2)
        aux = kind == "heat" and (mode == "E Heat" or worst["heat"] > 3)
        s["compressor"] = int(kind is not None and mode != "E Heat")
        s["aux_heat"] = int(aux)
        s["reverse"] = int(kind == "cool")
        s["fan"] = int(kind is not None or s["fan_mode"] == "Always On")
        s["air_handler_temp"] = 130 if aux else 105 if kind == "heat" else 52 if kind == "cool" else 72
        s["effective_mode"] = {"heat": "E Heat" if mode == "E Heat" else "Heat", "cool": "Cool"}.get(kind, mode)

    # -- writing (what the app sends) ----------------------------------------------------
    def _check_zone(self, n):
        if not 1 <= n <= self.zone_count:
            raise PanelError(f"Invalid zone {n}")
        return self.s["zones"][n - 1]

    def set_zone(self, zones, kv):
        with self.lock:
            self._link(True)
            for n in zones:
                z = self._check_zone(int(n))
                for k, v in kv:
                    if k == "heat":
                        z["heat_setpoint"] = _panel_range("heat setpoint", v, HEAT_RANGE)
                    elif k == "cool":
                        z["cool_setpoint"] = _panel_range("cool setpoint", v, COOL_RANGE)
                    elif k in ("temp", "hold", "out"):
                        z["temporary" if k == "temp" else k] = int(str(v).lower() in ("on", "1", "true"))
                    else:
                        raise PanelError(f"Invalid parameter '{k}'")
            self._note("set_zone", ",".join(str(z) for z in zones), *[f"{k}={v}" for k, v in kv])
            self._save()

    def set_system(self, kv):
        with self.lock:
            self._link(True)
            for k, v in kv:
                if k == "mode":
                    if v not in MODE_KEY:
                        raise PanelError(f"Invalid mode '{v}'")
                    self.s["system_mode"] = self.s["effective_mode"] = MODE_KEY[v]
                elif k == "fan":
                    self.s["fan_mode"] = "Always On" if v == "always_on" else "Auto"
                elif k == "all":
                    self.s["all_mode"] = int(v == "on")
                else:
                    raise PanelError(f"Invalid parameter '{k}'")
            self._note("set_system", *[f"{k}={v}" for k, v in kv])
            self._save()

    def set_time(self, day, hhmm):
        with self.lock:
            self._link(True)
            try:
                want = DAYS.index(str(day).lower()[:3]) * 1440 + int(hhmm.split(":")[0]) * 60 + int(hhmm.split(":")[1])
            except (ValueError, IndexError):
                raise PanelError(f"Invalid time '{day} {hhmm}'")
            here = dt.datetime.fromtimestamp(self.clock())
            have = here.weekday() * 1440 + here.hour * 60 + here.minute
            self.s["clock_offset_min"] = (want - have + 5040) % 10080 - 5040
            self.s["clock_offset_min"] = max(-1440, min(1440, self.s["clock_offset_min"]))
            self._note("set_time", day, hhmm)
            self._save()

    def sync_time(self):
        with self.lock:
            self._link(True)
            self.s["clock_offset_min"] = 0
            self._note("sync_time")
            self._save()

    def show_schedules(self):
        with self.lock:
            self._link()
            out = {}
            for key, progs in self.s["sched"].items():
                z, d = key.split(".")
                out.setdefault(int(z), {})[d] = {p: dict(e, cool=None if e["out"] else e["cool"],
                                                          heat=None if e["out"] else e["heat"])
                                                 for p, e in progs.items()}
            return out

    def set_schedule(self, zones, days, programs, kv):
        with self.lock:
            self._link(True)
            opts = dict(kv)
            for z in zones:
                self._check_zone(int(z))
                for d in (SCHED_DAYS if list(days) == ["all"] else days):
                    for p in programs:
                        e = self.s["sched"].get(f"{z}.{d}", {}).get(p)
                        if e is None:
                            raise PanelError(f"Invalid schedule {z} {d} {p}")
                        if "start" in opts:
                            hh, mm = str(opts["start"]).split(":")
                            e["start"] = f"{int(hh):02d}:{int(mm):02d}"
                        if "heat" in opts:
                            e["heat"], e["out"] = _panel_range("heat setpoint", opts["heat"], HEAT_RANGE), False
                        if "cool" in opts:
                            e["cool"], e["out"] = _panel_range("cool setpoint", opts["cool"], COOL_RANGE), False
                        if "out" in opts:
                            e["out"] = True
            self._note("set_schedule", ",".join(map(str, zones)), ",".join(days), ",".join(programs),
                       *[k if v is None else f"{k}={v}" for k, v in kv])
            self._save()

    # -- raw table access: rows are kept as written, unwritten rows read as zeros ------------------
    def read_all(self, dest=None, table=None):
        with self.lock:
            self._link()
            rows = sorted(self.s["raw"].items())
            if dest is not None:
                rows = [(k, v) for k, v in rows if k.startswith(f"{dest}.{table}.")]
            return "".join(f"{k} = {'.'.join(map(str, v))}\n" for k, v in rows) or "(no rows written yet)\n"

    def read_row(self, dest, table, row):
        with self.lock:
            self._link()
            return ".".join(map(str, self.s["raw"].get(f"{dest}.{table}.{row}", [0] * 8))) + "\n"

    def write_row(self, dest, table, row, data):
        with self.lock:
            self._link(True)
            self.s["raw"][f"{dest}.{table}.{row}"] = list(data)
            self._note("write", dest, table, row, ".".join(map(str, data)))
            self._save()

    # -- the Mock panel window ------------------------------------------------------------------
    def patch(self, d):
        """Apply a partial update from the window. Validates everything first, then applies it all
        or nothing. Returns the new state()."""
        if not isinstance(d, dict):
            raise ValidationError("send a JSON object")
        L = LIMITS
        new, zones_in = {}, d.get("zones")
        for k, v in d.items():
            if k == "zones":
                continue
            if k in ("system_mode", "effective_mode"):
                if v not in SYSTEM_MODES:
                    raise ValidationError(f"{k} must be one of {SYSTEM_MODES}")
                new[k] = v
            elif k == "fan_mode":
                if v not in FAN_MODES:
                    raise ValidationError(f"fan_mode must be one of {FAN_MODES}")
                new[k] = v
            elif k == "outside_temp":
                new[k] = -1 if v is None else _num(k, v, *L[k])
            elif k in ("air_handler_temp", "zone1_humidity", "clock_offset_min", "sim_speed", "delay_ms"):
                new[k] = _num(k, v, *L[k])
            elif k in SYSTEM_FLAGS or k in ("simulate", "unreachable", "fail_writes"):
                new[k] = _flag(k, v)
                if k in ("simulate", "unreachable", "fail_writes"):
                    new[k] = bool(new[k])
            else:
                raise ValidationError(f"unknown mock setting '{k}'")
        zone_new = {}
        if zones_in is not None:
            if not isinstance(zones_in, list) or len(zones_in) > self.zone_count:
                raise ValidationError(f"zones must be a list of at most {self.zone_count} objects")
            for i, zi in enumerate(zones_in):
                if not isinstance(zi, dict):
                    raise ValidationError("each zone must be an object")
                zn = {}
                for k, v in zi.items():
                    if k == "temperature":
                        zn[k] = _num(f"zone {i + 1} temperature", v, *L[k], kind=float)
                    elif k in ("heat_setpoint", "cool_setpoint", "damper_position"):
                        zn[k] = _num(f"zone {i + 1} {k.replace('_', ' ')}", v, *L[k])
                    elif k in ZONE_FLAGS:
                        zn[k] = _flag(f"zone {i + 1} {k}", v)
                    else:
                        raise ValidationError(f"unknown zone setting '{k}'")
                zone_new[i] = zn
        with self.lock:
            if new.get("simulate") and not self.s["simulate"]:
                self._last_t = self.clock()          # do not replay the time it was switched off
            self.s.update(new)
            for i, zn in zone_new.items():
                self.s["zones"][i].update(zn)
            if "system_mode" in new and "effective_mode" not in new:
                self.s["effective_mode"] = new["system_mode"]
            self._calls = {}
            self._save()
            return self.state()

    def reset(self):
        with self.lock:
            self.s = default_state(self.zone_count)
            self._calls = {}
            self._last_t = self.clock()
            self.log = []
            self._save()
            return self.state()


def _panel_range(name, v, rng):
    try:
        x = int(v)
    except (TypeError, ValueError):
        raise PanelError(f"Invalid {name}")
    if not rng[0] <= x <= rng[1]:
        raise PanelError(f"Invalid {name}")
    return x
