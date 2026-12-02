from datetime import date
from unittest import TestCase

from backend.analysis import analyze
from backend.models import MetricSpec, Period, ProductRow, RatioSpec, Report
from backend.reports import AMAZON_US, Diagnostics, EntitySpec, Field, ReportTemplate, _check_template


def row(asin, title, sales, units, sessions, parent=""):
    return ProductRow(asin, title, parent, {"sales_cents": sales, "units": units, "sessions": sessions})


class AnalysisTests(TestCase):
    def setUp(self):
        self.current = Period(
            date(2026, 11, 23), date(2026, 11, 29), "current.csv",
            [row("A", "商品 A", 8500, 9, 80), row("B", "商品 B", 3200, 3, 0)],
        )
        self.previous = Period(
            date(2026, 11, 16), date(2026, 11, 22), "previous.csv",
            [row("C", "商品 C", 1000, 1, 5), row("A", "商品 A 原名", 10000, 10, 100)],
        )

    def report(self, current=None, template=AMAZON_US):
        return Report(
            template.key, "US", "USD", False,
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
        self.assertEqual([product["entity"] for product in result["declines"]], ["A", "C"])
        actual = {product["entity"]: product for product in result["products"]}
        self.assertEqual(actual["A"]["title"], "商品 A")
        self.assertEqual(actual["B"]["presence"], "current_only")
        self.assertEqual(actual["C"]["presence"], "previous_only")
        self.assertEqual(actual["C"]["current"]["sales_cents"], 0)
        self.assertIsNone(actual["B"]["current"]["conversion"])
        self.assertIsNone(actual["B"]["changes"]["sales_cents"]["relative"])
        self.assertIsNone(actual["C"]["changes"]["conversion"]["absolute"])

    def test_rules_distinguish_observations_and_items_to_check(self):
        product = analyze(self.report())["declines"][0]
        self.assertIn("访问会话较上期下滑至少 10%。", product["observations"])
        self.assertTrue(all(suggestion.startswith("核查") for suggestion in product["suggestions"]))
        self.assertTrue(any("访问会话" in suggestion for suggestion in product["suggestions"]))

    def test_overall_conversion_is_undefined_without_sessions(self):
        current = Period(
            self.current.start, self.current.end, "current.csv",
            [row("A", "商品 A", 1500, 5, 0)],
        )
        totals = analyze(self.report(current))["totals"]
        self.assertIsNone(totals["current"]["conversion"])
        self.assertEqual(totals["changes"]["conversion"], {"absolute": None, "relative": None})

    def test_second_template_needs_no_analysis_changes(self):
        """A template with different metrics must flow through the same pipeline."""

        tickets = ReportTemplate(
            key="support-weekly-v1",
            name="客服周报",
            site="US",
            currency="USD",
            fields=(),
            metrics=(
                MetricSpec("tickets", "工单数", "count", "本期新建工单数。"),
                MetricSpec("handled", "处理量", "count", "本期已处理工单数。"),
            ),
            ratios=(RatioSpec("handle_rate", "处理率", "handled", "tickets", "处理量 ÷ 工单数。"),),
            diagnostics=Diagnostics("tickets", "tickets", "handle_rate", "handled", "tickets"),
        )
        current = Period(
            self.current.start, self.current.end, "c.csv",
            [ProductRow("A", "主题 A", "", {"tickets": 40, "handled": 30})],
        )
        previous = Period(
            self.previous.start, self.previous.end, "p.csv",
            [ProductRow("A", "主题 A", "", {"tickets": 20, "handled": 20})],
        )
        report = Report(tickets.key, "US", "USD", False, current, previous, {}, [])
        result = analyze(report, template=tickets)
        self.assertEqual(result["primary_metric"], "tickets")
        self.assertEqual(result["totals"]["current"], {"tickets": 40, "handled": 30, "handle_rate": 0.75})
        self.assertEqual(result["totals"]["previous"]["handle_rate"], 1.0)
        self.assertEqual(result["totals"]["changes"]["tickets"]["absolute"], 20)
        self.assertEqual(result["declines"], [])

    def test_join_uses_template_declared_metrics(self):
        """The join must not assume a sales/inventory pair."""

        from backend.analysis import joined_series
        from backend.models import Period

        left = Period(
            self.current.start, self.current.end, "l.csv",
            [ProductRow("A", "", "", {"tickets": 40}, self.current.start)],
        )
        right = Period(
            self.current.start, self.current.end, "r.csv",
            [ProductRow("A", "", "", {"clicks": 7}, self.current.start)],
        )
        result = joined_series(
            left.rows, right.rows, left_metric="tickets", right_metric="clicks",
        )
        self.assertEqual(result["left_metric"], "tickets")
        self.assertEqual(result["right_metric"], "clicks")
        self.assertEqual(result["matched"], 1)
        point = result["pairs"]["A"][0]
        self.assertEqual(point["left"], 40)
        self.assertEqual(point["right"], 7)

    def test_join_only_emits_observed_entity_day_pairs(self):
        from backend.analysis import joined_series

        first, second = self.current.start, self.current.end
        left = [
            ProductRow("A", "", "", {"sales": 0}, first),
            ProductRow("B", "", "", {"sales": 7}, second),
        ]
        right = [
            ProductRow("A", "", "", {"stock": 4}, first),
            ProductRow("C", "", "", {"stock": 9}, second),
        ]
        result = joined_series(left, right, left_metric="sales", right_metric="stock")
        self.assertEqual(result["entities"], ["A", "B", "C"])
        self.assertEqual(result["days"], [first.isoformat(), second.isoformat()])
        self.assertEqual(result["pairs"], {
            "A": [{"day": first.isoformat(), "left": 0, "right": 4}],
            "B": [{"day": second.isoformat(), "left": 7, "right": None}],
            "C": [{"day": second.isoformat(), "left": None, "right": 9}],
        })
        self.assertEqual((result["matched"], result["left_only"], result["right_only"]), (1, 1, 1))

    def test_link_metric_must_be_a_declared_metric(self):
        broken = ReportTemplate(
            key="badlink-v1", name="坏关联", site="US", currency="USD",
            fields=(
                Field("a", "A", True, ("a",)),
                Field("title", "标题", False, ("title",)),
                Field("parent_asin", "父级", False, ("parent",)),
                Field("currency", "币种", False, ("currency",)),
            ),
            metrics=(MetricSpec("a", "A", "count"),),
            entity=EntitySpec("a", "A", r"[A-Z0-9]{10}"),
            link_metric="missing_metric",
        )
        with self.assertRaises(ValueError) as error:
            _check_template(broken)
        self.assertIn("link metric", str(error.exception))

    def test_template_diagnostics_must_reference_known_metrics(self):
        broken = ReportTemplate(
            key="broken-v1", name="坏模板", site="US", currency="USD",
            fields=(
                Field("a", "A", True, ("a",)),
                Field("title", "标题", False, ("title",)),
                Field("parent_asin", "父级", False, ("parent",)),
                Field("currency", "币种", False, ("currency",)),
            ),
            metrics=(MetricSpec("a", "A", "count"),),
            ratios=(),
            diagnostics=Diagnostics("missing", "a", "ratio", "a", "a"),
            entity=EntitySpec("a", "A", r"[A-Z0-9]{10}"),
        )
        with self.assertRaises(ValueError) as error:
            _check_template(broken)
        self.assertIn("missing", str(error.exception))
