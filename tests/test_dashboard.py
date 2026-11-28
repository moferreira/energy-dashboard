from datetime import datetime, timezone
import json
from pathlib import Path
import time
import unittest
from dashboard import Store, parse_mapping, read_source

TEMPLATE = Path(__file__).resolve().parents[1] / "config" / "mqtt_topics.json.example"
PREFIX = "power_production/"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.mapping = json.loads(TEMPLATE.read_text())
        self.store = Store({"stale_after_seconds": 180}, self.mapping)
        self.store.set_connected(True)

    def ingest(self, topic, value, **kwargs):
        self.store.ingest(PREFIX + topic, value, **kwargs)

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

    def test_nested_scaled_aggregate(self):
        def w(value):
            return {"value": value, "scale": 10, "unit": "W"}
        self.ingest("power_data", {"home_importing_power": w(19727),
                    "home_exporting_power": w(0), "victron_exporting_power": w(20082),
                    "victron_importing_power": w(1000)})
        data = self.store.snapshot()
        self.assertAlmostEqual(data["loads_w"], 1972.7)
        self.assertAlmostEqual(data["victron_ac_w"], 1908.2)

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
        self.assertNotIn(PREFIX + "victron/battery_power", self.store.topics)
        self.assertNotIn(PREFIX + "solaredge/battery_power_kw", self.store.topics)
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
