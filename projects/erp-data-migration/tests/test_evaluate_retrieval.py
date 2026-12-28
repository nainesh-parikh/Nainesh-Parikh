"""Test the labelled benchmark, failure metrics and CLI behaviour."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evaluate_retrieval import CASES_PATH, evaluate_retrieval, load_cases
from retrieve_exception_evidence import retrieve_exception_evidence


class TestRetrievalEvaluation(unittest.TestCase):
    def test_baseline_fixture_all_cases_pass(self):
        report = evaluate_retrieval()
        self.assertEqual(report["total_cases"], 24)
        self.assertEqual(report["passed_cases"], 24)
        self.assertEqual(report["failed_cases"], 0)
        self.assertEqual(report["unsupported_cases"], 9)
        self.assertEqual(report["unsafe_non_abstentions"], 0)
        for metric in ("status_accuracy", "exact_rule_set_accuracy", "valid_evidence_rate",
                       "rule_micro_precision", "rule_micro_recall"):
            self.assertEqual(report[metric], 1.0)
        self.assertEqual(sum(row["cases"] for row in report["by_category"].values()), 24)
        self.assertEqual(sum(row["passed"] for row in report["by_category"].values()), 24)

    def test_false_accept_and_missed_rule_are_measured(self):
        def drifted(query):
            if query == "Why was this purchase order delayed?":
                return retrieve_exception_evidence("negative quantity")
            if query == "DUPLICATE_RECORD;NEGATIVE_QUANTITY":
                return retrieve_exception_evidence("negative quantity")
            return retrieve_exception_evidence(query)

        report = evaluate_retrieval(retriever=drifted)
        self.assertEqual(report["failed_cases"], 2)
        self.assertEqual(report["unsafe_non_abstentions"], 1)
        self.assertLess(report["exact_rule_set_accuracy"], 1)
        self.assertLess(report["rule_micro_precision"], 1)
        self.assertLess(report["rule_micro_recall"], 1)
        self.assertEqual({row["id"] for row in report["cases"] if not row["passed"]},
                         {"multi-01", "reject-01"})

    def test_wrong_citation_fails_even_with_correct_rules(self):
        def wrong_citation(query):
            result = retrieve_exception_evidence(query)
            if query == "blank SKU":
                result["evidence"][0]["source"] = "made-up-reference"
            return result

        report = evaluate_retrieval(retriever=wrong_citation)
        self.assertEqual(report["exact_rule_set_accuracy"], 1)
        self.assertEqual(report["failed_cases"], 1)
        self.assertLess(report["valid_evidence_rate"], 1)

    def test_duplicates_malformed_and_empty_results_do_not_pass(self):
        def duplicate(query):
            result = retrieve_exception_evidence(query)
            if query == "MISSING_ITEM_CODE":
                result["evidence"].append(result["evidence"][0])
            return result

        report = evaluate_retrieval(retriever=duplicate)
        self.assertEqual(report["failed_cases"], 1)
        self.assertEqual(report["rule_micro_precision"], 1)
        self.assertEqual(report["rule_micro_recall"], 1)
        empty = evaluate_retrieval(retriever=lambda query: None)
        self.assertEqual(empty["failed_cases"], 24)
        self.assertIsNone(empty["rule_micro_precision"])
        self.assertEqual(empty["rule_micro_recall"], 0)
        self.assertEqual(empty["unsafe_non_abstentions"], 9)

    def test_malformed_fixtures_are_rejected(self):
        baseline = json.loads(CASES_PATH.read_text())
        mutations = (
            lambda doc: doc.update(schema_version=True),
            lambda doc: doc["cases"].append(doc["cases"][0]),
            lambda doc: doc["cases"][0].update(expected_rule_codes=["BOGUS"]),
            lambda doc: doc["cases"][0].update(expected_rule_codes=[]),
            lambda doc: doc["cases"][0].update(category="unsupported"),
            lambda doc: doc.update(cases=doc["cases"][:3]),
            lambda doc: doc.update(expected_source=""),
        )
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "cases.json"
            for mutate in mutations:
                with self.subTest(mutation=mutate):
                    document = json.loads(json.dumps(baseline))
                    mutate(document)
                    path.write_text(json.dumps(document))
                    with self.assertRaises(ValueError):
                        load_cases(path)

    def test_cli_pass_fail_and_invalid_fixture(self):
        script = CASES_PATH.parent.parent / "evaluate_retrieval.py"
        baseline = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
        self.assertEqual(baseline.returncode, 0)
        self.assertEqual(json.loads(baseline.stdout)["passed_cases"], 24)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "cases.json"
            changed = json.loads(CASES_PATH.read_text())
            changed["cases"][0]["expected_rule_codes"] = ["DUPLICATE_RECORD"]
            path.write_text(json.dumps(changed))
            failure = subprocess.run([sys.executable, str(script), "--cases", str(path)],
                                     capture_output=True, text=True)
            self.assertEqual(failure.returncode, 1)
            self.assertEqual(json.loads(failure.stdout)["failed_cases"], 1)
            path.write_text("{}")
            invalid = subprocess.run([sys.executable, str(script), "--cases", str(path)],
                                     capture_output=True, text=True)
            self.assertEqual(invalid.returncode, 2)


if __name__ == "__main__":
    unittest.main()
