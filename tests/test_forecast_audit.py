"""Phase 5B.1: shelter occupancy baselines and their leakage-free evaluation.

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_forecast_audit

Group 1  MATHEMATICAL   metrics on hand-made series, the baselines, the no-leakage guarantee, the readiness gate.
Group 3  REAL PUBLIC    the recorded real DUSIB pages in tests/fixtures: the audit's figures are recomputed independently.
No simulated record is ever scored: `audit()` refuses anything not marked real, and a test proves it.
"""

import json
import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))

import demand_forecast_audit as tool  # noqa: E402
import forecast_baselines as fb  # noqa: E402


class TestBaselines(unittest.TestCase):
    def test_previous_takes_the_last_reported_night(self):
        self.assertEqual(fb.previous([5, None, 7, None]), 7.0)
        self.assertIsNone(fb.previous([None, None]))

    def test_median7_uses_only_the_last_seven_nights_and_needs_four_reports(self):
        self.assertEqual(fb.median7([100, 100, 100, 1, 2, 3, 4, 5, 6, 7]), 4.0)   # the three old 100s are outside the week
        self.assertEqual(fb.median7([None, None, None, 5, 6, 7, 8]), 6.5)
        self.assertIsNone(fb.median7([None, None, None, None, 5, 6, 7]))

    def test_seasonal_naive_is_the_same_night_a_week_earlier(self):
        self.assertEqual(fb.seasonal7([10, 11, 12, 13, 14, 15, 16]), 10.0)
        self.assertEqual(fb.seasonal7([10, 11, 12, 13, 14, 15, 16, 17]), 11.0)
        self.assertIsNone(fb.seasonal7([10, 11, 12]))
        self.assertIsNone(fb.seasonal7([None, 11, 12, 13, 14, 15, 16]))


class TestMetrics(unittest.TestCase):
    ROWS = [{"shelter": "a", "night": 7, "actual": 10.0, "forecast": {"m": 12.0}}, {"shelter": "a", "night": 8, "actual": 20.0, "forecast": {"m": 17.0}},
            {"shelter": "b", "night": 7, "actual": 30.0, "forecast": {"m": 30.0}}]

    def test_mae_rmse_wape_and_bias_by_hand(self):
        m = fb.metrics(self.ROWS, "m")
        self.assertEqual(m["n"], 3)
        self.assertAlmostEqual(m["mae"], (2 + 3 + 0) / 3, places=3)
        self.assertAlmostEqual(m["rmse"], math.sqrt((4 + 9 + 0) / 3), places=3)
        self.assertAlmostEqual(m["wape"], 5 / 60, places=4)
        self.assertAlmostEqual(m["bias"], (2 - 3 + 0) / 3, places=3)

    def test_wape_is_undefined_not_zero_when_nothing_was_there(self):
        rows = [{"shelter": "a", "night": 7, "actual": 0.0, "forecast": {"m": 1.0}}]
        self.assertIsNone(fb.metrics(rows, "m")["wape"])
        self.assertEqual(fb.metrics([], "m")["n"], 0)

    def test_overcrowding_counts(self):
        rows = [{"shelter": "a", "night": 7, "actual": 120.0, "forecast": {"m": 110.0}},   # hit
                {"shelter": "a", "night": 8, "actual": 90.0, "forecast": {"m": 105.0}},    # false alarm
                {"shelter": "a", "night": 9, "actual": 101.0, "forecast": {"m": 80.0}},    # missed
                {"shelter": "a", "night": 10, "actual": 50.0, "forecast": {"m": 60.0}}]    # correct negative
        o = fb.overcrowding(rows, {"a": 100}, "m")
        self.assertEqual((o["hit"], o["false_alarm"], o["missed"], o["correct_negative"], o["actual_over_capacity"]), (1, 1, 1, 1, 2))


class TestNoLeakage(unittest.TestCase):
    def test_changing_the_target_night_or_anything_after_it_cannot_change_its_forecast(self):
        rng = random.Random(7)
        for _ in range(40):
            n = rng.randint(9, 20)
            base = [rng.choice([None, rng.randint(0, 200)]) for _ in range(n)]
            for t in range(fb.FIRST_TARGET, n):
                tampered = base[:t] + [rng.randint(500, 900) for _ in range(n - t)]
                for name, fn in fb.FORECASTERS.items():
                    self.assertEqual(fn(list(base[:t])), fn(list(tampered[:t])), (name, t))
        # and through the evaluator itself: forecasts for night t are identical when only nights >= t are replaced
        a = {"s": [10, 11, 12, 13, 14, 15, 16, 17, 18, 19]}
        b = {"s": [10, 11, 12, 13, 14, 15, 16, 999, 888, 777]}
        ra, rb = fb.rolling_origin(a), fb.rolling_origin(b)
        self.assertEqual(ra[0]["forecast"], rb[0]["forecast"], "night 7 is forecast from nights 0-6 only")

    def test_the_forecast_function_cannot_modify_the_series_it_is_given(self):
        s = {"s": [1, 2, 3, 4, 5, 6, 7, 8, 9]}
        before = json.dumps(s)
        fb.rolling_origin(s)
        self.assertEqual(json.dumps(s), before)

    def test_every_method_is_scored_on_the_same_pairs(self):
        rng = random.Random(3)
        series = {f"s{i}": [rng.choice([None, None, rng.randint(0, 99)]) for _ in range(16)] for i in range(25)}
        rows = fb.rolling_origin(series)
        self.assertTrue(rows)
        for r in rows:
            self.assertEqual(set(r["forecast"]), set(fb.FORECASTERS))
            self.assertTrue(all(v is not None for v in r["forecast"].values()))
        counts = {m: fb.metrics(rows, m)["n"] for m in fb.FORECASTERS}
        self.assertEqual(len(set(counts.values())), 1, counts)

    def test_a_night_nobody_reported_is_never_scored(self):
        rows = fb.rolling_origin({"s": [5] * 7 + [None, 5, 5]})
        self.assertEqual([r["night"] for r in rows], [8, 9])


