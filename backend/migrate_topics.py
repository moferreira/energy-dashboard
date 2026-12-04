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


def upgraded_mapping(current, defaults):
    """Preserve custom mappings, including explicitly disabled fields."""
    result = dict(current)
    for field in ("loads_w", "victron_ac_w", "victron_total_w", "victron_min_soc",
                  "forecast_today_kwh_m2", "forecast_tomorrow_kwh_m2",
                  "production_forecast_today_kwh", "production_forecast_tomorrow_kwh",
                  "victron_battery_charge_w", "solaredge_battery_discharge_w",
                  "loads_ground_w", "loads_first_floor_w", "loads_gym_w"):
        if field not in result or (field in LEGACY_DEFAULTS and
                                  result[field] == LEGACY_DEFAULTS[field]):
            result[field] = defaults[field]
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
    backup = path.with_name(path.name + ".pre-v0.9.15")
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
