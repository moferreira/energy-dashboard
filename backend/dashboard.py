#!/usr/bin/env python3
"""Read-only MQTT subscriber and local SSE server for the energy dashboard."""
import argparse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
from pathlib import Path
import threading
import time

LOG = logging.getLogger("energy-dashboard")
FIELDS = (
    "grid_w", "grid_lost", "loads_w", "victron_ac_w", "victron_total_w", "victron_soc", "solaredge_soc",
    "solaredge_ac_w", "smartsolar_w", "victron_dc_w", "victron_state",
    "victron_battery_charge_w", "solaredge_battery_discharge_w", "victron_min_soc",
    "forecast_today_kwh_m2", "forecast_tomorrow_kwh_m2",
    "production_forecast_today_kwh", "production_forecast_tomorrow_kwh",
    "loads_ground_w", "loads_first_floor_w", "loads_gym_w",
)
FORECAST_FIELDS = ("forecast_today_kwh_m2", "forecast_tomorrow_kwh_m2")
PRODUCTION_FORECAST_FIELDS = ("production_forecast_today_kwh", "production_forecast_tomorrow_kwh")
DAILY_FORECAST_FIELDS = FORECAST_FIELDS + PRODUCTION_FORECAST_FIELDS


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def battery_capacities(cfg):
    """Validate configured usable capacities; absent capacities stay unknown."""
    capacities = cfg.get("battery_capacity_kwh", {})
    if not isinstance(capacities, dict) or set(capacities) - {"solaredge", "victron"}:
        raise ValueError("Invalid battery_capacity_kwh configuration")
    result = {}
    for battery, capacity in capacities.items():
        value = number(capacity)
        if value is None or value <= 0:
            raise ValueError("Invalid battery capacity for " + battery)
        result[battery] = value
    return result


def solaredge_battery_sign_confirmed(cfg):
    """The mapped battery power must be positive for discharge."""
    confirmed = cfg.get("solaredge_battery_sign_confirmed", False)
    if type(confirmed) is not bool:
        raise ValueError("solaredge_battery_sign_confirmed must be true or false")
    return confirmed


def forecast_thresholds(cfg):
    """Optional historical cutoffs in displayed Wh/m²; never invent defaults."""
    thresholds = cfg.get("forecast_thresholds_wh_m2")
    if thresholds is None:
        return None
    if not isinstance(thresholds, dict) or set(thresholds) != {"low_upper", "high_lower"}:
        raise ValueError("Invalid forecast_thresholds_wh_m2")
    low = number(thresholds["low_upper"])
    high = number(thresholds["high_lower"])
    if low is None or high is None or not 0 < low < high:
        raise ValueError("Forecast thresholds must satisfy 0 < low_upper < high_lower")
    return {"low_upper": low, "high_lower": high}


def forecast_level(energy, thresholds):
    if energy is None or thresholds is None:
        return None
    wh = energy * 1000
    if wh < thresholds["low_upper"]:
        return "Low"
    if wh >= thresholds["high_lower"]:
        return "High"
    return "Moderate"


def stored_energy(soc, capacity):
    if soc is None or capacity is None:
        return None
    return number(capacity * (soc / 100))


def forecast_date(field):
    """The producer's daily arrays are aligned to midnight UTC."""
    offset = 1 if field in ("forecast_tomorrow_kwh_m2", "production_forecast_tomorrow_kwh") else 0
    return (datetime.now(timezone.utc).date() + timedelta(days=offset)).isoformat()


def read_forecast(payload, source, field):
    """Integrate one complete day of mean irradiance into kWh/m²."""
    if not isinstance(payload, dict) or not isinstance(payload.get("timestamp"), str):
        return None
    day = forecast_date(field)
    if payload.get("date") != day or payload.get("unit") != "W/m²":
        return None
    try:
        start = datetime.fromisoformat(payload["start"])
    except (KeyError, ValueError, TypeError):
        return None
    if start.tzinfo is None or start.utcoffset() != timedelta(0) or (
            start.isoformat() != day + "T00:00:00+00:00"):
        return None
    interval = number(payload.get("interval"))
    scale = number(payload.get("scale"))
    values = payload.get(source["field"])
    if (interval is None or interval <= 0 or scale is None or scale <= 0
            or not isinstance(values, list) or not values
            or len(values) * interval != 86400):
        return None
    samples = [number(value) for value in values]
    if any(value is None or value < 0 for value in samples):
        return None
    try:
        energy = number(math.fsum(samples) / scale * (interval / 3600)
                        / 1000 * source.get("multiplier", 1))
    except OverflowError:
        return None
    return (energy, day) if energy is not None and energy >= 0 else None


