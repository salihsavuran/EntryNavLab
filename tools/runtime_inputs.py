"""Validation helpers for the pinned sanitized F48 runtime snapshot.

The snapshot is read as data only.  No file listed in the snapshot is
executed, and this module never consults the network.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

PACKAGE_ID_RE = re.compile(r"^[0-9A-F]{8}$")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
VERSION_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*_[0-9]+(?:\.[0-9]+)*$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SNAPSHOT_FILES = (
    "package-map.json",
    "elf-dependencies.json",
    "runtime-compatibility.md",
)


class RuntimeInputError(ValueError):
    """Raised when supplied runtime input data violates the lab schema."""


def _duplicate_key_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RuntimeInputError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _load_json(path: Path) -> Any:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeInputError(f"cannot read {path.name}: {exc}") from exc
    try:
        return json.loads(raw, object_pairs_hook=_duplicate_key_hook)
    except json.JSONDecodeError as exc:
        raise RuntimeInputError(f"invalid JSON in {path.name}: {exc}") from exc


def _expect_dict(value: Any, label: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RuntimeInputError(f"{label} must be an object")
    if set(value) != keys:
        missing = sorted(keys - set(value))
        extra = sorted(set(value) - keys)
        raise RuntimeInputError(
            f"{label} keys mismatch (missing={missing}, extra={extra})"
        )
    return value


def _expect_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise RuntimeInputError(f"{label} must be a non-empty string")
    return value


def _expect_list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise RuntimeInputError(f"{label} must be a list")
    return value


def validate_relative_path(path: Any, label: str) -> str:
    text = _expect_str(path, label)
    if "\x00" in text or "\\" in text:
        raise RuntimeInputError(f"{label} contains a forbidden character")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise RuntimeInputError(f"{label} must be relative: {text!r}")
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise RuntimeInputError(f"{label} is not a clean relative path: {text!r}")
    return text


def validate_guest_absolute_path(path: Any, label: str) -> str:
    text = _expect_str(path, label)
    if "\x00" in text or "\\" in text:
        raise RuntimeInputError(f"{label} contains a forbidden character")
    if not text.startswith("/") or text.startswith("//"):
        raise RuntimeInputError(f"{label} must be a single guest-absolute path: {text!r}")
    parts = text[1:].split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise RuntimeInputError(f"{label} is not a normalized guest path: {text!r}")
    return text


def validate_library_name(name: Any, label: str) -> str:
    text = _expect_str(name, label)
    if any(ch in text for ch in ("\x00", "/", "\\")) or text in (".", ".."):
        raise RuntimeInputError(f"{label} must be a plain library name: {text!r}")
    return text


def validate_version(version: Any, label: str) -> str:
    text = _expect_str(version, label)
    if not VERSION_RE.fullmatch(text):
        raise RuntimeInputError(f"{label} must be a three-part numeric version: {text!r}")
    return text


def validate_version_label(label_value: Any, label: str) -> str:
    text = _expect_str(label_value, label)
    if not VERSION_LABEL_RE.fullmatch(text):
        raise RuntimeInputError(f"{label} is not a version label: {text!r}")
    return text


def _validate_unique_names(values: list[Any], label: str) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for index, value in enumerate(values):
        name = validate_library_name(value, f"{label}[{index}]")
        if name in seen:
            raise RuntimeInputError(f"duplicate name in {label}: {name!r}")
        seen.add(name)
        result.append(name)
    return result


def parse_package_map(data: Any) -> dict[str, Any]:
    root = _expect_dict(data, "package-map", {"platform", "scope", "packages"})
    _expect_str(root["platform"], "package-map.platform")
    _expect_str(root["scope"], "package-map.scope")
    packages = _expect_list(root["packages"], "package-map.packages")
    if not packages:
        raise RuntimeInputError("package-map.packages must not be empty")
    ids: list[str] = []
    files: list[str] = []
    seen_files: set[str] = set()
    for index, raw in enumerate(packages):
        label = f"package-map.packages[{index}]"
        package = _expect_dict(raw, label, {"id", "version", "note", "files"})
        package_id = _expect_str(package["id"], f"{label}.id")
        if not PACKAGE_ID_RE.fullmatch(package_id):
            raise RuntimeInputError(f"{label}.id must be eight uppercase hex digits")
        if package_id in ids:
            raise RuntimeInputError(f"duplicate package ID: {package_id}")
        ids.append(package_id)
        validate_version(package["version"], f"{label}.version")
        _expect_str(package["note"], f"{label}.note")
        package_files = _expect_list(package["files"], f"{label}.files")
        expected_prefix = package_id[-4:].lower()
        for file_index, raw_path in enumerate(package_files):
            path = validate_relative_path(raw_path, f"{label}.files[{file_index}]")
            if path.split("/", 1)[0] != expected_prefix:
                raise RuntimeInputError(
                    f"{label}.files[{file_index}] must start with component prefix "
                    f"{expected_prefix!r}: {path!r}"
                )
            if path in seen_files:
                raise RuntimeInputError(f"duplicate package file path: {path}")
            seen_files.add(path)
            files.append(path)
    return {"package_ids": ids, "files": files}


def parse_elf_dependencies(data: Any, package_files: set[str] | None = None) -> dict[str, Any]:
    root = _expect_dict(
        data,
        "elf-dependencies",
        {
            "version",
            "root",
            "interpreter",
            "abi",
            "needed",
            "observed_version_tags",
            "candidates",
        },
    )
    validate_version(root["version"], "elf-dependencies.version")
    root_path = validate_relative_path(root["root"], "elf-dependencies.root")
    interpreter = validate_guest_absolute_path(
        root["interpreter"], "elf-dependencies.interpreter"
    )
    abi = _expect_str(root["abi"], "elf-dependencies.abi")
    direct = _validate_unique_names(
        _expect_list(root["needed"], "elf-dependencies.needed"),
        "elf-dependencies.needed",
    )
    observed_raw = root["observed_version_tags"]
    if not isinstance(observed_raw, dict):
        raise RuntimeInputError("elf-dependencies.observed_version_tags must be an object")
    observed: dict[str, list[str]] = {}
    for raw_path, labels in observed_raw.items():
        path = validate_relative_path(raw_path, "observed_version_tags key")
        label_list = _expect_list(labels, f"observed_version_tags[{path!r}]")
        cleaned: list[str] = []
        for index, value in enumerate(label_list):
            version = validate_version_label(
                value, f"observed_version_tags[{path!r}][{index}]"
            )
            if version in cleaned:
                raise RuntimeInputError(
                    f"duplicate version label {version!r} for {path!r}"
                )
            cleaned.append(version)
        observed[path] = cleaned

    candidates_raw = root["candidates"]
    if not isinstance(candidates_raw, dict):
        raise RuntimeInputError("elf-dependencies.candidates must be an object")
    candidates: dict[str, list[dict[str, Any]]] = {}
    candidate_paths: list[str] = []
    for raw_name, raw_candidates in candidates_raw.items():
        name = validate_library_name(raw_name, "candidates key")
        entries = _expect_list(raw_candidates, f"candidates[{name!r}]")
        cleaned_entries: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        for index, raw_entry in enumerate(entries):
            label = f"candidates[{name!r}][{index}]"
            entry = _expect_dict(raw_entry, label, {"path", "needed"})
            path = validate_relative_path(entry["path"], f"{label}.path")
            if path in seen_paths:
                raise RuntimeInputError(f"duplicate candidate path for {name!r}: {path}")
            seen_paths.add(path)
            needed = _validate_unique_names(
                _expect_list(entry["needed"], f"{label}.needed"), f"{label}.needed"
            )
            cleaned_entries.append({"path": path, "needed": needed})
            candidate_paths.append(path)
        candidates[name] = cleaned_entries

    all_paths = [root_path, *observed, *candidate_paths]
    if package_files is not None:
        missing_paths = sorted(set(all_paths) - package_files)
        if missing_paths:
            raise RuntimeInputError(
                "elf inventory references paths absent from package-map: "
                + ", ".join(missing_paths)
            )
    return {
        "version": root["version"],
        "root": root_path,
        "interpreter": interpreter,
        "abi": abi,
        "needed": direct,
        "observed_version_tags": observed,
        "candidates": candidates,
    }


def parse_sha256sums(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise RuntimeInputError(f"cannot read SHA256SUMS: {exc}") from exc
    result: dict[str, str] = {}
    for line_number, line in enumerate(lines, 1):
        if not line:
            continue
        parts = line.split("  ", 1)
        if len(parts) != 2:
            raise RuntimeInputError(f"SHA256SUMS line {line_number} is malformed")
        digest, name = parts
        if not SHA256_RE.fullmatch(digest):
            raise RuntimeInputError(f"SHA256SUMS line {line_number} has invalid digest")
        if "/" in name or "\\" in name or name in ("", ".", ".."):
            raise RuntimeInputError(f"SHA256SUMS line {line_number} has unsafe name")
        if name in result:
            raise RuntimeInputError(f"duplicate SHA256SUMS entry: {name}")
        result[name] = digest
    if set(result) != set(SNAPSHOT_FILES):
        raise RuntimeInputError(
            "SHA256SUMS must list exactly " + ", ".join(SNAPSHOT_FILES)
        )
    return result


def recursive_inventory(elf_data: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Return direct names, recursive names and recursive names with candidates.

    Recursion starts at the direct DT_NEEDED names and the interpreter
    basename, and follows only edges explicitly present in candidate
    ``needed`` arrays.  A candidate without an explicit edge is never expanded.
    """
    direct = list(elf_data["needed"])
    interpreter_name = elf_data["interpreter"].rsplit("/", 1)[-1]
    pending = list(direct) + [interpreter_name]
    seen: set[str] = set()
    covered: set[str] = set()
    while pending:
        name = pending.pop(0)
        if name in seen:
            continue
        seen.add(name)
        entries = elf_data["candidates"].get(name, [])
        if entries:
            covered.add(name)
        for entry in entries:
            for dependency in entry["needed"]:
                if dependency not in seen:
                    pending.append(dependency)
    recursive = sorted(seen)
    return direct, recursive, sorted(covered)


