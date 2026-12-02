"""The report library: storing a period once and reusing it in comparisons."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import duckdb
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.storage import DashboardStore, _legacy_fingerprint


WEEKLY_TEMPLATE = "amazon-us-sales-traffic-v1"
STOREFRONT_TEMPLATE = "storefront-sku-daily-v1"
SAMPLES = Path(__file__).resolve().parents[2] / "samples"


class BatchTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "batches.duckdb"
        self.client = TestClient(create_app(DashboardStore(self.database)))
        self.addCleanup(self.client.close)

    def preview(self, template: str = WEEKLY_TEMPLATE) -> dict:
        return self.client.post(f"/api/preview/demo?template={template}").json()

    def store(self, preview: dict, period: str = "current") -> str:
        response = self.client.post("/api/batches", json={
            "preview_id": preview["preview_id"], "period": period,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def import_period(
        self, contents: bytes, start: str, end: str, *, template: str = WEEKLY_TEMPLATE, filename: str = "upload.csv",
    ) -> dict:
        response = self.client.post("/api/batches/import", data={
            "start": start, "end": end, "template": template,
        }, files={"file": (filename, contents, "text/csv")})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_single_period_upload_reuses_a_library_batch(self):
        previous = self.import_period(
            (SAMPLES / "amazon-us-previous.csv").read_bytes(), "2026-11-16", "2026-11-22",
        )
        contents = (SAMPLES / "amazon-us-current.csv").read_bytes()
        current = self.import_period(contents, "2026-11-23", "2026-11-29", filename="this-week.csv")
        duplicate = self.import_period(contents, "2026-11-23", "2026-11-29", filename="new-export.csv")
        self.assertEqual(duplicate["id"], current["id"])
        self.assertEqual(current["filename"], "this-week.csv")
        self.assertNotIn("period", current)
        self.assertFalse(current["is_demo"])
        self.assertEqual(self.client.get("/api/dashboards").json()["dashboards"], [])
        self.assertEqual(len(self.client.get("/api/batches").json()["batches"]), 2)

        response = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": current["id"], "previous_batch": previous["id"],
        })
        self.assertEqual(response.status_code, 201, response.text)
        totals = response.json()["analysis"]["totals"]
        self.assertEqual((totals["current"]["sales_cents"], totals["previous"]["sales_cents"]), (539916, 645109))

    def test_legacy_batch_fingerprint_reuses_only_identical_rows(self):
        header = "(Child) ASIN,Title,(Parent) ASIN,Sessions,Units Ordered,Ordered Product Sales\n"
        old_csv = (header + "B0TEST0001,One|TWO,THREE,10,1,15.00\n").encode()
        other_csv = (header + "B0TEST0001,One,TWO|THREE,10,1,15.00\n").encode()
        dates = ("2026-11-23", "2026-11-29")
        old = self.import_period(old_csv, *dates)
        storage = DashboardStore(self.database)
        old_period = storage.batch(old["id"])["period"]
        old_key = _legacy_fingerprint(old_period, WEEKLY_TEMPLATE, "US", "USD")
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("UPDATE batches SET fingerprint = ? WHERE id = ?", [old_key, old["id"]])

        matching = self.import_period(old_csv, *dates)
        self.assertEqual(matching["id"], old["id"])
        other = self.import_period(other_csv, *dates)
        self.assertNotEqual(other["id"], old["id"])
        other_period = storage.batch(other["id"])["period"]
        self.assertEqual(_legacy_fingerprint(other_period, WEEKLY_TEMPLATE, "US", "USD"), old_key)
        self.assertEqual((other_period.rows[0].title, other_period.rows[0].parent_asin), ("One", "TWO|THREE"))
        self.assertEqual(len(self.client.get("/api/batches").json()["batches"]), 2)

    def test_saved_storefront_reports_keep_distinct_sales_bases(self):
        def upload_basis(header: str, day: str) -> dict:
            source = f"SKU,Date,{header},Units,Orders\nSKU-1,{day},80,2,2\n".encode()
            return self.import_period(source, day, day, template=STOREFRONT_TEMPLATE)

        current = upload_basis("Net Sales", "2026-11-24")
        previous = upload_basis("Gross Sales", "2026-11-23")
        response = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": current["id"], "previous_batch": previous["id"],
        })
        self.assertEqual(response.status_code, 422, response.text)
        error, = response.json()["detail"]["errors"]
        self.assertIn("本期使用净销售额，对照期使用毛销售额", error["message"])

        trend = self.client.post("/api/batches/trend", json={"end_batch": current["id"]})
        self.assertEqual(trend.status_code, 422, trend.text)
        self.assertIn("净销售额和毛销售额", trend.json()["detail"]["message"])

        corrected_basis = upload_basis("Gross Sales", "2026-11-24")
        self.assertNotEqual(corrected_basis["id"], current["id"])
        matching = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": corrected_basis["id"], "previous_batch": previous["id"],
        })
        self.assertEqual(matching.status_code, 201, matching.text)

    def test_one_batch_can_back_two_dashboards(self):
        preview = self.preview()
        current = self.store(preview, "current")
        previous = self.store(preview, "previous")
        first = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": current, "previous_batch": previous, "name": "第一份",
        })
        self.assertEqual(first.status_code, 201, first.text)
        second = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": current, "previous_batch": previous, "name": "第二份",
        })
        self.assertEqual(second.status_code, 201, second.text)
        self.assertNotEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(
            first.json()["analysis"]["totals"], second.json()["analysis"]["totals"],
            "both dashboards must compute the same numbers from the same batches",
        )
        self.assertEqual(first.json()["analysis"]["totals"]["current"]["sales_cents"], 539916)

    def test_reimporting_the_same_period_reuses_the_batch(self):
        preview = self.preview()
        first = self.store(preview, "current")
        second = self.store(self.preview(), "current")
        self.assertEqual(first, second, "identical content must not accumulate duplicates")
        self.assertEqual(len(self.client.get("/api/batches").json()["batches"]), 1)

    def test_batch_list_reports_period_template_and_rows(self):
        preview = self.preview()
        self.store(preview, "current")
        self.store(preview, "previous")
        batches = self.client.get("/api/batches").json()["batches"]
        self.assertEqual(len(batches), 2)
        newest = batches[0]
        self.assertEqual((newest["start"], newest["end"]), ("2026-11-23", "2026-11-29"))
        self.assertEqual(newest["row_count"], 7)
        self.assertEqual(newest["template_name"], "亚马逊美国站商品周报")
        self.assertEqual(newest["filename"], "amazon-us-current.csv")
        self.assertNotIn("period", self.client.get(f"/api/batches/{newest['id']}").json())

    def test_incompatible_batches_are_refused_with_a_reason(self):
        weekly = self.preview()
        current = self.store(weekly, "current")
        previous = self.store(weekly, "previous")
        inventory = self.preview("amazon-us-inventory-v1")
        stock = self.store(inventory, "current")

        mixed = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": stock, "previous_batch": previous,
        })
        self.assertEqual(mixed.status_code, 422, mixed.text)
        self.assertIn("报表模板不一致", mixed.json()["detail"]["message"])

        overlap = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": current, "previous_batch": current,
        })
        self.assertEqual(overlap.status_code, 422, overlap.text)
        self.assertIn("日期重叠", overlap.json()["detail"]["message"])

        self.assertEqual(self.client.post("/api/dashboards/from-batches", json={
            "current_batch": current, "previous_batch": "missing",
        }).status_code, 404)

    def test_batch_warnings_match_a_direct_import(self):
        preview = self.preview()
        current = self.store(preview, "current")
        previous = self.store(preview, "previous")
        board = self.client.post("/api/dashboards/from-batches", json={
            "current_batch": current, "previous_batch": previous,
        }).json()
        self.assertEqual(board["warnings"], preview["warnings"],
                         "a reused batch must carry the same entity warnings")

    def test_stored_batch_survives_a_restart(self):
        preview = self.preview()
        current = self.store(preview, "current")
        previous = self.store(preview, "previous")
        with TestClient(create_app(DashboardStore(self.database))) as restarted:
            batches = restarted.get("/api/batches").json()["batches"]
            self.assertEqual({batch["id"] for batch in batches}, {current, previous})
            board = restarted.post("/api/dashboards/from-batches", json={
                "current_batch": current, "previous_batch": previous,
            })
            self.assertEqual(board.status_code, 201, board.text)

    def test_saved_batch_rejects_expired_previews(self):
        response = self.client.post("/api/batches", json={
            "preview_id": "0" * 32, "period": "current",
        })
        self.assertEqual(response.status_code, 404, response.text)
