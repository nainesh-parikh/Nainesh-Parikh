"""Test SQL validation independently against generated and handcrafted data."""

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generate_data import INVENTORY_FIELDS, generate_files, generate_inventory, write_csv
from validate_inventory import EXCEPTION_FIELDS, EXCEPTIONS_CSV, SUMMARY_JSON, validate_inventory


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class TestInventoryValidation(unittest.TestCase):
    def assert_matches_oracle(self, size):
        with tempfile.TemporaryDirectory() as temp:
            fixtures, reports = Path(temp) / "fixtures", Path(temp) / "reports"
            generate_files(fixtures, size, 42)
            # Oracle is used exclusively by the test, not the validation pipeline.
            manifest = read_csv(fixtures / "expected_issues.csv")
            summary = validate_inventory(fixtures / "legacy_inventory.csv", reports)
            actual = read_csv(reports / EXCEPTIONS_CSV)
            expected = [{field: row[field] for field in EXCEPTION_FIELDS}
                        for row in manifest]
            self.assertEqual(actual, expected)
            defects_per_rule = max(1, size // 100)
            self.assertEqual(summary, {
                "source_rows": size + defects_per_rule,
                "accepted_rows": size - 2 * defects_per_rule,
                "rejected_rows": 3 * defects_per_rule,
                "exception_count": 3 * defects_per_rule,
                "issue_counts": {
                    "MISSING_ITEM_CODE": defects_per_rule,
                    "NEGATIVE_QUANTITY": defects_per_rule,
                    "DUPLICATE_RECORD": defects_per_rule,
                },
            })
            self.assertEqual(json.loads((reports / SUMMARY_JSON).read_text()), summary)

    def test_exact_oracle_1000(self):
        self.assert_matches_oracle(1000)

    def test_exact_oracle_100000(self):
        self.assert_matches_oracle(100_000)

    def test_clean_input_has_no_exceptions(self):
        clean, _, _ = generate_inventory(30)
        with tempfile.TemporaryDirectory() as temp:
            source, reports = Path(temp) / "source.csv", Path(temp) / "reports"
            write_csv(source, INVENTORY_FIELDS, clean)
            summary = validate_inventory(source, reports)
            self.assertEqual(summary["source_rows"], 30)
            self.assertEqual(summary["accepted_rows"], 30)
            self.assertEqual(summary["rejected_rows"], 0)
            self.assertEqual(summary["exception_count"], 0)
            self.assertEqual(read_csv(reports / EXCEPTIONS_CSV), [])

    def test_overlapping_exceptions_and_multiple_duplicates(self):
        clean, _, _ = generate_inventory(3)
        first = clean[0]
        # Three occurrences: first valid, second fails all three rules,
        # third fails only the duplicate rule. Zero stock is valid.
        records = [dict(first, quantity_on_hand="0"),
                   dict(first, item_code=" \t", quantity_on_hand="-2"),
                   dict(first, quantity_on_hand="0")]
        with tempfile.TemporaryDirectory() as temp:
            source, reports = Path(temp) / "source.csv", Path(temp) / "reports"
            write_csv(source, INVENTORY_FIELDS, records)
            summary = validate_inventory(source, reports)
            result = [(row["source_row_number"], row["issue_code"])
                      for row in read_csv(reports / EXCEPTIONS_CSV)]
            self.assertEqual(result, [
                ("2", "DUPLICATE_RECORD"), ("2", "MISSING_ITEM_CODE"),
                ("2", "NEGATIVE_QUANTITY"), ("3", "DUPLICATE_RECORD"),
            ])
            self.assertEqual(summary["accepted_rows"], 1)
            self.assertEqual(summary["rejected_rows"], 2)
            self.assertEqual(summary["exception_count"], 4)

    def test_invalid_quantity_is_not_silently_cast_to_zero(self):
        clean, _, _ = generate_inventory(3)
        for value in ("invalid", "3.5", "", str(2**63)):
            with self.subTest(quantity=value), tempfile.TemporaryDirectory() as temp:
                source, reports = Path(temp) / "source.csv", Path(temp) / "reports"
                write_csv(source, INVENTORY_FIELDS, [dict(clean[0], quantity_on_hand=value)])
                with self.assertRaisesRegex(ValueError, "quantity"):
                    validate_inventory(source, reports)
                self.assertFalse(reports.exists())

    def test_malformed_header_or_row_is_rejected(self):
        header = ",".join(INVENTORY_FIELDS)
        for content in ("record_id,item_code\n1,A\n", header + "\nINV-1,SITE-1\n"):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as temp:
                source, reports = Path(temp) / "source.csv", Path(temp) / "reports"
                source.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    validate_inventory(source, reports)
                self.assertFalse(reports.exists())

    def test_empty_input_with_header_has_zero_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            source, reports = Path(temp) / "source.csv", Path(temp) / "reports"
            write_csv(source, INVENTORY_FIELDS, [])
            summary = validate_inventory(source, reports)
            self.assertEqual(summary["source_rows"], 0)
            self.assertEqual(summary["accepted_rows"], 0)
            self.assertEqual(summary["rejected_rows"], 0)
            self.assertEqual(summary["exception_count"], 0)

    def test_repeat_runs_are_deterministic_and_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            generate_files(base / "fixtures")
            source = base / "fixtures" / "legacy_inventory.csv"
            first, second = base / "first", base / "second"
            validate_inventory(source, first)
            validate_inventory(source, second)
            for name in (EXCEPTIONS_CSV, SUMMARY_JSON):
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes())
            with self.assertRaises(FileExistsError):
                validate_inventory(source, first)


if __name__ == "__main__":
    unittest.main()
