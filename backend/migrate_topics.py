#!/usr/bin/env python3
"""Migrate only known legacy defaults and add missing dashboard readings."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from dashboard import parse_mapping

LEGACY_DEFAULTS = {
    "solaredge_battery_discharge_w": {
        "topic": "power_production/solaredge/battery_power_kw",
        "field": None,
        "multiplier": 1000,
        "enabled": False,
    },
    "victron_battery_charge_w": {
        "topic": "power_production/victron/battery_power",
        "field": None,
        "multiplier": 1,
        "enabled": False,
    },
    "loads_w": {
        "sources": [
            {
                "topic": "power_production/power_data",
                "field": "home_importing_power.value",
                "multiplier": 1,
                "unit": "W"
            },
            {
                "topic": "power_production/power_data",
                "field": "home_exporting_power.value",
                "multiplier": -1,
                "unit": "W"
            }
        ]
    },
    "victron_ac_w": {
        "sources": [
            {
                "topic": "power_production/power_data",
                "field": "victron_exporting_power.value",
                "multiplier": 1,
                "unit": "W"
            },
            {
                "topic": "power_production/power_data",
                "field": "victron_importing_power.value",
                "multiplier": -1,
                "unit": "W"
            }
        ]
    }
}


PREVIOUS_TOPIC_DEFAULTS = {
    "grid_w": {"topic": "power_production/victron/grid_power", "field": None, "multiplier": 1},
    "victron_ac_w": {"topic": "power_production/victron/load_power", "field": None, "multiplier": 1},
    "victron_total_w": {"topic": "power_production/victron/total_power", "field": None, "multiplier": 1},
    "victron_battery_charge_w": {"topic": "power_production/victron/battery_power", "field": None, "multiplier": 1, "enabled": True},
    "solaredge_battery_discharge_w": {"topic": "power_production/solaredge/battery_power_kw", "field": None, "multiplier": 1000, "enabled": True},
    "solaredge_ac_w": {"sources": [{"topic": "power_production/solaredge/inv1_power_kw", "field": None, "multiplier": 1000}, {"topic": "power_production/solaredge/inv2_power_kw", "field": None, "multiplier": 1000}], "max_skew_seconds": 10},
    "smartsolar_w": {"topic": "power_production/victron/smartsolar/power_kw", "field": None, "multiplier": 1000},
    "victron_soc": {"topic": "power_production/energy/battery/victron/soc", "field": "soc", "multiplier": 1, "unit": "%"},
    "solaredge_soc": {"topic": "power_production/energy/battery/solaredge/soc", "field": "soc", "multiplier": 1, "unit": "%"},
    "victron_min_soc": {"topic": "power_production/solar_forecast/tomorrow/min_soc", "field": "value", "multiplier": 1, "unit": "%"},
    "forecast_today_kwh_m2": {"topic": "power_production/power_data/forecast/today", "field": "values", "multiplier": 1, "unit": "W/m²", "stale_after_seconds": 7200},
    "forecast_tomorrow_kwh_m2": {"topic": "power_production/power_data/forecast/tomorrow", "field": "values", "multiplier": 1, "unit": "W/m²", "stale_after_seconds": 7200},
}

# The publisher already supplies scale=10. read_source divides by it.
# Correct only the known erroneous multiplier on the matching new topic.
SCALED_POWER_FIELDS = {
    "grid_w": 0.1,
    "victron_ac_w": 0.1,
    "victron_total_w": 0.1,
    "victron_battery_charge_w": 0.1,
    "solaredge_battery_discharge_w": -0.1,
    "solaredge_ac_w": 0.1,
    "smartsolar_w": 0.1,
}


def upgraded_mapping(current, defaults):
    """Preserve custom mappings, including explicitly disabled fields."""
    result = dict(current)
    fields = (*PREVIOUS_TOPIC_DEFAULTS, "loads_w", "grid_lost",
              "production_forecast_today_kwh", "production_forecast_tomorrow_kwh",
              "loads_ground_w", "loads_first_floor_w", "loads_gym_w")
    for field in fields:
        if field not in defaults:
            continue
        if field not in result or any(
                field in old and result[field] == old[field]
                for old in (LEGACY_DEFAULTS, PREVIOUS_TOPIC_DEFAULTS)):
            result[field] = defaults[field]
        elif field == "solaredge_battery_discharge_w" and result[field] == dict(
                PREVIOUS_TOPIC_DEFAULTS[field], multiplier=-1000):
            result[field] = defaults[field]
        rule = result[field]
        default = defaults[field]
        if (field in SCALED_POWER_FIELDS and isinstance(rule, dict)
                and isinstance(default, dict) and rule.get("topic") == default.get("topic")
                and rule.get("field") == default.get("field") == "value"
                and rule.get("unit", "W") == "W"
                and rule.get("multiplier") == SCALED_POWER_FIELDS[field]):
            result[field] = dict(rule, multiplier=default["multiplier"])
    return result


def migrate(path, template):
    with path.open(encoding="utf-8") as file:
        current = json.load(file)
    with template.open(encoding="utf-8") as file:
        defaults = json.load(file)
    updated = upgraded_mapping(current, defaults)
    parse_mapping(updated)
    if updated == current:
        return
    backup = path.with_name(path.name + ".pre-v0.9.17")
    if not backup.exists():
        with backup.open("xb") as target, path.open("rb") as source:
            os.fchmod(target.fileno(), 0o600)
            shutil.copyfileobj(source, target)
    stat = path.stat()
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".mqtt-topics-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(updated, file, indent=2)
            file.write("\n")
            os.fchown(file.fileno(), stat.st_uid, stat.st_gid)
            os.fchmod(file.fileno(), 0o640)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    print("MQTT mapping updated; previous mapping retained: " + str(backup))


if __name__ == "__main__":
    migrate(Path(sys.argv[1]), Path(sys.argv[2]))
