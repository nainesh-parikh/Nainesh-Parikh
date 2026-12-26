"""Export validated synthetic ERP migration reports as a Power BI-ready model."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from build_dashboard import LABELS, METRICS, load_reports, percent, read_rows
from migrate_inventory import QUARANTINE_CSV, QUARANTINE_FIELDS, RECONCILIATION_CSV, SUMMARY_JSON
from validate_inventory import RULES

DIM_SITE = "dim_site.csv"
DIM_RULE = "dim_rule.csv"
FACT_MIGRATION = "fact_migration.csv"
FACT_EXCEPTIONS = "fact_exceptions.csv"

TABLE_FIELDS = {
    DIM_SITE: ("site_key", "plant_code", "site_label"),
    DIM_RULE: ("rule_code", "rule_label"),
    FACT_MIGRATION: ("site_key", *METRICS),
    FACT_EXCEPTIONS: ("site_key", "rule_code", "issue_occurrences"),
}
INPUT_FILES = (SUMMARY_JSON, RECONCILIATION_CSV, QUARANTINE_CSV)


def prepare_model(report_dir: Path) -> tuple[dict, dict]:
    """Build four tables from a private temporary copy of three report files.

    Both validation and grouping use the same copied artifacts, preventing a
    second pass over an independently edited quarantine file. The report
    folder must contain one completed migration run, not concurrent writers.
    No raw target records, record identifiers or employer data are exported.
    """
    with tempfile.TemporaryDirectory(prefix="erp-bi-input-") as work:
        snapshot = Path(work)
        for name in INPUT_FILES:
            shutil.copyfile(report_dir / name, snapshot / name)
        summary, sites, expected_issues = load_reports(snapshot)
        # load_reports already validates each quarantine row, site, reason,
        # unique source ordinal, exact valuation and all site/batch totals.
        occurrences = Counter()
        for row in read_rows(snapshot / QUARANTINE_CSV, QUARANTINE_FIELDS):
            for code in row["issue_codes"].split(";"):
                occurrences[row["site_code"], code] += 1

    tables = {name: [] for name in TABLE_FIELDS}
    for key, site in enumerate(sites, 1):
        plant = site["plant_code"]
        # Integer keys are unique and reproducible within this snapshot,
        # including a blank or case-variant plant code imported as text.
        label = f"{key} | {plant}" if plant.strip() else f"{key} | (blank site)"
        tables[DIM_SITE].append((key, plant, label))
        tables[FACT_MIGRATION].append((key, *(site[field] for field in METRICS)))
        for rule in RULES:
            count = occurrences[plant, rule]
            if count > site["quarantine_rows"]:
                raise ValueError(f"Rule {rule} exceeds quarantined rows at site {plant}")
            tables[FACT_EXCEPTIONS].append((key, rule, count))

    tables[DIM_RULE] = [(rule, LABELS[rule]) for rule in RULES]

    # Reconcile the export itself independently of the source report ordering.
    for index, field in enumerate(METRICS, 1):
        if sum(row[index] for row in tables[FACT_MIGRATION]) != summary[field]:
            raise ValueError(f"Exported migration totals differ: {field}")
    exported_counts = dict.fromkeys(RULES, 0)
    for _, code, count in tables[FACT_EXCEPTIONS]:
        exported_counts[code] += count
    if exported_counts != expected_issues:
        raise ValueError("Exported rule totals differ from validated report")

    metrics = {
        "source_rows": summary["source_rows"],
        "loaded_rows": summary["target_rows"],
        "quarantined_rows": summary["quarantine_rows"],
        "load_rate": percent(summary["target_rows"], summary["source_rows"]),
        "rule_occurrences": sum(exported_counts.values()),
        "rule_counts": exported_counts,
        "row_variance": summary["row_variance"],
        "quantity_variance": summary["quantity_variance"],
        "value_variance_cents": summary["value_variance_cents"],
        "table_rows": {name: len(rows) for name, rows in tables.items()},
    }
    return tables, metrics


def export_bi_model(report_dir: Path, output_dir: Path) -> dict:
    """Write all four tables only after validation; refuse an existing directory."""
    report_dir, output_dir = Path(report_dir), Path(output_dir)
    if output_dir.exists() or output_dir.is_symlink():
        raise FileExistsError("BI output directory already exists; choose a fresh directory")
    tables, metrics = prepare_model(report_dir)
    # Exclusive directory creation also prevents overwriting a concurrent run.
    output_dir.mkdir(parents=True, exist_ok=False)
    created = []
    try:
        for name, fields in TABLE_FIELDS.items():
            path = output_dir / name
            with path.open("x", encoding="utf-8", newline="") as handle:
                created.append(path)
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(fields)
                writer.writerows(tables[name])
    except OSError:
        # Remove only artifacts created by this invocation, never input files.
        for path in created:
            path.unlink(missing_ok=True)
        output_dir.rmdir()
        raise
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path,
                        help="Fresh directory for the four CSV tables")
    args = parser.parse_args()
    try:
        result = export_bi_model(args.reports_dir, args.output_dir)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
