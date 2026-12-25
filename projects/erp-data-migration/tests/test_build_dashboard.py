"""Verify dashboard metrics, report integrity and safe deterministic rendering."""

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from build_dashboard import build_dashboard, euros, load_reports, percent
from generate_data import INVENTORY_FIELDS, generate_files, generate_inventory, write_csv
from migrate_inventory import QUARANTINE_CSV, RECONCILIATION_CSV, SUMMARY_JSON, migrate_inventory


def change_csv(path, edit):
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields, rows = reader.fieldnames, list(reader)
    edit(rows)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class TestDashboard(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.output = self.base / "dashboard.html"

    def fixture(self, size, name="run"):
        data, reports = self.base / name / "data", self.base / name / "reports"
        generate_files(data, size, seed=42)
        migrate_inventory(data / "legacy_inventory.csv", reports)
        return reports

    def custom(self, rows, name="custom"):
        base = self.base / name
        base.mkdir()
        source = base / "legacy.csv"
        write_csv(source, INVENTORY_FIELDS, rows)
        reports = base / "reports"
        migrate_inventory(source, reports)
        return reports

    def test_dashboard_1000(self):
        reports = self.fixture(1_000)
        result = build_dashboard(reports, self.output)
        self.assertEqual(result, {
            "source_rows": 1010, "target_rows": 980, "quarantine_rows": 30,
            "sites": 4, "issue_occurrences": 30, "load_rate": "97.03%",
            "issue_counts": {"MISSING_ITEM_CODE": 10, "NEGATIVE_QUANTITY": 10, "DUPLICATE_RECORD": 10},
        })
        page = self.output.read_text()
        for value in ("1,010", "980", "30", "97.03%", "SITE-01", "Balanced",
                      "Synthetic data simulation", "10 <small>(33.33%)",
                      "Site-level quantity and valuation controls"):
            self.assertIn(value, page)
        self.assertNotIn("<script", page)
        self.assertNotIn("https://", page)

    def test_dashboard_100000(self):
        reports = self.fixture(100_000)
        result = build_dashboard(reports, self.output)
        self.assertEqual((result["source_rows"], result["target_rows"], result["quarantine_rows"]),
                         (101_000, 98_000, 3_000))
        self.assertEqual(result["issue_occurrences"], 3_000)
        self.assertEqual(list(result["issue_counts"].values()), [1_000] * 3)
        self.assertEqual(result["load_rate"], "97.03%")
        summary, sites, _ = load_reports(reports)
        self.assertEqual(len(sites), 4)
        self.assertEqual(summary["source_value_cents"], 30_983_680_411_556)
        self.assertIn("€309,836,804,115.56", self.output.read_text())

    def test_overlapping_reasons_and_signed_value(self):
        clean, _, _ = generate_inventory(3)
        valid = dict(clean[0], quantity_on_hand="3", unit_cost_eur="0.05")
        overlapping = dict(valid, quantity_on_hand="-2", item_code=" ")
        reports = self.custom([valid, overlapping, dict(valid, quantity_on_hand="0")])
        result = build_dashboard(reports, self.output)
        self.assertEqual(result["quarantine_rows"], 2)
        self.assertEqual(result["issue_occurrences"], 4)
        self.assertEqual(result["issue_counts"]["DUPLICATE_RECORD"], 2)
        self.assertEqual(result["issue_counts"]["NEGATIVE_QUANTITY"], 1)
        self.assertEqual(result["issue_counts"]["MISSING_ITEM_CODE"], 1)
        self.assertIn("-€0.10", self.output.read_text())
        self.assertIn("percentages may sum to more than 100%", self.output.read_text())

    def test_empty_clean_and_all_rejected(self):
        clean, _, _ = generate_inventory(3)
        for i, (rows, rate) in enumerate((([], "N/A"), (clean, "100.00%"),
                                          ([dict(r, item_code="") for r in clean], "0.00%"))):
            with self.subTest(rate=rate):
                reports = self.custom(rows, f"edge-{i}")
                output = self.base / f"edge-{i}.html"
                result = build_dashboard(reports, output)
                self.assertEqual(result["load_rate"], rate)
                page = output.read_text()
                if not rows:
                    self.assertIn("No sites in this batch.", page)
                    self.assertIn("Empty batch", page)
                    self.assertNotIn("width:N/A", page)

    def test_html_escapes_site_code(self):
        clean, _, _ = generate_inventory(3)
        malicious = '<img src=x onerror="alert(1)"> & partners'
        reports = self.custom([dict(clean[0], site_code=malicious, item_code="")])
        build_dashboard(reports, self.output)
        page = self.output.read_text()
        self.assertNotIn(malicious, page)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; partners", page)

    def test_deterministic_and_overwrite_protection(self):
        reports = self.fixture(1_000)
        build_dashboard(reports, self.output)
        original = self.output.read_bytes()
        another = self.base / "another.html"
        build_dashboard(reports, another)
        self.assertEqual(another.read_bytes(), original)
        with self.assertRaises(FileExistsError):
            build_dashboard(reports, self.output)
        self.assertEqual(self.output.read_bytes(), original)

    def test_rejects_bad_summary_and_site_balance(self):
        reports = self.fixture(1_000)
        path = reports / SUMMARY_JSON
        original = path.read_text()
        for key, value in (("reconciled", False), ("currency", "USD"), ("sites", 5),
                           ("source_rows", True), ("row_variance", 1), ("target_rows", 981)):
            with self.subTest(key=key):
                summary = json.loads(original)
                summary[key] = value
                path.write_text(json.dumps(summary))
                with self.assertRaises(ValueError):
                    build_dashboard(reports, self.output)
                self.assertFalse(self.output.exists())
        path.write_text(original)
        change_csv(reports / RECONCILIATION_CSV, lambda rows: rows[0].update(row_variance="1"))
        with self.assertRaisesRegex(ValueError, "reconciliation variance"):
            build_dashboard(reports, self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_balanced_sites_that_disagree_with_summary(self):
        reports = self.fixture(1_000)
        def edit(rows):
            # Maintain each row's arithmetic while altering batch totals.
            for field in ("source_rows", "target_rows"):
                rows[0][field] = str(int(rows[0][field]) + 1)
        change_csv(reports / RECONCILIATION_CSV, edit)
        with self.assertRaisesRegex(ValueError, "Site totals differ"):
            build_dashboard(reports, self.output)
        self.assertFalse(self.output.exists())

    def test_missing_and_malformed_inputs(self):
        reports = self.fixture(1_000)
        path = reports / QUARANTINE_CSV
        original = path.read_text()
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            build_dashboard(reports, self.output)
        path.write_text("bad,header\n1,2\n")
        with self.assertRaisesRegex(ValueError, "unexpected header"):
            build_dashboard(reports, self.output)
        path.write_text(original + "too,few\n")
        with self.assertRaisesRegex(ValueError, "malformed data row"):
            build_dashboard(reports, self.output)
        self.assertFalse(self.output.exists())

    def test_quarantine_integrity(self):
        reports = self.fixture(1_000)
        path = reports / QUARANTINE_CSV
        original = path.read_text()
        for edits in (
            lambda rows: rows.pop(),
            lambda rows: rows.append(rows[0].copy()),
            lambda rows: rows[0].update(issue_codes="UNKNOWN"),
            lambda rows: rows[0].update(issue_codes="DUPLICATE_RECORD;DUPLICATE_RECORD"),
            lambda rows: rows[0].update(site_code="UNKNOWN"),
            lambda rows: rows[0].update(stock_value_cents="123"),
            lambda rows: rows[0].update(source_row_number="999999"),
        ):
            with self.subTest(edit=edits):
                path.write_text(original)
                change_csv(path, edits)
                with self.assertRaises(ValueError):
                    build_dashboard(reports, self.output)
                self.assertFalse(self.output.exists())

    def test_exact_display_math(self):
        self.assertEqual(percent(1, 32), "3.13%")
        self.assertEqual(percent(0, 0), "N/A")
        self.assertEqual(euros(-1), "-€0.01")
        self.assertEqual(euros(9_223_372_036_854_775_807), "€92,233,720,368,547,758.07")


if __name__ == "__main__":
    unittest.main()
