"""Validate the review ordering and one-row-per-exception integrity."""

import csv
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generate_data import INVENTORY_FIELDS, generate_files, generate_inventory, write_csv
from migrate_inventory import QUARANTINE_CSV, TARGET_CSV, migrate_inventory
from prioritize_exceptions import QUEUE_FIELDS, prioritize_exceptions
from validate_inventory import RULES


def read(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class TestTriage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.output = self.base / "queue.csv"

    def fixture(self, size):
        data, reports = self.base / "data", self.base / "reports"
        generate_files(data, size, seed=42)
        migrate_inventory(data / "legacy_inventory.csv", reports)
        return data, reports

    def custom(self, records, name="custom"):
        source = self.base / f"{name}.csv"
        write_csv(source, INVENTORY_FIELDS, records)
        reports = self.base / name
        migrate_inventory(source, reports)
        return reports

    def assert_fixture(self, size):
        data, reports = self.fixture(size)
        metrics = prioritize_exceptions(reports, self.output)
        actual = read(self.output)
        # Compare with the known injected-issue manifest and original legacy CSV.
        issues = defaultdict(list)
        counts = Counter()
        for row in read(data / "expected_issues.csv"):
            issues[int(row["source_row_number"])].append(row["issue_code"])
            counts[row["issue_code"]] += 1
        expected = []
        for ordinal, source in enumerate(read(data / "legacy_inventory.csv"), 1):
            if ordinal in issues:
                value = int(Decimal(source["unit_cost_eur"]) * 100) * int(source["quantity_on_hand"])
                expected.append((ordinal, source["site_code"], ";".join(sorted(issues[ordinal])),
                                 len(issues[ordinal]), value, abs(value)))
        expected.sort(key=lambda r: (-r[3], -r[5], r[0]))
        self.assertEqual(len(actual), len(expected))
        self.assertEqual(tuple(actual[0]), QUEUE_FIELDS)
        for rank, (record, oracle) in enumerate(zip(actual, expected), 1):
            self.assertEqual(int(record["rank"]), rank)
            self.assertEqual(record["priority"], "SINGLE_RULE")
            self.assertEqual((int(record["source_row_number"]), record["site_code"],
                              record["issue_codes"], int(record["rule_count"]),
                              int(record["signed_value_cents"]), int(record["absolute_value_cents"])),
                             oracle)
        self.assertEqual(metrics["rule_counts"], dict(counts))
        self.assertEqual(metrics["rule_occurrences"], 3 * max(1, size // 100))
        self.assertEqual(metrics["quarantined_rows"], len(expected))
        self.assertEqual(metrics["signed_value_cents"], sum(r[4] for r in expected))
        self.assertEqual(metrics["absolute_value_cents"], sum(r[5] for r in expected))

    def test_exact_1000(self):
        self.assert_fixture(1_000)

    def test_exact_100000(self):
        self.assert_fixture(100_000)

    def test_overlap_outranks_value_and_uses_absolute_value_and_ties(self):
        clean, _, _ = generate_inventory(6)
        records = [
            dict(clean[0], quantity_on_hand="10", unit_cost_eur="1.00"),
            dict(clean[0], item_code="", quantity_on_hand="-1", unit_cost_eur="0.01"),
            dict(clean[1], quantity_on_hand="-200", unit_cost_eur="1.00"),
            dict(clean[2], item_code="", quantity_on_hand="100", unit_cost_eur="1.00"),
            dict(clean[3], item_code="", quantity_on_hand="100", unit_cost_eur="1.00"),
            dict(clean[4], item_code="", quantity_on_hand="0", unit_cost_eur="1.00"),
        ]
        metrics = prioritize_exceptions(self.custom(records), self.output)
        queue = read(self.output)
        self.assertEqual([int(row["source_row_number"]) for row in queue], [2, 3, 4, 5, 6])
        self.assertEqual([row["priority"] for row in queue], ["MULTI_RULE"] + ["SINGLE_RULE"] * 4)
        self.assertEqual(queue[0]["issue_codes"], ";".join(sorted(RULES)))
        self.assertEqual(metrics["quarantined_rows"], 5)
        self.assertEqual(metrics["rule_occurrences"], 7)
        self.assertEqual(metrics["rule_counts"], {"DUPLICATE_RECORD": 1,
                         "MISSING_ITEM_CODE": 4, "NEGATIVE_QUANTITY": 2})
        self.assertEqual(metrics["multi_rule_rows"], 1)
        self.assertEqual(metrics["signed_value_cents"], -1)
        self.assertEqual(metrics["absolute_value_cents"], 40001)

    def test_empty_clean_and_all_rejected(self):
        clean, _, _ = generate_inventory(3)
        for idx, records in enumerate(([], clean, [dict(r, item_code="") for r in clean])):
            with self.subTest(idx=idx):
                output = self.base / f"queue-{idx}.csv"
                result = prioritize_exceptions(self.custom(records, f"case-{idx}"), output)
                expected = 3 if idx == 2 else 0
                self.assertEqual(result["quarantined_rows"], expected)
                self.assertEqual(len(read(output)), expected)
                self.assertEqual(output.read_text().splitlines()[0], ",".join(QUEUE_FIELDS))

    def test_repeatable_no_raw_target_and_no_overwrite(self):
        _, reports = self.fixture(1_000)
        (reports / TARGET_CSV).unlink()
        before = {p.name: p.read_bytes() for p in reports.iterdir()}
        first = prioritize_exceptions(reports, self.output)
        another = self.base / "second.csv"
        self.assertEqual(prioritize_exceptions(reports, another), first)
        self.assertEqual(self.output.read_bytes(), another.read_bytes())
        with self.assertRaises(FileExistsError):
            prioritize_exceptions(reports, self.output)
        self.assertEqual(before, {p.name: p.read_bytes() for p in reports.iterdir()})

    def test_invalid_quarantine_rejected_before_output(self):
        _, reports = self.fixture(1_000)
        path = reports / QUARANTINE_CSV
        original = path.read_text()
        rows = read(path)
        fields = tuple(rows[0])
        mutations = (
            lambda r: r[0].update(issue_codes="UNKNOWN"),
            lambda r: r[0].update(issue_codes="MISSING_ITEM_CODE;MISSING_ITEM_CODE"),
            lambda r: r[0].update(stock_value_cents="123"),
            lambda r: r.append(dict(r[0])),
            lambda r: r.pop(),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                path.write_text(original)
                records = read(path)
                mutate(records)
                with path.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(records)
                with self.assertRaises(ValueError):
                    prioritize_exceptions(reports, self.output)
                self.assertFalse(self.output.exists())

    def test_missing_report_rejected(self):
        _, reports = self.fixture(1_000)
        (reports / QUARANTINE_CSV).unlink()
        with self.assertRaises(FileNotFoundError):
            prioritize_exceptions(reports, self.output)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
