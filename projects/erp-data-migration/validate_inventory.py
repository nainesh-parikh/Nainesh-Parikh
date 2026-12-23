"""Validate a synthetic legacy inventory CSV using SQLite and export reports."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
from pathlib import Path

from generate_data import INVENTORY_FIELDS

EXCEPTION_FIELDS = ("source_row_number", "record_id", "issue_code", "field")
RULES = ("MISSING_ITEM_CODE", "NEGATIVE_QUANTITY", "DUPLICATE_RECORD")
SQL_PATH = Path(__file__).resolve().parent / "sql" / "validation.sql"
EXCEPTIONS_CSV = "inventory_exceptions.csv"
SUMMARY_JSON = "validation_summary.json"


def staged_records(source: Path):
    """Yield typed staging records; fail closed on invalid input structure."""
    with source.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        if tuple(next(reader, ())) != INVENTORY_FIELDS:
            raise ValueError(f"Expected CSV header: {', '.join(INVENTORY_FIELDS)}")
        for row_number, row in enumerate(reader, 1):
            if len(row) != len(INVENTORY_FIELDS):
                raise ValueError(f"Data row {row_number}: incorrect number of fields")
            if not row[0].strip():
                raise ValueError(f"Data row {row_number}: record_id must not be blank")

            # SQLite CAST can turn malformed texts into zero. Reject them
            # before staging instead of silently treating them as valid stock.
            quantity_text = row[4].strip()
            if not re.fullmatch(r"[+-]?[0-9]+", quantity_text):
                raise ValueError(f"Data row {row_number}: quantity must be an integer")
            quantity = int(quantity_text)
            if not -(2**63) <= quantity <= 2**63 - 1:
                raise ValueError(f"Data row {row_number}: quantity exceeds SQLite integer range")
            yield (row_number, *row[:4], quantity, *row[5:])


def validate_inventory(source: Path, output_dir: Path) -> dict:
    """Stage input, evaluate rules, and write deterministic exception reports.

    No clean reference CSV or expected-issues manifest is read. A passing row
    means only that none of the implemented rules was triggered.
    """
    source, output_dir = Path(source), Path(output_dir)
    exception_path = output_dir / EXCEPTIONS_CSV
    summary_path = output_dir / SUMMARY_JSON
    if exception_path.exists() or summary_path.exists():
        raise FileExistsError("Validation reports already exist; choose a fresh output directory")

    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript(SQL_PATH.read_text(encoding="utf-8"))
        with connection:
            connection.executemany(
                "INSERT INTO inventory_staging VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                staged_records(source),
            )
            # Materialize once so counts and the CSV describe the same result.
            connection.execute(
                "CREATE TEMP TABLE exception_results AS "
                "SELECT * FROM inventory_exceptions"
            )

        source_rows = connection.execute(
            "SELECT COUNT(*) FROM inventory_staging"
        ).fetchone()[0]
        exception_count, rejected_rows = connection.execute(
            "SELECT COUNT(*), COUNT(DISTINCT source_row_number) "
            "FROM exception_results"
        ).fetchone()
        issue_counts = dict.fromkeys(RULES, 0)
        issue_counts.update(connection.execute(
            "SELECT issue_code, COUNT(*) FROM exception_results GROUP BY issue_code"
        ))
        summary = {
            "source_rows": source_rows,
            "accepted_rows": source_rows - rejected_rows,
            "rejected_rows": rejected_rows,
            "exception_count": exception_count,
            "issue_counts": issue_counts,
        }

        # Do not create report files for malformed input.
        output_dir.mkdir(parents=True, exist_ok=True)
        with exception_path.open("x", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(EXCEPTION_FIELDS)
            writer.writerows(connection.execute(
                "SELECT source_row_number, record_id, issue_code, field "
                "FROM exception_results ORDER BY source_row_number, issue_code"
            ))
        with summary_path.open("x", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=2, sort_keys=True)
            handle.write("\n")
        return summary
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Legacy inventory CSV")
    parser.add_argument("--output-dir", type=Path, required=True, help="Fresh report directory")
    args = parser.parse_args()
    try:
        summary = validate_inventory(args.input, args.output_dir)
    except (ValueError, OSError, csv.Error, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
