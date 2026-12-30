"""Acceptance checks on persisted BI facts, not the exporter's in-memory tables."""

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from audit_bi_model import audit_bi_model
from export_bi_model import DIM_RULE, DIM_SITE, FACT_EXCEPTIONS, FACT_MIGRATION, export_bi_model
from generate_data import INVENTORY_FIELDS, generate_files, generate_inventory, write_csv
from migrate_inventory import QUARANTINE_CSV, migrate_inventory
from validate_inventory import RULES


def rows(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def edit_csv(path, edit):
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields, records = reader.fieldnames, list(reader)
    edit(records)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def scenario(audit, site="all_sites", rule="all_rules"):
    return next(row["metrics"] for row in audit["scenarios"]
                if row["site_scope"] == site and row["rule_scope"] == rule)


class TestBIAudit(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.reports = self.base / "reports"
        self.model = self.base / "model"

    def generated(self, size):
        data = self.base / "data"
        generate_files(data, size, seed=42)
        migrate_inventory(data / "legacy_inventory.csv", self.reports)
        export_bi_model(self.reports, self.model)
        return data

    def custom(self, records):
        source = self.base / "legacy.csv"
        write_csv(source, INVENTORY_FIELDS, records)
        migrate_inventory(source, self.reports)
        export_bi_model(self.reports, self.model)

    def verify_generated(self, size):
        data = self.generated(size)
        audit = audit_bi_model(self.reports, self.model)
        self.assertEqual(audit["status"], "passed")
        self.assertEqual(audit["scenario_count"], 42)
        self.assertEqual(len(audit["scenarios"]), 42)
        # Independent oracle calculated from the original synthetic source
        # and injected-issue manifest, not from either report or BI facts.
        manifest = defaultdict(list)
        for issue in rows(data / "expected_issues.csv"):
            manifest[int(issue["source_row_number"])].append(issue["issue_code"])
        populations, issues = defaultdict(Counter), Counter()
        with (data / "legacy_inventory.csv").open(newline="", encoding="utf-8") as handle:
            for ordinal, source in enumerate(csv.DictReader(handle), 1):
                plant = source["site_code"]
                units = int(source["quantity_on_hand"])
                cents = int(Decimal(source["unit_cost_eur"]) * 100) * units
                population = "quarantine" if ordinal in manifest else "target"
                for prefix in ("source", population):
                    populations[plant][f"{prefix}_rows"] += 1
                    populations[plant][f"{prefix}_units"] += units
                    populations[plant][f"{prefix}_value_cents"] += cents
                for rule in manifest[ordinal]:
                    issues[plant, rule] += 1
        sites = {row["site_key"]: row["plant_code"] for row in audit["sites"]}
        for item in audit["scenarios"]:
            selected = [sites[key] for key in item["site_keys"]]
            metrics = item["metrics"]
            for prefix in ("source", "target", "quarantine"):
                for measure in ("rows", "units", "value_cents"):
                    key = f"{prefix}_{measure}"
                    self.assertEqual(metrics[key], sum(populations[p][key] for p in selected))
            self.assertEqual(metrics["rule_occurrences"],
                             sum(issues[p, r] for p in selected for r in item["rule_codes"]))
            self.assertEqual([metrics[key] for key in ("row_variance", "quantity_variance",
                                                      "value_variance_cents", "sites_with_variance")],
                             [0, 0, 0, 0])
        overall = scenario(audit)
        defects = size // 100
        self.assertEqual([overall[k] for k in ("source_rows", "target_rows", "quarantine_rows")],
                         [size + defects, size - 2 * defects, 3 * defects])
        self.assertEqual(overall["load_rate_pct"], "97.03%")
        self.assertEqual(overall["occurrences_per_quarantined_row_pct"], "100.00%")
        self.assertEqual(scenario(audit, rule="no_rules")["rule_occurrences"], 0)
        self.assertEqual(scenario(audit, rule="no_rules")["quarantine_rows"], 3 * defects)
        self.assertIsNone(scenario(audit, site="no_sites")["load_rate_pct"])

    def test_baseline_1000(self):
        self.verify_generated(1_000)

    def test_baseline_100000(self):
        self.verify_generated(100_000)

    def test_weighted_rate_and_overlapping_rules(self):
        clean, _, _ = generate_inventory(4)
        valid = dict(clean[0], site_code="A", quantity_on_hand="3", unit_cost_eur="0.05")
        self.custom([valid, dict(valid, quantity_on_hand="-2", item_code=" "),
                     dict(valid, quantity_on_hand="0"), dict(clean[3], site_code="B")])
        audit = audit_bi_model(self.reports, self.model)
        overall, a, b = scenario(audit), scenario(audit, "site_1"), scenario(audit, "site_2")
        self.assertEqual(overall["load_rate_pct"], "50.00%")
        self.assertEqual(a["load_rate_pct"], "33.33%")
        self.assertEqual(b["load_rate_pct"], "100.00%")
        self.assertEqual(a["quarantine_value_cents"], -10)
        self.assertEqual(overall["quarantine_rows"], 2)
        self.assertEqual(overall["rule_occurrences"], 4)
        self.assertEqual(overall["occurrences_per_quarantined_row_pct"], "200.00%")
        for code, count in zip(RULES, (1, 1, 2)):
            selected = scenario(audit, rule=code)
            self.assertEqual(selected["rule_occurrences"], count)
            self.assertEqual(selected["quarantine_rows"], 2)
            self.assertEqual(selected["load_rate_pct"], "50.00%")
        self.assertEqual(scenario(audit, rule="first_two_rules")["rule_occurrences"], 2)
        self.assertIsNone(b["occurrences_per_quarantined_row_pct"])

    def test_empty_snapshot(self):
        self.custom([])
        audit = audit_bi_model(self.reports, self.model)
        self.assertEqual(audit["sites"], [])
        for item in audit["scenarios"]:
            metrics = item["metrics"]
            self.assertEqual(metrics["source_rows"], 0)
            self.assertEqual(metrics["rule_occurrences"], 0)
            for name in ("load_rate_pct", "quarantine_rate_pct", "occurrences_per_quarantined_row_pct"):
                self.assertIsNone(metrics[name])

    def test_zero_occurrences_must_be_materialized(self):
        clean, _, _ = generate_inventory(3)
        self.custom(clean)
        audit = audit_bi_model(self.reports, self.model)
        self.assertEqual(scenario(audit)["load_rate_pct"], "100.00%")
        self.assertIsNone(scenario(audit)["occurrences_per_quarantined_row_pct"])
        path = self.model / FACT_EXCEPTIONS
        self.assertTrue(all(r["issue_occurrences"] == "0" for r in rows(path)))
        edit_csv(path, lambda r: r.pop())
        with self.assertRaisesRegex(ValueError, "missing site-rule pair"):
            audit_bi_model(self.reports, self.model)

    def test_all_rejected_snapshot(self):
        clean, _, _ = generate_inventory(3)
        self.custom([dict(row, item_code="") for row in clean])
        metrics = scenario(audit_bi_model(self.reports, self.model))
        self.assertEqual(metrics["load_rate_pct"], "0.00%")
        self.assertEqual(metrics["quarantine_rate_pct"], "100.00%")
        self.assertEqual(metrics["quarantine_rows"], 3)
        self.assertEqual(metrics["occurrences_per_quarantined_row_pct"], "100.00%")

    def test_site_labels_blank_and_case_variants(self):
        clean, _, _ = generate_inventory(3)
        self.custom([dict(row, site_code=plant) for row, plant in zip(clean, ("", "SITE", "site"))])
        audit = audit_bi_model(self.reports, self.model)
        self.assertEqual([site["plant_code"] for site in audit["sites"]], ["", "SITE", "site"])
        self.assertEqual(scenario(audit, "first_two_sites")["source_rows"], 2)

    def test_rejects_missing_artifacts_and_malformed_header(self):
        self.generated(1_000)
        for name in (DIM_SITE, DIM_RULE, FACT_MIGRATION, FACT_EXCEPTIONS):
            with self.subTest(file=name):
                path = self.model / name
                original = path.read_bytes()
                path.unlink()
                with self.assertRaises(FileNotFoundError):
                    audit_bi_model(self.reports, self.model)
                path.write_text("bad,header\n")
                with self.assertRaisesRegex(ValueError, "unexpected header"):
                    audit_bi_model(self.reports, self.model)
                path.write_bytes(original)

    def test_rejects_duplicate_or_orphan_keys_missing_zero_rows_and_bad_types(self):
        self.generated(1_000)
        for name, edits in (
            (DIM_SITE, (lambda r: r.append(r[0].copy()), lambda r: r[0].update(site_key="0"),
                        lambda r: r[0].update(site_label="wrong"), lambda r: r.pop())),
            (DIM_RULE, (lambda r: r.append(r[0].copy()), lambda r: r[0].update(rule_label="wrong"),
                        lambda r: r.pop())),
            (FACT_MIGRATION, (lambda r: r.append(r[0].copy()), lambda r: r[0].update(site_key="999"),
                              lambda r: r[0].update(source_rows="1.0"), lambda r: r.pop())),
            (FACT_EXCEPTIONS, (lambda r: r.append(r[0].copy()), lambda r: r[0].update(site_key="999"),
                               lambda r: r[0].update(rule_code="UNKNOWN"),
                               lambda r: r[0].update(issue_occurrences="-1"), lambda r: r.pop())),
        ):
            path = self.model / name
            original = path.read_bytes()
            for edit in edits:
                with self.subTest(table=name, edit=edit):
                    path.write_bytes(original)
                    edit_csv(path, edit)
                    with self.assertRaises(ValueError):
                        audit_bi_model(self.reports, self.model)
            path.write_bytes(original)

    def test_rejects_offsetting_cent_drift_and_rule_drift(self):
        self.generated(1_000)
        path = self.model / FACT_MIGRATION
        original = path.read_bytes()

        def move_cent(records):
            # Grand totals and per-site balance remain correct, but values
            # have moved between sites.
            for field in ("source_value_cents", "target_value_cents"):
                records[0][field] = str(int(records[0][field]) + 1)
                records[1][field] = str(int(records[1][field]) - 1)
        edit_csv(path, move_cent)
        with self.assertRaisesRegex(ValueError, "differs from report"):
            audit_bi_model(self.reports, self.model)
        path.write_bytes(original)
        path = self.model / FACT_EXCEPTIONS

        def move_occurrence(records):
            # Same rule total and batch occurrence count; wrong site.
            donors = [r for r in records if int(r["issue_occurrences"]) > 0]
            donor = donors[0]
            receiver = next(r for r in records if r["rule_code"] == donor["rule_code"]
                            and r["site_key"] != donor["site_key"])
            donor["issue_occurrences"] = str(int(donor["issue_occurrences"]) - 1)
            receiver["issue_occurrences"] = str(int(receiver["issue_occurrences"]) + 1)
        edit_csv(path, move_occurrence)
        with self.assertRaisesRegex(ValueError, "differs from quarantine"):
            audit_bi_model(self.reports, self.model)

    def test_rejects_corrupted_source_quarantine(self):
        self.generated(1_000)
        edit_csv(self.reports / QUARANTINE_CSV, lambda r: r[0].update(issue_codes="UNKNOWN"))
        with self.assertRaises(ValueError):
            audit_bi_model(self.reports, self.model)

    def test_cli_deterministic_exclusive_output_and_no_output_on_failure(self):
        self.generated(1_000)
        before = {p: p.read_bytes() for folder in (self.model, self.reports) for p in folder.iterdir()}
        cmd = [sys.executable, str(PROJECT / "audit_bi_model.py"), "--reports-dir", str(self.reports),
               "--model-dir", str(self.model)]
        first = subprocess.run(cmd, check=True, capture_output=True)
        second = subprocess.run(cmd, check=True, capture_output=True)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(json.loads(first.stdout), audit_bi_model(self.reports, self.model))
        output = self.base / "audit.json"
        subprocess.run([*cmd, "--output", str(output)], check=True, capture_output=True)
        self.assertEqual(output.read_bytes(), first.stdout)
        failed = subprocess.run([*cmd, "--output", str(output)], capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(output.read_bytes(), first.stdout)
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        (self.model / FACT_EXCEPTIONS).unlink()
        rejected = self.base / "rejected.json"
        failed = subprocess.run([*cmd, "--output", str(rejected)], capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse(rejected.exists())
        self.assertEqual(failed.stdout, b"")


if __name__ == "__main__":
    unittest.main()
