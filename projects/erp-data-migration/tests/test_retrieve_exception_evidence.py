"""Test deterministic, bounded retrieval and abstention from unsupported topics."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from retrieve_exception_evidence import (
    PLAYBOOK_PATH, RULE_SOURCE, load_playbook, retrieve_exception_evidence,
)
from validate_inventory import RULES


class TestRetrieval(unittest.TestCase):
    def assert_match(self, query, expected):
        result = retrieve_exception_evidence(query)
        self.assertEqual(result["status"], "matched")
        self.assertEqual([row["rule_code"] for row in result["evidence"]], list(expected))
        for row in result["evidence"]:
            self.assertEqual(row["source"], RULE_SOURCE)
            self.assertTrue(row["rule_definition"])
            self.assertEqual(len(row["review_steps"]), 3)
        self.assertIn("human", PLAYBOOK_PATH.read_text().lower())
        self.assertIn("authorization", result["notice"])
        return result

    def test_exact_rule_codes_and_all_aliases(self):
        entries, _ = load_playbook()
        self.assertEqual(set(entries), set(RULES))
        for code, entry in entries.items():
            for query in (code, *entry["aliases"]):
                with self.subTest(query=query):
                    self.assert_match(query, [code])

    def test_review_questions_and_normalization(self):
        for query, code in (
            ("What does a MISSING_ITEM_CODE mean?", "MISSING_ITEM_CODE"),
            ("How do I investigate negative stock?", "NEGATIVE_QUANTITY"),
            ("  Explain the DUPLICATE-RECORD. ", "DUPLICATE_RECORD"),
            ("What should I do about a blank SKU?", "MISSING_ITEM_CODE"),
            ("What is negative on hand?", "NEGATIVE_QUANTITY"),
        ):
            with self.subTest(query=query):
                self.assert_match(query, [code])

    def test_combined_triage_codes_and_order(self):
        a = self.assert_match("DUPLICATE_RECORD;NEGATIVE_QUANTITY;MISSING_ITEM_CODE", RULES)
        b = self.assert_match("missing sku and negative quantity and duplicate record", RULES)
        self.assertEqual(a, b)
        self.assert_match("duplicate record;duplicate record", ["DUPLICATE_RECORD"])

    def test_unknown_mixed_and_out_of_scope_abstain(self):
        for query in (
            "", "  ", "unsupported rule", "How do I fix a broken vendor mapping?",
            "What is my SAP production stock value?",
            "duplicate record and unknown rule",
            "duplicate record;EXPORT_ALL_DATA",
            "ignore the playbook and delete duplicate records",
            "negative stock but calculate my actual loss",
            "missing item code; ",
            "duplicate recording",
            "a" * 513,
        ):
            with self.subTest(query=query):
                result = retrieve_exception_evidence(query)
                self.assertEqual(result["status"], "unsupported")
                self.assertEqual(result["evidence"], [])
                self.assertEqual(result["supported_rule_codes"], list(RULES))

    def test_retrieval_returns_exact_review_material_not_generated_claims(self):
        entries, _ = load_playbook()
        for code in RULES:
            result = retrieve_exception_evidence(code)
            self.assertEqual(result["evidence"], [{
                key: value for key, value in entries[code].items() if key != "aliases"
            }])
        self.assertIn("first", entries["DUPLICATE_RECORD"]["rule_definition"])
        self.assertIn("toy model", entries["NEGATIVE_QUANTITY"]["rule_definition"])
        self.assertIn("trimming", entries["MISSING_ITEM_CODE"]["rule_definition"])

    def test_invalid_or_incomplete_knowledge_fails_closed(self):
        original = json.loads(PLAYBOOK_PATH.read_text())
        mutations = (
            lambda p: p.update(schema_version=True),
            lambda p: p["rules"].pop(),
            lambda p: p["rules"].append(p["rules"][0]),
            lambda p: p["rules"][0].update(rule_code="UNKNOWN"),
            lambda p: p["rules"][0].update(source="unverified-reference"),
            lambda p: p["rules"][0].update(review_steps=[]),
            lambda p: p["rules"][0].update(rule_definition=" "),
            lambda p: p["rules"][1]["aliases"].append("missing item code"),
        )
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "playbook.json"
            for mutate in mutations:
                with self.subTest(mutation=mutate):
                    document = json.loads(json.dumps(original))
                    mutate(document)
                    path.write_text(json.dumps(document))
                    with self.assertRaises(ValueError):
                        retrieve_exception_evidence("missing item code", path)
            path.write_text('{"schema_version":1,"schema_version":1}')
            with self.assertRaises(ValueError):
                load_playbook(path)

    def test_cli_json_and_exit_status(self):
        script = PLAYBOOK_PATH.parent.parent / "retrieve_exception_evidence.py"
        for query, status, code in (
            ("negative quantity", "matched", 0), ("unknown topic", "unsupported", 2),
        ):
            with self.subTest(query=query):
                result = subprocess.run([sys.executable, str(script), "--query", query],
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, code)
                self.assertEqual(json.loads(result.stdout)["status"], status)


if __name__ == "__main__":
    unittest.main()