class TestReadinessGate(unittest.TestCase):
    def test_fourteen_nights_and_one_night_of_weather_is_not_enough(self):
        ml = fb.ml_readiness({"s": [1] * 14}, weather_nights=1)
        self.assertFalse(ml["ready"])
        self.assertEqual(ml["usable_targets"], 7)
        self.assertTrue(any("weather" in r for r in ml["reasons"]))

    def test_the_gate_opens_when_the_data_is_there(self):
        ml = fb.ml_readiness({"s": [1] * 120}, weather_nights=90)
        self.assertTrue(ml["ready"], ml)

    def test_history_alone_is_not_enough_without_weather(self):
        ml = fb.ml_readiness({"s": [1] * 120}, weather_nights=0)
        self.assertFalse(ml["ready"])

    def test_simulated_series_are_refused(self):
        for provenance in ("simulated", "demo", "", None):
            with self.assertRaises(ValueError):
                fb.audit({"s": [1] * 14}, {"s": 10}, provenance)


class TestRecordedRealData(unittest.TestCase):
    """Group 3: the recorded DUSIB pages. Every figure is recomputed here by a separate, plain loop."""

    @classmethod
    def setUpClass(cls):
        cls.series, cls.capacity, cls.dates = tool.load_pages()
        cls.report = tool.run()

    def test_the_two_recorded_pages_join_into_one_contiguous_window(self):
        self.assertEqual(len(self.dates), 22)
        self.assertEqual(self.dates[0], "2026-11-25")
        self.assertEqual(self.dates[-1], "2026-12-16")
        self.assertEqual(len(set(self.dates)), 22)
        self.assertTrue(all(len(v) == 22 for v in self.series.values()))
        self.assertEqual(len(self.series), 382)

    def test_the_data_audit_counts_match_a_plain_recount(self):
        a = self.report["data"]
        values = [x for v in self.series.values() for x in v]
        self.assertEqual(a["values"], len(values))
        self.assertEqual(a["missing"], sum(1 for x in values if x is None))
        self.assertEqual(a["never_reported"], sum(1 for v in self.series.values() if not any(x is not None for x in v)))

    def test_previous_night_mae_matches_an_independent_loop(self):
        errs = []
        for code, vals in self.series.items():
            for t in range(7, len(vals)):
                if vals[t] is None:
                    continue
                prior = [x for x in vals[:t]]
                last = next((x for x in reversed(prior) if x is not None), None)
                week = [x for x in prior[-7:] if x is not None]
                if last is None or len(week) < 4 or prior[-7] is None:
                    continue
                errs.append(abs(last - vals[t]))
        got = self.report["all_recorded_nights"]["methods"]["previous"]
        self.assertEqual(got["n"], len(errs))
        self.assertAlmostEqual(got["mae"], sum(errs) / len(errs), places=3)

    def test_the_audit_says_no_learned_model_can_be_validated_yet(self):
        for key in ("all_recorded_nights", "latest_14_nights_only"):
            ml = self.report[key]["ml"]
            self.assertFalse(ml["ready"], key)
            self.assertTrue(ml["reasons"])
        self.assertEqual(self.report["all_recorded_nights"]["ml"]["weather_nights"], 1)

    def test_the_common_scoring_set_is_a_subset_of_what_each_method_could_forecast_alone(self):
        for key in ("all_recorded_nights", "latest_14_nights_only"):
            r = self.report[key]
            for name, can in r["coverage"]["by_method"].items():
                self.assertLessEqual(r["pairs_scored"], can, (key, name))
            self.assertLessEqual(max(r["coverage"]["by_method"].values()), r["coverage"]["pairs"])
        self.assertLess(self.report["latest_14_nights_only"]["pairs_scored"], self.report["all_recorded_nights"]["pairs_scored"])


if __name__ == "__main__":
    unittest.main()
