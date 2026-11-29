#!/usr/bin/env python3
"""Add missing dashboard settings without replacing private configuration."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from dashboard import battery_capacities, forecast_thresholds, load_config, solaredge_battery_sign_confirmed


def upgraded_config(current, defaults):
    result = dict(current)
    capacities = battery_capacities(current)
    for battery, value in battery_capacities(defaults).items():
        capacities.setdefault(battery, value)
    result["battery_capacity_kwh"] = capacities
    if "forecast_thresholds_wh_m2" in defaults:
        result.setdefault("forecast_thresholds_wh_m2", defaults["forecast_thresholds_wh_m2"])
    if "solaredge_battery_sign_confirmed" in defaults:
        result.setdefault("solaredge_battery_sign_confirmed", defaults["solaredge_battery_sign_confirmed"])
    forecast_thresholds(result)
    solaredge_battery_sign_confirmed(result)
    return result


def migrate(path, template):
    current = load_config(path)
    with template.open(encoding="utf-8") as file:
        defaults = json.load(file)
    updated = upgraded_config(current, defaults)
    if updated == current:
        return
    backup = path.with_name(path.name + ".pre-v0.9.6")
    if not backup.exists():
        with backup.open("xb") as target, path.open("rb") as source:
            os.fchmod(target.fileno(), 0o600)
            shutil.copyfileobj(source, target)
    stat = path.stat()
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".dashboard-")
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
    print("Dashboard settings updated; previous configuration retained: " + str(backup))


if __name__ == "__main__":
    migrate(Path(sys.argv[1]), Path(sys.argv[2]))
