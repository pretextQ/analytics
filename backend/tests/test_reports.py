from datetime import date
from pathlib import Path
from unittest import TestCase

from backend.reports import (
    AMAZON_US, STOREFRONT_SKU_DAILY, PeriodInput, ReportValidationError,
    _map_fields, _money, _read_csv, parse_batch, parse_report, sales_basis, validate_comparison_fields,
)


def storefront_period(start: int, end: int, header: str, rows: str) -> PeriodInput:
    text = f"SKU,Date,{header},Units,Orders\n{rows}"
    return PeriodInput(date(2026, 11, start), date(2026, 11, end), "store.csv", text.encode())


class CsvValidationTests(TestCase):
    def test_currency_is_exact_integer_cents(self):
        for amount, cents in (("$1,234.50", 123450), ("USD 0.01", 1), ("19 USD", 1900), ("US$ 1.2", 120)):
            with self.subTest(amount=amount):
                self.assertEqual(_money(amount), cents)
        for amount in ("", "$1,2.00", "EUR 19", "€19.00", "1.005", "-0.01", "USD 1 USD"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                _money(amount)

    def test_csv_encoding_quoting_and_ambiguous_headers(self):
        text = '(Child) ASIN,Title,Sessions – Total,Units Ordered,Ordered Product Sales\nB0TEST0001,"商品, 甲",1,2,"$1,200.52"\n'
        for encoding in ("utf-8-sig", "utf-16"):
            with self.subTest(encoding=encoding):
                headers, rows, numbers = _read_csv(text.encode(encoding), "current")
                _, field_map = _map_fields(headers, AMAZON_US, "current")
                self.assertEqual(rows[0][1], "商品, 甲")
                self.assertEqual(numbers, [2])
                self.assertEqual(field_map["sessions"], 2)
        with self.assertRaises(ReportValidationError) as report:
            _map_fields(headers + ["Sessions"], AMAZON_US, "current")
        self.assertIn("多个候选列", report.exception.errors[0]["message"])
        with self.assertRaises(ReportValidationError) as report:
            _read_csv(text.replace('"$1,200.52"', "$1,200.52").encode(), "previous")
        self.assertEqual(report.exception.errors[0]["row"], 2)

    def test_sample_data_amounts_and_missing_asins(self):
        directory = Path(__file__).resolve().parents[2] / "samples"
        expected = {"current": 539916, "previous": 645109}
        asins = {}
        for period, total in expected.items():
            source = directory / f"amazon-us-{period}.csv"
            headers, rows, _ = _read_csv(source.read_bytes(), period)
            _, field_map = _map_fields(headers, AMAZON_US, period)
            self.assertEqual(sum(_money(row[field_map["sales_cents"]]) for row in rows), total)
            asins[period] = {row[field_map["asin"]] for row in rows}
        self.assertEqual(asins["current"] - asins["previous"], {"B0DEMO1007"})
        self.assertEqual(asins["previous"] - asins["current"], {"B0DEMO1008"})

    def test_bad_date_range_is_reported_before_parsing_files(self):
        current = PeriodInput(date(2026, 11, 23), date(2026, 11, 29), "current.csv", b"")
        previous = PeriodInput(date(2026, 11, 19), date(2026, 11, 24), "previous.csv", b"")
        with self.assertRaises(ReportValidationError) as report:
            parse_report(current, previous)
        self.assertEqual(len(report.exception.errors), 2)
        self.assertTrue(all(error["field"] == "日期范围" for error in report.exception.errors))

    def test_storefront_rejects_different_sales_bases_across_periods(self):
        current = storefront_period(23, 23, "Net Sales", "SKU-A,2026-11-23,80,2,2\n")
        previous = storefront_period(16, 16, "毛销售额", "SKU-A,2026-11-16,100,2,2\n")
        with self.assertRaises(ReportValidationError) as report:
            parse_report(current, previous, template=STOREFRONT_SKU_DAILY)
        error, = report.exception.errors
        self.assertEqual((error["period"], error["field"]), ("both", "成交金额"))
        self.assertIn("本期使用净销售额，对照期使用毛销售额", error["message"])

    def test_storefront_reports_require_one_sales_basis_column_per_file(self):
        source = storefront_period(23, 23, "Net Sales,Gross Sales", "SKU-A,2026-11-23,80,100,2,2\n")
        with self.assertRaises(ReportValidationError) as report:
            parse_batch(source, template=STOREFRONT_SKU_DAILY)
        error, = report.exception.errors
        self.assertIn("Net Sales、Gross Sales", error["message"])
        self.assertIn("销售额口径", error["message"])

    def test_parse_batch_retains_field_basis_and_accepts_historical_generic_aliases(self):
        source = storefront_period(23, 23, "NET  SALES", "SKU-A,2026-11-23,80,2,2\n")
        period, fields = parse_batch(source, template=STOREFRONT_SKU_DAILY, site="US", currency="USD")
        self.assertEqual(period.filename, "store.csv")
        self.assertEqual(period.rows[0].metrics["sales_cents"], 8000)
        self.assertEqual(sales_basis(STOREFRONT_SKU_DAILY, fields), "net")
        generic = [{"key": "sales_cents", "header": "销售额"}]
        self.assertIsNone(sales_basis(STOREFRONT_SKU_DAILY, generic))
        validate_comparison_fields(STOREFRONT_SKU_DAILY, fields, generic)

    def test_parse_batch_reports_invalid_dates_and_scope(self):
        source = PeriodInput(date(2026, 11, 24), date(2026, 11, 23), "batch.csv", b"")
        with self.assertRaises(ReportValidationError) as report:
            parse_batch(source, template=AMAZON_US, site="CA", currency="CAD")
        self.assertEqual(
            [(error["period"], error["field"]) for error in report.exception.errors],
            [("both", "站点与币种"), ("current", "日期范围")],
        )

    def test_daily_ratio_warnings_count_only_undefined_period_values(self):
        current = storefront_period(23, 24, "Net Sales", (
            "SKU-A,2026-11-23,0,0,0\nSKU-A,2026-11-24,20,2,2\n"
            "SKU-B,2026-11-23,0,0,0\nSKU-B,2026-11-24,0,0,0\n"
        ))
        previous = storefront_period(16, 17, "净销售额", (
            "SKU-A,2026-11-16,10,1,1\nSKU-B,2026-11-16,10,1,1\n"
        ))
        report = parse_report(current, previous, template=STOREFRONT_SKU_DAILY)
        warning, = report.warnings
        self.assertIn("本期有 1 个SKU", warning)
        self.assertIn("客单价因分母为 0", warning)
