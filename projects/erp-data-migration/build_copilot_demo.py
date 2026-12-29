"""Generate a self-contained, offline browser demo from the guarded review copilot."""

from __future__ import annotations

import argparse
from html import escape
from itertools import combinations
from pathlib import Path

from erp_review_copilot import review_exception
from retrieve_exception_evidence import PLAYBOOK_PATH
from validate_inventory import RULES

TEMPLATE_PATH = Path(__file__).with_name("copilot_demo_template.html")
SCENARIO_TOKEN = "{{SCENARIOS}}"
UNSUPPORTED_QUERY = "negative inventory and expired batch"


def _text(value: str) -> str:
    """Treat all playbook and copilot text as data, never HTML."""
    return escape(value, quote=True)


def scenario_queries() -> tuple[str, ...]:
    """Seven nonempty subsets of the three defined rules, plus a mixed unknown."""
    if len(RULES) != 3:
        raise ValueError("This demo covers exactly three validation rules; update the template and scenarios together.")
    supported = tuple(
        ";".join(codes)
        for size in range(1, len(RULES) + 1)
        for codes in combinations(RULES, size)
    )
    return (*supported, UNSUPPORTED_QUERY)


def _rule_card(rule: dict) -> str:
    focus = "".join(
        f'<li value="{step["step_number"]}">{_text(step["text"])}</li>'
        for step in rule["focus_steps"]
    )
    checklist = "".join(f"<li>{_text(step)}</li>" for step in rule["review_steps"])
    return (
        '<article class="rule">'
        f'<h3><code>{_text(rule["rule_code"])}</code></h3>'
        f'<p class="definition">{_text(rule["rule_definition"])}</p>'
        f'<p class="citation">Rule source: <code>{_text(rule["source"])}</code></p>'
        '<h4>Suggested focus</h4>'
        f'<ol class="focus">{focus}</ol>'
        '<h4>Full human-review checklist</h4>'
        f'<ol class="checklist">{checklist}</ol>'
        '</article>'
    )


def render_scenarios(playbook_path: Path = PLAYBOOK_PATH) -> str:
    """Materialize real local copilot responses; refuse incomplete/blocked results."""
    panels = []
    for index, query in enumerate(scenario_queries(), start=1):
        expected_codes = set(query.split(";")) if query != UNSUPPORTED_QUERY else set()
        expected_status = "review_ready" if expected_codes else "unsupported"
        result = review_exception(query, playbook_path=playbook_path)
        review = result["review"]
        if (result["status"] != expected_status
                or len(review) != len(expected_codes)
                or {item["rule_code"] for item in review} != expected_codes
                or result["human_review_required"] is not True):
            raise ValueError(f"Scenario {index} did not meet the expected review contract.")
        supported = expected_status == "review_ready"
        label = "Review ready" if supported else "Unsupported — withheld"
        title = " + ".join(code.replace("_", " ").capitalize()
                           for code in query.split(";")) if supported else "Mixed known and unknown topic"
        if supported:
            detail = "".join(_rule_card(rule) for rule in review)
        else:
            detail = (
                '<p class="withheld">No rule evidence or review steps released. '
                'The complete question falls outside the supported rule set; '
                'the local provider is not called.</p>'
            )
        panels.append(
            f'<details class="scenario" name="scenarios" id="scenario-{index}"'
            + (' open' if index == 1 else '')
            + '><summary>'
            + f'<span class="scenario-index">{index:02d}</span>'
            + f'<span class="scenario-title">{_text(title)}</span>'
            + f'<span class="status {expected_status}">{label}</span>'
            + '</summary><div class="scenario-body">'
            + f'<p class="query">Input: <code>{_text(query)}</code></p>'
            + f'<p class="reason">{_text(result["reason"])}</p>'
            + detail
            + f'<p class="notice">{_text(result["notice"])}</p>'
            + '</div></details>'
        )
    return "\n".join(panels)


def build_document(playbook_path: Path = PLAYBOOK_PATH) -> str:
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    if template.count(SCENARIO_TOKEN) != 1:
        raise ValueError("Demo template must contain exactly one scenario placeholder.")
    return template.replace(SCENARIO_TOKEN, render_scenarios(playbook_path))


def build_demo(output: Path, playbook_path: Path = PLAYBOOK_PATH) -> None:
    """Build in memory before creating a fresh file; never overwrite a previous demo."""
    output = Path(output)
    if output.suffix.lower() not in {".html", ".htm"}:
        raise ValueError("Choose a fresh .html or .htm output filename.")
    document = build_document(playbook_path)
    # Exclusive creation also rejects preexisting symlinks and concurrent writers.
    with output.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(document)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path,
                        help="Fresh HTML file in an existing output directory")
    args = parser.parse_args()
    try:
        build_demo(args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Generated offline copilot demo: {args.output}")


if __name__ == "__main__":
    main()
