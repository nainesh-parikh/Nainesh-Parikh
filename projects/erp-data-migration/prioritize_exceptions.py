"""Prioritize synthetic ERP quarantine records for human review, never release."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from build_dashboard import load_reports, read_rows
from migrate_inventory import QUARANTINE_CSV, QUARANTINE_FIELDS, RECONCILIATION_CSV, SUMMARY_JSON
from validate_inventory import RULES

QUEUE_FIELDS = (
    "rank", "priority", "source_row_number", "site_code", "issue_codes",
    "rule_count", "signed_value_cents", "absolute_value_cents",
)
INPUT_FILES = (SUMMARY_JSON, RECONCILIATION_CSV, QUARANTINE_CSV)


def prepare_queue(report_dir: Path) -> tuple[list[dict], dict]:
    """Cross-check a completed report snapshot, then rank every rejected row.

    Multiple rule failures take priority, followed by absolute simulated value
    and ascending source ordinal. These are review heuristics, not estimates
    of financial loss, real business severity or migration approval.
    """
    with tempfile.TemporaryDirectory(prefix="erp-triage-input-") as work:
        snapshot = Path(work)
        for name in INPUT_FILES:
            shutil.copyfile(report_dir / name, snapshot / name)
        summary, _, expected_issues = load_reports(snapshot)
        queue = []
        for record in read_rows(snapshot / QUARANTINE_CSV, QUARANTINE_FIELDS):
            codes = sorted(record["issue_codes"].split(";"))
            value = int(record["stock_value_cents"])
            count = len(codes)
            queue.append({
                "priority": "MULTI_RULE" if count > 1 else "SINGLE_RULE",
                "source_row_number": int(record["source_row_number"]),
                "site_code": record["site_code"],
                "issue_codes": ";".join(codes),
                "rule_count": count,
                "signed_value_cents": value,
                "absolute_value_cents": abs(value),
            })

    queue.sort(key=lambda row: (-row["rule_count"], -row["absolute_value_cents"],
                                row["source_row_number"]))
    rule_counts = dict.fromkeys(RULES, 0)
    priorities = Counter()
    for rank, row in enumerate(queue, 1):
        row["rank"] = rank
        priorities[row["priority"]] += 1
        for code in row["issue_codes"].split(";"):
            rule_counts[code] += 1

    if (len(queue) != summary["quarantine_rows"] or rule_counts != expected_issues
            or sum(row["signed_value_cents"] for row in queue) != summary["quarantine_value_cents"]):
        raise ValueError("Triage queue differs from validated quarantine evidence")

    return queue, {
        "quarantined_rows": len(queue),
        "multi_rule_rows": priorities["MULTI_RULE"],
        "single_rule_rows": priorities["SINGLE_RULE"],
        "rule_occurrences": sum(rule_counts.values()),
        "rule_counts": rule_counts,
        "signed_value_cents": summary["quarantine_value_cents"],
        "absolute_value_cents": sum(row["absolute_value_cents"] for row in queue),
        "currency": "EUR",
    }


def prioritize_exceptions(report_dir: Path, output: Path) -> dict:
    """Write a one-row-per-rejected-record queue after validation; never overwrite."""
    report_dir, output = Path(report_dir), Path(output)
    if output.exists() or output.is_symlink():
        raise FileExistsError("Triage output already exists; choose a fresh filename")
    queue, metrics = prepare_queue(report_dir)
    output.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with output.open("x", encoding="utf-8", newline="") as handle:
            created = True
            writer = csv.DictWriter(handle, fieldnames=QUEUE_FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(queue)
    except OSError:
        if created:
            output.unlink(missing_ok=True)
        raise
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New queue CSV")
    args = parser.parse_args()
    try:
        result = prioritize_exceptions(args.reports_dir, args.output)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
