"""Home Assistant helpers: blueprints (static files next to this module) and a
dashboard generated from the zone names, so the entity ids match what MQTT
discovery creates."""
import os
import re

import yaml

HERE = os.path.dirname(__file__)
BLUEPRINTS = os.path.join(HERE, "blueprints")
DEVICE = "comfortzone_ii"          # entity ids are <domain>.<device name>_<entity name>


def ha_slug(text):
    """Home Assistant's entity-id slug: lower case, every run of non-alphanumerics (apostrophes too) -> _."""
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


def eid(domain, name):
    return f"{domain}.{DEVICE}_{ha_slug(name)}"


def blueprint_names():
    return sorted(f[:-5] for f in os.listdir(BLUEPRINTS) if f.endswith(".yaml"))


def dashboard(zone_names, scenes=True):
    """A Lovelace dashboard (paste it into a dashboard's raw configuration editor)."""
    zones = list(zone_names)
    thermostats = [{"type": "thermostat", "entity": eid("climate", z), "name": z} for z in zones]
    problem = eid("binary_sensor", "Needs attention")
    cards = [
        {"type": "conditional",
         "conditions": [{"entity": problem, "state": "on"}],
         "card": {"type": "markdown", "title": "HVAC needs attention",
                  "content": "{% for i in state_attr('" + problem + "', 'issues') or [] %}\n- {{ i }}\n{% endfor %}"}},
        {"type": "grid", "columns": 2, "square": False, "cards": thermostats},
        {"type": "entities", "title": "System", "entities": [
            eid("select", "System mode"), *([eid("select", "Scene")] if scenes else []),
            eid("switch", "Away mode"),
            eid("switch", "Autonomous control"), eid("sensor", "Equipment"),
            eid("sensor", "Outdoor temperature"), eid("sensor", "Indoor humidity"),
            eid("binary_sensor", "Panel reachable")]},
        {"type": "history-graph", "title": "Temperatures, last 24 hours", "hours_to_show": 24,
         "entities": [eid("climate", z) for z in zones] + [eid("sensor", "Outdoor temperature")]},
        {"type": "entities", "title": "Vents open", "entities": [eid("sensor", f"{z} vents") for z in zones]},
        {"type": "entities", "title": "Today", "entities": [
            eid("sensor", "Cooling run time today"), eid("sensor", "Heating run time today"),
            eid("sensor", "Backup heat run time today"), eid("sensor", "Blower run time today"),
            eid("sensor", "Estimated energy today"), eid("sensor", "Estimated cost today")]},
        {"type": "entities", "title": "Maintenance", "entities": [
            eid("sensor", "Filter blower hours"), eid("button", "Filter changed"),
            eid("binary_sensor", "Compressor"), eid("binary_sensor", "Backup heat"),
            eid("binary_sensor", "Reversing valve"), eid("binary_sensor", "Blower fan")]},
        {"type": "logbook", "title": "Controller activity", "hours_to_show": 48,
         "target": {"entity_id": [eid("event", "Controller events")]}},
    ]
    view = {"title": "Comfort", "path": "comfort", "icon": "mdi:hvac", "cards": cards}
    return yaml.safe_dump({"title": "ComfortZone II", "views": [view]}, sort_keys=False, allow_unicode=True,
                          width=100)
