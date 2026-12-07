"""Reject controller unavailable markers before raw energy reaches Recorder."""
import unittest
from test_protocol import model, zinc


class RawEnergyTest(unittest.TestCase):
    def test_uint32_unavailable_is_not_energy_with_either_unit_source(self):
        for unit in ("Wh", "kWh"):
            for row in (
                {"curVal": zinc.Number(0xFFFFFFFF, unit)},
                {"curVal": zinc.Number(0xFFFFFFFF, ""), "unit": unit},
            ):
                with self.subTest(row=row):
                    row["curStatus"] = "ok"
                    self.assertIsNone(model.state(row))

    def test_valid_energy_survives_before_and_after_unavailable_marker(self):
        for unit in ("Wh", "kWh"):
            readings = [1234, 0xFFFFFFFF, 1235, 0]
            self.assertEqual(
                [model.state({"curVal": zinc.Number(v, unit)}) for v in readings],
                [1234, None, 1235, 0],
            )

    def test_marker_filter_is_scoped_to_energy_not_other_numeric_points(self):
        for unit in ("", "h", "min", "W", "kW"):
            self.assertEqual(model.state({"curVal": zinc.Number(0xFFFFFFFF, unit)}), 0xFFFFFFFF)

    def test_existing_quality_and_temperature_guards_are_preserved(self):
        self.assertIsNone(model.state({"curVal": zinc.Number(1234, "kWh"), "curStatus": "fault"}))
        self.assertIsNone(model.state({"curVal": zinc.Number(-32768, "°C")}))
        self.assertIsNone(model.state({"curVal": None}))
        self.assertEqual(model.state({"curVal": zinc.Number(32, "°C")}), 32)
