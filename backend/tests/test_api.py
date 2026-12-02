import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.storage import DashboardStore

HEADERS = "(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
CURRENT = HEADERS + 'B0TEST0001,"标题, 甲",0,2,"$1,234.50"\nB0TEST0003,新增,25,3,USD 20.10\n'
PREVIOUS = HEADERS + "B0TEST0001,旧标题,10,1,33.10 USD\nB0TEST0002,退出,25,4,$20\n"
DATES = {
    "current_start": "2026-11-23", "current_end": "2026-11-29",
    "previous_start": "2026-11-16", "previous_end": "2026-11-22",
}


class ReportApiTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.data_dir = Path(self.directory.name) / "persistent"
        self.database = self.data_dir / "lanshu.duckdb"
        self.client = TestClient(create_app(DashboardStore(self.database)))
        self.addCleanup(self.client.close)

    def preview(self, current=CURRENT, previous=PREVIOUS, **metadata):
        return self.client.post(
            "/api/preview", data={**DATES, **metadata},
            files={
                "file_current": ("本期.csv", current.encode("utf-8-sig"), "text/csv"),
                "file_previous": ("上期.csv", previous.encode("utf-8"), "text/csv"),
            },
        )

    def test_preview_does_not_persist_then_save_reopen_and_update(self):
        response = self.preview()
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertEqual(preview["fields"]["current"][0]["header"], "(Child) ASIN")
        self.assertFalse(preview["is_demo"])
        self.assertEqual(preview["analysis"]["totals"]["current"]["sales_cents"], 125460)
        self.assertAlmostEqual(preview["analysis"]["totals"]["current"]["conversion"], 5 / 25)
        self.assertEqual(self.client.get("/api/dashboards").json(), {"dashboards": []})
        self.assertFalse(self.data_dir.exists())

        payload = {"preview_id": preview["preview_id"], "config": {"explore_chart": "pie"}}
        saved_response = self.client.post("/api/dashboards", json=payload)
        self.assertEqual(saved_response.status_code, 201, saved_response.text)
        saved = saved_response.json()
        self.assertEqual(saved["analysis"], preview["analysis"])
        self.assertTrue(saved["created_at"].endswith("+00:00"))
        self.assertEqual(saved["periods"]["current"]["filename"], "本期.csv")
        self.assertEqual(saved["config"]["explore_chart"], "pie")
        self.assertTrue(self.database.is_file())

        endpoint = f"/api/dashboards/{saved['id']}"
        with patch.dict("os.environ", {"LANSHU_DATA_DIR": str(self.data_dir)}):
            with TestClient(create_app()) as restarted:
                self.assertEqual(restarted.get("/api/dashboards").json()["dashboards"][0]["id"], saved["id"])
                self.assertEqual(restarted.get(endpoint).json(), saved)
                self.assertEqual(restarted.post("/api/dashboards", json=payload).json(), saved)
                updated = restarted.patch(f"{endpoint}/config", json={"explore_metric": "units"})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["config"]["explore_metric"], "units")
        self.assertEqual(updated.json()["config"]["explore_chart"], "pie")
        self.assertEqual(updated.json()["config"]["metric_definitions"], saved["config"]["metric_definitions"])
        with TestClient(create_app(DashboardStore(self.database))) as restarted_again:
            self.assertEqual(restarted_again.get(endpoint).json(), updated.json())

    def test_legacy_report_rows_database_is_migrated_in_place(self):
        """A database written before the long-table change must keep working."""

        import duckdb

        legacy = self.data_dir / "lanshu.duckdb"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(legacy)) as connection:
            connection.execute("""
                CREATE TABLE dashboards (
                    id VARCHAR PRIMARY KEY, name VARCHAR NOT NULL, template VARCHAR NOT NULL,
                    site VARCHAR NOT NULL, currency VARCHAR NOT NULL, is_demo BOOLEAN NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    current_start DATE NOT NULL, current_end DATE NOT NULL,
                    current_filename VARCHAR NOT NULL, current_row_count INTEGER NOT NULL,
                    previous_start DATE NOT NULL, previous_end DATE NOT NULL,
                    previous_filename VARCHAR NOT NULL, previous_row_count INTEGER NOT NULL,
                    fields JSON NOT NULL, warnings JSON NOT NULL, config JSON NOT NULL
                );
                CREATE TABLE report_rows (
                    dashboard_id VARCHAR NOT NULL,
                    period VARCHAR NOT NULL CHECK (period IN ('current', 'previous')),
                    asin VARCHAR NOT NULL, title VARCHAR NOT NULL, parent_asin VARCHAR NOT NULL,
                    sales_cents BIGINT NOT NULL, units BIGINT NOT NULL, sessions BIGINT NOT NULL,
                    PRIMARY KEY (dashboard_id, period, asin)
                );
                INSERT INTO dashboards (id, name, template, site, currency, is_demo,
                    current_start, current_end, current_filename, current_row_count,
                    previous_start, previous_end, previous_filename, previous_row_count,
                    fields, warnings, config)
                VALUES ('legacyone', '旧看板', 'amazon-us-sales-traffic-v1', 'US', 'USD', false,
                    DATE '2026-11-23', DATE '2026-11-29', 'c.csv', 1,
                    DATE '2026-11-16', DATE '2026-11-22', 'p.csv', 1,
                    '{"current": [], "previous": []}', '[]',
                    '{"explore_metric": "units", "explore_chart": "pie", "rules_version": "amazon-us-v1"}');
                INSERT INTO report_rows VALUES ('legacyone', 'current', 'B0LEGACY01', '旧商品', 'B0PARENT01', 5000, 4, 50);
                INSERT INTO report_rows VALUES ('legacyone', 'previous', 'B0LEGACY01', '旧商品', 'B0PARENT01', 8000, 8, 100);
            """)

        client = TestClient(create_app(DashboardStore(legacy)))
        self.addCleanup(client.close)
        dashboard = client.get("/api/dashboards/legacyone")
        self.assertEqual(dashboard.status_code, 200, dashboard.text)
        body = dashboard.json()
        self.assertEqual(body["name"], "旧看板")
        self.assertEqual(body["config"]["explore_chart"], "pie")
        self.assertEqual(body["config"]["explore_metric"], "units")
        self.assertIn("metric_definitions", body["config"])
        self.assertEqual(body["analysis"]["totals"]["current"]["sales_cents"], 5000)
        self.assertEqual(body["analysis"]["totals"]["previous"]["sales_cents"], 8000)
        self.assertAlmostEqual(body["analysis"]["totals"]["current"]["conversion"], 4 / 50)
        self.assertEqual(body["analysis"]["summary"]["entities"], 1)

        with duckdb.connect(str(legacy)) as connection:
            tables = {item[0] for item in connection.execute(
                "SELECT table_name FROM information_schema.tables"
            ).fetchall()}
            self.assertNotIn("report_rows", tables)
            self.assertEqual(
                connection.execute("SELECT count(*) FROM report_metrics").fetchone()[0], 6
            )

        preview = client.post(
            "/api/preview", data=DATES,
            files={
                "file_current": ("本期.csv", CURRENT.encode("utf-8-sig"), "text/csv"),
                "file_previous": ("上期.csv", PREVIOUS.encode("utf-8"), "text/csv"),
            },
        ).json()
        saved = client.post("/api/dashboards", json={
            "preview_id": preview["preview_id"], "name": "新看板",
        })
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(len(client.get("/api/dashboards").json()["dashboards"]), 2)

    def test_interrupted_daily_schema_migration_recovers_both_tables(self):
        import duckdb

        saved = self.save_demo("amazon-us-sales-traffic-v1", "迁移恢复")
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("""
                CREATE TABLE report_entities_preday AS
                    SELECT dashboard_id, period, entity, title, parent FROM report_entities;
                CREATE TABLE report_metrics_preday AS
                    SELECT dashboard_id, period, entity, metric, value FROM report_metrics;
                DROP TABLE report_entities;
                DELETE FROM report_metrics WHERE metric != 'units';
            """)

        endpoint = f"/api/dashboards/{saved['id']}"
        response = self.client.get(endpoint)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), saved)
        self.assertEqual(self.client.get(endpoint).json(), saved)

        with duckdb.connect(str(self.database)) as connection:
            for table in ("report_entities_preday", "report_metrics_preday"):
                self.assertFalse(DashboardStore._has_table(connection, table))

    def test_saved_dashboard_accepts_custom_and_updated_names(self):
        preview = self.preview().json()
        saved = self.client.post("/api/dashboards", json={
            "preview_id": preview["preview_id"], "name": "  自定名称  ",
        })
        self.assertEqual(saved.status_code, 201, saved.text)
        dashboard = saved.json()
        self.assertEqual(dashboard["name"], "自定名称")
        self.assertEqual(dashboard["periods"], preview["periods"])
        endpoint = f"/api/dashboards/{dashboard['id']}"

        renamed = self.client.patch(endpoint, json={"name": "  二期名称  "})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(renamed.json()["name"], "二期名称")
        self.assertEqual(renamed.json()["config"], dashboard["config"])

        configured = self.client.patch(f"{endpoint}/config", json={"explore_metric": "units"})
        self.assertEqual(configured.json()["name"], "二期名称")
        self.assertEqual(configured.json()["config"]["explore_metric"], "units")

        for payload in ({"name": ""}, {"name": "x" * 81}):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.patch(endpoint, json=payload).status_code, 422)
        unknown_metric = self.client.patch(f"{endpoint}/config", json={"explore_metric": "not_a_metric"})
        self.assertEqual(unknown_metric.status_code, 422, unknown_metric.text)
        self.assertEqual(self.client.get(endpoint).json()["config"]["explore_metric"], "units")
        self.assertEqual(self.client.patch("/api/dashboards/missing", json={"name": "名称"}).status_code, 404)

    def test_duplicate_asins_bad_amount_and_missing_headers_report_periods(self):
        current = HEADERS + "B0TEST0001,A,0,1,$1\nb0test0001,B,10,2,EUR 2.1\n"
        previous = "(Child) ASIN,Title,Units Ordered,Ordered Product Sales\nB0TEST0002,B,1,2.10\n"
        response = self.preview(current, previous)
        self.assertEqual(response.status_code, 422, response.text)
        errors = response.json()["detail"]["errors"]
        self.assertTrue(any(error["period"] == "current" and error["row"] == 3 and "重复" in error["message"] for error in errors))
        self.assertTrue(any(error["field"] == "订购商品销售额" and "USD" in error["message"] for error in errors))
        self.assertTrue(any(error["period"] == "previous" and "缺少必需列" in error["message"] for error in errors))
        self.assertFalse(self.database.exists())

    def test_inconsistent_periods_and_marketplace(self):
        for metadata in (
            {"previous_end": "2026-11-24"},
            {"previous_start": "2026-11-15"},
            {"previous_start": "2026-02-30"},
            {"site": "GB"},
            {"currency": "GBP"},
            {"template": "does-not-exist"},
        ):
            with self.subTest(metadata=metadata):
                result = self.preview(**metadata)
                self.assertEqual(result.status_code, 422, result.text)
                self.assertTrue(result.json()["detail"]["errors"])

    def test_csv_marketplace_is_checked_for_each_product_template(self):
        for template, columns, current_values, previous_values in (
            ("amazon-us-sales-traffic-v1", "Sessions - Total,Units Ordered,Ordered Product Sales",
             "2,1,3.50", "2,1,3.50"),
            ("amazon-us-daily-v1", "Date,Sessions - Total,Units Ordered,Ordered Product Sales",
             "2026-11-23,2,1,3.50", "2026-11-16,2,1,3.50"),
            ("amazon-us-inventory-v1", "Date,Available,Inbound",
             "2026-11-23,2,1", "2026-11-16,3,1"),
        ):
            with self.subTest(template=template):
                header = f"(Child) ASIN,Marketplace,{columns}\n"
                previous = header + f"B0TEST0001,US,{previous_values}\n"
                allowed = self.preview(header + f"B0TEST0001,Amazon.com,{current_values}\n",
                                       previous, template=template)
                self.assertEqual(allowed.status_code, 200, allowed.text)
                rejected = self.preview(header + f"B0TEST0001,GB,{current_values}\n",
                                        previous, template=template)
                self.assertEqual(rejected.status_code, 422, rejected.text)
                error = rejected.json()["detail"]["errors"][0]
                self.assertEqual((error["period"], error["row"], error["field"]), ("current", 2, "站点"))

    def test_currency_metadata_and_malformed_row(self):
        current = HEADERS.rstrip("\n") + ",Currency\nB0TEST0001,A,0,1,$1,EUR\n"
        previous = HEADERS + "B0TEST0002,B,1,2,$1,234.56\n"
        result = self.preview(current, previous)
        self.assertEqual(result.status_code, 422, result.text)
        errors = result.json()["detail"]["errors"]
        self.assertTrue(any(error.get("field") == "币种" for error in errors))
        self.assertTrue(any("双引号" in error["message"] for error in errors))

    def test_ads_template_runs_without_template_specific_code(self):
        response = self.client.post("/api/preview/demo?template=amazon-ads-campaign-v1")
        self.assertEqual(response.status_code, 200, response.text)
        ads = response.json()
        self.assertEqual(ads["template_key"], "amazon-ads-campaign-v1")
        self.assertEqual(ads["name"], "亚马逊美国站广告活动周报")
        self.assertEqual(ads["site"], "US")
        totals = ads["analysis"]["totals"]["current"]
        self.assertEqual(totals["spend_cents"], 62145)
        self.assertEqual(totals["sales_cents"], 381180)
        self.assertEqual(totals["clicks"], 2040)
        self.assertAlmostEqual(totals["acos"], 62145 / 381180)
        self.assertAlmostEqual(totals["ctr"], 2040 / 63300)
        self.assertEqual(ads["analysis"]["primary_metric"], "sales_cents")
        self.assertEqual(
            [metric["key"] for metric in ads["metrics"]],
            ["spend_cents", "sales_cents", "clicks", "impressions", "units", "acos", "ctr", "cvr"],
        )
        self.assertTrue(ads["metrics"][-1]["ratio"])
        self.assertEqual(ads["config"]["explore_metric"], "spend_cents")
        campaign = ads["analysis"]["summary"]["change_top"][0]["entity"]
        self.assertTrue(campaign.startswith("SP") or campaign.startswith("SB") or campaign.startswith("SD"))

        saved = self.client.post("/api/dashboards", json={
            "preview_id": ads["preview_id"], "name": "广告周报",
            "config": {"explore_metric": "clicks", "explore_chart": "bar"},
        })
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["config"]["explore_metric"], "clicks")
        self.assertEqual(saved.json()["metrics"][2]["key"], "clicks")

        endpoint = f"/api/dashboards/{saved.json()['id']}"
        bad = self.client.patch(f"{endpoint}/config", json={"explore_metric": "sessions"})
        self.assertEqual(bad.status_code, 422, bad.text)
        ok = self.client.patch(f"{endpoint}/config", json={"explore_metric": "impressions"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["config"]["explore_metric"], "impressions")

    def test_ad_decline_explains_click_cost_using_the_calculated_metrics(self):
        header = "Campaign Name,Spend,Sales,Clicks,Impressions,Units\n"
        current = header + "Brand,5,90,5,50,1\n"
        previous = header + "Brand,20,100,10,100,1\n"
        response = self.preview(current, previous, template="amazon-ads-campaign-v1")
        self.assertEqual(response.status_code, 200, response.text)
        observations = response.json()["analysis"]["summary"]["declines"][0]["observations"]
        self.assertIn("广告花费 ÷ 点击量 的比值较上期下滑至少 10%。", observations)
        self.assertFalse(any("广告销售额 ÷ 点击量" in item for item in observations))

    def test_daily_template_exposes_a_time_series(self):
        response = self.client.post("/api/preview/demo?template=amazon-us-daily-v1")
        self.assertEqual(response.status_code, 200, response.text)
        daily = response.json()
        self.assertEqual(daily["template_key"], "amazon-us-daily-v1")
        self.assertEqual(daily["periods"]["current"]["grain"], "daily")
        self.assertEqual(daily["periods"]["current"]["days"], 7)
        self.assertGreater(daily["periods"]["current"]["row_count"], 7)

        series = daily["analysis"]["timeseries"]
        self.assertTrue(series["available"])
        self.assertEqual(len(series["days"]), 7)
        self.assertEqual(series["days"][0], "2026-11-23")
        self.assertEqual(series["days"][-1], "2026-11-29")
        sales = series["series"]["sales_cents"]
        self.assertEqual(len(sales), 7)
        self.assertEqual(sum(sales), daily["analysis"]["totals"]["current"]["sales_cents"])
        self.assertTrue(all(isinstance(value, (int, float)) for value in sales))
        conversion = series["series"]["conversion"]
        self.assertEqual(len(conversion), 7)
        self.assertTrue(all(value is None or isinstance(value, float) for value in conversion))

        saved = self.client.post("/api/dashboards", json={
            "preview_id": daily["preview_id"], "name": "每日明细",
        })
        self.assertEqual(saved.status_code, 201, saved.text)
        restored = self.client.get(f"/api/dashboards/{saved.json()['id']}").json()
        self.assertEqual(restored["analysis"]["timeseries"], series)
        self.assertTrue(restored["periods"]["current"]["grain"] == "daily")

    def test_period_template_reports_no_time_series(self):
        us = self.client.post("/api/preview/demo").json()
        self.assertFalse(us["analysis"]["timeseries"]["available"])
        self.assertEqual(us["periods"]["current"]["grain"], "period")

    def test_daily_rows_must_fall_inside_the_selected_period(self):
        header = "Date,(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
        current = header + "2026-12-05,B0TEST0001,A,10,1,$1\n"
        previous = header + "2026-11-16,B0TEST0002,B,10,1,$1\n"
        response = self.client.post(
            "/api/preview",
            data={**DATES, "template": "amazon-us-daily-v1"},
            files={
                "file_current": ("本期.csv", current.encode(), "text/csv"),
                "file_previous": ("上期.csv", previous.encode(), "text/csv"),
            },
        )
        self.assertEqual(response.status_code, 422, response.text)
        errors = response.json()["detail"]["errors"]
        self.assertTrue(any("不在所选周期内" in error["message"] for error in errors))

    def test_duplicate_daily_row_is_rejected(self):
        header = "Date,(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
        current = header + "2026-11-24,B0TEST0001,A,10,1,$1\n2026-11-24,b0test0001,A,5,1,$1\n"
        previous = header + "2026-11-16,B0TEST0002,B,10,1,$1\n"
        response = self.client.post(
            "/api/preview",
            data={**DATES, "template": "amazon-us-daily-v1"},
            files={
                "file_current": ("本期.csv", current.encode(), "text/csv"),
                "file_previous": ("上期.csv", previous.encode(), "text/csv"),
            },
        )
        self.assertEqual(response.status_code, 422, response.text)
        errors = response.json()["detail"]["errors"]
        self.assertTrue(any("重复" in error["message"] for error in errors))

    def save_demo(self, template: str, name: str) -> dict:
        preview = self.client.post(f"/api/preview/demo?template={template}").json()
        response = self.client.post("/api/dashboards", json={
            "preview_id": preview["preview_id"], "name": name,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_daily_sales_and_inventory_can_be_joined_by_day(self):
        sales = self.save_demo("amazon-us-daily-v1", "每日销售")
        stock = self.save_demo("amazon-us-inventory-v1", "每日库存")

        created = self.client.post(f"/api/dashboards/{sales['id']}/links", json={"dashboard_id": stock["id"]})
        self.assertEqual(created.status_code, 201, created.text)
        link = created.json()
        self.assertEqual({link["left_id"], link["right_id"]}, {sales["id"], stock["id"]})

        again = self.client.post(f"/api/dashboards/{sales['id']}/links", json={"dashboard_id": stock["id"]})
        self.assertEqual(again.status_code, 201, again.text)
        self.assertEqual(again.json()["id"], link["id"], "linking twice should be idempotent")

        joined = self.client.get(f"/api/dashboards/{sales['id']}/joined/{stock['id']}")
        self.assertEqual(joined.status_code, 200, joined.text)
        payload = joined.json()
        self.assertEqual(payload["left"]["id"], sales["id"])
        self.assertEqual(payload["right"]["id"], stock["id"])
        data = payload["join"]
        self.assertEqual(data["entities"], ["B0DEMO1001", "B0DEMO1002", "B0DEMO1003"])
        self.assertEqual(len(data["days"]), 7)
        self.assertEqual(data["matched"], 21)
        self.assertEqual(data["left_only"], 0)
        self.assertEqual(data["right_only"], 0)
        self.assertEqual(data["left_metric"], "sales_cents")
        self.assertEqual(data["right_metric"], "available")
        self.assertEqual(data["left_label"]["label"], "销售额")
        self.assertEqual(data["right_label"]["label"], "可售库存")
        first = data["pairs"]["B0DEMO1001"][0]
        self.assertEqual(first["day"], "2026-11-23")
        self.assertEqual(first["left"], 19437)
        self.assertEqual(first["right"], 820)

        listed = self.client.get(f"/api/dashboards/{stock['id']}/links").json()["links"]
        self.assertEqual([item["dashboard_id"] for item in listed], [sales["id"]])
        self.assertEqual(listed[0]["template"], "amazon-us-daily-v1")

        removed = self.client.delete(f"/api/links/{link['id']}")
        self.assertEqual(removed.status_code, 204)
        self.assertEqual(self.client.get(f"/api/dashboards/{stock['id']}/links").json()["links"], [])
        self.assertEqual(self.client.delete(f"/api/links/{link['id']}").status_code, 404)

    def test_link_rejects_a_site_mismatch(self):
        """A join keyed by (site, entity, day) cannot span two marketplaces."""

        import json
        import duckdb

        sales = self.save_demo("amazon-us-daily-v1", "每日销售")
        stock = self.save_demo("amazon-us-inventory-v1", "每日库存")
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("UPDATE dashboards SET site = 'CA' WHERE id = ?", [stock["id"]])
        response = self.client.post(f"/api/dashboards/{sales['id']}/links", json={"dashboard_id": stock["id"]})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("站点不一致", response.json()["detail"]["message"])
        joined = self.client.get(f"/api/dashboards/{sales['id']}/joined/{stock['id']}")
        self.assertEqual(joined.status_code, 422, joined.text)

    def test_joined_points_expose_their_site(self):
        sales = self.save_demo("amazon-us-daily-v1", "每日销售")
        stock = self.save_demo("amazon-us-inventory-v1", "每日库存")
        self.client.post(f"/api/dashboards/{sales['id']}/links", json={"dashboard_id": stock["id"]})
        join = self.client.get(f"/api/dashboards/{sales['id']}/joined/{stock['id']}").json()["join"]
        self.assertEqual((join["left_site"], join["right_site"]), ("US", "US"))
        self.assertFalse(join["site_mismatch"])
        self.assertTrue(all(point["site"] == "US" for point in join["pairs"]["B0DEMO1001"]))

    def test_joined_view_rejects_period_granularity(self):
        daily = self.save_demo("amazon-us-daily-v1", "每日销售")
        weekly = self.save_demo("amazon-us-sales-traffic-v1", "周报")
        response = self.client.get(f"/api/dashboards/{daily['id']}/joined/{weekly['id']}")
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("按日明细", response.json()["detail"]["message"])

    def test_link_rejects_period_granularity_before_saving(self):
        daily = self.save_demo("amazon-us-daily-v1", "每日销售")
        weekly = self.save_demo("amazon-us-sales-traffic-v1", "周报")
        summaries = self.client.get("/api/dashboards").json()["dashboards"]
        self.assertEqual({board["id"]: board["linkable"] for board in summaries}, {
            daily["id"]: True, weekly["id"]: False,
        })
        for left, right, invalid_side in ((daily, weekly, "右侧"), (weekly, daily, "左侧")):
            with self.subTest(invalid_side=invalid_side):
                path = f"/api/dashboards/{left['id']}/links"
                result = self.client.post(path, json={"dashboard_id": right["id"]})
                self.assertEqual(result.status_code, 422, result.text)
                self.assertIn(f"{invalid_side}看板不是按日明细", result.json()["detail"]["message"])
                self.assertEqual(self.client.get(path).json()["links"], [])

    def test_link_rejects_self_and_missing_dashboards(self):
        daily = self.save_demo("amazon-us-daily-v1", "每日销售")
        self.assertEqual(
            self.client.post(f"/api/dashboards/{daily['id']}/links", json={"dashboard_id": daily["id"]}).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(f"/api/dashboards/{daily['id']}/links", json={"dashboard_id": "missing"}).status_code,
            404,
        )
        self.assertEqual(self.client.get("/api/dashboards/missing/links").status_code, 404)

    def test_templates_are_grouped_by_category(self):
        """Every template states its category, so the picker can group them.

        A single deployment can hold reports from unrelated sources; without a
        category they would all compete in one flat list.
        """

        templates = self.client.get("/api/templates").json()["templates"]
        self.assertTrue(templates)
        for item in templates:
            self.assertTrue(item["category"], item["key"])
            self.assertTrue(item["description"], item["key"])
        categories = {item["category"] for item in templates}
        self.assertGreaterEqual(len(categories), 2, "expected more than one report source")
        amazon = [item for item in templates if item["category"] == "亚马逊美国站"]
        self.assertEqual(len(amazon), 5)

    def test_non_amazon_template_parses_and_keeps_its_own_rules(self):
        """A template from another source must not inherit the Amazon rules."""

        preview = self.client.post("/api/preview/demo?template=storefront-sku-daily-v1")
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertEqual(body["template_key"], "storefront-sku-daily-v1")
        self.assertEqual(body["template_name"], "独立站 SKU 销售日报")
        self.assertEqual(body["entity"]["label"], "SKU")
        self.assertEqual(body["config"]["rules_version"], "storefront-v1")
        self.assertEqual(body["entity"]["label"], "SKU")
        # No conversion ratio is declared, so the decline narrative stays off
        # instead of inventing one from unrelated metrics.
        self.assertTrue(body["analysis"]["summary"]["declines"])
        self.assertEqual(body["analysis"]["summary"]["declines"][0]["observations"], [])
        saved = self.client.post(
            "/api/dashboards",
            json={"preview_id": body["preview_id"], "name": "独立站一周"},
        )
        self.assertEqual(saved.status_code, 201, saved.text)
        stored = self.client.get(f"/api/dashboards/{saved.json()['id']}").json()
        self.assertEqual(stored["config"]["rules_version"], "storefront-v1")
        self.assertEqual(stored["site"], "US")

    def test_derived_average_is_money_not_a_percentage(self):
        """A derived metric may be an average, not only a share.

        Average order value used to inherit the ratio rendering, which printed
        it as 253595.89%. A mean keeps the numerator's unit and is compared as
        a relative change instead of percentage points.
        """

        preview = self.client.post("/api/preview/demo?template=storefront-sku-daily-v1")
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        kinds = {item["key"]: (item["kind"], item["ratio"]) for item in body["metrics"]}
        self.assertEqual(kinds["average_order"], ("money", False))
        self.assertIn("average_order", body["config"]["explore_metrics"])

        totals = body["analysis"]["totals"]
        # 33322.50 over 1143 orders is 29.1535..., kept to two decimals.
        self.assertEqual(totals["current"]["average_order"], 2915.35)
        change = totals["changes"]["average_order"]
        self.assertAlmostEqual(change["absolute"], -77.08, places=2)
        self.assertIsNotNone(change["relative"])

        # The same metric stays a share elsewhere: Amazon conversion is a ratio.
        amazon = self.client.post("/api/preview/demo").json()
        conversions = {item["key"]: item for item in amazon["metrics"]}
        self.assertEqual((conversions["conversion"]["kind"], conversions["conversion"]["ratio"]),
                         ("ratio", True))

    def test_average_explore_persists_without_an_additive_composition(self):
        board = self.save_demo("storefront-sku-daily-v1", "客单价探索")
        endpoint = f"/api/dashboards/{board['id']}"
        updated = self.client.patch(endpoint + "/config", json={
            "explore_metric": "average_order", "explore_chart": "pie",
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        config = updated.json()["config"]
        self.assertEqual(config["explore_metric"], "average_order")
        self.assertEqual(config["explore_chart"], "bar")
        self.assertNotIn("average_order", config["composition_metrics"])
        with TestClient(create_app(DashboardStore(self.database))) as restarted:
            self.assertEqual(restarted.get(endpoint).json()["config"], config)
            summary = restarted.post(endpoint + "/summary", json={"metric": "average_order"})
            self.assertEqual(summary.status_code, 200, summary.text)
            self.assertEqual(summary.json()["composition"], {"top": [], "other": 0, "total": None})
            self.assertTrue(summary.json()["change_top"])

    def test_saved_dashboard_warns_about_an_old_sales_basis_mismatch(self):
        import duckdb

        board = self.save_demo("storefront-sku-daily-v1", "旧口径看板")
        fields = board["fields"]
        for period, header in (("current", "Gross Sales"), ("previous", "Net Sales")):
            next(field for field in fields[period] if field["key"] == "sales_cents")["header"] = header
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("UPDATE dashboards SET fields = ? WHERE id = ?", [json.dumps(fields), board["id"]])
        reopened = self.client.get(f"/api/dashboards/{board['id']}")
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.assertTrue(any("毛销售额" in warning and "净销售额" in warning for warning in reopened.json()["warnings"]))

    def test_summary_can_compare_a_share_when_some_values_are_missing(self):
        board = self.save_demo("amazon-us-sales-traffic-v1", "转化率探索")
        summary = self.client.post(f"/api/dashboards/{board['id']}/summary", json={"metric": "conversion"})
        self.assertEqual(summary.status_code, 200, summary.text)
        body = summary.json()
        self.assertIsNone(body["composition"]["total"])
        self.assertGreater(body["decline_count"], 0)
        self.assertTrue(all(item["changes"]["conversion"]["absolute"] < 0 for item in body["declines"]))

    def test_entity_lookup_is_exact_even_with_many_similar_skus(self):
        header = "Date,SKU,Title,Net Sales,Units,Orders\n"
        current = header + "2026-11-23,SKU-1,Exact title,1,1,1\n" + "".join(
            f"2026-11-23,SKU-1-{i},Similar title,90,3,2\n" for i in range(201)
        )
        previous = header + "2026-11-16,SKU-1,Old title,2,1,1\n"
        preview = self.preview(current, previous, template="storefront-sku-daily-v1")
        self.assertEqual(preview.status_code, 200, preview.text)
        saved = self.client.post("/api/dashboards", json={"preview_id": preview.json()["preview_id"]})
        self.assertEqual(saved.status_code, 201, saved.text)
        endpoint = f"/api/dashboards/{saved.json()['id']}"
        page = self.client.post(endpoint + "/entities", json={"search": "SKU-1", "limit": 200})
        self.assertEqual(page.status_code, 200, page.text)
        self.assertNotIn("SKU-1", {item["entity"] for item in page.json()["items"]})
        found = self.client.get(endpoint + "/entity", params={"entity": "SKU-1"})
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.json()["title"], "Exact title")
        self.assertEqual(found.json()["previous"]["sales_cents"], 200)
        self.assertEqual(self.client.get(endpoint + "/entity", params={"entity": "SKU-"}).status_code, 404)

    def test_link_refuses_different_entity_identifiers(self):
        amazon = self.save_demo("amazon-us-daily-v1", "ASIN 报表")
        storefront = self.save_demo("storefront-sku-daily-v1", "SKU 报表")
        self.assertEqual(amazon["entity_key"], "asin")
        self.assertEqual(storefront["entity_key"], "sku")
        endpoint = f"/api/dashboards/{amazon['id']}"
        link = self.client.post(endpoint + "/links", json={"dashboard_id": storefront["id"]})
        self.assertEqual(link.status_code, 422, link.text)
        self.assertIn("不同的实体编号", link.json()["detail"]["message"])
        joined = endpoint + f"/joined/{storefront['id']}"
        self.assertEqual(self.client.get(joined).status_code, 422)
        self.assertEqual(self.client.get(joined + "/export").status_code, 422)

    def test_daily_title_uses_latest_nonempty_value_before_and_after_save(self):
        header = "Date,(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
        current = header + (
            "2026-11-29,B0TEST0001,,5,2,3.00\n"
            "2026-11-28,B0TEST0001,Latest title,4,1,2.00\n"
            "2026-11-23,B0TEST0001,Old title,2,1,1.00\n"
        )
        previous = header + "2026-11-16,B0TEST0001,Previous title,1,1,1.00\n"
        preview = self.preview(current, previous, template="amazon-us-daily-v1")
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertEqual(body["analysis"]["summary"]["composition"]["top"][0]["title"], "Latest title")
        saved = self.client.post("/api/dashboards", json={"preview_id": body["preview_id"]})
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["analysis"], body["analysis"])

    def test_derived_average_exports_in_its_own_unit(self):
        """The CSV writes an average as money, and a share as a percentage."""

        board = self.save_demo("storefront-sku-daily-v1", "均价导出")
        response = self.client.post(f"/api/dashboards/{board['id']}/export", json={"limit": 50})
        self.assertEqual(response.status_code, 200, response.text)
        header = response.text.splitlines()[0]
        self.assertIn("客单价", header)
        first = response.text.splitlines()[1].split(",")
        self.assertTrue(any(cell == "" or (cell.replace(".", "", 1).isdigit()) for cell in first))

        amazon = self.save_demo("amazon-us-sales-traffic-v1", "占比导出")
        ratio_response = self.client.post(f"/api/dashboards/{amazon['id']}/export", json={"limit": 50})
        self.assertEqual(ratio_response.status_code, 200, ratio_response.text)
        self.assertIn("%", ratio_response.text, "a share must still export as a percentage")

    def test_unknown_marketplace_reports_the_template_requirement(self):
        """A rejected marketplace names the template's own site and aliases.

        The message used to say "this template only accepts Amazon US reports"
        for every template, which is wrong as soon as a second source exists.
        """

        header = "(Child) ASIN,Marketplace,Sessions - Total,Units Ordered,Ordered Product Sales\n"
        result = self.preview(header + "B0TEST0001,GB,2,1,3.50\n", header + "B0TEST0001,US,2,1,3.50\n")
        self.assertEqual(result.status_code, 422, result.text)
        error = result.json()["detail"]["errors"][0]
        self.assertEqual(error["field"], "站点")
        self.assertIn("此模板只接受 US 站报表", error["message"])
        self.assertNotIn("亚马逊美国站", error["message"])

    def test_demo_is_explicit_and_has_expected_rows(self):
        response = self.client.post("/api/preview/demo")
        self.assertEqual(response.status_code, 200, response.text)
        demo = response.json()
        self.assertTrue(demo["is_demo"])
        self.assertFalse(self.database.exists())
        self.assertEqual(demo["periods"]["current"]["filename"], "amazon-us-current.csv")
        self.assertEqual(demo["analysis"]["totals"]["current"]["sales_cents"], 539916)
        self.assertEqual(demo["analysis"]["totals"]["previous"]["sales_cents"], 645109)
        self.assertTrue(demo["warnings"])

    def test_daily_products_reconcile_with_period_totals(self):
        """Every per-entity value must add up to the period total.

        Daily templates used to key a dict by entity, so the per-entity view
        silently kept only the last day while the totals summed every row.
        """

        preview = self.client.post("/api/preview/demo?template=amazon-us-daily-v1").json()
        daily = preview["analysis"]
        rows = self.client.post(
            f"/api/dashboards/{self.save_demo('amazon-us-daily-v1', '对账')['id']}/entities",
            json={"limit": 200},
        ).json()["items"]
        for key in ("sales_cents", "units", "sessions"):
            with self.subTest(metric=key):
                self.assertEqual(
                    sum(product["current"][key] for product in rows),
                    daily["totals"]["current"][key],
                )
                self.assertEqual(
                    sum(product["previous"][key] for product in rows),
                    daily["totals"]["previous"][key],
                )
        self.assertEqual(daily["totals"]["current"]["sales_cents"], 368007)
        self.assertEqual(preview["analysis"]["summary"]["entities"], 3)

    def test_daily_trend_exposes_both_periods(self):
        daily = self.client.post("/api/preview/demo?template=amazon-us-daily-v1").json()["analysis"]
        timeseries = daily["timeseries"]
        self.assertEqual(len(timeseries["days"]), 7)
        self.assertEqual(len(timeseries["previous"]["days"]), 7)
        self.assertEqual(
            sum(timeseries["series"]["sales_cents"]), daily["totals"]["current"]["sales_cents"],
        )

    def test_blank_date_cell_is_rejected_not_dropped(self):
        header = "Date,(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
        previous = header + "2026-11-16,B0TEST0002,B,10,1,$1\n"
        for label, body in (
            ("single", ",B0TEST0001,A,10,1,$1\n2026-11-24,B0TEST0001,A,10,1,$1\n"),
            ("duplicate", ",B0TEST0001,A,10,1,$1\n,B0TEST0001,A,10,1,$1\n"),
        ):
            with self.subTest(case=label):
                response = self.client.post(
                    "/api/preview",
                    data={**DATES, "template": "amazon-us-daily-v1"},
                    files={
                        "file_current": ("c.csv", (header + body).encode(), "text/csv"),
                        "file_previous": ("p.csv", previous.encode(), "text/csv"),
                    },
                )
                self.assertEqual(response.status_code, 422, response.text)
                errors = response.json()["detail"]["errors"]
                self.assertTrue(all(error["field"] == "日期" for error in errors))
                self.assertEqual([error["row"] for error in errors], [2] if label == "single" else [2, 3])

    def test_stale_rules_version_recomputes_instead_of_failing(self):
        import json
        import duckdb

        preview = self.client.post("/api/preview/demo").json()
        saved = self.client.post(
            "/api/dashboards", json={"preview_id": preview["preview_id"], "name": "旧规则"},
        ).json()
        with duckdb.connect(str(self.database)) as connection:
            config = json.loads(connection.execute(
                "SELECT config FROM dashboards WHERE id = ?", [saved["id"]],
            ).fetchone()[0])
            config["rules_version"] = "amazon-us-v0-old"
            connection.execute(
                "UPDATE dashboards SET config = ? WHERE id = ?", [json.dumps(config), saved["id"]],
            )
        response = self.client.get(f"/api/dashboards/{saved['id']}")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        from backend.analysis import RULES_VERSION

        self.assertEqual(body["config"]["rules_version"], RULES_VERSION)
        self.assertEqual(body["analysis"]["totals"]["current"]["sales_cents"], 539916)

    def test_inventory_totals_use_the_latest_snapshot(self):
        board = self.save_demo("amazon-us-inventory-v1", "库存合计")
        inventory = self.client.get(f"/api/dashboards/{board['id']}").json()["analysis"]
        rows = self.client.post(f"/api/dashboards/{board['id']}/entities", json={"limit": 200}).json()["items"]
        self.assertEqual(
            sum(product["current"]["available"] for product in rows),
            inventory["totals"]["current"]["available"],
        )
        # 7 daily snapshots must not be added together: 1430 is the last day.
        self.assertEqual(inventory["totals"]["current"]["available"], 1430)

    def test_inventory_discloses_older_snapshots_in_preview_and_saved_dashboard(self):
        header = "(Child) ASIN,Date,Available,Inbound\n"
        current = header + "B0TEST0001,2026-11-23,100,0\nB0TEST0002,2026-11-29,5,0\n"
        previous = header + "B0TEST0001,2026-11-22,20,0\n"
        response = self.preview(current, previous, template="amazon-us-inventory-v1")
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        analysis = preview["analysis"]
        self.assertEqual(analysis["totals"]["current"]["available"], 105)
        self.assertEqual(analysis["timeseries"]["series"]["available"][-1], 5)
        saved_board = self.client.post("/api/dashboards", json={"preview_id": preview["preview_id"]}).json()
        items = {
            item["entity"]: item for item in self.client.post(
                f"/api/dashboards/{saved_board['id']}/entities", json={"limit": 200},
            ).json()["items"]
        }
        self.assertEqual(items["B0TEST0001"]["snapshot_dates"],
                         {"current": "2026-11-23", "previous": "2026-11-22"})
        self.assertEqual(items["B0TEST0002"]["snapshot_dates"],
                         {"current": "2026-11-29", "previous": None})
        self.assertIn("本期有 1 个子 ASIN 使用早于 2026-11-29 的快照。详见明细中的快照日期。",
                      preview["warnings"])
        saved = self.client.post("/api/dashboards", json={"preview_id": preview["preview_id"]})
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["warnings"], preview["warnings"])
        self.assertEqual(saved.json()["analysis"], analysis)

    def test_link_returns_the_stored_orientation(self):
        def save(template, name):
            preview = self.client.post(f"/api/preview/demo?template={template}").json()
            return self.client.post(
                "/api/dashboards", json={"preview_id": preview["preview_id"], "name": name},
            ).json()

        sales = save("amazon-us-daily-v1", "销售")
        stock = save("amazon-us-inventory-v1", "库存")
        forward = self.client.post(
            f"/api/dashboards/{stock['id']}/links", json={"dashboard_id": sales["id"]},
        ).json()
        backward = self.client.post(
            f"/api/dashboards/{sales['id']}/links", json={"dashboard_id": stock["id"]},
        ).json()
        self.assertEqual(forward["id"], backward["id"])
        self.assertEqual(
            (forward["left_id"], forward["right_id"]),
            (backward["left_id"], backward["right_id"]),
        )

    def test_repeated_save_applies_the_new_name(self):
        preview = self.client.post("/api/preview/demo").json()
        first = self.client.post(
            "/api/dashboards", json={"preview_id": preview["preview_id"], "name": "第一次"},
        ).json()
        second = self.client.post(
            "/api/dashboards", json={"preview_id": preview["preview_id"], "name": "第二次改名"},
        ).json()
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["name"], "第二次改名")

    def test_row_limit_message_counts_rows_not_products(self):
        header = "Date,(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
        body = "".join(f"2026-11-24,B0TEST{i:04d},A,10,1,$1\n" for i in range(20_001))
        response = self.client.post(
            "/api/preview",
            data={**DATES, "template": "amazon-us-daily-v1"},
            files={
                "file_current": ("c.csv", (header + body).encode(), "text/csv"),
                "file_previous": (
                    "p.csv", (header + "2026-11-16,B0TEST0001,A,10,1,$1\n").encode(), "text/csv",
                ),
            },
        )
        self.assertEqual(response.status_code, 422, response.text)
        message = response.json()["detail"]["errors"][0]["message"]
        self.assertIn("行数据", message)
        self.assertNotIn("商品", message)


