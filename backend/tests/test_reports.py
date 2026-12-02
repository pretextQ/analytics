from datetime import date
from pathlib import Path
from unittest import TestCase

from backend.reports import AMAZON_US, PeriodInput, ReportValidationError, _map_fields, _money, _read_csv, parse_report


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
            parse_report(current, previous, site="US", currency="USD")
        self.assertEqual(len(report.exception.errors), 2)
        self.assertTrue(all(error["field"] == "日期范围" for error in report.exception.errors))
