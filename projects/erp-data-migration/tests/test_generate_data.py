"""Independent checks for the synthetic inventory fixture and fault manifest."""

import csv
import sys
import tempfile
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generate_data import generate_files, generate_inventory


class TestInventoryGenerator(unittest.TestCase):
    def test_seed_reproducibility(self):
        self.assertEqual(generate_inventory(1000, 42), generate_inventory(1000, 42))
        self.assertNotEqual(generate_inventory(1000, 42), generate_inventory(1000, 7))

    def test_clean_inventory_has_unique_positions_and_valid_values(self):
        clean, _, _ = generate_inventory(1000)
        self.assertEqual(len(clean), 1000)
        self.assertEqual(len({record["record_id"] for record in clean}), 1000)
        self.assertEqual(len({
            (record["site_code"], record["warehouse_code"], record["item_code"])
            for record in clean
        }), 1000)
        self.assertTrue(all(
            record["item_code"] and int(record["quantity_on_hand"]) >= 0
            and Decimal(record["unit_cost_eur"]) > 0
            for record in clean
        ))
        costs_by_item = {}
        for record in clean:
            self.assertEqual(
                costs_by_item.setdefault(record["item_code"], record["unit_cost_eur"]),
                record["unit_cost_eur"],
            )

    def test_detected_faults_exactly_match_ground_truth(self):
        clean, legacy, issues = generate_inventory(1000)
        self.assertEqual(len(clean), 1000)
        self.assertEqual(len(legacy), 1010)
        self.assertEqual(len(issues), 30)
        self.assertEqual(Counter(issue["issue_code"] for issue in issues), {
            "MISSING_ITEM_CODE": 10, "NEGATIVE_QUANTITY": 10, "DUPLICATE_RECORD": 10,
        })

        # Independently inspect the flawed source, not the generator's fault plan.
        detected = set()
        seen = set()
        for row_number, record in enumerate(legacy, 1):
            if not record["item_code"]:
                detected.add((row_number, record["record_id"], "MISSING_ITEM_CODE"))
            if int(record["quantity_on_hand"]) < 0:
                detected.add((row_number, record["record_id"], "NEGATIVE_QUANTITY"))
            if record["record_id"] in seen:
                detected.add((row_number, record["record_id"], "DUPLICATE_RECORD"))
            seen.add(record["record_id"])
        self.assertEqual(detected, {
            (int(issue["source_row_number"]), issue["record_id"], issue["issue_code"])
            for issue in issues
        })
        clean_by_id = {record["record_id"]: record for record in clean}
        for issue in issues:
            baseline = clean_by_id[issue["record_id"]]
            source = legacy[int(issue["source_row_number"]) - 1]
            self.assertEqual(issue["expected_value"], baseline[issue["field"]])
            if issue["issue_code"] == "DUPLICATE_RECORD":
                self.assertEqual(source, baseline)
            else:
                self.assertNotEqual(source[issue["field"]], issue["expected_value"])

    def test_csv_outputs_are_identical_for_same_seed(self):
        with tempfile.TemporaryDirectory() as temp:
            first, second = Path(temp) / "first", Path(temp) / "second"
            summary = generate_files(first, 1000, 42)
            self.assertEqual(summary, {"seed": 42, "clean_rows": 1000,
                                      "legacy_rows": 1010, "expected_issues": 30})
            generate_files(second, 1000, 42)
            for name in ("clean_inventory.csv", "legacy_inventory.csv", "expected_issues.csv"):
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes())
            with (first / "legacy_inventory.csv").open(newline="", encoding="utf-8") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 1010)
            with self.assertRaises(FileExistsError):
                generate_files(first, 1000, 42)

    def test_minimum_size_and_invalid_size(self):
        clean, legacy, issues = generate_inventory(3)
        self.assertEqual((len(clean), len(legacy), len(issues)), (3, 4, 3))
        with self.assertRaises(ValueError):
            generate_inventory(2)


if __name__ == "__main__":
    unittest.main()
