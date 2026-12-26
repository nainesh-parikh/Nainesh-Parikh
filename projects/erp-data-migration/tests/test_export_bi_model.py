"""Verify BI facts against independent source and exception-manifest oracles."""

import csv
import json
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from export_bi_model import (
    DIM_SITE, DIM_RULE, FACT_MIGRATION, FACT_EXCEPTIONS, TABLE_FIELDS,
    export_bi_model,
)
from generate_data import INVENTORY_FIELDS, generate_files, generate_inventory, write_csv
from migrate_inventory import (
    QUARANTINE_CSV, RECONCILIATION_CSV, SUMMARY_JSON, TARGET_CSV, migrate_inventory,
)
from validate_inventory import RULES


def rows(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def change_csv(path, edit):
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields, records = reader.fieldnames, list(reader)
    edit(records)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


class TestBIExport(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.output = self.base / "model"

    def fixture(self, size, name="run"):
        data, reports = self.base / name / "data", self.base / name / "reports"
        generate_files(data, size, seed=42)
        migrate_inventory(data / "legacy_inventory.csv", reports)
        return data, reports

    def custom(self, records, name="custom"):
        base = self.base / name
        base.mkdir()
        source = base / "legacy.csv"
        write_csv(source, INVENTORY_FIELDS, records)
        reports = base / "reports"
        migrate_inventory(source, reports)
        return reports

    def read_model(self, output=None):
        output = output or self.output
        self.assertEqual({p.name for p in output.iterdir()}, set(TABLE_FIELDS))
        tables = {}
        for name, fields in TABLE_FIELDS.items():
            with (output / name).open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(tuple(reader.fieldnames), fields)
                tables[name] = list(reader)
        return tables

    def assert_fixture(self, size):
        data, reports = self.fixture(size)
        result = export_bi_model(reports, self.output)
        model = self.read_model()
        # Independent oracle: calculate directly from legacy records and the
        # injected-issue manifest, never from migration or BI report totals.
        manifest = defaultdict(list)
        for issue in rows(data / "expected_issues.csv"):
            manifest[int(issue["source_row_number"])].append(issue["issue_code"])
        expected = defaultdict(Counter)
        issues = Counter()
        with (data / "legacy_inventory.csv").open(newline="", encoding="utf-8") as handle:
            for ordinal, source in enumerate(csv.DictReader(handle), 1):
                plant = source["site_code"]
                units = int(source["quantity_on_hand"])
                cents = int(Decimal(source["unit_cost_eur"]) * 100) * units
                population = "quarantine" if ordinal in manifest else "target"
                for prefix in ("source", population):
                    expected[plant][prefix + "_rows"] += 1
                    expected[plant][prefix + "_units"] += units
                    expected[plant][prefix + "_value_cents"] += cents
                for rule in manifest[ordinal]:
                    issues[plant, rule] += 1

        sites = {r["site_key"]: r["plant_code"] for r in model[DIM_SITE]}
        self.assertEqual(len(sites), len(model[DIM_SITE]))
        self.assertEqual(set(sites.values()), set(expected))
        self.assertEqual(list(sites.values()), sorted(expected))
        self.assertEqual(len({r["site_label"] for r in model[DIM_SITE]}), len(sites))
        rules = {r["rule_code"] for r in model[DIM_RULE]}
        self.assertEqual(rules, set(RULES))
        self.assertEqual(len(model[DIM_RULE]), len(rules))
        self.assertEqual({r["site_key"] for r in model[FACT_MIGRATION]}, set(sites))
        self.assertEqual(len(model[FACT_MIGRATION]), len(sites))
        for fact in model[FACT_MIGRATION]:
            oracle = expected[sites[fact["site_key"]]]
            for prefix in ("source", "target", "quarantine"):
                for measure in ("rows", "units", "value_cents"):
                    key = f"{prefix}_{measure}"
                    self.assertEqual(int(fact[key]), oracle[key])
            for field in ("row_variance", "quantity_variance", "value_variance_cents"):
                self.assertEqual(int(fact[field]), 0)

        combinations = {(r["site_key"], r["rule_code"]) for r in model[FACT_EXCEPTIONS]}
        self.assertEqual(combinations, {(key, rule) for key in sites for rule in rules})
        self.assertEqual(len(model[FACT_EXCEPTIONS]), len(combinations))
        for fact in model[FACT_EXCEPTIONS]:
            self.assertEqual(int(fact["issue_occurrences"]),
                             issues[sites[fact["site_key"]], fact["rule_code"]])
        defects = max(1, size // 100)
        self.assertEqual(result["source_rows"], size + defects)
        self.assertEqual(result["loaded_rows"], size - 2 * defects)
        self.assertEqual(result["quarantined_rows"], 3 * defects)
        self.assertEqual(result["rule_occurrences"], 3 * defects)
        self.assertEqual(result["rule_counts"], dict.fromkeys(RULES, defects))
        self.assertEqual(result["load_rate"], "97.03%")
        self.assertEqual(result["table_rows"], {
            DIM_SITE: 4, DIM_RULE: 3, FACT_MIGRATION: 4, FACT_EXCEPTIONS: 12,
        })
        self.assertEqual([result[f] for f in ("row_variance", "quantity_variance",
                                             "value_variance_cents")], [0, 0, 0])

    def test_exact_model_1000(self):
        self.assert_fixture(1_000)

    def test_exact_model_100000(self):
        self.assert_fixture(100_000)

    def test_overlap_counts_distinct_quarantine_and_negative_value(self):
        clean, _, _ = generate_inventory(3)
        valid = dict(clean[0], quantity_on_hand="3", unit_cost_eur="0.05")
        reports = self.custom([valid, dict(valid, quantity_on_hand="-2", item_code=" "),
                               dict(valid, quantity_on_hand="0")])
        result = export_bi_model(reports, self.output)
        model = self.read_model()
        migration, = model[FACT_MIGRATION]
        self.assertEqual(int(migration["quarantine_rows"]), 2)
        self.assertEqual(int(migration["quarantine_value_cents"]), -10)
        self.assertEqual(int(migration["target_value_cents"]), 15)
        self.assertEqual(int(migration["source_value_cents"]), 5)
        self.assertEqual(result["rule_occurrences"], 4)
        counts = {r["rule_code"]: int(r["issue_occurrences"]) for r in model[FACT_EXCEPTIONS]}
        self.assertEqual(counts, {"DUPLICATE_RECORD": 2, "NEGATIVE_QUANTITY": 1,
                                  "MISSING_ITEM_CODE": 1})
        self.assertEqual(sum(counts.values()) / int(migration["quarantine_rows"]), 2)
        # Rule selection affects the exception fact, not this migration fact.
        self.assertEqual(counts["NEGATIVE_QUANTITY"] / int(migration["quarantine_rows"]), 0.5)

    def test_empty_clean_and_all_rejected(self):
        clean, _, _ = generate_inventory(3)
        cases = (([], "N/A", 0), (clean, "100.00%", 0),
                 ([dict(r, item_code="") for r in clean], "0.00%", 3))
        for index, (records, rate, rejected) in enumerate(cases):
            with self.subTest(rate=rate):
                reports = self.custom(records, f"edge-{index}")
                output = self.base / f"model-{index}"
                result = export_bi_model(reports, output)
                model = self.read_model(output)
                self.assertEqual(result["load_rate"], rate)
                self.assertEqual(result["quarantined_rows"], rejected)
                self.assertEqual(result["rule_occurrences"], rejected)
                self.assertEqual(len(model[DIM_RULE]), 3)
                if not records:
                    for table in (DIM_SITE, FACT_MIGRATION, FACT_EXCEPTIONS):
                        self.assertEqual(model[table], [])
                else:
                    self.assertEqual(len(model[FACT_EXCEPTIONS]), 3 * len(model[DIM_SITE]))
                    self.assertTrue(any(r["issue_occurrences"] == "0"
                                        for r in model[FACT_EXCEPTIONS]))

    def test_blank_and_case_variant_site_keys(self):
        clean, _, _ = generate_inventory(3)
        plants = ["", "site", "SITE"]
        reports = self.custom([dict(row, site_code=plant) for row, plant in zip(clean, plants)])
        export_bi_model(reports, self.output)
        model = self.read_model()
        self.assertEqual([r["plant_code"] for r in model[DIM_SITE]], sorted(plants))
        self.assertEqual(len({r["site_key"] for r in model[DIM_SITE]}), 3)
        self.assertEqual(len({r["site_label"].casefold() for r in model[DIM_SITE]}), 3)

    def test_deterministic_outputs_and_unchanged_inputs(self):
        _, reports = self.fixture(1_000)
        # The BI report needs no raw target records.
        (reports / TARGET_CSV).unlink()
        before = {p.name: p.read_bytes() for p in reports.iterdir()}
        first = export_bi_model(reports, self.output)
        another = self.base / "another"
        self.assertEqual(export_bi_model(reports, another), first)
        self.assertEqual({p.name: p.read_bytes() for p in self.output.iterdir()},
                         {p.name: p.read_bytes() for p in another.iterdir()})
        self.assertEqual(before, {p.name: p.read_bytes() for p in reports.iterdir()})

    def test_existing_output_directory_is_protected(self):
        _, reports = self.fixture(1_000)
        self.output.mkdir()
        sentinel = self.output / "dim_site.csv"
        sentinel.write_text("existing output")
        with self.assertRaises(FileExistsError):
            export_bi_model(reports, self.output)
        self.assertEqual(sentinel.read_text(), "existing output")
        self.assertEqual(list(self.output.iterdir()), [sentinel])

    def test_missing_and_malformed_report_artifacts(self):
        _, reports = self.fixture(1_000)
        for name in (SUMMARY_JSON, RECONCILIATION_CSV, QUARANTINE_CSV):
            with self.subTest(name=name):
                path = reports / name
                original = path.read_bytes()
                path.unlink()
                with self.assertRaises(FileNotFoundError):
                    export_bi_model(reports, self.output)
                self.assertFalse(self.output.exists())
                path.write_bytes(b"bad header\n")
                with self.assertRaises(ValueError):
                    export_bi_model(reports, self.output)
                self.assertFalse(self.output.exists())
                path.write_bytes(original)

    def test_rejects_summary_mismatch_and_duplicate_json_key(self):
        _, reports = self.fixture(1_000)
        path = reports / SUMMARY_JSON
        original = path.read_text()
        summary = json.loads(original)
        # A summary that balances internally but disagrees with site totals.
        summary["source_rows"] += 1
        summary["target_rows"] += 1
        path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(ValueError, "Site totals differ"):
            export_bi_model(reports, self.output)
        self.assertFalse(self.output.exists())
        path.write_text(original.rstrip()[:-1] + ', "source_rows": 1010}')
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            export_bi_model(reports, self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_corrupted_site_and_quarantine_rows(self):
        _, reports = self.fixture(1_000)
        for filename, edits in (
            (RECONCILIATION_CSV, (
                lambda r: r.append(r[0].copy()),
                lambda r: r[0].update(row_variance="1"),
            )),
            (QUARANTINE_CSV, (
                lambda r: r.append(r[0].copy()),
                lambda r: r[0].update(issue_codes="UNKNOWN"),
                lambda r: r[0].update(issue_codes="DUPLICATE_RECORD;DUPLICATE_RECORD"),
                lambda r: r[0].update(stock_value_cents="123"),
                lambda r: r.pop(),
            )),
        ):
            path = reports / filename
            original = path.read_bytes()
            for edit in edits:
                with self.subTest(file=filename, edit=edit):
                    path.write_bytes(original)
                    change_csv(path, edit)
                    with self.assertRaises(ValueError):
                        export_bi_model(reports, self.output)
                    self.assertFalse(self.output.exists())
            path.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