def read_production_forecast(payload, source, field):
    """Read the published daily production estimate in kWh."""
    if not isinstance(payload, dict) or not isinstance(payload.get("timestamp"), str):
        return None
    day = forecast_date(field)
    if payload.get("date") != day or payload.get("unit") != "kWh":
        return None
    energy = read_source(payload, source)
    return (energy, day) if energy is not None and energy >= 0 else None


def source_age(payload, max_age):
    """Use the source timestamp when present, otherwise the reception time."""
    if not isinstance(payload, dict) or "timestamp" not in payload:
        return 0.0
    try:
        stamp = datetime.fromisoformat(payload["timestamp"])
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - stamp).total_seconds()
    except (ValueError, TypeError, OverflowError):
        return None
    if age > max_age or age < -60:
        return None
    return max(0.0, age)


def valid_topic(topic):
    return isinstance(topic, str) and bool(topic) and not any(
        c in topic for c in ("+", "#", "\x00")
    )


def load_config(path):
    with open(path, encoding="utf-8") as file:
        cfg = json.load(file)
    broker = cfg["broker"]
    if not isinstance(broker.get("host"), str) or not broker["host"].strip():
        raise ValueError("Set broker.host in the private configuration")
    if type(broker.get("port")) is not int or not 1 <= broker["port"] <= 65535:
        raise ValueError("Invalid broker.port")
    if not isinstance(broker.get("username", ""), str) or not isinstance(broker.get("password", ""), str):
        raise ValueError("Invalid broker credentials format")
    if type(broker.get("tls", False)) is not bool:
        raise ValueError("broker.tls must be true or false")
    max_age = number(cfg.get("stale_after_seconds", 180))
    if max_age is None or not 5 <= max_age <= 3600:
        raise ValueError("stale_after_seconds must be between 5 and 3600")
    battery_capacities(cfg)
    forecast_thresholds(cfg)
    solaredge_battery_sign_confirmed(cfg)
    return cfg


def parse_mapping(mapping):
    """Compile explicit sources for each dashboard field; no MQTT names in code."""
    if not isinstance(mapping, dict) or set(mapping) - set(FIELDS):
        raise ValueError("Unknown dashboard field in MQTT mapping")
    rules = {}
    for field, rule in mapping.items():
        if rule is None:
            continue
        if not isinstance(rule, dict) or type(rule.get("enabled", True)) is not bool:
            raise ValueError("Invalid mapping for " + field)
        if "sources" in rule:
            if set(rule) - {"sources", "max_skew_seconds", "enabled", "stale_after_seconds"}:
                raise ValueError("Invalid sum options for " + field)
            sources = rule["sources"]
        else:
            if set(rule) - {"topic", "field", "multiplier", "unit", "enabled", "stale_after_seconds"}:
                raise ValueError("Invalid source options for " + field)
            sources = [{k: v for k, v in rule.items() if k not in ("enabled", "stale_after_seconds")}]
        if "stale_after_seconds" in rule:
            age = number(rule["stale_after_seconds"])
            if age is None or not 5 <= age <= 86400:
                raise ValueError("Invalid freshness limit for " + field)
        skew = number(rule.get("max_skew_seconds", 10))
        if not isinstance(sources, list) or not sources or skew is None or not 0 <= skew <= 3600:
            raise ValueError("Invalid sources or time skew for " + field)
        if field in DAILY_FORECAST_FIELDS and len(sources) != 1:
            raise ValueError("Forecast requires a single source")
        if field == "grid_lost" and len(sources) != 1:
            raise ValueError("Grid alarm requires a single source")
        if field == "victron_state" and len(sources) != 1:
            raise ValueError("Victron state requires a single source")
        for source in sources:
            if not isinstance(source, dict) or set(source) - {"topic", "field", "multiplier", "unit"}:
                raise ValueError("Invalid source for " + field)
            path = source.get("field")
            multiplier = number(source.get("multiplier", 1))
            if not valid_topic(source.get("topic")):
                raise ValueError("Invalid MQTT topic for " + field)
            if path is not None and (not isinstance(path, str) or not all(path.split("."))):
                raise ValueError("Invalid JSON field path for " + field)
            if multiplier is None or multiplier == 0:
                raise ValueError("Invalid multiplier for " + field)
            if "unit" in source and (not isinstance(source["unit"], str) or path is None):
                raise ValueError("Invalid source unit for " + field)
            if field in FORECAST_FIELDS and (path != "values" or source.get("unit") != "W/m²" or multiplier <= 0):
                raise ValueError("Forecast requires the values array and W/m² unit")
            if field in PRODUCTION_FORECAST_FIELDS and (path != "value" or source.get("unit") != "kWh" or multiplier <= 0):
                raise ValueError("Production forecast requires value and kWh unit")
            if field == "grid_lost" and (path is not None or multiplier != 1 or "unit" in source):
                raise ValueError("Grid alarm requires an unscaled binary scalar")
            if field == "victron_state" and (multiplier != 1 or "unit" in source):
                raise ValueError("Invalid text source for " + field)
        if rule.get("enabled", True):
            rules[field] = (sources, skew)
    return rules


