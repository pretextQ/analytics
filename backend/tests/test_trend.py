"""Multi-period trends over consecutive stored batches."""

from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient

from backend.analysis import consecutive_batches
from backend.main import create_app
from backend.models import Period, ProductRow, Report
from backend.storage import DashboardStore

TEMPLATE = "amazon-us-daily-v1"
START = date(2026, 9, 7)


def week(start: date, offset: int, *, entities: int = 3, days: int = 7) -> Report:
    """A daily report whose values move with `offset` so trends are checkable."""

    rows = []
    for step in range(days):
        day = start + timedelta(days=step)
        for index in range(entities):
            rows.append(ProductRow(f"B0TREND{index:03d}", f"商品{index}", "", {
                "sessions": 100 + index * 10 + offset,
                "units": 5 + offset,
                "sales_cents": 100_00 + offset * 1_00 + index * 10_00,
            }, day))
    period = Period(start, start + timedelta(days=days - 1), f"w{offset}.csv", rows)
    return Report(TEMPLATE, "US", "USD", False, period, period, {}, [])


class TrendTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = DashboardStore(Path(self.directory.name) / "trend.duckdb")
        self.client = TestClient(create_app(self.store))
        self.addCleanup(self.client.close)

    def add_week(self, start: date, offset: int, **kwargs) -> str:
        return self.store.save_batch(week(start, offset, **kwargs), "current")

    def weeks(self, count: int) -> list[str]:
        return [
            self.add_week(START + timedelta(days=7 * index), index)
            for index in range(count)
        ]

    def trend(self, end_batch: str, **payload) -> dict:
        response = self.client.post("/api/batches/trend", json={
            "end_batch": end_batch, **payload,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_four_consecutive_weeks_are_ordered_oldest_first(self):
        ids = self.weeks(4)
        series = self.trend(ids[-1], periods=4)
        self.assertEqual(series["summary"]["count"], 4)
        self.assertEqual(series["notes"], [])
        self.assertEqual(
            [point["batch_id"] for point in series["periods"]], ids,
        )
        self.assertEqual(
            [point["start"] for point in series["periods"]],
            [(START + timedelta(days=7 * index)).isoformat() for index in range(4)],
        )

    def test_twelve_weeks_are_selected_from_a_longer_history(self):
        ids = self.weeks(14)
        series = self.trend(ids[-1], periods=12)
        self.assertEqual(series["summary"]["count"], 12)
        self.assertEqual(series["periods"][0]["batch_id"], ids[-12])
        self.assertEqual(series["periods"][-1]["batch_id"], ids[-1])

    def test_a_gap_truncates_the_series_and_explains_why(self):
        self.add_week(START, 0)
        self.add_week(START + timedelta(days=7), 1)
        # Skip a week, then continue: the walk must stop at the gap.
        fourth = self.add_week(START + timedelta(days=21), 3)
        series = self.trend(fourth, periods=4)
        self.assertEqual(series["summary"]["count"], 1, "the gap stops the walk")
        self.assertEqual([point["batch_id"] for point in series["periods"]], [fourth])
        self.assertIn("不连续", series["notes"][0])

    def test_a_change_of_period_length_truncates_the_series(self):
        short = self.add_week(START, 0, days=7)
        long = self.add_week(START + timedelta(days=7), 1, days=14)
        series = self.trend(long, periods=4)
        self.assertEqual(series["summary"]["count"], 1)
        self.assertEqual(series["periods"][0]["batch_id"], long)
        self.assertIn("长度不同", series["notes"][0])
        self.assertIsNotNone(short)

    def test_fewer_batches_than_requested_is_reported(self):
        ids = self.weeks(2)
        series = self.trend(ids[-1], periods=4)
        self.assertEqual(series["summary"]["count"], 2)
        self.assertIn("只有 2 个连续周期", series["notes"][-1])
        self.assertEqual(series["requested"], 4)

    def test_period_over_period_change_uses_the_previous_point(self):
        ids = self.weeks(3)
        series = self.trend(ids[-1], periods=4, metric="sales_cents", baseline="previous")
        points = series["periods"]
        self.assertIsNone(points[0]["change"]["absolute"], "the first period has no predecessor")
        # The fixture adds 300 cents a day, so one week is 2,100 cents.
        step = 300 * 7
        self.assertEqual(points[1]["change"]["absolute"], step)
        self.assertEqual(points[2]["change"]["absolute"], step)

    def test_first_baseline_compares_every_period_with_the_earliest(self):
        ids = self.weeks(3)
        series = self.trend(ids[-1], periods=4, metric="sales_cents", baseline="first")
        points = series["periods"]
        step = 300 * 7
        self.assertEqual(points[0]["baseline_change"]["absolute"], 0)
        self.assertEqual(points[1]["baseline_change"]["absolute"], step)
        self.assertEqual(points[2]["baseline_change"]["absolute"], step * 2)
        self.assertEqual(series["baseline"], "first")

    def test_totals_match_the_two_period_dashboard_numbers(self):
        """A trend point must equal the same period shown as a dashboard side."""

        ids = self.weeks(2)
        series = self.trend(ids[-1], periods=4, metric="sessions")
        point = series["periods"][-1]
        dashboard = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": ids[-1], "previous_batch": ids[0], "name": "核对",
        })
        self.assertEqual(dashboard.status_code, 201, dashboard.text)
        totals = dashboard.json()["analysis"]["totals"]["current"]
        self.assertEqual(point["totals"]["sessions"], totals["sessions"])
        self.assertEqual(point["totals"]["sales_cents"], totals["sales_cents"])
        self.assertEqual(point["totals"]["units"], totals["units"])

    def test_ratios_are_floats_like_the_dashboard(self):
        """A trend ratio must serialize as a number, not as a "2/49" string."""

        ids = self.weeks(2)
        series = self.trend(ids[-1], periods=4, metric="sales_cents")
        conversion = series["periods"][-1]["totals"]["conversion"]
        self.assertIsInstance(conversion, float, "ratios must be JSON numbers")
        self.assertAlmostEqual(
            conversion,
            series["periods"][-1]["totals"]["units"]
            / series["periods"][-1]["totals"]["sessions"],
            places=12,
        )

    def test_summary_reports_range_and_extremes(self):
        ids = self.weeks(4)
        series = self.trend(ids[-1], periods=4, metric="units")
        summary = series["summary"]
        self.assertEqual(summary["first"], START.isoformat())
        self.assertEqual(summary["last"], (START + timedelta(days=27)).isoformat())
        # 3 entities x 7 days x (5 + offset) units per week.
        weekly = [21 * (5 + offset) for offset in range(4)]
        self.assertEqual(summary["min"], min(weekly))
        self.assertEqual(summary["max"], max(weekly))
        self.assertEqual(summary["total"], sum(weekly))

    def test_unknown_metric_and_unknown_batch_are_rejected(self):
        ids = self.weeks(2)
        bad_metric = self.client.post("/api/batches/trend", json={
            "end_batch": ids[-1], "periods": 4, "metric": "not_a_metric",
        })
        self.assertEqual(bad_metric.status_code, 422, bad_metric.text)
        missing = self.client.post("/api/batches/trend", json={
            "end_batch": "0" * 32, "periods": 4,
        })
        self.assertEqual(missing.status_code, 404, missing.text)

    def test_only_four_or_twelve_periods_are_accepted(self):
        ids = self.weeks(2)
        for periods in (3, 6, 52):
            with self.subTest(periods=periods):
                response = self.client.post("/api/batches/trend", json={
                    "end_batch": ids[-1], "periods": periods,
                })
                self.assertEqual(response.status_code, 422, response.text)

    def test_batches_from_another_template_are_ignored(self):
        ids = self.weeks(3)
        other = self.store.save_batch(
            Report("amazon-us-sales-traffic-v1", "US", "USD", False,
                   week(START, 9).current, week(START, 9).previous, {}, []),
            "current",
        )
        series = self.trend(other, periods=4)
        self.assertEqual(series["summary"]["count"], 1)
        self.assertNotIn(ids[0], [point["batch_id"] for point in series["periods"]])


class ConsecutiveSelectionTests(TestCase):
    def batch(self, batch_id: str, start: date, days: int) -> dict:
        return {
            "id": batch_id, "start": start.isoformat(),
            "end": (start + timedelta(days=days - 1)).isoformat(),
        }

    def test_single_period_is_returned_when_nothing_precedes_it(self):
        chosen, notes = consecutive_batches([self.batch("a", START, 7)], "a", 4)
        self.assertEqual([item["id"] for item in chosen], ["a"])
        self.assertIn("只有 1 个连续周期", notes[-1])

    def test_overlapping_periods_stop_the_walk(self):
        # "a" and "b" share two days, so the walk stops before reaching "a".
        items = [
            self.batch("a", START, 7),
            self.batch("b", START + timedelta(days=5), 7),
            self.batch("c", START + timedelta(days=12), 7),
        ]
        chosen, notes = consecutive_batches(items, "c", 4)
        self.assertEqual([item["id"] for item in chosen], ["b", "c"])
        self.assertIn("不连续", notes[0])
