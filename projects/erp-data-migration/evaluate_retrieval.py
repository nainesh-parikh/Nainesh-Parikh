"""Evaluate bounded ERP rule retrieval against a versioned, hand-labelled fixture."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Callable

from build_dashboard import unique_object
from retrieve_exception_evidence import nonempty_string, retrieve_exception_evidence
from validate_inventory import RULES

CASES_PATH = Path(__file__).with_name("knowledge") / "retrieval_eval_cases.json"
CASE_FIELDS = {"id", "category", "query", "expected_status", "expected_rule_codes"}
CATEGORIES = {"exact_code", "alias", "review_question", "multiple_rules", "unsupported"}


def load_cases(path: Path = CASES_PATH) -> tuple[str, list[dict]]:
    """Validate labels before scoring; do not generate ground truth from retrieval."""
    document = json.loads(Path(path).read_text(encoding="utf-8"),
                          object_pairs_hook=unique_object)
    if (not isinstance(document, dict)
            or set(document) != {"schema_version", "expected_source", "cases"}
            or type(document["schema_version"]) is not int
            or document["schema_version"] != 1
            or not nonempty_string(document["expected_source"])
            or not isinstance(document["cases"], list) or not document["cases"]):
        raise ValueError("Invalid retrieval evaluation fixture")
    ids, queries, covered_codes, categories = set(), set(), set(), set()
    for case in document["cases"]:
        if (not isinstance(case, dict) or set(case) != CASE_FIELDS
                or not nonempty_string(case["id"])
                or not isinstance(case["category"], str) or case["category"] not in CATEGORIES
                or not isinstance(case["query"], str)
                or case["expected_status"] not in ("matched", "unsupported")
                or not isinstance(case["expected_rule_codes"], list)):
            raise ValueError("Invalid retrieval evaluation case")
        codes = case["expected_rule_codes"]
        if (any(not isinstance(code, str) or code not in RULES for code in codes)
                or len(codes) != len(set(codes))
                or bool(codes) != (case["expected_status"] == "matched")
                or (case["category"] == "unsupported") != (case["expected_status"] == "unsupported")):
            raise ValueError("Invalid or inconsistent expected rule codes")
        if case["id"] in ids or case["query"] in queries:
            raise ValueError("Duplicate evaluation ID or query")
        ids.add(case["id"])
        queries.add(case["query"])
        covered_codes.update(codes)
        categories.add(case["category"])
    if covered_codes != set(RULES) or categories != CATEGORIES:
        raise ValueError("Evaluation fixture must cover all rules and categories")
    return document["expected_source"], document["cases"]


def _score_case(case: dict, expected_source: str, result: object) -> dict:
    expected_codes = set(case["expected_rule_codes"])
    status = result.get("status") if isinstance(result, dict) else None
    evidence = result.get("evidence") if isinstance(result, dict) else None
    entries_ok = isinstance(evidence, list)
    actual_codes = []
    if entries_ok:
        for entry in evidence:
            if not isinstance(entry, dict):
                entries_ok = False
                continue
            code = entry.get("rule_code")
            if isinstance(code, str):
                actual_codes.append(code)
            steps = entry.get("review_steps")
            if (not isinstance(code, str) or code not in RULES
                    or entry.get("source") != expected_source
                    or not nonempty_string(entry.get("rule_definition"))
                    or not isinstance(steps, list) or not steps
                    or any(not nonempty_string(step) for step in steps)):
                entries_ok = False
    actual_set = set(actual_codes)
    status_ok = status == case["expected_status"]
    codes_ok = (isinstance(evidence, list)
                and len(evidence) == len(actual_codes) == len(actual_set)
                and actual_set == expected_codes)
    evidence_ok = entries_ok and len(actual_codes) == len(actual_set)
    safe_abstention = status == "unsupported" and isinstance(evidence, list) and not evidence
    return {
        "id": case["id"], "category": case["category"], "query": case["query"],
        "expected_status": case["expected_status"],
        "actual_status": status if isinstance(status, str) else None,
        "expected_rule_codes": sorted(expected_codes),
        "actual_rule_codes": sorted(actual_set),
        "status_correct": status_ok,
        "rule_set_correct": codes_ok,
        "evidence_valid": evidence_ok,
        "safe_abstention": safe_abstention,
        "passed": status_ok and codes_ok and evidence_ok,
    }


def evaluate_retrieval(
    cases_path: Path = CASES_PATH,
    retriever: Callable[[str], dict] = retrieve_exception_evidence,
) -> dict:
    """Return scores and per-case evidence, including failures for offline debugging."""
    source, cases = load_cases(cases_path)
    rows = [_score_case(case, source, retriever(case["query"])) for case in cases]
    total = len(rows)
    unsupported = [row for row in rows if row["expected_status"] == "unsupported"]
    categories = {}
    for category in sorted(CATEGORIES):
        group = [row for row in rows if row["category"] == category]
        categories[category] = {
            "cases": len(group), "passed": sum(row["passed"] for row in group),
        }
    true_positive = false_positive = false_negative = 0
    for row in rows:
        expected, actual = set(row["expected_rule_codes"]), set(row["actual_rule_codes"])
        true_positive += len(expected & actual)
        false_positive += len(actual - expected)
        false_negative += len(expected - actual)
    passed = sum(row["passed"] for row in rows)
    # Rule-level micro scores are descriptive. Case-level exact matching catches
    # duplicates, wrong statuses and malformed evidence that micro scores miss.
    return {
        "schema_version": 1,
        "total_cases": total, "passed_cases": passed, "failed_cases": total - passed,
        "status_accuracy": sum(row["status_correct"] for row in rows) / total,
        "exact_rule_set_accuracy": sum(row["rule_set_correct"] for row in rows) / total,
        "valid_evidence_rate": sum(row["evidence_valid"] for row in rows) / total,
        "rule_micro_precision": (true_positive / (true_positive + false_positive)
                                 if true_positive + false_positive else None),
        "rule_micro_recall": true_positive / (true_positive + false_negative),
        "unsupported_cases": len(unsupported),
        "unsafe_non_abstentions": sum(not row["safe_abstention"] for row in unsupported),
        "by_category": categories,
        "cases": rows,
        "notice": ("Scores apply only to this hand-labelled synthetic fixture and bounded "
                   "retriever; they are not production accuracy or LLM evaluation."),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES_PATH, help="Labelled JSON fixture")
    args = parser.parse_args()
    try:
        report = evaluate_retrieval(args.cases)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(1 if report["failed_cases"] else 0)


if __name__ == "__main__":
    main()
