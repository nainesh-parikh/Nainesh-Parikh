"""Reconcile migration outputs against independent synthetic-data expectations."""

import csv
import json
import sqlite3
import sys
import tempfile
import unittest
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generate_data import INVENTORY_FIELDS, generate_files, generate_inventory, write_csv
from migrate_inventory import (
    MAX_SQLITE_INT, OUTPUT_NAMES, QUARANTINE_CSV, RECONCILIATION_CSV,
    SUMMARY_JSON, TARGET_CSV, migrate_inventory, reconcile, stage_and_load,
)


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class TestMigration(unittest.TestCase):
    def assert_fixture(self, size):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            fixtures, reports = base / "fixtures", base / "reports"
            generate_files(fixtures, size, seed=42)
            source = fixtures / "legacy_inventory.csv"
            manifest = defaultdict(list)
            for issue in read_csv(fixtures / "expected_issues.csv"):
                manifest[int(issue["source_row_number"])].append(issue["issue_code"])

            # The migration consumes only the legacy CSV, never the manifest.
            summary = migrate_inventory(source, reports)
            source_rows = read_csv(source)
            target_rows = iter(read_csv(reports / TARGET_CSV))
            rejected_rows = iter(read_csv(reports / QUARANTINE_CSV))
            sites = defaultdict(lambda: defaultdict(int))
            for ordinal, row in enumerate(source_rows, 1):
                units = int(row["quantity_on_hand"])
                cents = int(Decimal(row["unit_cost_eur"]) * 100)
                value = units * cents
                site = sites[row["site_code"]]
                population = "quarantine" if ordinal in manifest else "target"
                for prefix in ("source", population):
                    site[prefix + "_rows"] += 1
                    site[prefix + "_units"] += units
                    site[prefix + "_value_cents"] += value

                if population == "quarantine":
                    actual = next(rejected_rows)
                    self.assertEqual(actual, {
                        **row, "source_row_number": str(ordinal),
                        "unit_cost_cents": str(cents), "stock_value_cents": str(value),
                        "issue_codes": ";".join(sorted(manifest[ordinal])),
                    })
                else:
                    actual = next(target_rows)
                    # Compare every mapped field, not just aggregate counts.
                    self.assertEqual(actual, {
                        "source_row_number": str(ordinal),
                        "inventory_id": row["record_id"],
                        "plant_code": row["site_code"],
                        "storage_location": row["warehouse_code"],
                        "sku": row["item_code"], "on_hand_units": str(units),
                        "unit_cost_cents": str(cents), "stock_value_cents": str(value),
                        "stock_uom": row["uom"], "source_last_updated": row["last_updated"],
                    })
            self.assertIsNone(next(target_rows, None))
            self.assertIsNone(next(rejected_rows, None))

            site_report = {row["plant_code"]: row for row in read_csv(reports / RECONCILIATION_CSV)}
            self.assertEqual(set(site_report), set(sites))
            for site_code, expected in sites.items():
                actual = site_report[site_code]
                for prefix in ("source", "target", "quarantine"):
                    for measure in ("rows", "units", "value_cents"):
                        key = f"{prefix}_{measure}"
                        self.assertEqual(int(actual[key]), expected[key])
                        self.assertEqual(summary[key], sum(s[key] for s in sites.values()))
                for field in ("row_variance", "quantity_variance", "value_variance_cents"):
                    self.assertEqual(actual[field], "0")
                    self.assertEqual(summary[field], 0)
            defects = max(1, size // 100)
            self.assertEqual(summary["source_rows"], size + defects)
            self.assertEqual(summary["target_rows"], size - 2 * defects)
            self.assertEqual(summary["quarantine_rows"], 3 * defects)
            self.assertEqual(summary["sites"], len(sites))
            self.assertTrue(summary["reconciled"])
            self.assertEqual(json.loads((reports / SUMMARY_JSON).read_text()), summary)

    def test_exact_migration_and_reconciliation_1000(self):
        self.assert_fixture(1000)

    def test_exact_migration_and_reconciliation_100000(self):
        self.assert_fixture(100_000)

    def test_overlapping_defects_and_signed_quarantine_value(self):
        clean, _, _ = generate_inventory(3)
        first = dict(clean[0], quantity_on_hand="3", unit_cost_eur="0.05")
        overlapping = dict(first, quantity_on_hand="-2", item_code=" ")
        last = dict(first, quantity_on_hand="0", unit_cost_eur="0")
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source, reports = base / "source.csv", base / "reports"
            write_csv(source, INVENTORY_FIELDS, [first, overlapping, last])
            summary = migrate_inventory(source, reports)
            rejected = read_csv(reports / QUARANTINE_CSV)
            self.assertEqual(len(rejected), 2)
            self.assertEqual(rejected[0]["issue_codes"],
                             "DUPLICATE_RECORD;MISSING_ITEM_CODE;NEGATIVE_QUANTITY")
            self.assertEqual(rejected[1]["issue_codes"], "DUPLICATE_RECORD")
            self.assertEqual(summary["target_value_cents"], 15)
            self.assertEqual(summary["quarantine_value_cents"], -10)
            self.assertEqual(summary["source_value_cents"], 5)
            self.assertEqual(summary["source_units"], 1)
            self.assertEqual(summary["target_units"], 3)
            self.assertEqual(summary["quarantine_units"], -2)

    def test_financial_input_fails_without_reports_even_if_already_rejected(self):
        clean, _, _ = generate_inventory(3)
        for value in ("", "NaN", "1.001", "-0.01", "1e2", "EUR 2", "1,23",
                      str(MAX_SQLITE_INT)):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                source, reports = base / "source.csv", base / "reports"
                row = dict(clean[0], item_code="", unit_cost_eur=value)
                write_csv(source, INVENTORY_FIELDS, [row])
                with self.assertRaisesRegex(ValueError, "unit cost"):
                    migrate_inventory(source, reports)
                self.assertFalse(reports.exists())

    def test_aggregate_overflow_fails_instead_of_rounding_or_wrapping(self):
        clean, _, _ = generate_inventory(3)
        # Isolate quantity-sum overflow, monetary-sum overflow, product overflow.
        per_row = MAX_SQLITE_INT // 2 + 1
        high_cost = f"{per_row // 100}.{per_row % 100:02d}"
        cases = (
            [dict(r, quantity_on_hand=str(per_row), unit_cost_eur="0") for r in clean[:2]],
            [dict(r, quantity_on_hand="1", unit_cost_eur=high_cost) for r in clean[:2]],
            [dict(clean[0], quantity_on_hand="3", unit_cost_eur=high_cost)],
        )
        for rows in cases:
            with self.subTest(rows=rows), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                source, reports = base / "source.csv", base / "reports"
                write_csv(source, INVENTORY_FIELDS, rows)
                with self.assertRaisesRegex(ValueError, "safe SQLite integer range"):
                    migrate_inventory(source, reports)
                self.assertFalse(reports.exists())

    def test_empty_batch_reconciles_with_zero_totals(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source, reports = base / "source.csv", base / "reports"
            write_csv(source, INVENTORY_FIELDS, [])
            summary = migrate_inventory(source, reports)
            self.assertTrue(summary["reconciled"])
            self.assertEqual(summary["sites"], 0)
            for key, value in summary.items():
                if key.endswith(("_rows", "_units", "_cents", "_variance")):
                    self.assertEqual(value, 0)
            for name in (TARGET_CSV, QUARANTINE_CSV, RECONCILIATION_CSV):
                self.assertEqual(read_csv(reports / name), [])

    def test_clean_and_entirely_rejected_batches(self):
        clean, _, _ = generate_inventory(3)
        for rows, expected in ((clean, 3), ([dict(r, item_code="") for r in clean], 0)):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                source, reports = base / "source.csv", base / "reports"
                write_csv(source, INVENTORY_FIELDS, rows)
                summary = migrate_inventory(source, reports)
                self.assertEqual(summary["target_rows"], expected)
                self.assertEqual(summary["quarantine_rows"], 3 - expected)
                self.assertTrue(summary["reconciled"])

    def test_reconciliation_rejects_nonzero_and_offsetting_target_errors(self):
        clean, _, _ = generate_inventory(3)
        rows = [dict(r, quantity_on_hand="10", unit_cost_eur="1.00") for r in clean]
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.csv"
            write_csv(source, INVENTORY_FIELDS, rows)
            conn = sqlite3.connect(":memory:")
            try:
                stage_and_load(conn, source)
                conn.execute("UPDATE inventory_target SET stock_value_cents = 1001 WHERE source_row_number = 1")
                with self.assertRaisesRegex(ValueError, "nonzero"):
                    reconcile(conn)
                conn.execute("UPDATE inventory_target SET stock_value_cents = 999 WHERE source_row_number = 2")
                with self.assertRaisesRegex(ValueError, "mapped target"):
                    reconcile(conn)
            finally:
                conn.close()

    def test_outputs_repeatable_non_overwriting_and_source_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            generate_files(base / "fixtures")
            source = base / "fixtures" / "legacy_inventory.csv"
            original = source.read_bytes()
            first, second = base / "first", base / "second"
            migrate_inventory(source, first)
            migrate_inventory(source, second)
            for name in OUTPUT_NAMES:
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes())
            with self.assertRaises(FileExistsError):
                migrate_inventory(source, first)
            self.assertEqual(source.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
