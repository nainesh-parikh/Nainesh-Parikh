"""Simulate ERP inventory migration with quarantine and exact EUR reconciliation."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
from pathlib import Path

from generate_data import INVENTORY_FIELDS
from validate_inventory import SQL_PATH as VALIDATION_SQL_PATH, staged_records

MIGRATION_SQL_PATH = Path(__file__).resolve().parent / "sql" / "migration.sql"
MAX_SQLITE_INT = 2**63 - 1
TARGET_FIELDS = (
    "source_row_number", "inventory_id", "plant_code", "storage_location",
    "sku", "on_hand_units", "unit_cost_cents", "stock_value_cents",
    "stock_uom", "source_last_updated",
)
QUARANTINE_FIELDS = (
    "source_row_number", *INVENTORY_FIELDS, "unit_cost_cents",
    "stock_value_cents", "issue_codes",
)
RECONCILIATION_FIELDS = (
    "plant_code", "source_rows", "target_rows", "quarantine_rows",
    "source_units", "target_units", "quarantine_units",
    "source_value_cents", "target_value_cents", "quarantine_value_cents",
    "row_variance", "quantity_variance", "value_variance_cents",
)
TARGET_CSV = "target_inventory.csv"
QUARANTINE_CSV = "quarantine_inventory.csv"
RECONCILIATION_CSV = "site_reconciliation.csv"
SUMMARY_JSON = "migration_summary.json"
OUTPUT_NAMES = (TARGET_CSV, QUARANTINE_CSV, RECONCILIATION_CSV, SUMMARY_JSON)
VARIANCE_FIELDS = ("row_variance", "quantity_variance", "value_variance_cents")


def cost_in_cents(text: str, row_number: int) -> int:
    """Parse nonnegative decimal EUR without binary floats or rounding."""
    match = re.fullmatch(r"([0-9]+)(?:\.([0-9]{1,2}))?", text.strip())
    if not match:
        raise ValueError(f"Data row {row_number}: unit cost must be nonnegative EUR "
                         "with at most two decimal places")
    whole, fractional = match.groups()
    whole = whole.lstrip("0") or "0"
    if len(whole) > len(str(MAX_SQLITE_INT)):
        raise ValueError(f"Data row {row_number}: unit cost exceeds SQLite integer range")
    cents = int(whole) * 100 + int((fractional or "").ljust(2, "0"))
    if cents > MAX_SQLITE_INT:
        raise ValueError(f"Data row {row_number}: unit cost exceeds SQLite integer range")
    return cents


def financial_records(connection: sqlite3.Connection):
    """Provide exact cents and enforce a bound on all possible subset sums.

    SQLite can silently promote overflowing multiplication to REAL, and
    integer SUM can overflow. Work in Python integers first; reject batches
    whose absolute totals exceed signed 64-bit range rather than lose precision.
    """
    absolute_units = absolute_value = 0
    for row_number, quantity, cost in connection.execute(
        "SELECT source_row_number, quantity_on_hand, unit_cost_eur "
        "FROM inventory_staging ORDER BY source_row_number"
    ):
        cents = cost_in_cents(cost, row_number)
        value = quantity * cents
        absolute_units += abs(quantity)
        absolute_value += abs(value)
        if max(absolute_units, absolute_value) > MAX_SQLITE_INT:
            raise ValueError(f"Data row {row_number}: absolute quantity or stock value "
                             "totals exceed safe SQLite integer range")
        yield row_number, cents, value


def stage_and_load(connection: sqlite3.Connection, source: Path) -> None:
    """Load a fresh database; the existing validation rules decide eligibility."""
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(VALIDATION_SQL_PATH.read_text(encoding="utf-8"))
    connection.executescript(MIGRATION_SQL_PATH.read_text(encoding="utf-8"))
    with connection:
        connection.executemany(
            "INSERT INTO inventory_staging VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            staged_records(source),
        )
        connection.executemany(
            "INSERT INTO source_financials VALUES (?, ?, ?)",
            financial_records(connection),
        )
        # Sort the reasons before concatenating them; each rejected source row
        # appears once, including rows that violate more than one rule.
        connection.execute(
            "INSERT INTO migration_rejected "
            "SELECT source_row_number, GROUP_CONCAT(issue_code, ';') "
            "FROM (SELECT source_row_number, issue_code FROM inventory_exceptions "
            "ORDER BY source_row_number, issue_code) "
            "GROUP BY source_row_number"
        )
        connection.execute(
            "INSERT INTO inventory_target SELECT * FROM eligible_source "
            "ORDER BY source_row_number"
        )


def reconcile(connection: sqlite3.Connection) -> tuple[list[dict], dict]:
    """Independently compare SQL population totals; fail on a nonzero variance."""
    site_rows = [
        dict(zip(RECONCILIATION_FIELDS, row))
        for row in connection.execute(
            "SELECT " + ", ".join(RECONCILIATION_FIELDS) +
            " FROM site_reconciliation ORDER BY plant_code"
        )
    ]
    totals = {
        field: sum(site[field] for site in site_rows)
        for field in RECONCILIATION_FIELDS[1:]
    }
    # Account for every staged source row even if a future financial join
    # accidentally drops one. The foreign keys prevent invented source rows.
    actual_source_count = connection.execute(
        "SELECT COUNT(*) FROM inventory_staging"
    ).fetchone()[0]
    if totals["source_rows"] != actual_source_count:
        raise ValueError("Reconciliation failed: not all staged source rows accounted for")
    if any(row[field] for row in [*site_rows, totals] for field in VARIANCE_FIELDS):
        raise ValueError("Reconciliation failed: nonzero site or total variance")

    # Count/value equality alone can miss offsetting record-level errors.
    # Check the mapped target and eligibility population in both directions.
    columns = ", ".join(TARGET_FIELDS)
    for left, right in (("inventory_target", "eligible_source"),
                        ("eligible_source", "inventory_target")):
        difference = connection.execute(
            f"SELECT * FROM (SELECT {columns} FROM {left} "
            f"EXCEPT SELECT {columns} FROM {right}) LIMIT 1"
        ).fetchone()
        if difference is not None:
            raise ValueError("Reconciliation failed: mapped target differs from eligible source")
    return site_rows, {"currency": "EUR", "monetary_unit": "cents",
                       "reconciled": True, **totals, "sites": len(site_rows)}


def export_csv(path: Path, fields: tuple[str, ...], rows) -> None:
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def migrate_inventory(source: Path, output_dir: Path) -> dict:
    """Simulate migration; publish reports only after validation/reconciliation."""
    source, output_dir = Path(source), Path(output_dir)
    if any((output_dir / name).exists() for name in OUTPUT_NAMES):
        raise FileExistsError("Migration reports already exist; choose a fresh output directory")
    connection = sqlite3.connect(":memory:")
    try:
        stage_and_load(connection, source)
        site_rows, summary = reconcile(connection)
        output_dir.mkdir(parents=True, exist_ok=True)
        for name, fields, population in (
            (TARGET_CSV, TARGET_FIELDS, "inventory_target"),
            (QUARANTINE_CSV, QUARANTINE_FIELDS, "quarantine_records"),
        ):
            export_csv(output_dir / name, fields, connection.execute(
                "SELECT " + ", ".join(fields) + f" FROM {population} "
                "ORDER BY source_row_number"
            ))
        export_csv(output_dir / RECONCILIATION_CSV, RECONCILIATION_FIELDS,
                   (tuple(row[field] for field in RECONCILIATION_FIELDS) for row in site_rows))
        with (output_dir / SUMMARY_JSON).open("x", encoding="utf-8") as handle:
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
        summary = migrate_inventory(args.input, args.output_dir)
    except (ValueError, OSError, csv.Error, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
