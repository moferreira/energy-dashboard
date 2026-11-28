#!/usr/bin/env python3
"""Read-only MQTT subscriber and local SSE server for the energy dashboard."""
import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import threading
import time

LOG = logging.getLogger("energy-dashboard")
FIELDS = (
    "grid_w", "loads_w", "victron_ac_w", "victron_soc", "solaredge_soc",
    "solaredge_ac_w", "smartsolar_w", "victron_dc_w", "victron_state",
    "victron_battery_charge_w", "solaredge_battery_discharge_w",
)
EXTRA_FIELDS = FIELDS[5:]
SOC_TOPICS = {
    "victron_battery_soc": "victron_soc",
    "solaredge_battery_soc": "solaredge_soc",
}


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def measurement(obj, unit, key="value"):
    if not isinstance(obj, dict) or obj.get("unit") != unit:
        return None
    value, scale = number(obj.get(key)), number(obj.get("scale"))
    if value is None or scale is None or scale <= 0:
        return None
    return number(value / scale)


def net_power(payload, positive, negative):
    a = measurement(payload.get(positive), "W")
    b = measurement(payload.get(negative), "W")
    if a is None or b is None or a < 0 or b < 0:
        return None
    return number(a - b)


def source_age(payload, max_age):
    """Timestamps are UTC; legacy naive timestamps are interpreted as UTC."""
    if "timestamp" not in payload:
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
    if not isinstance(cfg.get("topic_prefix", ""), str):
        raise ValueError("Invalid topic_prefix")
    max_age = number(cfg.get("stale_after_seconds", 180))
    if max_age is None or not 5 <= max_age <= 3600:
        raise ValueError("stale_after_seconds must be between 5 and 3600")
    prefix = cfg.get("topic_prefix", "").strip("/")
    prefix = prefix + "/" if prefix else ""
    if not valid_topic(prefix + "power_data"):
        raise ValueError("Invalid topic_prefix")
    extras = cfg.get("extra_topics", {})
    if not isinstance(extras, dict) or set(extras) - set(EXTRA_FIELDS):
        raise ValueError("Invalid extra_topics fields")
    topics = [prefix + "power_data"] + [prefix + "power_data/" + k for k in SOC_TOPICS]
    for field, topic in extras.items():
        if topic == "":
            continue
        if not valid_topic(topic) or topic in topics:
            raise ValueError("Invalid or duplicate extra topic for " + field)
        topics.append(topic)
    for key in ("derive_solaredge_ac", "derive_victron_dc"):
        if type(cfg.get(key, False)) is not bool:
            raise ValueError(key + " must be true or false")
    return cfg


class Store:
    def __init__(self, cfg):
        self.lock = threading.Lock()
        self.connected = False
        self.values = {}
        self.max_age = cfg.get("stale_after_seconds", 180)
        prefix = cfg.get("topic_prefix", "").strip("/")
        self.base = (prefix + "/" if prefix else "") + "power_data"
        self.soc_topics = {self.base + "/" + k: v for k, v in SOC_TOPICS.items()}
        self.extra_topics = {v: k for k, v in cfg.get("extra_topics", {}).items() if v}
        self.topics = [self.base, *self.soc_topics, *self.extra_topics]
        self.derive_solaredge = cfg.get("derive_solaredge_ac", False)
        self.derive_dc = cfg.get("derive_victron_dc", False)

    def set_connected(self, connected):
        with self.lock:
            self.connected = connected
            self.values.clear()

    def ingest(self, topic, payload, retained=False):
        if retained or not isinstance(payload, dict) or topic not in self.topics:
            return
        age = source_age(payload, self.max_age)
        if age is None:
            return
        updates = {}
        if topic == self.base:
            updates["grid_w"] = net_power(payload, "grid_importing_power", "grid_exporting_power")
            loads = net_power(payload, "home_importing_power", "home_exporting_power")
            updates["loads_w"] = loads if loads is not None and loads >= 0 else None
            updates["victron_ac_w"] = net_power(payload, "victron_exporting_power", "victron_importing_power")
        elif topic in self.soc_topics:
            soc = measurement(payload, "%", "soc")
            updates[self.soc_topics[topic]] = soc if soc is not None and 0 <= soc <= 100 else None
        else:
            field = self.extra_topics[topic]
            if field == "victron_state":
                value = payload.get("value")
                updates[field] = value.strip()[:60] if isinstance(value, str) and value.strip() else None
            else:
                value = measurement(payload, "W")
                updates[field] = None if field == "smartsolar_w" and value is not None and value < 0 else value
        stamp = time.monotonic() - age
        with self.lock:
            if not self.connected:
                return
            for key, value in updates.items():
                previous = self.values.get(key)
                if previous is not None and stamp < previous[1]:
                    continue
                self.values[key] = (value, stamp)

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            connected = self.connected
            fresh = {key: (value, stamp) for key, (value, stamp) in self.values.items()
                     if connected and now - stamp <= self.max_age and value is not None}
        result = {key: fresh.get(key, (None, 0))[0] for key in FIELDS}
        # Only enable derived flows after confirming the installation topology.
        if self.derive_solaredge and result["solaredge_ac_w"] is None:
            a, b = result["loads_w"], result["victron_ac_w"]
            if a is not None and b is not None:
                result["solaredge_ac_w"] = a - b
        if self.derive_dc and result["victron_dc_w"] is None:
            a, b = result["smartsolar_w"], result["victron_battery_charge_w"]
            if a is not None and b is not None:
                # Avoid combining measurements from very different times.
                if abs(fresh["smartsolar_w"][1] - fresh["victron_battery_charge_w"][1]) <= 10:
                    result["victron_dc_w"] = a - b
        # The net battery charge is used internally, never sent to the browser.
        result.pop("victron_battery_charge_w")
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
    parser.add_argument("--check-config", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = load_config(args.config)
    if args.check_config:
        print("Dashboard configuration: OK")
        return
    store = Store(cfg)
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
