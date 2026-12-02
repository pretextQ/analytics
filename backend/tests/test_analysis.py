from datetime import date
from unittest import TestCase

from backend.analysis import analyze
from backend.models import Period, ProductRow, Report


class AnalysisTests(TestCase):
    def setUp(self):
        self.current = Period(
            date(2026, 11, 23), date(2026, 11, 29), "current.csv",
            [
                ProductRow("A", "商品 A", "", 8500, 9, 80),
                ProductRow("B", "商品 B", "", 3200, 3, 0),
            ],
        )
        self.previous = Period(
            date(2026, 11, 16), date(2026, 11, 22), "previous.csv",
            [
                ProductRow("C", "商品 C", "", 1000, 1, 5),
                ProductRow("A", "商品 A 原名", "", 10000, 10, 100),
            ],
        )

    def report(self, current=None):
        return Report(
            "amazon-us-sales-traffic-v1", "US", "USD", False,
            current or self.current, self.previous, {}, [],
        )

    def test_join_weights_conversion_and_keeps_integer_cents(self):
        result = analyze(self.report())
        self.assertEqual(result["period_days"], 7)
        totals = result["totals"]
        self.assertEqual(totals["current"], {"sales_cents": 11700, "units": 12, "sessions": 80, "conversion": 12 / 80})
        self.assertEqual(totals["previous"]["conversion"], 11 / 105)
        self.assertEqual(totals["changes"]["sales_cents"]["absolute"], 700)
        self.assertAlmostEqual(totals["changes"]["conversion"]["absolute"], 12 / 80 - 11 / 105)
        self.assertEqual([product["asin"] for product in result["declines"]], ["A", "C"])
        actual = {product["asin"]: product for product in result["products"]}
        self.assertEqual(actual["A"]["title"], "商品 A")
        self.assertEqual(actual["B"]["presence"], "current_only")
        self.assertEqual(actual["C"]["presence"], "previous_only")
        self.assertEqual(actual["C"]["current"]["sales_cents"], 0)
        self.assertIsNone(actual["B"]["current"]["conversion"])
        self.assertIsNone(actual["B"]["changes"]["sales_cents"]["relative"])
        self.assertIsNone(actual["C"]["changes"]["conversion"]["absolute"])

    def test_rules_distinguish_observations_and_items_to_check(self):
        product = analyze(self.report())["declines"][0]
        self.assertIn("商品会话数较上期下滑至少 10%。", product["observations"])
        self.assertTrue(all(suggestion.startswith("核查") for suggestion in product["suggestions"]))
        self.assertTrue(any("广告投放" in suggestion for suggestion in product["suggestions"]))

    def test_overall_conversion_is_undefined_without_sessions(self):
        current = Period(
            self.current.start, self.current.end, "current.csv",
            [ProductRow("A", "商品 A", "", 1500, 5, 0)],
        )
        totals = analyze(self.report(current))["totals"]
        self.assertIsNone(totals["current"]["conversion"])
        self.assertEqual(totals["changes"]["conversion"], {"absolute": None, "relative": None})
