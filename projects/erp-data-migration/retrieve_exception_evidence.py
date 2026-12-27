"""Retrieve local ERP rule evidence without an LLM, external services or repairs."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from build_dashboard import unique_object
from validate_inventory import RULES

PLAYBOOK_PATH = Path(__file__).with_name("knowledge") / "exception_playbook.json"
RULE_SOURCE = "sql/validation.sql#inventory_exceptions"
REVIEW_NOTICE = (
    "Synthetic rule guidance only. Not a diagnosis of a particular record, "
    "financial advice, or authorization to change or release inventory."
)
ENTRY_FIELDS = {"rule_code", "aliases", "source", "rule_definition", "review_steps"}
# Restrict the question grammar instead of trying to answer arbitrary requests.
# Codes and aliases can also be supplied directly (including triage CSV codes).
PREFIXES = (
    "how should i investigate ", "how should i review ", "how do i investigate ",
    "how do i review ", "what should i do about ", "how should i handle ",
    "what does ", "what is ", "what are ", "explain ", "review ", "investigate ",
    "show evidence for ", "evidence for ",
)
SUFFIXES = (" mean", " indicate")


def normalize(value: str) -> str:
    return " ".join(re.sub(r"[_-]", " ", value.casefold()).split())


def nonempty_string(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def load_playbook(path: Path = PLAYBOOK_PATH) -> tuple[dict, dict]:
    """Fail closed on schema drift, unknown/missing rules or ambiguous aliases."""
    playbook = json.loads(Path(path).read_text(encoding="utf-8"),
                          object_pairs_hook=unique_object)
    if (not isinstance(playbook, dict) or set(playbook) != {"schema_version", "scope", "rules"}
            or type(playbook["schema_version"]) is not int or playbook["schema_version"] != 1
            or not nonempty_string(playbook["scope"]) or not isinstance(playbook["rules"], list)):
        raise ValueError("Invalid exception playbook schema")
    entries, aliases = {}, {}
    for entry in playbook["rules"]:
        if not isinstance(entry, dict) or set(entry) != ENTRY_FIELDS:
            raise ValueError("Invalid playbook rule schema")
        code = entry["rule_code"]
        if not isinstance(code, str) or code not in RULES or code in entries:
            raise ValueError("Unexpected or duplicate playbook rule code")
        if entry["source"] != RULE_SOURCE or not nonempty_string(entry["rule_definition"]):
            raise ValueError(f"{code}: invalid rule source or definition")
        for field in ("aliases", "review_steps"):
            values = entry[field]
            if (not isinstance(values, list) or not values
                    or any(not nonempty_string(value) for value in values)):
                raise ValueError(f"{code}: invalid {field}")
        entries[code] = entry
        for term in (code, *entry["aliases"]):
            key = normalize(term)
            if not key:
                raise ValueError("Empty normalized alias")
            if key in aliases and aliases[key] != code:
                raise ValueError("Ambiguous alias refers to multiple rules")
            aliases[key] = code
    if set(entries) != set(RULES):
        raise ValueError("Playbook must cover every implemented validation rule")
    return entries, aliases


def match_topics(query: str, aliases: dict) -> set[str] | None:
    """Match exact topics or bounded natural-language review questions.

    No fuzzy keyword matches: unknown topics, conflicting instructions and
    queries beyond this three-rule knowledge base must abstain in full.
    """
    if not isinstance(query, str) or len(query) > 512:
        return None
    phrase = normalize(query.strip().rstrip("?."))
    for prefix in PREFIXES:
        if phrase.startswith(prefix):
            phrase = phrase[len(prefix):]
            break
    for suffix in SUFFIXES:
        if phrase.endswith(suffix):
            phrase = phrase[:-len(suffix)]
            break
    # Match the entire remainder; a partial known topic is insufficient.
    parts = re.split(r"\s*(?:[,;]|\band\b|\bor\b)\s*", phrase)
    codes = set()
    for part in parts:
        part = re.sub(r"^(?:an?|the)\s+", "", part.strip())
        if part not in aliases:
            return None
        codes.add(aliases[part])
    return codes or None


def retrieve_exception_evidence(query: str, playbook_path: Path = PLAYBOOK_PATH) -> dict:
    """Return file-backed guidance for supported topics, otherwise no evidence."""
    entries, aliases = load_playbook(playbook_path)
    codes = match_topics(query, aliases)
    evidence = []
    for code in RULES:
        if codes and code in codes:
            entry = entries[code]
            evidence.append({
                "rule_code": code,
                "source": entry["source"],
                "rule_definition": entry["rule_definition"],
                "review_steps": entry["review_steps"],
            })
    return {
        "status": "matched" if evidence else "unsupported",
        "evidence": evidence,
        "supported_rule_codes": list(RULES),
        "notice": REVIEW_NOTICE,
        "reason": ("Matched exact supported rule topics."
                   if evidence else "No complete supported review topic; use a rule code or known alias."),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", required=True,
                        help="Rule code(s), alias(es), or supported review question")
    args = parser.parse_args()
    try:
        result = retrieve_exception_evidence(args.query)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] == "unsupported":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
