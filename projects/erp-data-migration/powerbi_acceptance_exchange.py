"""Generate a native-model DAX acceptance query and check its copied results.

Every operation re-audits the same completed synthetic migration snapshot.
No native DAX engine is invoked by Python; the verifier checks supplied data,
not its provenance or whether the query actually ran in Power BI.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

from audit_bi_model import audit_bi_model
from build_dashboard import integer

# Column order is intentionally fixed across all ROW expressions in UNION.
# Reference the installed model measures: do not DEFINE replacements that
# could hide errors in the user's semantic model.
INTEGER_MEASURES = {
    "source_rows": "Source Rows",
    "target_rows": "Loaded Rows",
    "quarantine_rows": "Quarantined Rows",
    "row_variance": "Row Variance",
    "source_units": "Source Units",
    "target_units": "Loaded Units",
    "quarantine_units": "Quarantined Units",
    "quantity_variance": "Quantity Variance",
    "source_value_cents": "Source Value Cents",
    "target_value_cents": "Loaded Value Cents",
    "quarantine_value_cents": "Quarantined Value Cents",
    "value_variance_cents": "Value Variance Cents",
    "rule_occurrences": "Rule Occurrences",
    "sites_with_variance": "Sites With Variance",
}
RATE_MEASURES = {
    "load_rate_pct": "Load Rate",
    "quarantine_rate_pct": "Quarantine Rate",
    "occurrences_per_quarantined_row_pct": "Occurrences per Quarantined Row",
}
FIELDS = ("audit_sha256", "site_scope", "rule_scope", *INTEGER_MEASURES, *RATE_MEASURES)
BLANK = "BLANK"


def audit_fingerprint(audit: dict) -> str:
    """Detect accidentally mixing a query/export with a different audit."""
    canonical = json.dumps(audit, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def dax_string(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def dimension_filter(scope: str, all_scope: str, values: list, column: str) -> str | None:
    # A cleared slicer means no dimension filter. An empty selection means
    # no matching dimension rows, rather than a TREATAS of BLANK (which
    # could select an unknown-member row in a misconfigured model).
    if scope == all_scope:
        return None
    if not values:
        return f"FILTER(ALL({column}), FALSE())"
    literals = ", ".join(str(v) if type(v) is int else dax_string(v) for v in values)
    return f"TREATAS({{{literals}}}, {column})"


def generate_query(audit: dict) -> str:
    """Render one read-only EVALUATE query from a fresh audit_bi_model result."""
    fingerprint = audit_fingerprint(audit)
    expressions = []
    for item in audit["scenarios"]:
        columns = [
            f'"audit_sha256", "{fingerprint}"',
            f'"site_scope", {dax_string(item["site_scope"])}',
            f'"rule_scope", {dax_string(item["rule_scope"])}',
        ]
        # Do not convert counts or cents into rounded display values. This
        # preserves integers and lets the verifier reject blanks/fractions.
        columns.extend(f'"{field}", [{measure}]' for field, measure in INTEGER_MEASURES.items())
        for field, measure in RATE_MEASURES.items():
            columns.append(f'"{field}", IF(ISBLANK([{measure}]), "{BLANK}", '
                           f'FORMAT([{measure}], "0.00%", "en-US"))')
        row = "ROW(\n            " + ",\n            ".join(columns) + "\n        )"
        filters = [dimension_filter(item["site_scope"], "all_sites", item["site_keys"], "DimSite[site_key]"),
                   dimension_filter(item["rule_scope"], "all_rules", item["rule_codes"], "DimRule[rule_code]")]
        applied = [value for value in filters if value is not None]
        if applied:
            row = "CALCULATETABLE(\n        " + row + ",\n        " + ",\n        ".join(applied) + "\n    )"
        expressions.append(row)
    return ("// ERP acceptance exchange: synthetic snapshot; installed measures only\n"
            "// Audit SHA-256: " + fingerprint + "\n"
            "EVALUATE\nUNION(\n    " + ",\n    ".join(expressions) +
            "\n)\nORDER BY [site_scope], [rule_scope]\n")


def normalized_header(text: str) -> str:
    # DAX query view may label aliased columns with surrounding brackets.
    return text[1:-1] if text.startswith("[") and text.endswith("]") else text


def verify_results(audit: dict, results: Path, delimiter: str = "\t") -> dict:
    """Require every scenario exactly once and compare all supplied cells.

    Compare signed integers exactly (including cents), and the rendered
    two-decimal percentages or explicit BLANK marker. Refuse incomplete,
    duplicate, malformed or unexpected results rather than partial success.
    """
    fingerprint = audit_fingerprint(audit)
    expected = {(row["site_scope"], row["rule_scope"]): row["metrics"] for row in audit["scenarios"]}
    seen = set()
    with Path(results).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter, strict=True)
        header = next(reader, None)
        if header is None:
            raise ValueError("results: missing header")
        names = [normalized_header(field) for field in header]
        if len(names) != len(FIELDS) or set(names) != set(FIELDS):
            raise ValueError("results: missing, duplicate or unexpected column")
        for line, cells in enumerate(reader, 2):
            if len(cells) != len(names):
                raise ValueError(f"results row {line}: incorrect number of columns")
            row = dict(zip(names, cells))
            key = row["site_scope"], row["rule_scope"]
            if row["audit_sha256"] != fingerprint:
                raise ValueError(f"results row {line}: audit fingerprint mismatch")
            if key not in expected:
                raise ValueError(f"results row {line}: unexpected scenario {key}")
            if key in seen:
                raise ValueError(f"results row {line}: duplicate scenario {key}")
            seen.add(key)
            metrics = expected[key]
            for field in INTEGER_MEASURES:
                actual = integer(row[field], f"{key} {field}")
                if actual != metrics[field]:
                    raise ValueError(f"{key} {field}: expected {metrics[field]}, received {actual}")
            for field in RATE_MEASURES:
                target = BLANK if metrics[field] is None else metrics[field]
                if row[field] != target:
                    raise ValueError(f"{key} {field}: expected {target}, received {row[field]!r}")
    missing = expected.keys() - seen
    if missing:
        raise ValueError(f"results: missing {len(missing)} scenarios; first {sorted(missing)[0]}")
    return {
        "status": "passed",
        "scope": "supplied results match offline audit; provenance/native DAX execution not attested",
        "audit_sha256": fingerprint,
        "scenario_count": len(seen),
        "metric_cells_checked": len(seen) * (len(INTEGER_MEASURES) + len(RATE_MEASURES)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("generate", "verify"):
        cli = sub.add_parser(command)
        cli.add_argument("--reports-dir", required=True, type=Path)
        cli.add_argument("--model-dir", required=True, type=Path)
        cli.add_argument("--output", type=Path, help="Fresh output file; default stdout")
        if command == "verify":
            cli.add_argument("--results", required=True, type=Path)
            cli.add_argument("--format", choices=("tsv", "csv"), default="tsv",
                             help="DAX Query View copied grid is TSV (default)")
    args = parser.parse_args()
    try:
        # Recompute the validated audit instead of trusting an editable expected
        # result JSON. Both generation and verification need the same inputs.
        audit = audit_bi_model(args.reports_dir, args.model_dir)
        if args.command == "generate":
            rendered = generate_query(audit)
        else:
            result = verify_results(audit, args.results, "\t" if args.format == "tsv" else ",")
            rendered = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.output is None:
            print(rendered, end="")
        else:
            with args.output.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(rendered)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