def validate_snapshot(root_directory: str | Path, *, verify_hashes: bool = True) -> dict[str, Any]:
    root = Path(root_directory)
    if not root.is_dir():
        raise RuntimeInputError(f"snapshot directory not found: {root}")
    hashes = parse_sha256sums(root / "SHA256SUMS")
    file_metadata: dict[str, dict[str, Any]] = {}
    for name in SNAPSHOT_FILES:
        file_path = root / name
        if not file_path.is_file():
            raise RuntimeInputError(f"missing snapshot file: {name}")
        payload = file_path.read_bytes()
        actual = hashlib.sha256(payload).hexdigest()
        if verify_hashes and actual != hashes[name]:
            raise RuntimeInputError(
                f"SHA-256 mismatch for {name}: expected {hashes[name]}, got {actual}"
            )
        file_metadata[name] = {"sha256": actual, "bytes": len(payload)}

    package_data = parse_package_map(_load_json(root / "package-map.json"))
    package_file_set = set(package_data["files"])
    elf_data = parse_elf_dependencies(
        _load_json(root / "elf-dependencies.json"), package_file_set
    )
    compatibility = (root / "runtime-compatibility.md").read_text(encoding="utf-8")
    if not compatibility.strip():
        raise RuntimeInputError("runtime-compatibility.md must not be empty")

    direct, recursive, recursive_covered = recursive_inventory(elf_data)
    candidates = elf_data["candidates"]
    duplicate_candidate_names = [
        {"name": name, "count": len(candidates[name])}
        for name in sorted(candidates)
        if len(candidates[name]) > 1
    ]
    missing_recursive = [name for name in recursive if not candidates.get(name)]
    missing_direct = [name for name in direct if not candidates.get(name)]
    empty_candidates = [name for name in sorted(candidates) if not candidates[name]]
    return {
        "files": file_metadata,
        "hashes_verified": verify_hashes,
        "package_count": len(package_data["package_ids"]),
        "package_ids": package_data["package_ids"],
        "package_file_count": len(package_data["files"]),
        "interpreter": elf_data["interpreter"],
        "root": elf_data["root"],
        "direct_names_count": len(direct),
        "direct_covered_count": len(direct) - len(missing_direct),
        "direct_missing": missing_direct,
        "recursive_names_count": len(recursive),
        "recursive_covered_count": len(recursive_covered),
        "recursive_missing": missing_recursive,
        "candidate_names_count": len(candidates),
        "candidate_entries_count": sum(len(entries) for entries in candidates.values()),
        "empty_candidate_names": empty_candidates,
        "duplicate_candidate_names": duplicate_candidate_names,
        "observed_version_tag_objects": len(elf_data["observed_version_tags"]),
        "observed_version_tags_count": sum(
            len(labels) for labels in elf_data["observed_version_tags"].values()
        ),
    }


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments == ["--help"]:
        print("Usage: python3 -m tools.runtime_inputs SNAPSHOT_DIRECTORY")
        return 0
    if len(arguments) != 1:
        print("error: expected exactly one snapshot directory", file=sys.stderr)
        return 2
    try:
        summary = validate_snapshot(arguments[0])
    except RuntimeInputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
