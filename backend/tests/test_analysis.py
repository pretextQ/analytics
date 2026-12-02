from datetime import date, timedelta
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

    def test_first_observation_carries_the_actual_values(self):
        """The opening sentence used to be a fixed phrase with no numbers."""

        product = analyze(self.report())["declines"][0]
        self.assertEqual(
            product["observations"][0],
            "本期销售额为 $85.00，上期为 $100.00，下降 15.00%。",
        )
        rising = Period(
            self.current.start, self.current.end, "current.csv",
            [row("A", "商品 A", 12000, 12, 90)],
        )
        product = analyze(self.report(rising))["products"][0]
        self.assertEqual(
            product["observations"],
            ["本期销售额为 $120.00，上期为 $100.00，持平或上升。"],
            "a rise must not be described as a decline",
        )

    def test_single_pass_series_matches_the_reference_scan(self):
        """The one-pass aggregation must reproduce the per-day rescan exactly."""

        from backend.analysis import _period_series
        from backend.reports import AMAZON_DAILY

        days = [date(2026, 11, 23) + timedelta(days=offset) for offset in range(4)]
        rows = []
        for index, day in enumerate(days):
            for entity, sessions in (("A", 10), ("B", 0), ("C", 40 + index)):
                rows.append(ProductRow(entity, entity, "", {
                    "sales_cents": 100 * (index + 1), "units": index, "sessions": sessions,
                }, day))

        def reference(period_rows):
            """The original implementation: rescan every row for every day."""

            present = sorted({row.day for row in period_rows if row.day is not None})
            totals = {
                spec.key: [
                    sum(row.metrics.get(spec.key, 0) for row in period_rows if row.day == day)
                    for day in present
                ]
                for spec in AMAZON_DAILY.metrics
            }
            for spec in AMAZON_DAILY.ratios:
                totals[spec.key] = [
                    None if (value := spec.compute({
                        key: totals[key][index] for key in AMAZON_DAILY.metric_keys
                    })) is None else float(value)
                    for index, _day in enumerate(present)
                ]
            return present, totals

        self.assertEqual(_period_series(rows, AMAZON_DAILY), reference(rows))

    def test_parent_is_null_when_no_template_column_supplies_it(self):
        products = analyze(self.report())["products"]
        self.assertTrue(all(product["parent_asin"] is None for product in products))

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
            "A": [{"day": first.isoformat(), "site": "", "left": 0, "right": 4}],
            "B": [{"day": second.isoformat(), "site": "", "left": 7, "right": None}],
            "C": [{"day": second.isoformat(), "site": "", "left": None, "right": 9}],
        })
        self.assertEqual((result["matched"], result["left_only"], result["right_only"]), (1, 1, 1))

    def test_join_keeps_marketplaces_apart(self):
        """The same ASIN on two sites is two series, not one shared point."""

        from backend.analysis import joined_series

        day = self.current.start
        left = [ProductRow("B0SAME0001", "", "", {"sales": 100}, day)]
        right = [ProductRow("B0SAME0001", "", "", {"stock": 7}, day)]
        same = joined_series(left, right, left_metric="sales", right_metric="stock",
                             left_site="US", right_site="US")
        self.assertEqual(same["matched"], 1)
        self.assertFalse(same["site_mismatch"])
        self.assertEqual(same["pairs"]["B0SAME0001"][0]["site"], "US")

        other = joined_series(left, right, left_metric="sales", right_metric="stock",
                              left_site="US", right_site="CA")
        self.assertTrue(other["site_mismatch"])
        self.assertEqual(other["matched"], 0, "different sites must not share a key")
        self.assertEqual((other["left_only"], other["right_only"]), (1, 1))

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
