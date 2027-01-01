"""Exercise the full synthetic ERP workflow, evidence integrity and publication safety."""

import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import run_demo as demo


class TestRunDemo(unittest.TestCase):
    EXPECTED_ARTIFACTS = {
        "source/clean_inventory.csv", "source/legacy_inventory.csv", "source/expected_issues.csv",
        "validation/inventory_exceptions.csv", "validation/validation_summary.json",
        "migration/target_inventory.csv", "migration/quarantine_inventory.csv",
        "migration/site_reconciliation.csv", "migration/migration_summary.json",
        "dashboard.html", "bi/dim_site.csv", "bi/dim_rule.csv", "bi/fact_migration.csv",
        "bi/fact_exceptions.csv", "review_queue.csv", "retrieval_evaluation.json",
        "copilot_review.json", "copilot_unsupported.json", "copilot.html",
        "bi_acceptance.json", "acceptance_query.dax",
    }

    def assert_bundle(self, output, manifest, rows, seed):
        per_rule = max(1, rows // 100)
        self.assertEqual(manifest, json.loads((output / demo.MANIFEST).read_text(encoding="utf-8")))
        self.assertEqual(manifest["status"], "completed")
        self.assertEqual(manifest["fixture"], {"clean_rows": rows, "legacy_rows": rows + per_rule,
                                              "expected_issues": 3 * per_rule, "seed": seed})
        reconciliation = manifest["reconciliation"]
        self.assertEqual(reconciliation["source_rows"], rows + per_rule)
        self.assertEqual(reconciliation["target_rows"], rows - 2 * per_rule)
        self.assertEqual(reconciliation["quarantine_rows"], 3 * per_rule)
        self.assertTrue(reconciliation["reconciled"])
        self.assertTrue(manifest["validation"]["exact_synthetic_oracle_match"])
        for measure, variance in (("rows", "row_variance"), ("units", "quantity_variance"),
                                  ("value_cents", "value_variance_cents")):
            self.assertEqual(reconciliation[variance], 0)
            self.assertEqual(reconciliation[f"source_{measure}"],
                             reconciliation[f"target_{measure}"] + reconciliation[f"quarantine_{measure}"])
        self.assertEqual(manifest["review_queue"]["quarantined_rows"], 3 * per_rule)
        self.assertEqual(manifest["retrieval_evaluation"]["passed_cases"], 24)
        self.assertEqual(manifest["retrieval_evaluation"]["unsafe_non_abstentions"], 0)
        self.assertEqual(manifest["copilot"]["supported_status"], "review_ready")
        self.assertEqual(manifest["copilot"]["unsupported_status"], "unsupported")
        self.assertEqual(json.loads((output / "copilot_unsupported.json").read_text())["review"], [])

        self.assertEqual({row["path"] for row in manifest["artifacts"]}, self.EXPECTED_ARTIFACTS)
        self.assertEqual(len(manifest["artifacts"]), len(self.EXPECTED_ARTIFACTS))
        self.assertEqual({p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()},
                         self.EXPECTED_ARTIFACTS | {demo.MANIFEST})
        for item in manifest["artifacts"]:
            with self.subTest(path=item["path"]):
                content = (output / item["path"]).read_bytes()
                self.assertEqual(item["bytes"], len(content))
                self.assertEqual(item["sha256"], hashlib.sha256(content).hexdigest())
        self.assertNotIn(str(output), (output / demo.MANIFEST).read_text(encoding="utf-8"))
        acceptance = json.loads((output / "bi_acceptance.json").read_text(encoding="utf-8"))
        bi = manifest["bi_acceptance"]
        self.assertEqual(bi["status"], "passed")
        self.assertEqual(bi["scenario_count"], len(acceptance["scenarios"]))
        self.assertEqual(bi["expected_metric_cells"], bi["scenario_count"] * 17)
        digest = hashlib.sha256(json.dumps(acceptance, sort_keys=True, separators=(",", ":"),
                                          allow_nan=False).encode()).hexdigest()
        self.assertEqual(bi["audit_sha256"], digest)
        query = (output / "acceptance_query.dax").read_text(encoding="utf-8")
        self.assertIn(digest, query)
        self.assertIn("EVALUATE", query)
        self.assertEqual(query.count('"audit_sha256"'), bi["scenario_count"])
        self.assertEqual(bi["native_dax_execution"], "not_run")
        self.assertEqual(bi["native_result_grid"], "not_included")

    def test_small_baseline_and_exact_oracle(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "small bundle"
            manifest = demo.run_demo(output, rows=3, seed=7)
            self.assert_bundle(output, manifest, 3, 7)
            self.assertEqual(manifest["bi_acceptance"]["scenario_count"], 18)
            with (output / "source/expected_issues.csv").open(newline="") as expected, \
                    (output / "validation/inventory_exceptions.csv").open(newline="") as actual:
                fields = ("source_row_number", "record_id", "issue_code", "field")
                self.assertEqual({tuple(row[key] for key in fields) for row in csv.DictReader(expected)},
                                 {tuple(row[key] for key in fields) for row in csv.DictReader(actual)})
            self.assertEqual(list(Path(work).iterdir()), [output])

    def test_1000_rows_and_deterministic_artifacts(self):
        with tempfile.TemporaryDirectory() as work:
            first, second = (Path(work) / name for name in ("first", "second"))
            a = demo.run_demo(first, 1000, 42)
            b = demo.run_demo(second, 1000, 42)
            self.assert_bundle(first, a, 1000, 42)
            self.assertEqual(a, b)
            self.assertEqual(a["bi_acceptance"]["scenario_count"], 42)
            self.assertEqual((first / demo.MANIFEST).read_bytes(), (second / demo.MANIFEST).read_bytes())
            for path in self.EXPECTED_ARTIFACTS:
                self.assertEqual((first / path).read_bytes(), (second / path).read_bytes(), path)

    def test_100000_rows_and_financial_totals(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "large"
            result = demo.run_demo(output, 100000, 42)
            self.assert_bundle(output, result, 100000, 42)
            self.assertEqual(result["reconciliation"]["source_units"], 250216368)
            self.assertEqual(result["reconciliation"]["source_value_cents"], 30983680411556)
            self.assertEqual(result["reconciliation"]["target_value_cents"], 30355480506439)
            self.assertEqual(result["reconciliation"]["quarantine_value_cents"], 628199905117)
            self.assertEqual(result["bi_acceptance"]["scenario_count"], 42)

    def test_existing_directory_file_and_dangling_symlink_are_untouched(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            directory, file, link = (root / name for name in ("existing", "file", "link"))
            directory.mkdir()
            (directory / "keep.txt").write_text("preserve")
            file.write_text("also preserve")
            paths = [directory, file]
            try:
                link.symlink_to(root / "missing")
            except (OSError, NotImplementedError):
                pass  # Some Windows environments disallow symlinks.
            else:
                paths.append(link)
            for output in paths:
                with self.subTest(output=output), patch.object(demo, "build_bundle") as build:
                    with self.assertRaises(FileExistsError):
                        demo.run_demo(output, 3)
                    build.assert_not_called()
            self.assertEqual((directory / "keep.txt").read_text(), "preserve")
            self.assertEqual(file.read_text(), "also preserve")
            self.assertFalse((root / "missing").exists())
            self.assertEqual(set(root.iterdir()), set(paths))

    def test_failure_after_prior_stages_leaves_no_output_or_staging(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "failed"
            with patch.object(demo, "audit_bi_model", side_effect=ValueError("injected audit failure")):
                with self.assertRaisesRegex(ValueError, "injected audit failure"):
                    demo.run_demo(output, 12)
            self.assertEqual(list(Path(work).iterdir()), [])

    def test_mismatching_oracle_prevents_migration_and_publication(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "failed"
            with patch.object(demo, "issue_keys", side_effect=[[('wrong',)], [('other',)]]), \
                    patch.object(demo, "migrate_inventory") as migrate:
                with self.assertRaisesRegex(ValueError, "fixture oracle"):
                    demo.run_demo(output, 3)
                migrate.assert_not_called()
            self.assertEqual(list(Path(work).iterdir()), [])

    def test_partial_publish_failure_cleans_only_created_output(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            output = root / "failed"
            unrelated = root / "keep.txt"
            unrelated.write_text("untouched")
            copy = demo.shutil.copyfileobj
            calls = 0

            def fail_second(source, target):
                nonlocal calls
                calls += 1
                if calls == 2:
                    target.write(b"partial")
                    raise OSError("injected copy failure")
                return copy(source, target)

            publish = demo.publish_bundle

            def fail_publication(stage, destination):
                with patch.object(demo.shutil, "copyfileobj", side_effect=fail_second):
                    return publish(stage, destination)

            with patch.object(demo, "publish_bundle", side_effect=fail_publication):
                with self.assertRaisesRegex(OSError, "injected copy failure"):
                    demo.run_demo(output, 3)
            self.assertEqual(calls, 2)
            self.assertEqual(list(root.iterdir()), [unrelated])
            self.assertEqual(unrelated.read_text(), "untouched")

    def test_destination_created_during_build_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            output = root / "competing"
            build = demo.build_bundle

            def competing_build(stage, rows, seed):
                result = build(stage, rows, seed)
                output.mkdir()
                (output / "keep.txt").write_text("other writer")
                return result

            with patch.object(demo, "build_bundle", side_effect=competing_build):
                with self.assertRaises(FileExistsError):
                    demo.run_demo(output, 3)
            self.assertEqual(list(root.iterdir()), [output])
            self.assertEqual(list(output.iterdir()), [output / "keep.txt"])
            self.assertEqual((output / "keep.txt").read_text(), "other writer")

    def test_cli_from_outside_project_and_invalid_arguments(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            output = root / "CLI bundle"
            args = [sys.executable, str(PROJECT / "run_demo.py"), "--output-dir", str(output),
                    "--rows", "3", "--seed", "-12"]
            result = subprocess.run(args, cwd=root, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout)["target_rows"], 1)
            self.assertEqual(json.loads(result.stdout)["native_dax_execution"], "not_run")
            self.assert_bundle(output, json.loads((output / demo.MANIFEST).read_text()), 3, -12)
            for params in ([("--rows", "2"), ("--output-dir", str(root / "invalid"))],
                           [("--rows", "3"), ("--output-dir", str(root / "missing" / "nested"))]):
                rejected = subprocess.run([sys.executable, str(PROJECT / "run_demo.py"),
                                           *(value for pair in params for value in pair)],
                                          cwd=root, capture_output=True, text=True)
                self.assertNotEqual(rejected.returncode, 0)
                self.assertEqual(rejected.stdout, "")
            self.assertEqual(list(root.iterdir()), [output])


if __name__ == "__main__":
    unittest.main()
