"""Local manifest validator for a future separate ARM sysroot.

Manifests are synthetic metadata only.  The validator reads local files to
check SHA-256 digests and never fetches packages, installs software, follows a
symlink outside the supplied root or executes any input.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.runtime_sysroot import SysrootError, SysrootResolver

MANIFEST_SCHEMA = "entrynav-linkage-sysroot-manifest/v1"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
LICENSE_RE = re.compile(r"^[A-Za-z0-9.+() -]+$")
MAX_PROVENANCE_LENGTH = 512
MAX_LICENSE_LENGTH = 128


class LinkageManifestError(ValueError):
    """Raised for invalid or non-matching sysroot manifest data."""


@dataclass(frozen=True)
class ManifestFile:
    path: str
    sha256: str
    license: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "sha256": self.sha256, "license": self.license}


@dataclass(frozen=True)
class SysrootManifest:
    provenance: str
    architecture: dict[str, Any]
    files: tuple[ManifestFile, ...]

    def by_path(self) -> dict[str, ManifestFile]:
        return {item.path: item for item in self.files}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": MANIFEST_SCHEMA,
            "provenance": self.provenance,
            "architecture": dict(self.architecture),
            "files": [item.to_dict() for item in self.files],
        }


def _duplicate_key_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LinkageManifestError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _expect_dict(value: Any, label: str, required: set[str], optional: set[str] = set()) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise LinkageManifestError(f"{label} must be an object")
    missing = sorted(required - set(value))
    extra = sorted(set(value) - required - optional)
    if missing or extra:
        raise LinkageManifestError(
            f"{label} fields invalid (missing={missing}, unknown={extra})"
        )
    return value


def _validate_provenance(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LinkageManifestError("provenance must be a non-empty string")
    if len(value) > MAX_PROVENANCE_LENGTH:
        raise LinkageManifestError("provenance exceeds length limit")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise LinkageManifestError("provenance contains control characters")
    return value


def _validate_architecture(value: Any) -> dict[str, Any]:
    arch = _expect_dict(
        value,
        "manifest.architecture",
        {"machine", "class_bits", "little_endian", "eabi_version", "float_abi"},
    )
    expected = {
        "machine": "EM_ARM",
        "class_bits": 32,
        "little_endian": True,
        "eabi_version": 5,
        "float_abi": "hard",
    }
    for key, expected_value in expected.items():
        actual = arch[key]
        if key == "class_bits" or key == "eabi_version":
            if isinstance(actual, bool) or not isinstance(actual, int):
                raise LinkageManifestError(f"architecture.{key} must be an integer")
        elif isinstance(actual, bool) != isinstance(expected_value, bool):
            raise LinkageManifestError(f"architecture.{key} has wrong type")
        if actual != expected_value:
            raise LinkageManifestError(
                f"architecture.{key} must be {expected_value!r}, got {actual!r}"
            )
    return dict(arch)


def _validate_relative_manifest_path(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise LinkageManifestError(f"{label} must be a non-empty relative path")
    if "\x00" in value or "\\" in value:
        raise LinkageManifestError(f"{label} contains a forbidden character")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value) or "://" in value:
        raise LinkageManifestError(f"{label} must be a relative local path: {value!r}")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise LinkageManifestError(f"{label} is not a clean relative path: {value!r}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise LinkageManifestError(f"{label} contains control characters")
    return value


def _validate_license(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LinkageManifestError(f"{label} must be a non-empty license field")
    if len(value) > MAX_LICENSE_LENGTH:
        raise LinkageManifestError(f"{label} exceeds length limit")
    if not LICENSE_RE.fullmatch(value):
        raise LinkageManifestError(f"{label} contains unsupported characters: {value!r}")
    return value


def parse_manifest(data: Any) -> SysrootManifest:
    root = _expect_dict(
        data, "manifest", {"schema", "provenance", "architecture", "files"}
    )
    if root["schema"] != MANIFEST_SCHEMA:
        raise LinkageManifestError(f"unsupported manifest schema: {root['schema']!r}")
    provenance = _validate_provenance(root["provenance"])
    architecture = _validate_architecture(root["architecture"])
    raw_files = root["files"]
    if not isinstance(raw_files, list) or not raw_files:
        raise LinkageManifestError("manifest.files must be a non-empty list")
    files: list[ManifestFile] = []
    seen_paths: set[str] = set()
    for index, raw in enumerate(raw_files):
        label = f"manifest.files[{index}]"
        entry = _expect_dict(raw, label, {"path", "sha256", "license"})
        path = _validate_relative_manifest_path(entry["path"], f"{label}.path")
        if path in seen_paths:
            raise LinkageManifestError(f"duplicate manifest path: {path}")
        seen_paths.add(path)
        digest = entry["sha256"]
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise LinkageManifestError(f"{label}.sha256 must be 64 lowercase hex digits")
        license_value = _validate_license(entry["license"], f"{label}.license")
        files.append(ManifestFile(path=path, sha256=digest, license=license_value))
    return SysrootManifest(
        provenance=provenance,
        architecture=architecture,
        files=tuple(files),
    )


def load_manifest(path: str | Path) -> SysrootManifest:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LinkageManifestError(f"cannot read manifest: {exc}") from exc
    try:
        data = json.loads(text, object_pairs_hook=_duplicate_key_hook)
    except json.JSONDecodeError as exc:
        raise LinkageManifestError(f"invalid manifest JSON: {exc}") from exc
    return parse_manifest(data)


def verify_manifest_files(
    manifest: SysrootManifest,
    root: str | Path,
) -> dict[str, Any]:
    """Check every manifest entry inside ``root`` read-only by SHA-256."""
    if not isinstance(manifest, SysrootManifest):
        raise LinkageManifestError("verify_manifest_files requires a SysrootManifest")
    root_path = Path(root)
    try:
        resolver = SysrootResolver(root_path)
    except SysrootError as exc:
        raise LinkageManifestError(f"invalid sysroot root: {exc}") from exc
    verified: dict[str, str] = {}
    total_bytes = 0
    for item in manifest.files:
        try:
            resolution = resolver.resolve("/" + item.path)
        except SysrootError as exc:
            raise LinkageManifestError(
                f"unsafe or missing manifest path {item.path}: {exc}"
            ) from exc
        host_path = resolution.host_path
        if not host_path.is_file():
            raise LinkageManifestError(f"manifest file is not a regular file: {item.path}")
        payload = host_path.read_bytes()
        actual = hashlib.sha256(payload).hexdigest()
        if actual != item.sha256:
            raise LinkageManifestError(
                f"digest mismatch for {item.path}: expected {item.sha256}, got {actual}"
            )
        verified[item.path] = actual
        total_bytes += len(payload)
    return {
        "verified": True,
        "file_count": len(verified),
        "total_bytes": total_bytes,
        "files": {path: {"sha256": verified[path]} for path in sorted(verified)},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.linkage_manifest",
        description="Validate a local synthetic ARM sysroot manifest.",
    )
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--root")
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        output: dict[str, Any] = {
            "valid": True,
            "schema": MANIFEST_SCHEMA,
            "file_count": len(manifest.files),
            "architecture": manifest.architecture,
        }
        if args.root is not None:
            output["files"] = verify_manifest_files(manifest, args.root)
    except (LinkageManifestError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(output, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
