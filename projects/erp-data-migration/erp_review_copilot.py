"""Offline ERP review copilot contract: select verified evidence, never repair records."""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
from typing import Callable

from retrieve_exception_evidence import PLAYBOOK_PATH, retrieve_exception_evidence

# The provider is a trusted callable implementing an untrusted-output protocol.
# No SDK, live model, credentials or network transport is included.
Provider = Callable[[str, list[dict]], object]
HUMAN_REVIEW_NOTICE = (
    "Synthetic ERP review guidance only. A human data owner must verify the record, "
    "confirm any proposed correction and approve re-validation. No records are "
    "diagnosed, changed, repaired, loaded or released by this copilot."
)
SELECTION_FIELDS = {"rule_code", "source", "focus_step_numbers"}


def demo_provider(query: str, evidence: list[dict]) -> dict:
    """Deterministic local mock; demonstrates the provider contract, not AI inference."""
    return {"selections": [
        {"rule_code": item["rule_code"], "source": item["source"],
         "focus_step_numbers": [1]}
        for item in evidence
    ]}


def _validate_selections(response: object, evidence: list[dict]) -> list[dict]:
    """Accept only selectors of retrieved facts; reject free text and partial coverage."""
    if (not isinstance(response, dict) or set(response) != {"selections"}
            or not isinstance(response["selections"], list)):
        raise ValueError("Invalid provider response schema")
    by_code = {item["rule_code"]: item for item in evidence}
    selections = response["selections"]
    if len(selections) != len(evidence):
        raise ValueError("Every retrieved rule must be covered exactly once")
    seen = set()
    review = []
    for selection in selections:
        if not isinstance(selection, dict) or set(selection) != SELECTION_FIELDS:
            raise ValueError("Unexpected provider selection fields")
        code = selection["rule_code"]
        if not isinstance(code, str) or code not in by_code or code in seen:
            raise ValueError("Unknown or duplicate rule reference")
        item = by_code[code]
        if selection["source"] != item["source"]:
            raise ValueError("Citation does not match retrieved evidence")
        numbers = selection["focus_step_numbers"]
        steps = item["review_steps"]
        if (not isinstance(numbers, list) or not numbers
                or any(type(number) is not int or number < 1 or number > len(steps)
                       for number in numbers)
                or len(numbers) != len(set(numbers))):
            raise ValueError("Invalid or duplicate review step selection")
        seen.add(code)
        # Render only trusted source text. Selected focus steps are optional points
        # of attention, not a shortened checklist or execution order.
        review.append({
            "rule_code": code,
            "source": item["source"],
            "rule_definition": item["rule_definition"],
            "focus_steps": [{"step_number": number, "text": steps[number - 1]}
                            for number in sorted(numbers)],
            "review_steps": list(steps),
        })
    # Length and uniqueness checks above also guarantee complete rule coverage.
    return review


def _result(status: str, reason: str, review: list[dict] | None = None) -> dict:
    return {
        "status": status, "reason": reason, "review": review if review is not None else [],
        "human_review_required": True, "notice": HUMAN_REVIEW_NOTICE,
    }


def review_exception(
    query: str, provider: Provider = demo_provider, playbook_path: Path = PLAYBOOK_PATH,
) -> dict:
    """Retrieve bounded rule evidence, validate provider selectors, and render review guidance.

    The provider receives only a supported question and a copy of the synthetic
    playbook excerpts (not record data). Treat outputs as untrusted. A caller
    supplying arbitrary executable provider code must itself trust that code:
    this interface validates responses, not provider side effects or network use.
    """
    try:
        retrieved = retrieve_exception_evidence(query, playbook_path)
    except (OSError, ValueError):
        return _result("blocked", "Local evidence could not be validated.")
    if retrieved["status"] != "matched":
        return _result("unsupported", "No complete supported review topic; provider not called.")
    evidence = retrieved["evidence"]
    try:
        response = provider(query, deepcopy(evidence))
    except Exception:
        # Never echo arbitrary exception messages, which could contain secrets.
        return _result("blocked", "Provider failed; no review output released.")
    try:
        review = _validate_selections(response, evidence)
    except (TypeError, ValueError):
        return _result("blocked", "Provider response failed evidence checks; no review output released.")
    return _result("review_ready", "Verified evidence selected for human review.", review)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", required=True, help="Local rule code(s) or bounded review question")
    args = parser.parse_args()
    result = review_exception(args.query)
    print(json.dumps({"provider": "local_demo", **result}, indent=2, sort_keys=True))
    raise SystemExit({"review_ready": 0, "unsupported": 2, "blocked": 3}[result["status"]])


if __name__ == "__main__":
    main()