def read_source(payload, source, text=False):
    """Read a scalar or dotted JSON path and honor the enclosing scale and unit."""
    value = payload
    parent = None
    path = source.get("field")
    if path is not None:
        for part in path.split("."):
            if not isinstance(value, dict) or part not in value:
                return None
            parent = value
            value = value[part]
    if text:
        return value.strip()[:60] if isinstance(value, str) and value.strip() else None
    value = number(value)
    if value is None:
        return None
    if "unit" in source and (parent is None or parent.get("unit") != source["unit"]):
        return None
    scale = number(parent.get("scale", 1)) if parent is not None else 1
    if scale is None or scale <= 0:
        return None
    return number(value / scale * source.get("multiplier", 1))


class Store:
    def __init__(self, cfg, mapping):
        self.lock = threading.Lock()
        self.connected = False
        self.values = {}
        self.max_age = cfg.get("stale_after_seconds", 180)
        self.capacities = battery_capacities(cfg)
        self.forecast_thresholds = forecast_thresholds(cfg)
        self.solaredge_sign_confirmed = solaredge_battery_sign_confirmed(cfg)
        self.rules = parse_mapping(mapping)
        self.field_max_age = {field: mapping[field].get("stale_after_seconds", self.max_age)
                              for field in self.rules}
        self.by_topic = {}
        for field, (sources, _) in self.rules.items():
            for index, source in enumerate(sources):
                self.by_topic.setdefault(source["topic"], []).append((field, index, source))
        self.topics = list(self.by_topic)
        if not self.topics:
            raise ValueError("No enabled MQTT topics")

    def set_connected(self, connected):
        with self.lock:
            self.connected = connected
            self.values.clear()

    def ingest(self, topic, payload, retained=False):
        if retained or topic not in self.by_topic:
            return
        updates = []
        for field, index, source in self.by_topic[topic]:
            age = source_age(payload, self.field_max_age[field])
            if age is None:
                continue
            stamp = time.monotonic() - age
            if field in FORECAST_FIELDS:
                value = read_forecast(payload, source, field)
            elif field in PRODUCTION_FORECAST_FIELDS:
                value = read_production_forecast(payload, source, field)
            elif field == "grid_lost":
                # Only the explicit 0/1 publisher states are valid; no inference from watts.
                value = number(payload)
                if value not in (0, 1):
                    value = None
            else:
                value = read_source(payload, source, field == "victron_state")
            updates.append(((field, index), value, stamp))
        with self.lock:
            if not self.connected:
                return
            for key, value, stamp in updates:
                previous = self.values.get(key)
                if previous is None or stamp >= previous[1]:
                    self.values[key] = (value, stamp)

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            connected = self.connected
            fresh = {key: (value, stamp) for key, (value, stamp) in self.values.items()
                     if connected and now - stamp <= self.field_max_age[key[0]] and value is not None}
        result = dict.fromkeys(FIELDS)
        for field, (sources, skew) in self.rules.items():
            items = [fresh.get((field, index)) for index in range(len(sources))]
            if any(item is None for item in items):
                continue
            stamps = [item[1] for item in items]
            if max(stamps) - min(stamps) > skew:
                continue
            if field in DAILY_FORECAST_FIELDS:
                energy, day = items[0][0]
                if day == forecast_date(field):
                    result[field] = energy
                continue
            value = items[0][0] if field == "victron_state" else number(sum(item[0] for item in items))
            if value is None:
                continue
            if field in ("victron_soc", "solaredge_soc", "victron_min_soc") and not 0 <= value <= 100:
                continue
            if field in ("loads_w", "smartsolar_w", "loads_ground_w",
                         "loads_first_floor_w", "loads_gym_w") and value < 0:
                continue
            result[field] = value
        # Zero is unambiguous. Never infer direction from an unverified sign.
        se_power = result["solaredge_battery_discharge_w"]
        unconfirmed = se_power is not None and se_power != 0 and not self.solaredge_sign_confirmed
        result["solaredge_battery_direction_unconfirmed"] = unconfirmed
        if unconfirmed:
            result["solaredge_battery_discharge_w"] = None
        # Positive Victron net battery power means charging.
        for day in ("today", "tomorrow"):
            result["forecast_" + day + "_level"] = forecast_level(
                result["forecast_" + day + "_kwh_m2"], self.forecast_thresholds)
        for battery in ("solaredge", "victron"):
            result[battery + "_energy_kwh"] = stored_energy(
                result[battery + "_soc"], self.capacities.get(battery))
        energies = (result["solaredge_energy_kwh"], result["victron_energy_kwh"])
        result["total_energy_kwh"] = number(sum(energies)) if all(
            energy is not None for energy in energies) else None
        result["victron_min_energy_kwh"] = stored_energy(
            result["victron_min_soc"], self.capacities.get("victron"))
        result["mqtt_connected"] = connected
        return result


