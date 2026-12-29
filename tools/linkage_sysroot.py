"""Static audit of a lab sysroot for C/C++ providers and version labels.

Reads ELF dynamic tables only.  Does not load libraries, execute inputs or
modify the sysroot.  Requirements are synthetic metadata and distinguish a
missing library, missing symbol, missing version and unknown requirement.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from tools.linkage_symbols import (
    DynamicSymbol,
    LinkageSymbolError,
    SymbolTableReport,
    read_dynamic_symbols,
)

AUDIT_SCHEMA = "entrynav-linkage-sysroot-audit/v1"
REQUIREMENTS_SCHEMA = "entrynav-linkage-requirements/v1"
AUDIT_STATUSES = (
    "satisfied",
    "missing_library",
    "missing_symbol",
    "missing_version",
    "unknown",
    "ambiguous_provider",
)
VERSION_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*_[A-Za-z0-9_.]+$")
NAME_RE = re.compile(r"^[A-Za-z0-9_.+_-]+$")


class LinkageSysrootError(ValueError):
    """Raised for malformed audit/requirement metadata."""


@dataclass(frozen=True)
class SysrootRequirement:
    id: str
    library: str | None = None
    symbol: str | None = None
    version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"id": self.id}
        if self.library is not None:
            result["library"] = self.library
        if self.symbol is not None:
            result["symbol"] = self.symbol
        if self.version is not None:
            result["version"] = self.version
        return result


@dataclass(frozen=True)
class SysrootProvider:
    guest_path: str
    soname: str | None
    sha256: str
    report: SymbolTableReport
    provider_class: str

    def summary(self) -> dict[str, Any]:
        return {
            "guest_path": self.guest_path,
            "soname": self.soname,
            "provider_class": self.provider_class,
            "sha256": self.sha256,
            "provided_versions": list(self.report.provided_versions),
            "defined_symbol_count": len(self.report.defined_symbols),
        }


def _duplicate_key_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LinkageSysrootError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _expect_dict(value: Any, label: str, required: set[str], optional: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise LinkageSysrootError(f"{label} must be an object")
    missing = sorted(required - set(value))
    extra = sorted(set(value) - required - optional)
    if missing or extra:
        raise LinkageSysrootError(
            f"{label} fields invalid (missing={missing}, unknown={extra})"
        )
    return value


def _validate_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value or not NAME_RE.fullmatch(value):
        raise LinkageSysrootError(f"{label} is not a safe library/symbol name: {value!r}")
    return value


def _validate_version(value: Any, label: str) -> str:
    if not isinstance(value, str) or not VERSION_RE.fullmatch(value):
        raise LinkageSysrootError(f"{label} is not a version label: {value!r}")
    return value


def parse_requirements(data: Any) -> tuple[SysrootRequirement, ...]:
    root = _expect_dict(data, "requirements", {"schema", "requirements"}, set())
    if root["schema"] != REQUIREMENTS_SCHEMA:
        raise LinkageSysrootError(
            f"unsupported requirements schema: {root['schema']!r}"
        )
    raw_items = root["requirements"]
    if not isinstance(raw_items, list):
        raise LinkageSysrootError("requirements.requirements must be a list")
    requirements: list[SysrootRequirement] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_items):
        label = f"requirements[{index}]"
        item = _expect_dict(
            raw, label, {"id"}, {"library", "symbol", "version"}
        )
        req_id = item["id"]
        if not isinstance(req_id, str) or not req_id:
            raise LinkageSysrootError(f"{label}.id must be a non-empty string")
        if req_id in seen_ids:
            raise LinkageSysrootError(f"duplicate requirement id: {req_id}")
        seen_ids.add(req_id)
        library = (
            _validate_name(item["library"], f"{label}.library")
            if "library" in item
            else None
        )
        symbol = (
            _validate_name(item["symbol"], f"{label}.symbol")
            if "symbol" in item
            else None
        )
        version = (
            _validate_version(item["version"], f"{label}.version")
            if "version" in item
            else None
        )
        requirements.append(
            SysrootRequirement(
                id=req_id,
                library=library,
                symbol=symbol,
                version=version,
            )
        )
    return tuple(requirements)


def load_requirements(path: str | Path) -> tuple[SysrootRequirement, ...]:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LinkageSysrootError(f"cannot read requirements: {exc}") from exc
    try:
        data = json.loads(text, object_pairs_hook=_duplicate_key_hook)
    except json.JSONDecodeError as exc:
        raise LinkageSysrootError(f"invalid requirements JSON: {exc}") from exc
    return parse_requirements(data)


def _provider_class(soname: str | None, report: SymbolTableReport) -> str:
    labels = report.provided_versions
    if (
        (soname and (soname.startswith("libstdc++") or soname.startswith("libc++")))
        or any(label.startswith(("GLIBCXX_", "CXXABI_")) for label in labels)
    ):
        return "cxx"
    return "c"


def scan_sysroot_providers(sysroot: str | Path) -> tuple[SysrootProvider, ...]:
    root = Path(sysroot)
    if not root.is_dir():
        raise LinkageSysrootError("sysroot is not a directory")
    providers: list[SysrootProvider] = []
    errors: list[tuple[str, str]] = []
    # Do not follow symlinks while walking; every regular file is read as data.
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        for filename in filenames:
            path = Path(directory) / filename
            try:
                info = path.lstat()
            except OSError as exc:
                errors.append((f"/{path.relative_to(root)}", str(exc)))
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            try:
                if path.read_bytes()[:4] != b"\x7fELF":
                    continue
            except OSError as exc:
                errors.append((f"/{path.relative_to(root)}", str(exc)))
                continue
            try:
                report = read_dynamic_symbols(path)
            except LinkageSymbolError as exc:
                errors.append((f"/{path.relative_to(root)}", str(exc)))
                continue
            if not report.soname:
                # Executables/PIE helpers (e.g. busybox/runtime) are not
                # provider libraries and have no provider SONAME.
                continue
            rel = "/" + path.relative_to(root).as_posix()
            providers.append(
                SysrootProvider(
                    guest_path=rel,
                    soname=report.soname,
                    sha256=report.sha256,
                    report=report,
                    provider_class=_provider_class(report.soname, report),
                )
            )
    if errors:
        # Keep the audit deterministic and path-safe; unexpected ELF errors
        # are surfaced rather than silently treated as present.
        raise LinkageSysrootError(
            "failed to inspect sysroot ELF files: "
            + ", ".join(f"{path}: {message}" for path, message in sorted(errors))
        )
    providers.sort(key=lambda item: (item.soname or "", item.guest_path))
    return tuple(providers)


def sysroot_fingerprint(sysroot: str | Path) -> str:
    """Deterministic read-only tree fingerprint (files, dirs and symlinks)."""
    root = Path(sysroot)
    if not root.is_dir():
        raise LinkageSysrootError("sysroot is not a directory")
    digest = hashlib.sha256()
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        rel_dir = Path(directory).relative_to(root).as_posix()
        digest.update(f"D\0{rel_dir}\0".encode("utf-8"))
        for name in filenames:
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            try:
                info = path.lstat()
            except OSError as exc:
                raise LinkageSysrootError(f"cannot stat sysroot entry: {exc}") from exc
            if stat.S_ISLNK(info.st_mode):
                target = os.readlink(path)
                digest.update(f"L\0{rel}\0{target}\0".encode("utf-8"))
            elif stat.S_ISREG(info.st_mode):
                digest.update(f"F\0{rel}\0{info.st_size}\0".encode("utf-8"))
                digest.update(hashlib.sha256(path.read_bytes()).digest())
            else:
                digest.update(f"O\0{rel}\0{info.st_mode}\0".encode("utf-8"))
    return digest.hexdigest()


def _symbol_matches(
    symbol: DynamicSymbol, requirement: SysrootRequirement
) -> bool:
    if symbol.name != requirement.symbol or not symbol.defined or symbol.local:
        return False
    if not symbol.version_known:
        return False
    if requirement.version is not None:
        return (
            not symbol.unversioned
            and symbol.version_name == requirement.version
        )
    return not symbol.version_hidden


def _evaluate_requirement(
    requirement: SysrootRequirement,
    providers_by_soname: dict[str, tuple[SysrootProvider, ...]],
) -> dict[str, Any]:
    if not requirement.library:
        return {
            **requirement.to_dict(),
            "status": "unknown",
            "reason": "provider_unknown",
            "provider": None,
            "available_symbol_versions": [],
            "provided_versions": [],
        }
    candidates = providers_by_soname.get(requirement.library, ())
    if not candidates:
        return {
            **requirement.to_dict(),
            "status": "missing_library",
            "reason": "library_not_found",
            "provider": None,
            "available_symbol_versions": [],
            "provided_versions": [],
        }
    distinct_hashes = {candidate.sha256 for candidate in candidates}
    if len(distinct_hashes) > 1:
        return {
            **requirement.to_dict(),
            "status": "ambiguous_provider",
            "reason": "multiple_distinct_providers_for_soname",
            "provider": None,
            "providers": sorted(candidate.guest_path for candidate in candidates),
            "available_symbol_versions": [],
            "provided_versions": [],
        }
    provider = candidates[0]
    report = provider.report
    provided_versions = sorted(report.provided_versions)
    if requirement.symbol is None and requirement.version is None:
        return {
            **requirement.to_dict(),
            "status": "satisfied",
            "reason": None,
            "provider": provider.guest_path,
            "available_symbol_versions": [],
            "provided_versions": provided_versions,
        }
    if requirement.symbol is None:
        if requirement.version in report.provided_versions:
            return {
                **requirement.to_dict(),
                "status": "satisfied",
                "reason": None,
                "provider": provider.guest_path,
                "available_symbol_versions": [],
                "provided_versions": provided_versions,
            }
        return {
            **requirement.to_dict(),
            "status": "missing_version",
            "reason": "version_definition_missing",
            "provider": provider.guest_path,
            "available_symbol_versions": [],
            "provided_versions": provided_versions,
        }
    same_name = [
        symbol for symbol in report.defined_symbols if symbol.name == requirement.symbol
    ]
    available_versions = sorted(
        {
            symbol.version_name if symbol.version_name is not None else "<unversioned>"
            for symbol in same_name
            if symbol.version_known
        }
    )
    if not same_name:
        return {
            **requirement.to_dict(),
            "status": "missing_symbol",
            "reason": "symbol_not_defined",
            "provider": provider.guest_path,
            "available_symbol_versions": [],
            "provided_versions": provided_versions,
        }
    if any(_symbol_matches(symbol, requirement) for symbol in same_name):
        return {
            **requirement.to_dict(),
            "status": "satisfied",
            "reason": None,
            "provider": provider.guest_path,
            "available_symbol_versions": available_versions,
            "provided_versions": provided_versions,
        }
    return {
        **requirement.to_dict(),
        "status": "missing_version",
        "reason": "version_not_defined_on_symbol",
        "provider": provider.guest_path,
        "available_symbol_versions": available_versions,
        "provided_versions": provided_versions,
    }


def audit_sysroot(
    sysroot: str | Path,
    requirements: Iterable[SysrootRequirement] = (),
) -> dict[str, Any]:
    providers = scan_sysroot_providers(sysroot)
    providers_by_soname: dict[str, list[SysrootProvider]] = {}
    for provider in providers:
        if provider.soname:
            providers_by_soname.setdefault(provider.soname, []).append(provider)
    grouped = {
        soname: tuple(sorted(items, key=lambda item: item.guest_path))
        for soname, items in sorted(providers_by_soname.items())
    }
    c_providers = [provider for provider in providers if provider.provider_class == "c"]
    cxx_providers = [provider for provider in providers if provider.provider_class == "cxx"]
    definitions: dict[str, dict[str, Any]] = {}
    for prefix in ("GLIBC", "GLIBCXX", "CXXABI"):
        by_label: dict[str, set[str]] = {}
        for provider in providers:
            for label in provider.report.provided_versions:
                if label.startswith(prefix + "_"):
                    by_label.setdefault(label, set()).add(provider.soname or provider.guest_path)
        labels = sorted(by_label)
        definitions[prefix] = {
            "present": bool(labels),
            "labels": labels,
            "providers": {label: sorted(by_label[label]) for label in labels},
        }
    requirement_results: list[dict[str, Any]] = []
    counts = {status: 0 for status in AUDIT_STATUSES}
    for requirement in sorted(requirements, key=lambda item: item.id):
        if not isinstance(requirement, SysrootRequirement):
            raise LinkageSysrootError("requirements must be SysrootRequirement instances")
        result = _evaluate_requirement(requirement, grouped)
        requirement_results.append(result)
        counts[result["status"]] += 1
    return {
        "schema": AUDIT_SCHEMA,
        "scope": (
            "Static ELF metadata audit of the supplied lab sysroot only; "
            "no execution, loading or BMW compatibility inference."
        ),
        "exact_glibc_release_required": False,
        "release_assumption": (
            "No exact glibc release is assumed; static symbols and version "
            "labels are reported as evidence without inferring a required release."
        ),
        "providers": {
            "c_count": len(c_providers),
            "cxx_count": len(cxx_providers),
            "c": [provider.summary() for provider in c_providers],
            "cxx": [provider.summary() for provider in cxx_providers],
        },
        "definitions": definitions,
        "requirements": requirement_results,
        "summary": {
            **counts,
            "total": len(requirement_results),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.linkage_sysroot",
        description="Static lab sysroot C/C++ provider and version audit.",
    )
    parser.add_argument("--sysroot", required=True)
    parser.add_argument("--requirements")
    parser.add_argument("--fingerprint", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.fingerprint:
            print(
                json.dumps(
                    {"fingerprint": sysroot_fingerprint(args.sysroot)},
                    indent=2,
                    sort_keys=True,
                )
            )
            return 0
        requirements = (
            load_requirements(args.requirements) if args.requirements else ()
        )
        result = audit_sysroot(args.sysroot, requirements)
    except (LinkageSysrootError, OSError, LinkageSymbolError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
