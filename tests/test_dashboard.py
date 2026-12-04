from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch
from dashboard import Store, parse_mapping, read_source, battery_capacities, forecast_date, forecast_thresholds, forecast_level
from migrate_config import upgraded_config
from migrate_topics import LEGACY_DEFAULTS, PREVIOUS_TOPIC_DEFAULTS, upgraded_mapping

TEMPLATE = Path(__file__).resolve().parents[1] / "config" / "mqtt_topics.json.example"
PREFIX = "power_production/"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        # Keep the historical scalar-topic fixtures for compatibility tests.
        self.mapping = json.loads(TEMPLATE.read_text())
        self.mapping.update(PREVIOUS_TOPIC_DEFAULTS)
        self.store = Store({"stale_after_seconds": 180}, self.mapping)
        self.store.set_connected(True)

    def ingest(self, topic, value, **kwargs):
        self.store.ingest(PREFIX + topic, value, **kwargs)

    def test_grid_lost_alarm(self):
        defaults = json.loads(TEMPLATE.read_text())
        field = "grid_lost"
        topic = "power_data/alarms/victron/grid_lost"
        store = Store({}, defaults)
        store.set_connected(True)
        self.assertIn(topic, store.topics)
        self.assertIsNone(store.snapshot()[field])
        store.ingest(topic, 1, retained=True)
        self.assertIsNone(store.snapshot()[field])
        store.ingest(defaults["grid_w"]["topic"],
                     {"value": -1760, "scale": 10, "unit": "W"})
        for value in (0, 1, 0, 1):
            store.ingest(topic, value)
            self.assertEqual(store.snapshot()[field], value)
            self.assertEqual(store.snapshot()["grid_w"], -176)
        for bad in (None, True, False, 2, -1, 0.5, "1", {"value": 1}):
            store.ingest(topic, bad)
            self.assertIsNone(store.snapshot()[field])
        store.ingest(topic, 1)
        store.values[(field, 0)] = (1, time.monotonic() - 31)
        self.assertIsNone(store.snapshot()[field])
        store.ingest(topic, 1)
        store.set_connected(False)
        self.assertIsNone(store.snapshot()[field])
        current = dict(defaults)
        del current[field]
        self.assertEqual(upgraded_mapping(current, defaults), defaults)
        current[field] = None
        self.assertIsNone(upgraded_mapping(current, defaults)[field])
        with self.assertRaises(ValueError):
            parse_mapping({field: dict(defaults[field], multiplier=0.1)})

    def test_scaled_power_defaults_and_upgrade(self):
        defaults = json.loads(TEMPLATE.read_text())
        topics = {
            "grid_w": "power_data/power/victron/ac_in",
            "victron_ac_w": "power_data/power/victron/ac_out",
            "victron_total_w": "power_data/power/victron/net",
            "victron_battery_charge_w": "power_data/power/battery/victron",
            "solaredge_battery_discharge_w": "power_data/power/battery/solaredge",
            "solaredge_ac_w": "power_data/power/solaredge/ac",
            "smartsolar_w": "power_data/power/victron/smartsolar",
        }
        store = Store({"solaredge_battery_sign_confirmed": True}, defaults)
        store.set_connected(True)
        current = dict(defaults)
        for field, topic in topics.items():
            sign = -1 if field == "solaredge_battery_discharge_w" else 1
            self.assertEqual(defaults[field]["topic"], topic)
            self.assertEqual(defaults[field]["multiplier"], sign)
            store.ingest(topic, {"value": 12345, "scale": 10, "unit": "W"})
            self.assertAlmostEqual(store.snapshot()[field], sign * 1234.5)
            current[field] = dict(defaults[field], multiplier=sign * 0.1)
        self.assertEqual(upgraded_mapping(current, defaults), defaults)
        self.assertEqual(upgraded_mapping(defaults, defaults), defaults)
        legacy = dict(defaults, **PREVIOUS_TOPIC_DEFAULTS)
        self.assertEqual(upgraded_mapping(legacy, defaults), defaults)
        current["grid_w"] = dict(defaults["grid_w"], topic="custom/grid", multiplier=0.1)
        current["victron_ac_w"] = None
        current["smartsolar_w"] = dict(defaults["smartsolar_w"], multiplier=2)
        current["victron_total_w"] = dict(defaults["victron_total_w"], multiplier=0.1,
                                         enabled=False, stale_after_seconds=90)
        updated = upgraded_mapping(current, defaults)
        for field in ("grid_w", "victron_ac_w", "smartsolar_w"):
            self.assertEqual(updated[field], current[field])
        self.assertEqual(updated["victron_total_w"],
                         dict(current["victron_total_w"], multiplier=1))
        for field in ("victron_soc", "solaredge_soc", "victron_min_soc"):
            self.assertEqual(defaults[field]["stale_after_seconds"], 360)

    def test_solaredge_battery_sign(self):
        field = "solaredge_battery_discharge_w"
        topic = PREFIX + "solaredge/battery_power_kw"
        flag = "solaredge_battery_direction_unconfirmed"
        self.store.ingest(topic, 0)
        self.assertEqual(self.store.snapshot()[field], 0)
        self.assertFalse(self.store.snapshot()[flag])
        for raw in (0.5, -0.5):
            self.store.ingest(topic, raw)
            self.assertIsNone(self.store.snapshot()[field])
            self.assertTrue(self.store.snapshot()[flag])
        for multiplier in (1000, -1000):
            mapping = dict(self.mapping)
            mapping[field] = dict(mapping[field], multiplier=multiplier)
            store = Store({"solaredge_battery_sign_confirmed": True}, mapping)
            store.set_connected(True)
            for raw in (0.5, -0.5, 0):
                store.ingest(topic, raw)
                self.assertEqual(store.snapshot()[field], raw * multiplier)
                self.assertFalse(store.snapshot()[flag])
            store.values[(field, 0)] = (500, time.monotonic() - 181)
            self.assertIsNone(store.snapshot()[field])
            store.set_connected(False)
            self.assertFalse(store.snapshot()[flag])
        with self.assertRaises(ValueError):
            Store({"solaredge_battery_sign_confirmed": "true"}, self.mapping)
        current = dict(self.mapping)
        current[field] = LEGACY_DEFAULTS[field]
        self.assertEqual(upgraded_mapping(current, self.mapping)[field], self.mapping[field])
        current[field] = None
        self.assertIsNone(upgraded_mapping(current, self.mapping)[field])

    def test_battery_flow_and_forecast_levels(self):
        self.ingest("victron/battery_power", 250)
        self.assertEqual(self.store.snapshot()["victron_battery_charge_w"], 250)
        self.ingest("victron/battery_power", -300)
        self.assertEqual(self.store.snapshot()["victron_battery_charge_w"], -300)
        self.store.values[("victron_battery_charge_w", 0)] = (-300, time.monotonic() - 181)
        self.assertIsNone(self.store.snapshot()["victron_battery_charge_w"])
        self.assertIsNone(self.store.snapshot()["forecast_today_level"])
        # Synthetic cutoffs for testing only, not operating defaults.
        limits = forecast_thresholds({"forecast_thresholds_wh_m2":
                                      {"low_upper": 1000, "high_lower": 3000}})
        for energy, label in ((0, "Low"), (1, "Moderate"), (2.9, "Moderate"),
                              (3, "High"), (None, None)):
            self.assertEqual(forecast_level(energy, limits), label)
        self.assertIsNone(forecast_level(2, None))
        for bad in ({"low_upper": 3, "high_lower": 1}, {"low_upper": 0, "high_lower": 2}):
            with self.assertRaises(ValueError):
                forecast_thresholds({"forecast_thresholds_wh_m2": bad})
        store = Store({"forecast_thresholds_wh_m2": limits}, self.mapping)
        store.set_connected(True)
        day = forecast_date("forecast_today_kwh_m2")
        store.ingest(PREFIX + "power_data/forecast/today",
                     {"timestamp": datetime.now(timezone.utc).isoformat(),
                      "date": day, "start": day + "T00:00:00Z", "interval": 3600,
                      "scale": 1, "unit": "W/m²", "values": [100] * 24})
        self.assertEqual(store.snapshot()["forecast_today_level"], "Moderate")
        store.set_connected(False)
        self.assertIsNone(store.snapshot()["forecast_today_level"])
        current = dict(self.mapping)
        current["victron_battery_charge_w"] = LEGACY_DEFAULTS["victron_battery_charge_w"]
        self.assertEqual(upgraded_mapping(current, self.mapping)["victron_battery_charge_w"],
                         self.mapping["victron_battery_charge_w"])
        current["victron_battery_charge_w"] = None
        self.assertIsNone(upgraded_mapping(current, self.mapping)["victron_battery_charge_w"])

    def test_solar_forecast(self):
        today = [0,0,0,0,0,0,0,5,81,203,325,445,446,417,318,184,63,1,0,0,0,0,0,0]
        tomorrow = [0,0,0,0,0,0,0,5,79,201,322,368,339,241,172,125,55,1,0,0,0,0,0,0]
        for day, samples, expected in (("today", today, 2.488),
                                       ("tomorrow", tomorrow, 1.908)):
            field = "forecast_" + day + "_kwh_m2"
            topic = PREFIX + "power_data/forecast/" + day
            date = forecast_date(field)
            payload = {"timestamp": (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat(),
                       "date": date, "start": date + "T00:00:00Z",
                       "interval": 3600, "scale": 1, "unit": "W/m²",
                       "values": samples}
            # Give successive updates strictly increasing source timestamps.
            stamp = datetime.fromisoformat(payload["timestamp"])
            def ingest(message):
                nonlocal stamp
                stamp += timedelta(seconds=1)
                self.store.ingest(topic, dict(message, timestamp=stamp.isoformat()))
            self.assertIn(topic, self.store.topics)
            ingest(payload)
            self.assertAlmostEqual(self.store.snapshot()[field], expected)
            ingest(dict(payload, values=[v * 10 for v in samples], scale=10))
            self.assertAlmostEqual(self.store.snapshot()[field], expected)
            ingest(dict(payload, interval=1800,
                              values=[v for v in samples for _ in range(2)]))
            self.assertAlmostEqual(self.store.snapshot()[field], expected)
            ingest(dict(payload, values=[0] * 24))
            self.assertEqual(self.store.snapshot()[field], 0)
            for invalid in (dict(payload, values=samples[:-1]),
                            dict(payload, values=[None] * 24),
                            dict(payload, values=[-1] * 24),
                            dict(payload, unit="W"), dict(payload, scale=0),
                            dict(payload, date="2000-01-01"),
                            dict(payload, start=date + "T01:00:00Z")):
                ingest(invalid)
                self.assertIsNone(self.store.snapshot()[field])
            ingest(payload)
            with patch("dashboard.forecast_date", return_value="2000-01-01"):
                self.assertIsNone(self.store.snapshot()[field])
            self.store.values[(field, 0)] = ((expected, date), time.monotonic() - 7201)
            self.assertIsNone(self.store.snapshot()[field])
            self.store.set_connected(False)
            self.store.set_connected(True)
        self.store.ingest(PREFIX + "victron/grid_power", -100)
        self.store.values[("grid_w", 0)] = (-100, time.monotonic() - 181)
        self.assertIsNone(self.store.snapshot()["grid_w"])

    def test_production_forecast(self):
        for day, expected in (("today", 39.59), ("tomorrow", 40.66)):
            field = "production_forecast_" + day + "_kwh"
            topic = "power_data/production_forecast/" + day
            date = forecast_date(field)
            payload = {"timestamp": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
                       "date": date, "value": expected, "scale": 1, "unit": "kWh"}
            stamp = datetime.fromisoformat(payload["timestamp"])
            def ingest(message):
                nonlocal stamp
                stamp += timedelta(seconds=1)
                self.store.ingest(topic, dict(message, timestamp=stamp.isoformat()))
            self.assertIn(topic, self.store.topics)
            ingest(payload)
            self.assertAlmostEqual(self.store.snapshot()[field], expected)
            ingest(dict(payload, value=expected * 100, scale=100))
            self.assertAlmostEqual(self.store.snapshot()[field], expected)
            for invalid in (dict(payload, value=-1), dict(payload, value=None),
                            dict(payload, unit="W"), dict(payload, date="2000-01-01"),
                            dict(payload, scale=0)):
                ingest(invalid)
                self.assertIsNone(self.store.snapshot()[field])
            ingest(payload)
            with patch("dashboard.forecast_date", return_value="2000-01-01"):
                self.assertIsNone(self.store.snapshot()[field])
            self.store.values[(field, 0)] = ((expected, date), time.monotonic() - 7201)
            self.assertIsNone(self.store.snapshot()[field])
        current = dict(self.mapping)
        for day in ("today", "tomorrow"):
            del current["production_forecast_" + day + "_kwh"]
        self.assertEqual(upgraded_mapping(current, self.mapping), self.mapping)
        current["production_forecast_today_kwh"] = None
        self.assertIsNone(upgraded_mapping(current, self.mapping)["production_forecast_today_kwh"])

    def test_forecast_mapping_upgrade(self):
        current = dict(self.mapping)
        for day in ("today", "tomorrow"):
            del current["forecast_" + day + "_kwh_m2"]
        self.assertEqual(upgraded_mapping(current, self.mapping), self.mapping)
        current["forecast_today_kwh_m2"] = None
        self.assertIsNone(upgraded_mapping(current, self.mapping)["forecast_today_kwh_m2"])
        with self.assertRaises(ValueError):
            parse_mapping({"grid_w": {"topic": "grid", "stale_after_seconds": -1}})

    def test_minimum_reserve(self):
        store = Store({"battery_capacity_kwh": {"solaredge": 9, "victron": 32}},
                      self.mapping)
        store.set_connected(True)
        topic = PREFIX + "solar_forecast/tomorrow/min_soc"
        self.assertIn(topic, store.topics)
        self.assertIsNone(store.snapshot()["victron_min_energy_kwh"])
        store.ingest(topic, {"value": 37.5, "unit": "%"})
        data = store.snapshot()
        self.assertEqual(data["victron_min_soc"], 37.5)
        self.assertAlmostEqual(data["victron_min_energy_kwh"], 12)
        self.assertIsNone(data["victron_soc"])
        store.ingest(topic, {"value": 0, "unit": "%"})
        self.assertEqual(store.snapshot()["victron_min_energy_kwh"], 0)
        for payload in ({"value": 101, "unit": "%"}, {"value": -1, "unit": "%"},
                        {"value": 20, "unit": "W"}):
            store.ingest(topic, payload)
            self.assertIsNone(store.snapshot()["victron_min_soc"])
            self.assertIsNone(store.snapshot()["victron_min_energy_kwh"])
        store.ingest(topic, {"value": 250, "scale": 10, "unit": "%"})
        self.assertEqual(store.snapshot()["victron_min_energy_kwh"], 8)
        store.values[("victron_min_soc", 0)] = (25, time.monotonic() - 181)
        self.assertIsNone(store.snapshot()["victron_min_energy_kwh"])
        store.ingest(topic, {"value": 50, "unit": "%"})
        store.set_connected(False)
        self.assertIsNone(store.snapshot()["victron_min_soc"])
        self.assertIsNone(store.snapshot()["victron_min_energy_kwh"])

    def test_reserve_mapping_upgrade(self):
        current = dict(self.mapping)
        del current["victron_min_soc"]
        self.assertEqual(upgraded_mapping(current, self.mapping)["victron_min_soc"],
                         self.mapping["victron_min_soc"])
        current["victron_min_soc"] = None
        self.assertIsNone(upgraded_mapping(current, self.mapping)["victron_min_soc"])

    def test_stored_energy(self):
        config = {"battery_capacity_kwh": {"solaredge": 9, "victron": 32}}
        store = Store(config, self.mapping)
        store.set_connected(True)
        self.assertIsNone(store.snapshot()["total_energy_kwh"])
        store.ingest(PREFIX + "energy/battery/solaredge/soc", {"soc": 97, "unit": "%"})
        self.assertAlmostEqual(store.snapshot()["solaredge_energy_kwh"], 8.73)
        self.assertIsNone(store.snapshot()["victron_energy_kwh"])
        self.assertIsNone(store.snapshot()["total_energy_kwh"])
        store.ingest(PREFIX + "energy/battery/victron/soc", {"soc": 40, "unit": "%"})
        self.assertAlmostEqual(store.snapshot()["victron_energy_kwh"], 12.8)
        self.assertAlmostEqual(store.snapshot()["total_energy_kwh"], 21.53)
        store.ingest(PREFIX + "energy/battery/victron/soc", {"soc": 0, "unit": "%"})
        self.assertEqual(store.snapshot()["victron_energy_kwh"], 0)
        self.assertAlmostEqual(store.snapshot()["total_energy_kwh"], 8.73)
        store.values[("victron_soc", 0)] = (0, time.monotonic() - 181)
        self.assertIsNone(store.snapshot()["total_energy_kwh"])
        store.set_connected(False)
        self.assertIsNone(store.snapshot()["solaredge_energy_kwh"])
        self.assertIsNone(store.snapshot()["total_energy_kwh"])

    def test_capacity_upgrade_and_validation(self):
        defaults = json.loads(TEMPLATE.with_name("dashboard.json.example").read_text())
        current = {"broker": {"host": "example", "password": "test"},
                   "battery_capacity_kwh": {"victron": 30}}
        updated = upgraded_config(current, defaults)
        self.assertEqual(updated["broker"], current["broker"])
        self.assertEqual(updated["battery_capacity_kwh"], {"solaredge": 9, "victron": 30})
        self.assertEqual(upgraded_config(updated, defaults), updated)
        self.assertEqual(upgraded_config({}, defaults)["battery_capacity_kwh"],
                         {"solaredge": 9, "victron": 32})
        for invalid in (0, -1, True, "32", float("inf")):
            with self.assertRaises(ValueError):
                battery_capacities({"battery_capacity_kwh": {"victron": invalid}})

    def test_confirmed_scalar_and_soc_payloads(self):
        self.ingest("victron/grid_power", -213)
        self.ingest("victron/smartsolar/power_kw", 0.7)
        self.ingest("energy/battery/victron/soc", {"timestamp": datetime.now(timezone.utc).isoformat(),
                    "soc": 26.899999618530273, "scale": 1, "unit": "%"})
        self.ingest("energy/battery/solaredge/soc", {"soc": 970, "scale": 10, "unit": "%"})
        data = self.store.snapshot()
        self.assertEqual(data["grid_w"], -213)
        self.assertEqual(data["smartsolar_w"], 700)
        self.assertAlmostEqual(data["victron_soc"], 26.9, places=5)
        self.assertEqual(data["solaredge_soc"], 97)

    def test_sum_requires_both_fresh_sources(self):
        self.ingest("solaredge/inv1_power_kw", 1.3)
        self.assertIsNone(self.store.snapshot()["solaredge_ac_w"])
        self.ingest("solaredge/inv2_power_kw", 2.2)
        self.assertEqual(self.store.snapshot()["solaredge_ac_w"], 3500)
        self.store.values[("solaredge_ac_w", 0)] = (1300, time.monotonic() - 11)
        self.assertIsNone(self.store.snapshot()["solaredge_ac_w"])
        self.ingest("solaredge/inv1_power_kw", 0)
        self.assertEqual(self.store.snapshot()["solaredge_ac_w"], 2200)

    def test_home_load_breakdown(self):
        topic = "power_data/home_power"
        fields = ("loads_ground_w", "loads_first_floor_w", "loads_gym_w", "loads_w")
        self.store.ingest(topic, {"ground": 2391.1, "first_floor": 1916.9,
                                  "gym": 172.6, "value": 4480.6,
                                  "scale": 1, "unit": "W"})
        data = self.store.snapshot()
        for field, expected in zip(fields, (2391.1, 1916.9, 172.6, 4480.6)):
            self.assertAlmostEqual(data[field], expected)
        self.store.ingest(topic, {"value": 1000, "scale": 1, "unit": "W"})
        data = self.store.snapshot()
        self.assertEqual(data["loads_w"], 1000)
        for field in fields[:-1]:
            self.assertIsNone(data[field])
        self.store.ingest(topic, {"ground": 200, "first_floor": 300,
                                  "gym": 0, "value": 500, "scale": 10, "unit": "W"})
        data = self.store.snapshot()
        self.assertEqual([data[field] for field in fields], [20, 30, 0, 50])
        self.store.ingest(topic, {"ground": -1, "first_floor": "bad",
                                  "gym": None, "value": 100, "unit": "W"})
        self.assertEqual(self.store.snapshot()["loads_w"], 100)
        for field in fields[:-1]:
            self.assertIsNone(self.store.snapshot()[field])
        self.store.set_connected(False)
        for field in fields:
            self.assertIsNone(self.store.snapshot()[field])

    def test_home_load_mapping_upgrade(self):
        current = dict(self.mapping)
        for field in ("loads_ground_w", "loads_first_floor_w", "loads_gym_w"):
            del current[field]
        self.assertEqual(upgraded_mapping(current, self.mapping), self.mapping)
        current["loads_ground_w"] = None
        self.assertIsNone(upgraded_mapping(current, self.mapping)["loads_ground_w"])

    def test_victron_and_home_power(self):
        self.store.ingest("power_data/home_power", {"value": 15440, "scale": 10, "unit": "W"})
        self.ingest("victron/load_power", 105)
        self.ingest("victron/total_power", 238)
        data = self.store.snapshot()
        self.assertEqual(data["loads_w"], 1544)
        self.assertEqual(data["victron_ac_w"], 105)
        self.assertEqual(data["victron_total_w"], 238)
        self.ingest("victron/total_power", -500)
        self.assertEqual(self.store.snapshot()["victron_total_w"], -500)
        self.assertEqual(self.store.snapshot()["victron_ac_w"], 105)
        self.ingest("victron/load_power", -30)
        self.assertEqual(self.store.snapshot()["victron_ac_w"], -30)

    def test_mapping_upgrade_preserves_local_choices(self):
        current = dict(self.mapping)
        current.update(LEGACY_DEFAULTS)
        del current["victron_total_w"]
        custom = {"topic": "custom/load", "field": None, "multiplier": 1}
        current["loads_w"] = custom
        updated = upgraded_mapping(current, self.mapping)
        self.assertEqual(updated["loads_w"], custom)
        self.assertEqual(updated["victron_ac_w"], self.mapping["victron_ac_w"])
        self.assertEqual(updated["victron_total_w"], self.mapping["victron_total_w"])
        self.assertEqual(upgraded_mapping(updated, self.mapping), updated)
        current["victron_ac_w"] = None
        self.assertIsNone(upgraded_mapping(current, self.mapping)["victron_ac_w"])
        self.assertEqual(upgraded_mapping(LEGACY_DEFAULTS, self.mapping)["loads_w"],
                         self.mapping["loads_w"])

    def test_nested_scaled_aggregate(self):
        custom = Store({}, {"loads_w": LEGACY_DEFAULTS["loads_w"]})
        custom.set_connected(True)
        def w(value):
            return {"value": value, "scale": 10, "unit": "W"}
        custom.ingest(PREFIX + "power_data", {"home_importing_power": w(19727),
                      "home_exporting_power": w(0)})
        self.assertAlmostEqual(custom.snapshot()["loads_w"], 1972.7)

    def test_invalid_stale_retained_and_disconnect(self):
        self.ingest("victron/smartsolar/power_kw", 0.8, retained=True)
        self.assertIsNone(self.store.snapshot()["smartsolar_w"])
        self.ingest("victron/smartsolar/power_kw", True)
        self.assertIsNone(self.store.snapshot()["smartsolar_w"])
        self.ingest("victron/smartsolar/power_kw", 0.8)
        self.assertEqual(self.store.snapshot()["smartsolar_w"], 800)
        self.store.values[("smartsolar_w", 0)] = (800, time.monotonic() - 181)
        self.assertIsNone(self.store.snapshot()["smartsolar_w"])
        self.ingest("energy/battery/victron/soc", {"timestamp": "2000-01-01T00:00:00Z",
                    "soc": 20, "scale": 1, "unit": "%"})
        self.assertIsNone(self.store.snapshot()["victron_soc"])
        self.ingest("energy/battery/victron/soc", {"soc": 101, "unit": "%"})
        self.assertIsNone(self.store.snapshot()["victron_soc"])
        self.store.set_connected(False)
        self.assertFalse(self.store.snapshot()["mqtt_connected"])
        self.assertIsNone(self.store.snapshot()["grid_w"])

    def test_disabled_and_configurable_sources(self):
        self.assertIn(PREFIX + "victron/battery_power", self.store.topics)
        self.assertIn(PREFIX + "solaredge/battery_power_kw", self.store.topics)
        self.assertIsNone(self.store.snapshot()["solaredge_battery_discharge_w"])
        custom = Store({}, {"grid_w": {"topic": "other", "field": None, "multiplier": -1},
                            "victron_state": {"topic": "state", "field": "value"}})
        custom.set_connected(True)
        custom.ingest("other", 125)
        custom.ingest("state", {"value": "Inverting"})
        self.assertEqual(custom.snapshot()["grid_w"], -125)
        self.assertEqual(custom.snapshot()["victron_state"], "Inverting")
        self.assertIsNone(read_source({"value": 1, "scale": 0}, {"field": "value"}))
        with self.assertRaises(ValueError):
            parse_mapping({"grid_w": {"topic": "bad/#"}})


if __name__ == "__main__":
    unittest.main()
