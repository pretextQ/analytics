"""Paging, search, sorting and filtering for the entity detail list."""

from unittest import TestCase

from backend.analysis import query_entities
from backend.reports import AMAZON_US, demo_report


class EntityQueryTests(TestCase):
    def setUp(self):
        self.report = demo_report()
        self.rows = query_entities(self.report, AMAZON_US, limit=200)["items"]

    def test_default_order_is_by_current_value_then_entity(self):
        values = [row["current"]["sales_cents"] for row in self.rows]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(self.rows[0]["entity"], "B0DEMO1003")

    def test_paging_never_repeats_or_drops_a_row(self):
        seen = []
        total = query_entities(self.report, AMAZON_US, limit=3)["total"]
        for offset in range(0, total, 3):
            page = query_entities(self.report, AMAZON_US, offset=offset, limit=3)
            seen.extend(row["entity"] for row in page["items"])
        self.assertEqual(len(seen), total)
        self.assertEqual(len(set(seen)), total)

    def test_ties_keep_a_stable_order_across_pages(self):
        """Two entities with the same value must not swap places while paging."""

        # B0DEMO1006 and B0DEMO1008 both sit at 0 sales this period.
        first = query_entities(self.report, AMAZON_US, limit=200)["items"]
        second = query_entities(self.report, AMAZON_US, limit=200)["items"]
        self.assertEqual([row["entity"] for row in first], [row["entity"] for row in second])
        zeroes = [row["entity"] for row in first if row["current"]["sales_cents"] == 0]
        self.assertEqual(zeroes, sorted(zeroes))

    def test_search_matches_entity_title_and_parent(self):
        self.assertEqual(
            [row["entity"] for row in query_entities(self.report, AMAZON_US, search="餐垫")["items"]],
            ["B0DEMO1003"],
        )
        self.assertEqual(
            [row["entity"] for row in query_entities(self.report, AMAZON_US, search="b0demo1001")["items"]],
            ["B0DEMO1001"],
        )
        self.assertEqual(
            [row["entity"] for row in query_entities(self.report, AMAZON_US, search="B0DEMO2003")["items"]],
            ["B0DEMO1003"],
        )
        self.assertEqual(query_entities(self.report, AMAZON_US, search="不存在的商品")["items"], [])

    def test_presence_filters(self):
        only_current = query_entities(self.report, AMAZON_US, presence="current_only")
        only_previous = query_entities(self.report, AMAZON_US, presence="previous_only")
        declining = query_entities(self.report, AMAZON_US, presence="decline")
        self.assertEqual([row["entity"] for row in only_current["items"]], ["B0DEMO1007"])
        self.assertEqual([row["entity"] for row in only_previous["items"]], ["B0DEMO1008"])
        self.assertEqual(declining["declines"], 5)
        self.assertTrue(all(row["changes"]["sales_cents"]["absolute"] < 0 for row in declining["items"]))

    def test_sorting_directions(self):
        ascending = query_entities(self.report, AMAZON_US, sort="change", direction="asc")["items"]
        changes = [row["changes"]["sales_cents"]["absolute"] for row in ascending]
        self.assertEqual(changes[:2], [-47430, -37671])
        self.assertEqual(changes, sorted(changes))
        descending = query_entities(self.report, AMAZON_US, sort="change", direction="desc")["items"]
        changes = [row["changes"]["sales_cents"]["absolute"] for row in descending]
        self.assertEqual(changes[0], 16887)
        self.assertEqual(changes, sorted(changes, reverse=True))

    def test_missing_ratios_sort_last_in_both_directions(self):
        """A null ratio must not be treated as zero, which would sort it first."""

        for direction in ("asc", "desc"):
            with self.subTest(direction=direction):
                rows = query_entities(
                    self.report, AMAZON_US, sort="relative", direction=direction,
                )["items"]
                values = [row["changes"]["sales_cents"]["relative"] for row in rows]
                missing = [index for index, value in enumerate(values) if value is None]
                self.assertTrue(missing, "the sample has entities without a comparison base")
                self.assertEqual(missing, list(range(len(values) - len(missing), len(values))))
                present = [value for value in values if value is not None]
                self.assertEqual(present, sorted(present, reverse=direction == "desc"))

    def test_unknown_arguments_are_rejected(self):
        for arguments in (
            {"presence": "everything"},
            {"sort": "profit"},
            {"metric": "not_a_metric"},
        ):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                query_entities(self.report, AMAZON_US, **arguments)

    def test_summary_matches_the_full_list(self):
        """The first-screen summary must agree with the rows it summarises."""

        from backend.analysis import _declines, analysis_summary, entity_rows, primary_metric

        rows = entity_rows(self.report, AMAZON_US)
        primary = primary_metric(AMAZON_US)
        summary = analysis_summary(rows, _declines(rows, primary), primary)
        self.assertEqual(summary["entities"], len(rows))
        self.assertEqual(summary["decline_count"], 5)
        self.assertEqual(summary["decline_loss"], sum(
            abs(row["changes"][primary]["absolute"]) for row in rows
            if row["changes"][primary]["absolute"] < 0
        ))
        self.assertEqual(
            summary["composition"]["total"],
            sum(row["current"][primary] for row in rows),
        )
        self.assertEqual(
            summary["composition"]["total"],
            sum(row["current"][primary] for row in summary["composition"]["top"])
            + summary["composition"]["other"],
        )
        self.assertLessEqual(len(summary["change_top"]), 8)
