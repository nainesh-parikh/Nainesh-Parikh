"""Build a reproducible, offline ERP migration evidence bundle from synthetic data."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

from audit_bi_model import audit_bi_model
from build_copilot_demo import build_demo
from build_dashboard import build_dashboard
from erp_review_copilot import review_exception
from evaluate_retrieval import evaluate_retrieval
from export_bi_model import export_bi_model
from generate_data import generate_files
from migrate_inventory import VARIANCE_FIELDS, migrate_inventory
from powerbi_acceptance_exchange import audit_fingerprint, generate_query
from prioritize_exceptions import prioritize_exceptions
from validate_inventory import validate_inventory

MANIFEST = "evidence_manifest.json"
SUPPORTED_QUERY = "DUPLICATE_RECORD;NEGATIVE_QUANTITY"
UNSUPPORTED_QUERY = "negative inventory and expired batch"


def write_json(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")


def issue_keys(path: Path) -> list[tuple[str, ...]]:
    """Compare exact synthetic oracle keys, not just error totals."""
    fields = ("source_row_number", "record_id", "issue_code", "field")
    with path.open(encoding="utf-8", newline="") as handle:
        return sorted(tuple(row[field] for field in fields) for row in csv.DictReader(handle))


def artifact_index(root: Path) -> list[dict]:
    """Record relative artifact paths, byte counts and hashes; no run timestamps."""
    entries = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink in staging: {path.name}")
        if not path.is_file():
            continue
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
                size += len(block)
        entries.append({"path": path.relative_to(root).as_posix(),
                        "bytes": size, "sha256": digest.hexdigest()})
    return entries


def build_bundle(stage: Path, rows: int, seed: int) -> dict:
    """Compose existing project APIs and cross-check their actual outputs."""
    source, validation, migration, bi = (
        stage / name for name in ("source", "validation", "migration", "bi")
    )
    fixture = generate_files(source, rows, seed)
    legacy = source / "legacy_inventory.csv"
    checks = validate_inventory(legacy, validation)
    expected = issue_keys(source / "expected_issues.csv")
    actual = issue_keys(validation / "inventory_exceptions.csv")
    if actual != expected or len(actual) != fixture["expected_issues"]:
        raise ValueError("Validation does not match the synthetic fixture oracle")

    reconciled = migrate_inventory(legacy, migration)
    if not reconciled["reconciled"] or any(reconciled[key] for key in VARIANCE_FIELDS):
        raise ValueError("Migration reconciliation failed")
    if (fixture["legacy_rows"] != reconciled["source_rows"]
            or checks["source_rows"] != reconciled["source_rows"]
            or checks["accepted_rows"] != reconciled["target_rows"]
            or checks["rejected_rows"] != reconciled["quarantine_rows"]):
        raise ValueError("Standalone validation and migration populations differ")

    dashboard = build_dashboard(migration, stage / "dashboard.html")
    exported = export_bi_model(migration, bi)
    queue = prioritize_exceptions(migration, stage / "review_queue.csv")
    if (dashboard["issue_counts"] != checks["issue_counts"]
            or exported["rule_counts"] != checks["issue_counts"]
            or queue["rule_counts"] != checks["issue_counts"]
            or queue["quarantined_rows"] != reconciled["quarantine_rows"]):
        raise ValueError("BI or triage evidence differs from standalone validation")

    evaluation = evaluate_retrieval()
    if evaluation["failed_cases"] or evaluation["unsafe_non_abstentions"]:
        raise ValueError("Bounded retrieval evaluation failed")
    write_json(stage / "retrieval_evaluation.json", evaluation)
    supported = review_exception(SUPPORTED_QUERY)
    unsupported = review_exception(UNSUPPORTED_QUERY)
    if (supported["status"] != "review_ready" or not supported["review"]
            or not supported["human_review_required"]
            or unsupported["status"] != "unsupported" or unsupported["review"]):
        raise ValueError("Guarded copilot did not meet the offline review contract")
    write_json(stage / "copilot_review.json", {"provider": "local_demo", **supported})
    write_json(stage / "copilot_unsupported.json", {"provider": "local_demo", **unsupported})
    build_demo(stage / "copilot.html")

    audit = audit_bi_model(migration, bi)
    if audit["status"] != "passed" or audit["table_rows"] != exported["table_rows"]:
        raise ValueError("Offline BI acceptance audit failed")
    write_json(stage / "bi_acceptance.json", audit)
    with (stage / "acceptance_query.dax").open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(generate_query(audit))

    return {
        "schema_version": 1,
        "status": "completed",
        "scope": "synthetic inventory; offline Python/SQLite evidence, not production ERP or a live LLM",
        "fixture": fixture,
        "validation": {**checks, "exact_synthetic_oracle_match": True},
        "reconciliation": reconciled,
        "dashboard": dashboard,
        "bi_export": exported,
        "review_queue": queue,
        "retrieval_evaluation": {name: evaluation[name] for name in (
            "total_cases", "passed_cases", "failed_cases", "unsupported_cases", "unsafe_non_abstentions"
        )},
        "copilot": {"provider": "local_demo", "supported_status": supported["status"],
                    "unsupported_status": unsupported["status"], "human_review_required": True},
        "bi_acceptance": {"status": audit["status"], "scenario_count": audit["scenario_count"],
                          "expected_metric_cells": sum(len(item["metrics"]) for item in audit["scenarios"]),
                          "audit_sha256": audit_fingerprint(audit),
                          "native_dax_execution": "not_run", "native_result_grid": "not_included"},
        "artifacts": artifact_index(stage),
    }


def publish_bundle(stage: Path, output: Path) -> None:
    """Reserve a new destination exclusively; copy artifacts, publishing manifest last.

    Only paths created by this invocation are removed on a copy failure.
    The destination is briefly visible while publishing; consumers should
    wait for the manifest, and must not write into a bundle during creation.
    """
    output.mkdir(exist_ok=False)
    directories = [output]
    files = []
    try:
        entries = sorted(stage.rglob("*"))
        for path in entries:
            if path.is_dir():
                destination = output / path.relative_to(stage)
                destination.mkdir(exist_ok=False)
                directories.append(destination)
        ordered = [path for path in entries if path.is_file() and path.name != MANIFEST]
        ordered.append(stage / MANIFEST)
        for path in ordered:
            destination = output / path.relative_to(stage)
            with path.open("rb") as source, destination.open("xb") as target:
                files.append(destination)
                shutil.copyfileobj(source, target)
    except BaseException:
        for path in reversed(files):
            path.unlink(missing_ok=True)
        for directory in reversed(directories):
            try:
                directory.rmdir()
            except OSError:
                # Never remove a nonempty directory recursively: an unrelated
                # entry might have been created by another process.
                pass
        raise


def run_demo(output: Path, rows: int = 1000, seed: int = 42) -> dict:
    """Run all stages in disposable sibling staging; publish only checked results."""
    output = Path(output)
    if rows < 3:
        raise ValueError("rows must be at least 3")
    if output.exists() or output.is_symlink():
        raise FileExistsError("Output already exists; choose a fresh directory")
    if not output.parent.is_dir():
        raise ValueError("Output parent must be an existing directory")
    with tempfile.TemporaryDirectory(prefix=".erp-demo-", dir=output.parent) as temp:
        stage = Path(temp)
        manifest = build_bundle(stage, rows, seed)
        write_json(stage / MANIFEST, manifest)
        publish_bundle(stage, output)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1000, help="Synthetic clean baseline rows (>=3)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output-dir", type=Path, required=True, help="Fresh output directory, existing parent")
    args = parser.parse_args()
    try:
        result = run_demo(args.output_dir, args.rows, args.seed)
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps({"status": result["status"], "manifest": str(args.output_dir / MANIFEST),
                      "source_rows": result["reconciliation"]["source_rows"],
                      "target_rows": result["reconciliation"]["target_rows"],
                      "quarantine_rows": result["reconciliation"]["quarantine_rows"],
                      "native_dax_execution": result["bi_acceptance"]["native_dax_execution"]},
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
