"""Exercise the acceptance exchange; supplied grids are simulated, not DAX output."""

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from audit_bi_model import audit_bi_model
from export_bi_model import DIM_SITE, export_bi_model
from generate_data import INVENTORY_FIELDS, generate_files, generate_inventory, write_csv
from migrate_inventory import migrate_inventory
from powerbi_acceptance_exchange import (
    BLANK, FIELDS, INTEGER_MEASURES, RATE_MEASURES, audit_fingerprint,
    generate_query, verify_results,
)
from validate_inventory import RULES


def simulated_grid(audit):
    """Construct an expected grid solely to test the parser/verifier contract."""
    return [dict(audit_sha256=audit_fingerprint(audit), site_scope=item["site_scope"],
                 rule_scope=item["rule_scope"], **{
                     key: BLANK if value is None else str(value)
                     for key, value in item["metrics"].items()
                 }) for item in audit["scenarios"]]


class TestAcceptanceExchange(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.reports = self.base / "reports"
        self.model = self.base / "model"
        self.results = self.base / "grid.tsv"

    def baseline(self, count=1000):
        data = self.base / "data"
        generate_files(data, count, seed=42)
        migrate_inventory(data / "legacy_inventory.csv", self.reports)
        export_bi_model(self.reports, self.model)
        return audit_bi_model(self.reports, self.model)

    def custom(self, records):
        source = self.base / "legacy.csv"
        write_csv(source, INVENTORY_FIELDS, records)
        migrate_inventory(source, self.reports)
        export_bi_model(self.reports, self.model)
        return audit_bi_model(self.reports, self.model)

    def write_grid(self, records, fields=FIELDS, delimiter="\t", brackets=False):
        with self.results.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle, delimiter=delimiter)
            writer.writerow([f"[{field}]" if brackets else field for field in fields])
            writer.writerows([[row[field] for field in fields] for row in records])

    def test_query_covers_all_scopes_and_installed_measure_names(self):
        audit = self.baseline()
        query = generate_query(audit)
        self.assertEqual(query, generate_query(audit_bi_model(self.reports, self.model)))
        self.assertEqual(query.count("ROW(\n"), 42)
        self.assertEqual(query.count("CALCULATETABLE("), 41)
        self.assertEqual(query.count("EVALUATE\n"), 1)
        self.assertNotIn("DEFINE", query)
        self.assertNotIn("30983680411556", query)  # No expected metric values embedded.
        self.assertIn('TREATAS({1, 2}, DimSite[site_key])', query)
        self.assertIn('TREATAS({"MISSING_ITEM_CODE", "NEGATIVE_QUANTITY"}, DimRule[rule_code])', query)
        self.assertEqual(query.count("FILTER(ALL(DimSite[site_key]), FALSE())"), 6)
        self.assertEqual(query.count("FILTER(ALL(DimRule[rule_code]), FALSE())"), 7)
        self.assertEqual(query.count("TREATAS("), 30 + 28)  # 5 site scopes x 6, 4 rule scopes x 7.
        for field, measure in INTEGER_MEASURES.items():
            self.assertEqual(query.count(f'"{field}", [{measure}]'), 42)
        for field, measure in RATE_MEASURES.items():
            self.assertEqual(query.count(f'"{field}", IF(ISBLANK([{measure}]), "BLANK", '
                                         f'FORMAT([{measure}], "0.00%", "en-US"))'), 42)
        for item in audit["scenarios"]:
            self.assertIn(f'"site_scope", "{item["site_scope"]}",\n            '
                          f'"rule_scope", "{item["rule_scope"]}"', query)
        # The unfiltered row is not wrapped in a filter or a hardcoded list of all keys.
        self.assertTrue(query.split("UNION(\n    ", 1)[1].startswith("ROW("))
        self.assertEqual(set(INTEGER_MEASURES) | set(RATE_MEASURES), set(audit["scenarios"][0]["metrics"]))

    def test_1000_tsv_bom_bracket_headers_and_reversed_rows(self):
        audit = self.baseline()
        records = simulated_grid(audit)
        self.write_grid(records[::-1], fields=FIELDS[::-1], brackets=True)
        result = verify_results(audit, self.results)
        self.assertEqual(result["scenario_count"], 42)
        self.assertEqual(result["metric_cells_checked"], 714)
        self.assertEqual(result["audit_sha256"], audit_fingerprint(audit))
        self.assertEqual(records[0]["source_rows"], "1010")
        self.assertEqual(records[0]["target_rows"], "980")
        self.assertEqual(records[0]["quarantine_rows"], "30")
        self.assertEqual(records[0]["load_rate_pct"], "97.03%")

    def test_100000_csv_exact_cents_and_cent_drift(self):
        audit = self.baseline(100000)
        records = simulated_grid(audit)
        self.assertEqual(len(records), 42)
        self.assertEqual(records[0]["source_value_cents"], "30983680411556")
        self.assertEqual(records[0]["target_value_cents"], "30355480506439")
        self.assertEqual(records[0]["quarantine_value_cents"], "628199905117")
        self.assertEqual(generate_query(audit).count("ROW(\n"), 42)
        self.write_grid(records, delimiter=",")
        self.assertEqual(verify_results(audit, self.results, ",")["metric_cells_checked"], 714)
        # One cent shifted even though still displayed to the same approximate EUR amount.
        records[0]["source_value_cents"] = str(int(records[0]["source_value_cents"]) + 1)
        self.write_grid(records, delimiter=",")
        with self.assertRaisesRegex(ValueError, "source_value_cents.*expected"):
            verify_results(audit, self.results, ",")

    def test_overlap_blank_and_signed_values(self):
        clean, _, _ = generate_inventory(4)
        valid = dict(clean[0], site_code="A", quantity_on_hand="3", unit_cost_eur="0.05")
        audit = self.custom([valid, dict(valid, quantity_on_hand="-2", item_code=" "),
                             dict(valid, quantity_on_hand="0"), dict(clean[3], site_code="B")])
        records = simulated_grid(audit)
        self.assertEqual(records[0]["occurrences_per_quarantined_row_pct"], "200.00%")
        self.assertEqual(records[0]["quarantine_value_cents"], "-10")
        one_rule = next(r for r in records if r["site_scope"] == "all_sites" and r["rule_scope"] == RULES[0])
        self.assertEqual(one_rule["quarantine_rows"], "2")
        self.assertEqual(one_rule["occurrences_per_quarantined_row_pct"], "50.00%")
        site_b = next(r for r in records if r["site_scope"] == "site_2" and r["rule_scope"] == "all_rules")
        self.assertEqual(site_b["occurrences_per_quarantined_row_pct"], BLANK)
        self.write_grid(records)
        self.assertEqual(verify_results(audit, self.results)["scenario_count"], len(records))
        # Incorrect bidirectional rule filter reduces the denominator.
        one_rule["quarantine_rows"] = "1"
        one_rule["occurrences_per_quarantined_row_pct"] = "100.00%"
        self.write_grid(records)
        with self.assertRaisesRegex(ValueError, "quarantine_rows.*expected"):
            verify_results(audit, self.results)

    def test_empty_snapshot_and_zero_not_blank(self):
        audit = self.custom([])
        records = simulated_grid(audit)
        self.assertEqual(len(records), 12)
        self.assertEqual(generate_query(audit).count("ROW(\n"), 12)
        self.assertTrue(all(row["load_rate_pct"] == BLANK for row in records))
        self.assertTrue(all(row["source_rows"] == "0" for row in records))
        self.write_grid(records)
        self.assertEqual(verify_results(audit, self.results)["scenario_count"], 12)
        records[0]["load_rate_pct"] = "0.00%"
        self.write_grid(records)
        with self.assertRaisesRegex(ValueError, "expected BLANK"):
            verify_results(audit, self.results)
        records[0]["load_rate_pct"] = BLANK
        records[0]["source_rows"] = ""
        self.write_grid(records)
        with self.assertRaisesRegex(ValueError, "expected a signed 64-bit integer"):
            verify_results(audit, self.results)

    def test_zero_rate_must_not_be_blank(self):
        clean, _, _ = generate_inventory(3)
        audit = self.custom([dict(row, item_code="") for row in clean])
        records = simulated_grid(audit)
        self.assertEqual(records[0]["load_rate_pct"], "0.00%")
        self.assertEqual(records[0]["quarantine_rate_pct"], "100.00%")
        self.write_grid(records)
        verify_results(audit, self.results)
        records[0]["load_rate_pct"] = BLANK
        self.write_grid(records)
        with self.assertRaisesRegex(ValueError, "expected 0.00%"):
            verify_results(audit, self.results)

    def test_rejects_missing_duplicate_unknown_and_stale_scenarios(self):
        audit = self.baseline()
        records = simulated_grid(audit)
        for invalid, reason in (
            (records[:-1], "missing 1 scenarios"),
            (records + [records[0]], "duplicate scenario"),
            ([dict(records[0], rule_scope="unexpected")] + records[1:], "unexpected scenario"),
            ([dict(records[0], audit_sha256="0" * 64)] + records[1:], "fingerprint mismatch"),
            ([dict(records[0], site_scope="site_1")] + records[1:], "expected"),
        ):
            with self.subTest(reason=reason):
                self.write_grid(invalid)
                with self.assertRaisesRegex(ValueError, reason):
                    verify_results(audit, self.results)

    def test_rejects_malformed_headers_rows_and_cells(self):
        audit = self.baseline()
        records = simulated_grid(audit)
        for fields in (FIELDS[:-1], FIELDS[:-1] + (FIELDS[0],), FIELDS + (FIELDS[-1],)):
            with self.subTest(fields=fields):
                self.write_grid(records, fields=fields)
                with self.assertRaisesRegex(ValueError, "column"):
                    verify_results(audit, self.results)
        for field, value in (("source_rows", "1010.0"), ("source_rows", "1,010"),
                             ("source_value_cents", "1e10"), ("load_rate_pct", "97.03"),
                             ("load_rate_pct", "97.04%")):
            with self.subTest(field=field, value=value):
                self.write_grid([dict(records[0], **{field: value})] + records[1:])
                with self.assertRaises(ValueError):
                    verify_results(audit, self.results)
        self.results.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing header"):
            verify_results(audit, self.results)
        self.write_grid(records)
        with self.results.open("a", encoding="utf-8") as handle:
            handle.write("bad\trow\n")
        with self.assertRaisesRegex(ValueError, "incorrect number of columns"):
            verify_results(audit, self.results)
        self.write_grid(records)
        with self.results.open("a", encoding="utf-8") as handle:
            handle.write('"unterminated')
        with self.assertRaises(csv.Error):
            verify_results(audit, self.results)

    def test_cli_fresh_audit_output_protection_and_no_success_on_failure(self):
        audit = self.baseline()
        self.write_grid(simulated_grid(audit))
        args = ["--reports-dir", str(self.reports), "--model-dir", str(self.model)]
        script = [sys.executable, str(PROJECT / "powerbi_acceptance_exchange.py")]
        inputs_before = {p: p.read_bytes() for folder in (self.reports, self.model) for p in folder.iterdir()}
        query = self.base / "query.dax"
        cmd = [*script, "generate", *args, "--output", str(query)]
        subprocess.run(cmd, check=True, capture_output=True)
        self.assertEqual(query.read_text(), generate_query(audit))
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.assertEqual(query.read_text(), generate_query(audit))
        verify = [*script, "verify", *args, "--results", str(self.results)]
        report = self.base / "verified.json"
        subprocess.run([*verify, "--output", str(report)], check=True, capture_output=True)
        self.assertEqual(json.loads(report.read_text())["metric_cells_checked"], 714)
        previous = report.read_bytes()
        self.assertNotEqual(subprocess.run([*verify, "--output", str(report)], capture_output=True).returncode, 0)
        self.assertEqual(report.read_bytes(), previous)
        self.assertEqual(inputs_before, {p: p.read_bytes() for p in inputs_before})
        self.write_grid(simulated_grid(audit)[:-1])
        rejected = self.base / "rejected.json"
        bad = subprocess.run([*verify, "--output", str(rejected)], capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(rejected.exists())
        self.assertEqual(bad.stdout, b"")
        self.write_grid(simulated_grid(audit))
        (self.model / DIM_SITE).write_text("invalid\n")
        bad = subprocess.run(verify, capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(bad.stdout, b"")
        bad = subprocess.run([*script, "generate", *args, "--output", str(rejected)], capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(rejected.exists())


if __name__ == "__main__":
    unittest.main()