def start_mqtt(cfg, store):
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311)
    broker = cfg["broker"]
    if broker.get("username"):
        client.username_pw_set(broker["username"], broker.get("password", ""))
    if broker.get("tls", False):
        client.tls_set()

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            LOG.warning("MQTT connection refused: %s", reason_code)
            store.set_connected(False)
            return
        store.set_connected(True)
        rc, _ = client.subscribe([(topic, 1) for topic in store.topics])
        if rc != mqtt.MQTT_ERR_SUCCESS:
            store.set_connected(False)
            LOG.error("MQTT subscription failed: %s", rc)
        else:
            LOG.info("MQTT connected; subscribed to %d topics", len(store.topics))

    def on_disconnect(client, userdata, flags, reason_code, properties):
        store.set_connected(False)
        LOG.warning("MQTT disconnected: %s", reason_code)

    def on_message(client, userdata, message):
        if message.retain or len(message.payload) > 65536:
            return
        try:
            payload = json.loads(message.payload)
            store.ingest(message.topic, payload)
        except (ValueError, UnicodeError, RecursionError, OverflowError):
            LOG.warning("Invalid MQTT payload on %s", message.topic)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=2, max_delay=30)
    client.connect_async(broker["host"], broker["port"], keepalive=30)
    client.loop_start()
    return client


def handler_factory(store):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", "3")
                self.end_headers()
                self.wfile.write(b"ok\n")
                return
            if self.path != "/events":
                self.send_error(404)
                return
            self.connection.settimeout(20)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.end_headers()
            try:
                while True:
                    data = json.dumps(store.snapshot(), allow_nan=False, separators=(",", ":"))
                    self.wfile.write(("data: " + data + "\n\n").encode())
                    self.wfile.flush()
                    time.sleep(2)
            except (OSError, ConnectionError):
                return

        def log_message(self, fmt, *args):
            LOG.debug(fmt, *args)
    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--topics", help="Path to MQTT mapping; defaults to mqtt_topics.json beside dashboard.json")
    parser.add_argument("--check-config", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = load_config(args.config)
    topics_path = Path(args.topics) if args.topics else Path(args.config).with_name("mqtt_topics.json")
    with topics_path.open(encoding="utf-8") as file:
        mapping = json.load(file)
    store = Store(cfg, mapping)
    if args.check_config:
        print("Dashboard configuration and MQTT mapping: OK")
        return
    server = ThreadingHTTPServer(("127.0.0.1", 8765), handler_factory(store))
    client = start_mqtt(cfg, store)
    try:
        LOG.info("SSE server listening on loopback")
        server.serve_forever()
    finally:
        client.disconnect()
        client.loop_stop()
        server.server_close()


if __name__ == "__main__":
    main()
