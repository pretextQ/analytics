"""The product-level ads template and its additive rollup."""

import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient

from backend.analysis import analyze
from backend.main import create_app
from backend.reports import AMAZON_ADS_PRODUCT, demo_report
from backend.storage import DashboardStore

HEADER = (
    "Date,Advertised ASIN,Ad Group Name,Campaign Name,"
    "Impressions,Clicks,Spend,7 Day Total Sales ,7 Day Total Units (#)\n"
)
DATES = {
    "current_start": "2026-11-23", "current_end": "2026-11-29",
    "previous_start": "2026-11-16", "previous_end": "2026-11-22",
}


class AdsProductTemplateTests(TestCase):
    def test_sample_rolls_up_ad_groups_into_one_row_per_asin_day(self):
        report = demo_report(AMAZON_ADS_PRODUCT)
        self.assertEqual(report.current.metadata()["grain"], "daily")
        self.assertEqual(report.current.metadata()["days"], 7)
        self.assertEqual(len(report.current.rows), 21, "3 ASINs x 7 days after rollup")
        keys = [(row.entity, row.day) for row in report.current.rows]
        self.assertEqual(len(keys), len(set(keys)), "no ASIN/day may survive twice")
        self.assertEqual(report.warnings, [])

    def test_additive_metrics_sum_across_ad_groups(self):
        analysis = analyze(demo_report(AMAZON_ADS_PRODUCT))
        totals = analysis["totals"]["current"]
        self.assertEqual(
            totals["spend_cents"],
            sum(row["current"]["spend_cents"] for row in analysis["products"]),
        )
        self.assertEqual(
            totals["impressions"],
            sum(row["current"]["impressions"] for row in analysis["products"]),
        )
        # ACOS is derived from the summed values, not averaged per row.
        self.assertAlmostEqual(
            totals["acos"], totals["spend_cents"] / totals["sales_cents"], places=9,
        )

    def test_two_rows_for_one_asin_and_day_are_summed(self):
        header = HEADER
        body = (
            "2026-11-23,B0TEST0001,组 A,活动,1000,10,5.00,50.00,1\n"
            "2026-11-23,B0TEST0001,组 B,活动,500,5,2.50,25.00,1\n"
            "2026-11-23,B0TEST0002,组 A,活动,800,8,4.00,40.00,0\n"
        )
        previous = HEADER + "2026-11-16,B0TEST0001,组 A,活动,900,9,4.50,45.00,1\n"
        with TemporaryDirectory() as directory:
            client = TestClient(create_app(DashboardStore(Path(directory) / "x.duckdb")))
            response = client.post("/api/preview", data={**DATES, "template": "amazon-ads-product-v1"}, files={
                "file_current": ("c.csv", (header + body).encode(), "text/csv"),
                "file_previous": ("p.csv", previous.encode(), "text/csv"),
            })
            self.assertEqual(response.status_code, 200, response.text)
            totals = response.json()["analysis"]["totals"]["current"]
            self.assertEqual(totals["spend_cents"], 1150, "5.00 + 2.50 + 4.00")
            self.assertEqual(totals["impressions"], 2300)
            self.assertEqual(totals["clicks"], 23)

    def test_marketplace_metadata_is_validated_when_supplied(self):
        header = HEADER.rstrip("\n") + ",Marketplace ID\n"
        previous = header + "2026-11-16,B0TEST0001,A,Campaign,900,9,4.50,45.00,1,US\n"
        with TemporaryDirectory() as directory:
            app = create_app(DashboardStore(Path(directory) / "marketplace.duckdb"))
            with TestClient(app) as client:
                for region, status in (("Amazon.com", 200), ("CA", 422)):
                    with self.subTest(region=region):
                        current = header + f"2026-11-23,B0TEST0001,A,Campaign,1000,10,5.00,50.00,1,{region}\n"
                        response = client.post("/api/preview", data={**DATES, "template": "amazon-ads-product-v1"}, files={
                            "file_current": ("c.csv", current.encode(), "text/csv"),
                            "file_previous": ("p.csv", previous.encode(), "text/csv"),
                        })
                        self.assertEqual(response.status_code, status, response.text)
                        if status == 422:
                            error, = response.json()["detail"]["errors"]
                            self.assertEqual((error["period"], error["row"], error["field"]), ("current", 2, "站点"))

    def test_duplicate_asin_day_is_still_rejected_without_a_rollup(self):
        """A template without a rollup column must keep rejecting duplicates."""

        header = "(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
        body = "B0TEST0001,甲,10,1,$1\nB0TEST0001,甲,10,1,$1\n"
        with TemporaryDirectory() as directory:
            client = TestClient(create_app(DashboardStore(Path(directory) / "y.duckdb")))
            response = client.post("/api/preview", data=DATES, files={
                "file_current": ("c.csv", (header + body).encode(), "text/csv"),
                "file_previous": ("p.csv", (header + "B0TEST0002,乙,10,1,$1\n").encode(), "text/csv"),
            })
            self.assertEqual(response.status_code, 422, response.text)

    def test_ads_dashboard_joins_with_sales_and_stock_by_asin_and_day(self):
        with TemporaryDirectory() as directory:
            client = TestClient(create_app(DashboardStore(Path(directory) / "z.duckdb")))
            def save(template, name):
                preview = client.post(f"/api/preview/demo?template={template}").json()
                return client.post("/api/dashboards", json={
                    "preview_id": preview["preview_id"], "name": name,
                }).json()
            ads = save("amazon-ads-product-v1", "广告商品")
            sales = save("amazon-us-daily-v1", "每日销售")
            stock = save("amazon-us-inventory-v1", "每日库存")
            for other in (sales, stock):
                with self.subTest(other=other["name"]):
                    created = client.post(f"/api/dashboards/{ads['id']}/links",
                                          json={"dashboard_id": other["id"]})
                    self.assertEqual(created.status_code, 201, created.text)
                    join = client.get(
                        f"/api/dashboards/{ads['id']}/joined/{other['id']}"
                    ).json()["join"]
                    self.assertEqual(join["left_label"]["key"], "spend_cents")
                    self.assertEqual(join["matched"], 21)
                    first = join["pairs"]["B0DEMO1001"][0]
                    self.assertEqual(first["day"], "2026-11-23")
                    self.assertEqual(first["site"], "US")
                    self.assertIsNotNone(first["left"])
                    self.assertIsNotNone(first["right"])

    def test_export_includes_the_ads_metrics(self):
        with TemporaryDirectory() as directory:
            client = TestClient(create_app(DashboardStore(Path(directory) / "e.duckdb")))
            preview = client.post("/api/preview/demo?template=amazon-ads-product-v1").json()
            board = client.post("/api/dashboards", json={
                "preview_id": preview["preview_id"], "name": "广告导出",
            }).json()
            response = client.post(f"/api/dashboards/{board['id']}/export", json={})
            rows = list(csv.DictReader(io.StringIO(
                response.content.decode("utf-8-sig"), newline="",
            )))
            self.assertEqual(len(rows), 3)
            self.assertIn("本期广告花费", rows[0])
            self.assertIn("本期ACOS", rows[0])
