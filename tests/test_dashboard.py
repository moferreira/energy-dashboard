import time
import unittest
from dashboard import Store, measurement, source_age


def w(value, scale=1):
    return {"value": value, "scale": scale, "unit": "W"}


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.store = Store({"stale_after_seconds": 180, "extra_topics": {
            "smartsolar_w": "extra/smart", "victron_state": "extra/state",
            "victron_battery_charge_w": "extra/charge",
        }})
        self.store.set_connected(True)

    def test_scale_and_directions(self):
        self.store.ingest("power_data", {
            "grid_importing_power": w(0), "grid_exporting_power": w(800),
            "home_importing_power": w(19727, 10), "home_exporting_power": w(0),
            "victron_exporting_power": w(20082, 10), "victron_importing_power": w(0),
        })
        data = self.store.snapshot()
        self.assertEqual(data["grid_w"], -800)
        self.assertAlmostEqual(data["loads_w"], 1972.7)
        self.assertAlmostEqual(data["victron_ac_w"], 2008.2)
        self.assertIsNone(data["solaredge_ac_w"])

    def test_soc_and_validation(self):
        self.store.ingest("power_data/victron_battery_soc", {"soc": 49.5, "scale": 1, "unit": "%"})
        self.assertEqual(self.store.snapshot()["victron_soc"], 49.5)
        self.store.ingest("power_data/victron_battery_soc", {"soc": 101, "scale": 1, "unit": "%"})
        self.assertIsNone(self.store.snapshot()["victron_soc"])
        self.assertIsNone(measurement(w(1, 0), "W"))
        self.assertIsNone(measurement(w(True), "W"))
        self.assertIsNone(source_age({"timestamp": "2000-01-01T00:00:00Z"}, 180))

    def test_missing_stale_and_disconnect(self):
        self.store.ingest("extra/smart", w(2181), retained=True)
        self.assertIsNone(self.store.snapshot()["smartsolar_w"])
        self.store.ingest("extra/smart", w(2181))
        self.assertEqual(self.store.snapshot()["smartsolar_w"], 2181)
        self.store.values["smartsolar_w"] = (2181, time.monotonic() - 181)
        self.assertIsNone(self.store.snapshot()["smartsolar_w"])
        self.store.ingest("extra/state", {"value": "External control"})
        self.assertEqual(self.store.snapshot()["victron_state"], "External control")
        self.store.set_connected(False)
        self.assertFalse(self.store.snapshot()["mqtt_connected"])
        self.assertIsNone(self.store.snapshot()["victron_state"])

    def test_optional_dc_derivation(self):
        self.store.ingest("extra/smart", w(2181))
        self.store.ingest("extra/charge", w(1200))
        data = self.store.snapshot()
        self.assertIsNone(data["victron_dc_w"])
        self.assertNotIn("victron_battery_charge_w", data)
        self.store.derive_dc = True
        self.assertEqual(self.store.snapshot()["victron_dc_w"], 981)


if __name__ == "__main__":
    unittest.main()
