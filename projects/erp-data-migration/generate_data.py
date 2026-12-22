"""Generate fictional ERP inventory and an exact data-quality test oracle."""

from __future__ import annotations

import argparse
import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

INVENTORY_FIELDS = (
    "record_id", "site_code", "warehouse_code", "item_code",
    "quantity_on_hand", "unit_cost_eur", "uom", "last_updated",
)
ISSUE_FIELDS = ("source_row_number", "record_id", "issue_code", "field", "expected_value")


def generate_inventory(rows: int, seed: int = 42):
    """Return clean rows, legacy rows and ground-truth issues.

    Each clean row describes a unique SKU/site/warehouse position. Faults
    occur on distinct clean records. Duplicates are appended, not substituted.
    """
    if rows < 3:
        raise ValueError("rows must be at least 3")
    rng = random.Random(seed)
    clean = []
    cost_cents = 0
    for i in range(rows):
        item_index, position = divmod(i, 12)
        site, warehouse = divmod(position, 3)
        if position == 0:
            cost_cents = rng.randint(100, 250_000)
        clean.append({
            "record_id": f"INV-{i + 1:07d}",
            "site_code": f"SITE-{site + 1:02d}",
            "warehouse_code": f"WH-{warehouse + 1:02d}",
            "item_code": f"SKU-{item_index + 1:07d}",
            "quantity_on_hand": str(rng.randint(0, 5000)),
            "unit_cost_eur": f"{cost_cents // 100}.{cost_cents % 100:02d}",
            "uom": "EA",
            "last_updated": (date(2026, 12, 1) - timedelta(days=rng.randrange(90))).isoformat(),
        })

    legacy = [record.copy() for record in clean]
    issues = []
    per_type = max(1, rows // 100)
    fault_rng = random.Random(seed ^ 0x455250)
    selected = fault_rng.sample(range(rows), 3 * per_type)
    for indices, code, field, replacement in (
        (selected[:per_type], "MISSING_ITEM_CODE", "item_code", ""),
        (selected[per_type:2 * per_type], "NEGATIVE_QUANTITY", "quantity_on_hand", "-1"),
    ):
        for index in indices:
            issues.append({
                "source_row_number": str(index + 1),
                "record_id": clean[index]["record_id"],
                "issue_code": code,
                "field": field,
                "expected_value": clean[index][field],
            })
            legacy[index][field] = replacement

    for index in selected[2 * per_type:]:
        legacy.append(clean[index].copy())
        issues.append({
            "source_row_number": str(len(legacy)),
            "record_id": clean[index]["record_id"],
            "issue_code": "DUPLICATE_RECORD",
            "field": "record_id",
            "expected_value": clean[index]["record_id"],
        })

    issues.sort(key=lambda issue: int(issue["source_row_number"]))
    return clean, legacy, issues


def write_csv(path: Path, fields: tuple[str, ...], records: list[dict[str, str]]) -> None:
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def generate_files(output_dir: Path, rows: int = 1000, seed: int = 42) -> dict[str, int]:
    """Write three CSVs; refuse to overwrite previous runs."""
    if rows < 3:
        raise ValueError("rows must be at least 3")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    names = ("clean_inventory.csv", "legacy_inventory.csv", "expected_issues.csv")
    if any((output_dir / name).exists() for name in names):
        raise FileExistsError("Output CSV already exists; choose a fresh output directory")
    clean, legacy, issues = generate_inventory(rows, seed)
    write_csv(output_dir / names[0], INVENTORY_FIELDS, clean)
    write_csv(output_dir / names[1], INVENTORY_FIELDS, legacy)
    write_csv(output_dir / names[2], ISSUE_FIELDS, issues)
    return {
        "seed": seed,
        "clean_rows": len(clean),
        "legacy_rows": len(legacy),
        "expected_issues": len(issues),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1000, help="Number of clean inventory rows (>=3)")
    parser.add_argument("--seed", type=int, default=42, help="Reproducible random seed")
    parser.add_argument("--output-dir", type=Path, required=True, help="Fresh CSV output directory")
    args = parser.parse_args()
    try:
        summary = generate_files(args.output_dir, args.rows, args.seed)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
