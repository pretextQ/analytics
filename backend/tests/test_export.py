"""CSV export: row counts, units, empty cells and formula safety."""

import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient

from backend.export import FORMULA_PREFIXES, safe_text
from backend.main import create_app
from backend.storage import DashboardStore

HEADER = "(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
DATES = {
    "current_start": "2026-11-23", "current_end": "2026-11-29",
    "previous_start": "2026-11-16", "previous_end": "2026-11-22",
}


def read_csv(response) -> list[dict]:
    text = response.content.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text, newline="")))


class ExportTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "export.duckdb"
        self.client = TestClient(create_app(DashboardStore(self.database)))
        self.addCleanup(self.client.close)

    def save_demo(self, template: str, name: str) -> dict:
        preview = self.client.post(f"/api/preview/demo?template={template}").json()
        response = self.client.post("/api/dashboards", json={
            "preview_id": preview["preview_id"], "name": name,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_comparison_export_covers_every_row_and_matches_the_dashboard(self):
        board = self.save_demo("amazon-us-sales-traffic-v1", "导出对比")
        response = self.client.post(f"/api/dashboards/{board['id']}/export", json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("text/csv", response.headers["content-type"])
        rows = read_csv(response)
        self.assertEqual(len(rows), 8, "one row per entity across both periods")
        first = rows[0]
        self.assertEqual(first["子 ASIN编号"], "B0DEMO1003")
        # Amounts are plain decimals in the dashboard's own cents.
        self.assertEqual(first["本期销售额"], "1395.00")
        self.assertEqual(first["对照期销售额"], "1869.30")
        self.assertEqual(first["销售额变化"], "-474.30")
        self.assertEqual(first["本期单位会话销量比"], "6.21%")
        self.assertEqual(first["对照期文件"], "amazon-us-previous.csv")
        self.assertEqual(first["本期开始"], "2026-11-23")

    def test_export_follows_the_current_filter_not_just_the_page(self):
        board = self.save_demo("amazon-us-sales-traffic-v1", "筛选导出")
        endpoint = f"/api/dashboards/{board['id']}/export"
        declining = read_csv(self.client.post(endpoint, json={"presence": "decline", "limit": 1}))
        self.assertEqual(len(declining), 5, "export must ignore the page size")
        self.assertTrue(all(row["销售额变化"].startswith("-") for row in declining))
        searched = read_csv(self.client.post(endpoint, json={"search": "收纳"}))
        self.assertEqual([row["子 ASIN编号"] for row in searched], ["B0DEMO1002", "B0DEMO1008"])

    def test_empty_values_stay_empty_and_real_zeroes_stay_zero(self):
        board = self.save_demo("amazon-us-sales-traffic-v1", "空值与零")
        rows = {row["子 ASIN编号"]: row for row in read_csv(
            self.client.post(f"/api/dashboards/{board['id']}/export", json={}),
        )}
        # B0DEMO1006 has zero sessions, so its conversion has no value.
        self.assertEqual(rows["B0DEMO1006"]["本期单位会话销量比"], "")
        # It genuinely sold nothing, and that zero is a real observation.
        self.assertEqual(rows["B0DEMO1006"]["本期销售额"], "0.00")
        self.assertEqual(rows["B0DEMO1006"]["本期订购件数"], "0")

    def test_formula_like_titles_are_neutralised(self):
        header = HEADER.rstrip(chr(10)) + ",(Parent) ASIN" + chr(10)
        rows_body = [
            'B0TEST0001,=1+1,10,1,$1,P1',
            'B0TEST0002,@SUM(A1),10,1,$1,P2',
            'B0TEST0003,普通商品,10,1,$1,P3',
        ]
        current = header + chr(10).join(rows_body) + chr(10)
        previous = header + 'B0TEST0001,=1+1,10,1,$1,P1' + chr(10)
        preview = self.client.post("/api/preview", data=DATES, files={
            "file_current": ("c.csv", current.encode(), "text/csv"),
            "file_previous": ("p.csv", previous.encode(), "text/csv"),
        }).json()
        board = self.client.post("/api/dashboards", json={
            "preview_id": preview["preview_id"], "name": "公式",
        }).json()
        rows = {row["子 ASIN编号"]: row for row in read_csv(
            self.client.post(f"/api/dashboards/{board['id']}/export", json={}),
        )}
        self.assertEqual(rows["B0TEST0001"]["商品名称"], "'=1+1")
        self.assertEqual(rows["B0TEST0002"]["商品名称"], "'@SUM(A1)")
        self.assertEqual(rows["B0TEST0003"]["商品名称"], "普通商品")

    def test_joined_export_lists_every_matched_point(self):
        sales = self.save_demo("amazon-us-daily-v1", "每日销售")
        stock = self.save_demo("amazon-us-inventory-v1", "每日库存")
        response = self.client.get(f"/api/dashboards/{sales['id']}/joined/{stock['id']}/export")
        self.assertEqual(response.status_code, 200, response.text)
        rows = read_csv(response)
        self.assertEqual(len(rows), 21, "21 matched entity-day points")
        first = rows[0]
        self.assertEqual(first["实体"], "B0DEMO1001")
        self.assertEqual(first["站点"], "US")
        self.assertEqual(first["日期"], "2026-11-23")
        self.assertEqual(first["销售额"], "194.37")
        self.assertEqual(first["可售库存"], "820")
        self.assertEqual(first["左看板本期开始"], "2026-11-23")
        self.assertEqual(first["左看板本期结束"], "2026-11-29")
        self.assertEqual(first["左看板本期文件"], "amazon-daily-current.csv")
        self.assertEqual(first["右看板本期开始"], "2026-11-23")
        self.assertEqual(first["右看板本期结束"], "2026-11-29")
        self.assertEqual(first["右看板本期文件"], "amazon-inventory-current.csv")

    def test_average_order_rounds_half_a_cent_like_the_dashboard(self):
        header = "Date,SKU,Net Sales,Units,Orders\n"
        preview = self.client.post("/api/preview", data={**DATES, "template": "storefront-sku-daily-v1"}, files={
            "file_current": ("c.csv", header + "2026-11-23,SKU-1,2.01,2,2\n", "text/csv"),
            "file_previous": ("p.csv", header + "2026-11-16,SKU-1,2.00,2,2\n", "text/csv"),
        })
        self.assertEqual(preview.status_code, 200, preview.text)
        board = self.client.post("/api/dashboards", json={"preview_id": preview.json()["preview_id"]})
        self.assertEqual(board.status_code, 201, board.text)
        response = self.client.post(f"/api/dashboards/{board.json()['id']}/export", json={})
        self.assertEqual(response.status_code, 200, response.text)
        row = read_csv(response)[0]
        self.assertEqual((row["对照期客单价"], row["本期客单价"], row["客单价变化"]), ("1.00", "1.01", "0.01"))

    def test_export_rejects_missing_dashboards_and_bad_filters(self):
        board = self.save_demo("amazon-us-daily-v1", "错误")
        self.assertEqual(self.client.post("/api/dashboards/missing/export", json={}).status_code, 404)
        self.assertEqual(
            self.client.post(f"/api/dashboards/{board['id']}/export", json={"metric": "nope"}).status_code,
            422,
        )
        self.assertEqual(
            self.client.get(f"/api/dashboards/{board['id']}/joined/missing/export").status_code, 404,
        )

    def test_safe_text_covers_every_spreadsheet_prefix(self):
        for prefix in FORMULA_PREFIXES:
            with self.subTest(prefix=prefix):
                self.assertEqual(safe_text(prefix + "cmd"), "'" + prefix + "cmd")
        self.assertEqual(safe_text("普通商品"), "普通商品")
        self.assertEqual(safe_text(""), "")
