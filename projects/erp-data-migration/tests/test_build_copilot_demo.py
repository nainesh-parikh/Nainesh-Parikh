"""Verify the offline demo against actual copilot evidence and its output boundary."""

import json
import subprocess
import sys
import tempfile
import unittest
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_copilot_demo as demo
from erp_review_copilot import review_exception
from retrieve_exception_evidence import PLAYBOOK_PATH, retrieve_exception_evidence


class ScenarioParser(HTMLParser):
    """Collect panel-local markup/text independently of the HTML generator."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.panels = []
        self.current = None
        self.elements = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.elements.append((tag, attrs))
        if tag == "details":
            self.current = {"attrs": attrs, "text": [], "elements": []}
            self.panels.append(self.current)
        if self.current is not None:
            self.current["elements"].append((tag, attrs))

    def handle_endtag(self, tag):
        if tag == "details":
            self.current = None

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"].append(data)


def parse_document(document):
    parser = ScenarioParser()
    parser.feed(document)
    parser.close()
    return parser


class TestCopilotDemo(unittest.TestCase):
    EXPECTED_QUERIES = (
        "MISSING_ITEM_CODE", "NEGATIVE_QUANTITY", "DUPLICATE_RECORD",
        "MISSING_ITEM_CODE;NEGATIVE_QUANTITY", "MISSING_ITEM_CODE;DUPLICATE_RECORD",
        "NEGATIVE_QUANTITY;DUPLICATE_RECORD",
        "MISSING_ITEM_CODE;NEGATIVE_QUANTITY;DUPLICATE_RECORD",
        "negative inventory and expired batch",
    )

    def test_exact_eight_scenarios_and_native_disclosure_controls(self):
        self.assertEqual(demo.scenario_queries(), self.EXPECTED_QUERIES)
        page = parse_document(demo.build_document())
        self.assertEqual(len(page.panels), len(self.EXPECTED_QUERIES))
        for index, (panel, query) in enumerate(zip(page.panels, self.EXPECTED_QUERIES), 1):
            with self.subTest(query=query):
                self.assertEqual(panel["attrs"]["id"], f"scenario-{index}")
                self.assertEqual(panel["attrs"]["name"], "scenarios")
                self.assertEqual("open" in panel["attrs"], index == 1)
                self.assertIn(query, panel["text"])
                self.assertEqual(sum(tag == "summary" for tag, _ in panel["elements"]), 1)

    def test_supported_panels_match_evidence_and_full_checklist(self):
        page = parse_document(demo.build_document())
        for panel, query in zip(page.panels[:7], self.EXPECTED_QUERIES[:7]):
            with self.subTest(query=query):
                text = panel["text"]
                elements = panel["elements"]
                evidence = retrieve_exception_evidence(query)["evidence"]
                review = review_exception(query)
                self.assertIn("Review ready", text)
                self.assertIn(review["reason"], text)
                self.assertIn(review["notice"], text)
                self.assertEqual(sum(tag == "article" for tag, _ in elements), len(evidence))
                self.assertEqual(sum(tag == "ol" and attrs.get("class") == "checklist"
                                     for tag, attrs in elements), len(evidence))
                self.assertEqual(sum(tag == "ol" and attrs.get("class") == "focus"
                                     for tag, attrs in elements), len(evidence))
                # All original steps appear in checklist order even when the first
                # is also shown in focus; each non-focus step appears exactly once.
                for rule in evidence:
                    self.assertIn(rule["rule_definition"], text)
                    self.assertIn(rule["rule_code"], text)
                    self.assertEqual(text.count(rule["review_steps"][0]), 2)
                    start = max(i for i, t in enumerate(text) if t == rule["review_steps"][0])
                    for step in rule["review_steps"][1:]:
                        self.assertEqual(text.count(step), 1)
                        self.assertGreater(text.index(step), start)
                        start = text.index(step)
                self.assertEqual(text.count("sql/validation.sql#inventory_exceptions"),
                                 len(evidence))

    def test_unsupported_panel_releases_no_review_evidence(self):
        panel = parse_document(demo.build_document()).panels[-1]
        self.assertIn("Unsupported — withheld", panel["text"])
        self.assertIn(review_exception(self.EXPECTED_QUERIES[-1])["reason"], panel["text"])
        self.assertFalse(any(tag in {"article", "ol"} for tag, _ in panel["elements"]))
        self.assertNotIn("sql/validation.sql#inventory_exceptions", panel["text"])

    def test_evidence_is_escaped_as_text_including_script_terminators(self):
        payload = '</script><img src="https://invalid.example" onerror="alert(1)"> &\' <tag>'
        source = json.loads(PLAYBOOK_PATH.read_text(encoding="utf-8"))
        source["rules"][0]["rule_definition"] = payload
        source["rules"][0]["review_steps"][0] = payload
        with tempfile.TemporaryDirectory() as work:
            playbook = Path(work) / "playbook.json"
            playbook.write_text(json.dumps(source), encoding="utf-8")
            document = demo.build_document(playbook)
        self.assertNotIn(payload, document)
        self.assertIn(escape(payload, quote=True), document)
        page = parse_document(document)
        self.assertIn(payload, page.panels[0]["text"])
        self.assertFalse(any(tag in {"img", "script", "tag"} for tag, _ in page.elements))

    def test_offline_markup_has_no_executable_or_external_resources(self):
        page = parse_document(demo.build_document())
        self.assertFalse(any(tag in {"script", "img", "iframe", "object", "embed", "link",
                                     "form", "input", "button", "base"}
                             for tag, _ in page.elements))
        self.assertFalse(any(key in {"href", "src", "action", "srcset"} or key.startswith("on")
                             for _, attrs in page.elements for key in attrs))
        policies = [attrs["content"] for tag, attrs in page.elements
                    if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy"]
        self.assertEqual(len(policies), 1)
        self.assertIn("default-src 'none'", policies[0])

    def test_repeatable_outputs_and_overwrite_protection(self):
        with tempfile.TemporaryDirectory() as work:
            first, second = [Path(work) / name for name in ("first.html", "second.html")]
            demo.build_demo(first)
            demo.build_demo(second)
            before = first.read_bytes()
            self.assertEqual(before, second.read_bytes())
            with self.assertRaises(FileExistsError):
                demo.build_demo(first)
            self.assertEqual(before, first.read_bytes())

    def test_invalid_playbook_aborts_without_output(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "bad.json"
            output = Path(work) / "demo.html"
            path.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                demo.build_demo(output, path)
            self.assertFalse(output.exists())

    def test_incomplete_copilot_response_aborts_without_output(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "demo.html"
            with patch.object(demo, "review_exception", return_value={
                "status": "review_ready", "review": [], "human_review_required": True,
            }):
                with self.assertRaises(ValueError):
                    demo.build_demo(output)
            self.assertFalse(output.exists())

    def test_cli_build_and_existing_output_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "demo.html"
            cmd = [sys.executable, str(demo.TEMPLATE_PATH.with_name("build_copilot_demo.py")),
                   "--output", str(path)]
            first = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            before = path.read_bytes()
            self.assertIn(b"ERP review copilot", before)
            second = subprocess.run(cmd, capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(before, path.read_bytes())

    def test_non_html_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "not-html.txt"
            with self.assertRaises(ValueError):
                demo.build_demo(path)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
