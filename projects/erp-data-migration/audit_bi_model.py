"""Audit imported ERP BI CSVs and produce an offline KPI acceptance matrix.

Compare exports to a completed synthetic migration report; do not rebuild the
tables with the exporter or execute DAX. No source or target record IDs appear
in the result. All input artifacts must belong to one non-concurrent run.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from build_dashboard import LABELS, METRICS, check_balance, integer, load_reports, percent, read_rows
from export_bi_model import DIM_RULE, DIM_SITE, FACT_EXCEPTIONS, FACT_MIGRATION, INPUT_FILES, TABLE_FIELDS
from migrate_inventory import QUARANTINE_CSV, QUARANTINE_FIELDS
from validate_inventory import RULES


def read_model(model: Path, sites: list[dict], expected_counts: Counter) -> tuple[dict, dict, dict]:
    """Read the actual four CSVs and prove their grain, keys and values."""
    expected_sites = {site["plant_code"]: site for site in sites}
    site_keys, plants = {}, set()
    for row in read_rows(model / DIM_SITE, TABLE_FIELDS[DIM_SITE]):
        key = integer(row["site_key"], "DimSite key")
        plant = row["plant_code"]
        if key <= 0 or key in site_keys or plant in plants:
            raise ValueError("DimSite: invalid or duplicate site key/plant")
        if plant not in expected_sites:
            raise ValueError("DimSite: unknown plant")
        label = f"{key} | {plant}" if plant.strip() else f"{key} | (blank site)"
        if row["site_label"] != label:
            raise ValueError("DimSite: unexpected site label")
        site_keys[key] = plant
        plants.add(plant)
    if site_keys != dict(enumerate(sorted(expected_sites), 1)):
        raise ValueError("DimSite: incomplete or incorrect snapshot key mapping")

    rules = {}
    for row in read_rows(model / DIM_RULE, TABLE_FIELDS[DIM_RULE]):
        code = row["rule_code"]
        if code in rules or code not in RULES:
            raise ValueError("DimRule: duplicate or unknown rule")
        rules[code] = row["rule_label"]
    if rules != LABELS:
        raise ValueError("DimRule: missing rule or incorrect label")

    migration = {}
    for row in read_rows(model / FACT_MIGRATION, TABLE_FIELDS[FACT_MIGRATION]):
        key = integer(row["site_key"], "FactMigration key")
        if key not in site_keys or key in migration:
            raise ValueError("FactMigration: orphan or duplicate site key")
        values = {field: integer(row[field], f"FactMigration {key}: {field}")
                  for field in METRICS}
        check_balance(values, f"FactMigration {key}")
        source = expected_sites[site_keys[key]]
        for field in METRICS:
            if values[field] != source[field]:
                raise ValueError(f"FactMigration {key}: {field} differs from report")
        migration[key] = values
    if migration.keys() != site_keys.keys():
        raise ValueError("FactMigration: missing site")

    exceptions = {}
    for row in read_rows(model / FACT_EXCEPTIONS, TABLE_FIELDS[FACT_EXCEPTIONS]):
        key = integer(row["site_key"], "FactExceptions site key")
        code = row["rule_code"]
        if key not in site_keys or code not in rules or (key, code) in exceptions:
            raise ValueError("FactExceptions: orphan key or duplicate site-rule pair")
        count = integer(row["issue_occurrences"], f"FactExceptions {key}/{code}")
        if not 0 <= count <= migration[key]["quarantine_rows"]:
            raise ValueError("FactExceptions: invalid occurrence count")
        if count != expected_counts[site_keys[key], code]:
            raise ValueError(f"FactExceptions {key}/{code}: count differs from quarantine")
        exceptions[key, code] = count
    if exceptions.keys() != {(key, code) for key in site_keys for code in RULES}:
        raise ValueError("FactExceptions: missing site-rule pair (including zero counts)")
    return site_keys, migration, exceptions


def display_rate(numerator: int, denominator: int) -> str | None:
    """Two-decimal percentage for comparison to visuals; null represents BLANK."""
    return percent(numerator, denominator) if denominator else None


def acceptance_matrix(site_keys: dict, migration: dict, exceptions: dict) -> list[dict]:
    """Evaluate the documented single-direction filter paths using imported facts.

    For each selected site set, migration totals are evaluated once, so a rule
    filter never changes the denominator. The matrix contains representative
    multi-selects, not an exponential enumeration of every possible subset.
    """
    keys = sorted(site_keys)
    site_scopes = [("all_sites", keys)]
    site_scopes.extend((f"site_{key}", [key]) for key in keys)
    if len(keys) >= 3:
        site_scopes.append(("first_two_sites", keys[:2]))
    site_scopes.append(("no_sites", []))
    rule_scopes = [("all_rules", list(RULES)),
                   *((code, [code]) for code in RULES),
                   ("first_two_rules", list(RULES[:2])), ("no_rules", [])]
    scenarios = []
    for site_scope, selection in site_scopes:
        totals = {field: sum(migration[key][field] for key in selection)
                  for field in METRICS}
        # DAX variance measures are differences of sums, not just imported
        # variance fields. Report both the aggregated and calculated checks.
        for measure, variance in (("rows", "row_variance"),
                                  ("units", "quantity_variance"),
                                  ("value_cents", "value_variance_cents")):
            difference = totals[f"source_{measure}"] - totals[f"target_{measure}"] - totals[f"quarantine_{measure}"]
            if difference != totals[variance] or difference:
                raise ValueError(f"{site_scope}: inconsistent {variance}")
        sites_with_variance = sum(
            any(migration[key][field] != 0 for field in
                ("row_variance", "quantity_variance", "value_variance_cents"))
            for key in selection
        )
        for rule_scope, selected_rules in rule_scopes:
            occurrences = sum(exceptions[key, code] for key in selection for code in selected_rules)
            scenarios.append({
                "site_scope": site_scope, "site_keys": selection,
                "rule_scope": rule_scope, "rule_codes": selected_rules,
                "metrics": {
                    **totals,
                    "load_rate_pct": display_rate(totals["target_rows"], totals["source_rows"]),
                    "quarantine_rate_pct": display_rate(totals["quarantine_rows"], totals["source_rows"]),
                    "rule_occurrences": occurrences,
                    "occurrences_per_quarantined_row_pct": display_rate(occurrences, totals["quarantine_rows"]),
                    "sites_with_variance": sites_with_variance,
                },
            })
    return scenarios


def audit_bi_model(report_dir: Path, model_dir: Path) -> dict:
    """Cross-check a saved export, then return reproducible acceptance values."""
    # Validate and count from the same private snapshot, without reading any
    # raw inventory inputs, re-exporting tables or altering the source files.
    with tempfile.TemporaryDirectory(prefix="erp-bi-audit-") as work:
        reports, model = Path(work) / "reports", Path(work) / "model"
        reports.mkdir()
        model.mkdir()
        for name in INPUT_FILES:
            shutil.copyfile(Path(report_dir) / name, reports / name)
        for name in TABLE_FIELDS:
            shutil.copyfile(Path(model_dir) / name, model / name)
        summary, sites, expected_rule_totals = load_reports(reports)
        expected_counts = Counter(
            (row["site_code"], code)
            for row in read_rows(reports / QUARANTINE_CSV, QUARANTINE_FIELDS)
            for code in row["issue_codes"].split(";")
        )
        site_keys, migration, exceptions = read_model(model, sites, expected_counts)

    scenarios = acceptance_matrix(site_keys, migration, exceptions)
    overall = scenarios[0]["metrics"]
    if any(overall[field] != summary[field] for field in METRICS):
        raise ValueError("All-site KPI totals differ from migration summary")
    if overall["rule_occurrences"] != sum(expected_rule_totals.values()):
        raise ValueError("All-rule occurrence total differs from report")
    return {
        "status": "passed",
        "scope": "offline CSV acceptance; not native Power BI or DAX validation",
        "table_rows": {DIM_SITE: len(site_keys), DIM_RULE: len(RULES),
                       FACT_MIGRATION: len(migration), FACT_EXCEPTIONS: len(exceptions)},
        "sites": [{"site_key": key, "plant_code": site_keys[key]} for key in sorted(site_keys)],
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports-dir", required=True, type=Path)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path,
                        help="Optional fresh JSON file; default prints to stdout")
    args = parser.parse_args()
    try:
        # Validate before opening a file. Exclusive creation protects existing
        # outputs (and dangling symlinks); rejected runs emit no success matrix.
        result = audit_bi_model(args.reports_dir, args.model_dir)
        rendered = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.output is None:
            print(rendered, end="")
        else:
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(rendered)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
