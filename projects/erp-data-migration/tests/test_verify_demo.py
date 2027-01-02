"""Check the independent verifier against real output and corrupted copies."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from run_demo import run_demo
from verify_demo import MANIFEST, verify_bundle


class TestVerifyDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.original = Path(temp.name) / "original"
        cls.manifest = run_demo(cls.original, rows=100, seed=42)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "bundle"
        shutil.copytree(self.original, self.root)

    def read_manifest(self):
        return json.loads((self.root / MANIFEST).read_text(encoding="utf-8"))

    def write_manifest(self, manifest):
        (self.root / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.root.rglob("*") if p.is_file()}

    def test_valid_real_bundle_and_read_only(self):
        before = self.snapshot()
        result = verify_bundle(self.root)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["artifact_count"], len(self.manifest["artifacts"]))
        self.assertEqual(result["artifact_bytes"],
                         sum(x["bytes"] for x in self.manifest["artifacts"]))
        self.assertEqual(verify_bundle(self.root), result)
        self.assertEqual(before, self.snapshot())

    def test_same_size_content_tampering(self):
        path = self.root / "dashboard.html"
        contents = path.read_bytes()
        path.write_bytes(bytes([contents[0] ^ 1]) + contents[1:])
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            verify_bundle(self.root)

    def test_truncated_artifact(self):
        path = self.root / "dashboard.html"
        path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Byte count mismatch"):
            verify_bundle(self.root)

    def test_missing_and_unexpected_artifacts(self):
        (self.root / "dashboard.html").unlink()
        (self.root / "extra.txt").write_text("extra", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing=.*dashboard.html.*unexpected=.*extra.txt"):
            verify_bundle(self.root)

    def test_extra_file_in_nested_directory(self):
        (self.root / "source" / "unknown.csv").touch()
        with self.assertRaisesRegex(ValueError, "unexpected=.*source/unknown.csv"):
            verify_bundle(self.root)

    def test_missing_manifest(self):
        (self.root / MANIFEST).unlink()
        with self.assertRaises(FileNotFoundError):
            verify_bundle(self.root)

    def test_invalid_json_and_duplicate_keys(self):
        for body in ("{", '{"schema_version":1,"schema_version":1}', '{"value":NaN}'):
            with self.subTest(body=body):
                (self.root / MANIFEST).write_text(body, encoding="utf-8")
                with self.assertRaises(ValueError):
                    verify_bundle(self.root)

    def test_incomplete_or_wrong_schema(self):
        for key, value in (("status", "running"), ("schema_version", 2),
                           ("schema_version", True), ("schema_version", 1.0)):
            with self.subTest(key=key, value=value):
                manifest = json.loads(json.dumps(self.manifest))
                manifest[key] = value
                self.write_manifest(manifest)
                with self.assertRaisesRegex(ValueError, "completed schema-version-1"):
                    verify_bundle(self.root)

    def test_invalid_artifact_lists_and_entries(self):
        for entries in ([], None, {}, [None], [{"path": "foo"}]):
            with self.subTest(entries=entries):
                manifest = self.read_manifest()
                manifest["artifacts"] = entries
                self.write_manifest(manifest)
                with self.assertRaises(ValueError):
                    verify_bundle(self.root)

    def test_invalid_sizes_and_digests(self):
        for key, value in (("bytes", -1), ("bytes", True), ("bytes", "12"),
                           ("sha256", "z" * 64), ("sha256", "a" * 63),
                           ("sha256", None)):
            with self.subTest(key=key, value=value):
                manifest = json.loads(json.dumps(self.manifest))
                manifest["artifacts"][0][key] = value
                self.write_manifest(manifest)
                with self.assertRaisesRegex(ValueError, "Invalid (byte count|SHA-256)"):
                    verify_bundle(self.root)

    def test_duplicate_path(self):
        manifest = self.read_manifest()
        manifest["artifacts"].append(manifest["artifacts"][0])
        self.write_manifest(manifest)
        with self.assertRaisesRegex(ValueError, "Duplicate artifact path"):
            verify_bundle(self.root)

    def test_unsafe_paths(self):
        for name in ("/etc/passwd", "../outside", "source/../outside", "./source/file",
                     "source//file", "source/file/", r"source\file", "C:/file",
                     r"\server\file", "source/\x00file", "source/\nfile", MANIFEST, "", None):
            with self.subTest(name=name):
                manifest = json.loads(json.dumps(self.manifest))
                manifest["artifacts"][0]["path"] = name
                self.write_manifest(manifest)
                with self.assertRaisesRegex(ValueError, "[Pp]ath"):
                    verify_bundle(self.root)

    def test_symlink_artifact(self):
        path = self.root / "dashboard.html"
        path.unlink()
        self.make_symlink(path, self.original / "dashboard.html")
        with self.assertRaisesRegex(ValueError, "symlink"):
            verify_bundle(self.root)

    def make_symlink(self, path, target, directory=False):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except (NotImplementedError, OSError):
            self.skipTest("Symlinks not available on this platform")

    def test_symlink_directory(self):
        shutil.rmtree(self.root / "source")
        self.make_symlink(self.root / "source", self.original / "source", directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            verify_bundle(self.root)

    def test_symlink_manifest(self):
        (self.root / MANIFEST).unlink()
        self.make_symlink(self.root / MANIFEST, self.original / MANIFEST)
        with self.assertRaisesRegex(ValueError, "symlink"):
            verify_bundle(self.root)

    def test_symlink_bundle_root(self):
        alias = self.root.parent / "alias"
        self.make_symlink(alias, self.root, directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            verify_bundle(alias)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO not available")
    def test_special_file(self):
        os.mkfifo(self.root / "pipe")
        with self.assertRaisesRegex(ValueError, "special file"):
            verify_bundle(self.root)

    def test_command_exit_status(self):
        command = [sys.executable, str(PROJECT / "verify_demo.py"),
                   "--bundle-dir", str(self.root)]
        passed = subprocess.run(command, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(passed.stdout)["status"], "verified")
        (self.root / "dashboard.html").unlink()
        failed = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(failed.stdout, "")
        self.assertIn("File inventory mismatch", failed.stderr)


if __name__ == "__main__":
    unittest.main()
