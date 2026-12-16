"""Tests for the offline planning assumptions. No model calls."""
from decimal import Decimal
import unittest

import caac_estimate_extraction as estimate


class Estimates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = estimate.observations()
        cls.plans, cls.collisions = estimate.plans()
        cls.corpus = cls.plans["corpus"]

    def test_holds_and_partial_articles(self):
        c = self.corpus
        self.assertEqual(c["ready_windows"] + c["hold"], c["windows"])
        self.assertEqual(c["fully_ready_articles"] + c["held_articles"], c["articles"])
        self.assertEqual((c["ready_windows"], c["hold"], c["partial_articles"]), (17354, 689, 25))

    def test_ids_are_plan_local(self):
        self.assertEqual(self.collisions, self.plans["development"]["windows"])
        self.assertEqual(self.collisions, 34)

    def test_normal_and_max(self):
        for scope, counts in [("development", (63, 97)), ("corpus", (29461, 46815))]:
            p = self.plans[scope]
            self.assertEqual((p["normal_calls"], p["max_content_calls"]), counts)
            self.assertEqual(tuple(estimate.forecast(p, self.samples, r)["calls"] for r in (0, 100)), counts)

    def test_price_units(self):
        self.assertEqual(estimate.cost({"input": 1_000_000, "output": 1_000_000}), Decimal("2.8"))
        row = estimate.forecast(self.corpus, self.samples, 20)
        self.assertEqual(row["by_step"]["review"], 3471)
        self.assertEqual(row["tokens"], {"input": 29280568, "output": 11190884})
        self.assertEqual(row["estimated_yuan"], "45.8062224")

    def test_more_workers_only_change_time(self):
        a, b = [estimate.forecast(self.corpus, self.samples, 20, workers=w) for w in (4, 8)]
        self.assertEqual(a["estimated_yuan"], b["estimated_yuan"])
        self.assertLess(abs(Decimal(a["hours_at_sample_latency"]) -
                            2 * Decimal(b["hours_at_sample_latency"])), Decimal("0.002"))

    def test_usage_multiplier(self):
        a, b = [estimate.forecast(self.corpus, self.samples, 40, f) for f in (1, 2)]
        self.assertEqual(a["calls"], b["calls"])
        self.assertEqual(2 * Decimal(a["estimated_yuan"]), Decimal(b["estimated_yuan"]))

    def test_invalid_scenarios(self):
        for args in [(-1,), (101,), (20, 0), (20, 1, 0), (20, 1, 4, 1.1), ("NaN",)]:
            with self.assertRaises(ValueError):
                estimate.forecast(self.corpus, self.samples, *args)


if __name__ == "__main__":
    unittest.main()
