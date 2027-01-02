"""Independently verify the file inventory and hashes of a completed demo bundle.

This read-only check assumes a stationary local directory and an unsigned
manifest. It verifies integrity, not authorship, business correctness or DAX.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path

MANIFEST = "evidence_manifest.json"


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def safe_path(value: object) -> str:
    """Require a canonical, portable, relative POSIX file path."""
    if not isinstance(value, str) or not value:
        raise ValueError("Artifact path must be a nonempty string")
    if (any(part in ("", ".", "..") for part in value.split("/"))
            or "\\" in value or ":" in value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or value == MANIFEST):
        raise ValueError(f"Unsafe artifact path: {value!r}")
    return value


def read_index(root: Path) -> dict[str, tuple[int, str]]:
    path = root / MANIFEST
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Manifest must be a regular file, not a symlink")
    with path.open(encoding="utf-8") as handle:
        manifest = json.load(handle, object_pairs_hook=unique_object,
                             parse_constant=reject_constant)
    if (not isinstance(manifest, dict)
            or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != 1
            or manifest.get("status") != "completed"):
        raise ValueError("Expected a completed schema-version-1 manifest")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise ValueError("Manifest must contain a nonempty artifacts list")
    index = {}
    for entry in artifacts:
        if not isinstance(entry, dict) or set(entry) != {"path", "bytes", "sha256"}:
            raise ValueError("Invalid artifact entry fields")
        name = safe_path(entry["path"])
        if name in index:
            raise ValueError(f"Duplicate artifact path: {name!r}")
        size, digest = entry["bytes"], entry["sha256"]
        if type(size) is not int or size < 0:
            raise ValueError(f"Invalid byte count: {name!r}")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError(f"Invalid SHA-256: {name!r}")
        index[name] = (size, digest)
    return index


def file_inventory(root: Path) -> dict[str, Path]:
    """Walk real directory entries without following symlinks."""
    result = {}

    def on_error(error: OSError) -> None:
        raise error

    for directory, dirs, files in os.walk(root, followlinks=False, onerror=on_error):
        for name in sorted(dirs + files):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode):
                raise ValueError(f"Unexpected symlink or special file: {relative!r}")
            if relative != MANIFEST:
                result[relative] = path
    return result


def fingerprint(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            size += len(block)
            digest.update(block)
    return size, digest.hexdigest()


def verify_bundle(root: Path) -> dict:
    """Return measured file and byte counts or raise on the first failure."""
    root = Path(root)
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("Bundle root must be a real directory, not a symlink")
    index = read_index(root)
    actual = file_inventory(root)
    missing, extra = sorted(index.keys() - actual.keys()), sorted(actual.keys() - index.keys())
    if missing or extra:
        raise ValueError(f"File inventory mismatch: missing={missing!r}; unexpected={extra!r}")
    total = 0
    for name in sorted(index):
        size, digest = fingerprint(actual[name])
        expected_size, expected_digest = index[name]
        if size != expected_size:
            raise ValueError(f"Byte count mismatch: {name!r}")
        if digest != expected_digest:
            raise ValueError(f"SHA-256 mismatch: {name!r}")
        total += size
    return {"status": "verified", "artifact_count": len(index), "artifact_bytes": total,
            "scope": "file inventory and SHA-256 against unsigned manifest; not native DAX"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir", type=Path, required=True,
                        help="Existing completed demo bundle directory")
    args = parser.parse_args()
    try:
        result = verify_bundle(args.bundle_dir)
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
