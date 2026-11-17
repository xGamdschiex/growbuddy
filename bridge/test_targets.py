import unittest

import targets as t

DAY = 86400.0


class TargetsTest(unittest.TestCase):
    def test_veg_curve_matches_spec(self):
        self.assertAlmostEqual(t.vpd_curve("veg", 0), 0.8)
        self.assertAlmostEqual(t.vpd_curve("veg", 7), 0.9)  # Ende Woche 1
        self.assertAlmostEqual(t.vpd_curve("veg", 14), 1.0)  # Ende Woche 2
        self.assertAlmostEqual(t.vpd_curve("veg", 60), 1.2)  # danach halten
        self.assertAlmostEqual(t.vpd_curve("veg", 7, {"veg": 14}), 1.0)  # kürzere Rampe (Autos)
        self.assertAlmostEqual(t.vpd_curve("seedling", 14), 0.8)
        self.assertAlmostEqual(t.vpd_curve("bloom", 21), 1.35)

    def test_flush_and_unknown(self):
        self.assertAlmostEqual(t.vpd_curve("flush", 3, last=1.5), 1.4)
        self.assertAlmostEqual(t.vpd_curve("flush", 3, last=1.3), 1.3)
        self.assertIsNone(t.vpd_curve(None, 3))
        self.assertIsNone(t.vpd_curve("veg", None))
        self.assertIsNone(t.phase_kind("Dry"))

    def test_rate_limit_and_clamp(self):
        self.assertAlmostEqual(t.limit_step(0.8, 0, 1.2, DAY), 0.85)  # Phasensprung → max 0,05/Tag
        self.assertAlmostEqual(t.limit_step(0.8, 0, 0.82, DAY), 0.82)
        self.assertAlmostEqual(t.limit_step(1.0, 0, 0.5, DAY / 2), 0.975)
        self.assertAlmostEqual(t.limit_step(1.6, 0, 3.0, 10 * DAY), 1.6)
        self.assertAlmostEqual(t.limit_step(0.4, 0, 0.0, 10 * DAY), 0.4)

    def test_days_in_phase(self):
        now = 1_800_000_000
        self.assertAlmostEqual(t.days_in_phase({"phase_start": now - 3 * DAY}, now), 3)
        self.assertAlmostEqual(t.days_in_phase({"week": 2, "day": 3}, now), 10)
        self.assertAlmostEqual(t.days_in_phase({"week": 1, "day": 5}, now, now - DAY), 6)
        self.assertIsNone(t.days_in_phase({}, now))
        self.assertIsNone(t.days_in_phase(None, now))

    def test_outlook_and_bands(self):
        end, at = t.vpd_outlook("veg", 7, None, 0)
        self.assertAlmostEqual(end, 1.2)
        self.assertAlmostEqual(at, 21 * DAY)
        self.assertIsNone(t.vpd_outlook("veg", 30, None, 0))
        self.assertEqual(t.climate_band("bloom", "rh"), (40, 55))
        self.assertIsNone(t.climate_band(None, "temp"))
        lo, hi = t.climate_band("veg", "vpd", 0.9)
        self.assertAlmostEqual(lo, 0.75)
        self.assertAlmostEqual(hi, 1.05)

    def test_dli_like_app(self):
        # 1100 PPF, 0,8 × 0,8 m, 40 %, 20 h, je 30 min Rampe
        dli = t.dli_estimate(1100, 0.64, 1200, 40, 30, 30)
        full = 1100 * 0.4 * 0.85 / 0.64
        ramp = 1100 * 0.25 * 0.85 / 0.64
        self.assertAlmostEqual(dli, (full * 1140 * 60 + ramp * 60 * 60) / 1e6)
        self.assertIsNone(t.dli_estimate(1100, 0, 1200, 40))

    def test_climate_ok(self):
        self.assertTrue(t.climate_ok(22.5, 60.0))
        self.assertFalse(t.climate_ok(18.7, 100.0))
        self.assertFalse(t.climate_ok(-10.1, 60.0))

    def test_ramp_clamped(self):
        self.assertEqual(t.clamp_ramp({"veg": 3, "bloom": 500, "x": 1})["veg"], 7)
        self.assertEqual(t.clamp_ramp({"bloom": 500})["bloom"], 120)
        self.assertEqual(t.clamp_ramp(None), t.RAMP_DEFAULT)


if __name__ == "__main__":
    unittest.main()
