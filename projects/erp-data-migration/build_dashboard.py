"""Generate an offline control dashboard from synthetic migration reports."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from html import escape
from pathlib import Path
from string import Template

from migrate_inventory import (
    MAX_SQLITE_INT, QUARANTINE_CSV, QUARANTINE_FIELDS, RECONCILIATION_CSV,
    RECONCILIATION_FIELDS, SUMMARY_JSON, cost_in_cents,
)
from validate_inventory import RULES

TEMPLATE_PATH = Path(__file__).with_name("dashboard_template.html")
METRICS = RECONCILIATION_FIELDS[1:]
MEASURES = (("Rows", "rows", "row_variance"),
            ("Signed quantity", "units", "quantity_variance"),
            ("Stock valuation (EUR)", "value_cents", "value_variance_cents"))
LABELS = {
    "MISSING_ITEM_CODE": "Missing item code",
    "NEGATIVE_QUANTITY": "Negative quantity",
    "DUPLICATE_RECORD": "Duplicate record",
}


def integer(value, label: str) -> int:
    if type(value) is str and re.fullmatch(r"-?[0-9]+", value):
        value = int(value)
    if type(value) is not int or abs(value) > MAX_SQLITE_INT:
        raise ValueError(f"{label}: expected a signed 64-bit integer")
    return value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def read_rows(path: Path, fields: tuple[str, ...]):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        if tuple(next(reader, ())) != fields:
            raise ValueError(f"{path.name}: unexpected header")
        for ordinal, row in enumerate(reader, 1):
            if len(row) != len(fields):
                raise ValueError(f"{path.name}: malformed data row {ordinal}")
            yield dict(zip(fields, row))


def check_balance(row: dict, label: str) -> None:
    for population in ("source", "target", "quarantine"):
        count = row[f"{population}_rows"]
        if count < 0:
            raise ValueError(f"{label}: negative record count")
        if count == 0 and (row[f"{population}_units"] or row[f"{population}_value_cents"]):
            raise ValueError(f"{label}: empty population with nonzero totals")
    if row["target_units"] < 0 or row["target_value_cents"] < 0:
        raise ValueError(f"{label}: negative eligible population totals")
    for _, measure, variance in MEASURES:
        calculated = row[f"source_{measure}"] - row[f"target_{measure}"] - row[f"quarantine_{measure}"]
        if calculated != 0 or row[variance] != 0:
            raise ValueError(f"{label}: reconciliation variance in {measure}")


def load_reports(report_dir: Path) -> tuple[dict, list[dict], dict]:
    """Cross-check report schemas, partitions, site totals and quarantine evidence.

    This is consistency validation of report artifacts, not re-validation of
    the original source or target records. No raw target CSV is necessary.
    """
    report_dir = Path(report_dir)
    summary = json.loads((report_dir / SUMMARY_JSON).read_text(encoding="utf-8"),
                         object_pairs_hook=unique_object)
    expected = {*METRICS, "currency", "monetary_unit", "reconciled", "sites"}
    if not isinstance(summary, dict) or set(summary) != expected:
        raise ValueError("Unexpected migration summary schema")
    if (summary["currency"] != "EUR" or summary["monetary_unit"] != "cents"
            or summary["reconciled"] is not True):
        raise ValueError("Expected reconciled inventory report in EUR cents")
    for key in (*METRICS, "sites"):
        if type(summary[key]) is not int:
            raise ValueError(f"Summary {key}: expected JSON integer")
        integer(summary[key], f"Summary {key}")
    check_balance(summary, "Summary")

    sites = {}
    for row in read_rows(report_dir / RECONCILIATION_CSV, RECONCILIATION_FIELDS):
        site = row["plant_code"]
        if site in sites:
            raise ValueError("Duplicate site in reconciliation")
        for key in METRICS:
            row[key] = integer(row[key], f"Site {site}: {key}")
        check_balance(row, f"Site {site}")
        if row["source_rows"] == 0:
            raise ValueError("Unexpected site with zero source records")
        sites[site] = row
    if summary["sites"] != len(sites):
        raise ValueError("Site count differs from migration summary")
    for key in METRICS:
        if sum(row[key] for row in sites.values()) != summary[key]:
            raise ValueError(f"Site totals differ from migration summary: {key}")

    issues = dict.fromkeys(RULES, 0)
    quarantine_totals = defaultdict(lambda: [0, 0, 0])
    seen_ordinals = set()
    for row in read_rows(report_dir / QUARANTINE_CSV, QUARANTINE_FIELDS):
        ordinal = integer(row["source_row_number"], "Quarantine source row")
        if not 1 <= ordinal <= summary["source_rows"] or ordinal in seen_ordinals:
            raise ValueError("Invalid or duplicate quarantine source row")
        seen_ordinals.add(ordinal)
        site = row["site_code"]
        if site not in sites:
            raise ValueError("Quarantine refers to an unknown site")
        if not row["record_id"].strip():
            raise ValueError("Quarantine record ID is blank")
        codes = row["issue_codes"].split(";")
        if len(set(codes)) != len(codes) or any(code not in issues for code in codes):
            raise ValueError("Unexpected, empty or repeated quarantine issue code")
        units = integer(row["quantity_on_hand"], "Quarantine units")
        cents = integer(row["unit_cost_cents"], "Quarantine unit cost")
        value = integer(row["stock_value_cents"], "Quarantine stock value")
        if cents != cost_in_cents(row["unit_cost_eur"], ordinal) or value != units * cents:
            raise ValueError("Inconsistent quarantine valuation")
        for code in codes:
            issues[code] += 1
        totals = quarantine_totals[site]
        totals[0] += 1
        totals[1] += units
        totals[2] += value
    for site, row in sites.items():
        expected_totals = [row[f"quarantine_{key}"] for key in ("rows", "units", "value_cents")]
        if quarantine_totals[site] != expected_totals:
            raise ValueError(f"Quarantine totals differ from site reconciliation: {site}")

    return summary, [sites[key] for key in sorted(sites)], issues


def percent(numerator: int, denominator: int) -> str:
    """Percentage to two decimals, exact integer rounding; N/A for empty population."""
    if not denominator:
        return "N/A"
    hundredths = (numerator * 20_000 + denominator) // (2 * denominator)
    return f"{hundredths // 100}.{hundredths % 100:02d}%"


def euros(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    return f"{sign}€{whole:,}.{fraction:02d}"


def fmt(value: int, measure: str = "rows") -> str:
    return euros(value) if measure == "value_cents" else f"{value:,}"


def bar(rate: str, kind: str) -> str:
    width = "0%" if rate == "N/A" else rate
    return (f'<div class="track" aria-hidden="true"><div class="fill {kind}" '
            f'style="width:{width}"></div></div>')


def site_label(code: str) -> str:
    return escape(code) if code.strip() else "<em>(blank site)</em>"


def render_dashboard(summary: dict, sites: list[dict], issues: dict) -> str:
    source, target, rejected = (summary[f"{p}_rows"] for p in ("source", "target", "quarantine"))
    load_rate, reject_rate = percent(target, source), percent(rejected, source)
    site_rows = []
    site_finance = []
    for row in sites:
        rate = percent(row["target_rows"], row["source_rows"])
        site_rows.append(
            f'<tr><th scope="row">{site_label(row["plant_code"])}</th>'
            + "".join(f'<td>{fmt(row[f"{p}_rows"])}</td>' for p in ("source", "target", "quarantine"))
            + f'<td><div class="rate">{rate}{bar(rate, "accepted")}</div></td>'
            + '<td class="ok">Balanced</td></tr>'
        )
        for label, measure, variance in MEASURES[1:]:
            site_finance.append(
                f'<tr><th scope="row">{site_label(row["plant_code"])}</th><td>{label}</td>'
                + "".join(f'<td>{fmt(row[f"{p}_{measure}"], measure)}</td>'
                          for p in ("source", "target", "quarantine"))
                + f'<td class="ok">{fmt(row[variance], measure)}</td></tr>'
            )
    reconciliation = []
    for label, measure, variance in MEASURES:
        reconciliation.append(
            f'<tr><th scope="row">{label}</th>'
            + "".join(f'<td>{fmt(summary[f"{p}_{measure}"], measure)}</td>'
                      for p in ("source", "target", "quarantine"))
            + f'<td class="ok">{fmt(summary[variance], measure)}</td></tr>'
        )
    issue_rows = []
    for code in sorted(RULES, key=lambda item: (-issues[item], item)):
        rate = percent(issues[code], rejected)
        issue_rows.append(
            f'<div class="issue"><div class="issue-label"><span>{LABELS[code]}</span>'
            f'<strong>{issues[code]:,} <small>({rate})</small></strong></div>'
            f'{bar(rate, "quarantined")}</div>'
        )

    filled = {
        "source": fmt(source), "target": fmt(target), "rejected": fmt(rejected),
        "load_rate": load_rate, "reject_rate": reject_rate,
        "overview_bar": bar(load_rate, "accepted"),
        "site_count": fmt(summary["sites"]),
        "status": "Balanced" if source else "No records",
        "status_note": ("All reported site and batch variances are zero."
                        if source else "Empty batch; no load rate or population to assess."),
        "site_rows": "".join(site_rows) or '<tr><td colspan="6">No sites in this batch.</td></tr>',
        "finance_rows": "".join(site_finance) or '<tr><td colspan="6">No sites in this batch.</td></tr>',
        "reconciliation_rows": "".join(reconciliation),
        "issue_rows": "".join(issue_rows),
        "occurrences": fmt(sum(issues.values())),
    }
    return Template(TEMPLATE_PATH.read_text(encoding="utf-8")).substitute(filled)


def build_dashboard(report_dir: Path, output: Path) -> dict:
    """Build a deterministic report without overwriting an existing file."""
    output = Path(output)
    if output.exists():
        raise FileExistsError("Dashboard already exists; choose a fresh output file")
    summary, sites, issues = load_reports(report_dir)
    document = render_dashboard(summary, sites, issues)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(document)
    return {"source_rows": summary["source_rows"], "target_rows": summary["target_rows"],
            "quarantine_rows": summary["quarantine_rows"], "sites": summary["sites"],
            "issue_occurrences": sum(issues.values()), "issue_counts": issues,
            "load_rate": percent(summary["target_rows"], summary["source_rows"])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports-dir", type=Path, required=True, help="Migration report directory")
    parser.add_argument("--output", type=Path, required=True, help="New HTML dashboard")
    args = parser.parse_args()
    try:
        result = build_dashboard(args.reports_dir, args.output)
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
