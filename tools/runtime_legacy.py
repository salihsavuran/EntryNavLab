"""Assess the F48 glibc 2.15/libstdc++ baseline against a local lab sysroot.

This tool reads metadata and ELF headers only.  It never replaces or aliases
host/Debian libraries and never executes an inspected component.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from tools.lab_dependencies import InventoryError, read_inventory
from tools.runtime_compat import TARGET_ABI, compare_abi
from tools.runtime_elf import RuntimeElfError, inspect_elf
from tools.runtime_inputs import RuntimeInputError, validate_snapshot
from tools.runtime_sysroot import SysrootError, SysrootResolver

SCHEMA = "entrynav-legacy-baseline/v1"
DEFAULT_SEARCH_DIRS = ("/lib", "/usr/lib")
BASELINE_PROVIDER_NAMES = (
    "ld-linux.so.3",
    "libc.so.6",
    "libm.so.6",
    "libpthread.so.0",
    "libdl.so.2",
    "librt.so.1",
    "libresolv.so.2",
    "libgcc_s.so.1",
    "libstdc++.so.6",
    "libstdc++.so.6.0.14",
)
TARGET_CANDIDATE_KEYS = (
    "ld-linux.so.3",
    "libc.so.6",
    "libstdc++.so.6",
    "libgcc_s.so.1",
)
_GLIBC_FILENAME_RE = re.compile(r"^(?:ld|libc)-([0-9]+\.[0-9]+(?:\.[0-9]+)?)\.so$")


def _classify_label(label: str) -> str:
    if label.startswith("GLIBCXX_") or label.startswith("CXXABI_"):
        return "libstdc++"
    if label.startswith("GLIBC_"):
        return "glibc"
    if label.startswith("GCC_"):
        return "libgcc"
    return "other"


def _basename(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _target_metadata(inventory: Any) -> dict[str, Any]:
    candidate_files: dict[str, list[str]] = {}
    for name in TARGET_CANDIDATE_KEYS:
        candidate_files[name] = sorted(
            {_basename(candidate.path) for candidate in inventory.candidates_for(name)}
        )
    glibc_files = sorted(
        {
            filename
            for name in ("ld-linux.so.3", "libc.so.6")
            for filename in candidate_files[name]
            if _GLIBC_FILENAME_RE.match(filename)
        }
    )
    glibc_versions = sorted(
        {
            match.group(1)
            for filename in glibc_files
            if (match := _GLIBC_FILENAME_RE.match(filename))
        }
    )
    libstdcxx_files = sorted(
        filename
        for filename in candidate_files["libstdc++.so.6"]
        if filename.startswith("libstdc++")
    )
    return {
        "candidate_files": candidate_files,
        "glibc_files": glibc_files,
        "glibc_versions": glibc_versions,
        "glibc_version": glibc_versions[0] if len(glibc_versions) == 1 else None,
        "libstdcxx_files": libstdcxx_files,
        "libstdcxx_filename": libstdcxx_files[0] if len(libstdcxx_files) == 1 else None,
    }


def _inspect_provider(
    resolver: SysrootResolver, name: str, search_dirs: Iterable[str]
) -> dict[str, Any]:
    lookup = resolver.lookup_provider(name, search_dirs)
    result: dict[str, Any] = {
        "present": bool(lookup.providers),
        "ambiguous": lookup.ambiguous,
        "guest_paths": sorted(provider.guest_path for provider in lookup.providers),
        "resolved_guest_paths": sorted(
            {provider.resolution.resolved_guest_path for provider in lookup.providers}
        ),
        "soname": None,
        "sha256": None,
        "abi_status": None,
        "provided_versions": [],
        "inspection_error": None,
    }
    if not lookup.providers:
        return result
    try:
        info = inspect_elf(lookup.unique_targets[0])
    except RuntimeElfError as exc:
        result["inspection_error"] = f"{type(exc).__name__}: {exc}"
        return result
    result.update(
        {
            "soname": info.soname,
            "sha256": info.sha256,
            "abi_status": compare_abi(info, TARGET_ABI)["status"],
            "provided_versions": list(info.provided_versions),
        }
    )
    return result


def assess_legacy_baseline(
    snapshot_directory: str | Path,
    sysroot_directory: str | Path,
    *,
    search_dirs: Iterable[str] | None = None,
) -> dict[str, Any]:
    snapshot = Path(snapshot_directory)
    sysroot = Path(sysroot_directory)
    search = tuple(search_dirs) if search_dirs is not None else DEFAULT_SEARCH_DIRS
    if not search:
        raise RuntimeInputError("at least one guest search directory is required")
    validate_snapshot(snapshot, verify_hashes=True)
    inventory = read_inventory(snapshot / "elf-dependencies.json")
    resolver = SysrootResolver(sysroot)
    target = _target_metadata(inventory)

    local_providers: dict[str, dict[str, Any]] = {}
    missing_providers: list[str] = []
    ambiguous_providers: list[str] = []
    for name in BASELINE_PROVIDER_NAMES:
        info = _inspect_provider(resolver, name, search)
        local_providers[name] = info
        if not info["present"]:
            missing_providers.append(name)
        elif info["ambiguous"]:
            ambiguous_providers.append(name)

    # Exact legacy component filenames are checked independently from SONAME
    # aliases; a local SONAME provider does not silently stand in for a
    # baseline file name such as ld-2.15.so or libstdc++.so.6.0.14.
    legacy_component_names = sorted(
        {
            filename
            for files in target["candidate_files"].values()
            for filename in files
        }
    )
    legacy_components: dict[str, dict[str, Any]] = {}
    for filename in legacy_component_names:
        legacy_components[filename] = _inspect_provider(resolver, filename, search)

    observed_labels = sorted(
        {
            label
            for labels in inventory.observed_version_tags.values()
            for label in labels
        }
    )
    satisfied_by_local: dict[str, list[str]] = {}
    missing_labels: list[str] = []
    for label in observed_labels:
        providers = sorted(
            name
            for name, info in local_providers.items()
            if label in info["provided_versions"]
        )
        if providers:
            satisfied_by_local[label] = providers
        else:
            missing_labels.append(label)
    groups: dict[str, dict[str, list[str]]] = {}
    for group in ("glibc", "libstdc++", "libgcc", "other"):
        group_labels = [label for label in observed_labels if _classify_label(label) == group]
        if not group_labels:
            continue
        groups[group] = {
            "observed": group_labels,
            "present": [label for label in group_labels if label in satisfied_by_local],
            "missing": [label for label in group_labels if label in missing_labels],
        }

    target_glibc_files = target["glibc_files"]
    target_libstdcxx_files = target["libstdcxx_files"]
    glibc_baseline_available = bool(target_glibc_files) and all(
        legacy_components[filename]["present"] for filename in target_glibc_files
    )
    libstdcxx_baseline_available = bool(target_libstdcxx_files) and all(
        legacy_components[filename]["present"] for filename in target_libstdcxx_files
    )
    local_glibc_providers = {
        name: local_providers[name]
        for name in ("ld-linux.so.3", "libc.so.6", "libm.so.6", "libpthread.so.0", "libdl.so.2", "librt.so.1", "libresolv.so.2")
        if local_providers[name]["present"]
    }
    local_glibc_max_label = {}
    for name, info in local_glibc_providers.items():
        numeric = []
        for label in info["provided_versions"]:
            if label.startswith("GLIBC_"):
                try:
                    numeric.append(tuple(int(part) for part in label[6:].split(".")))
                except ValueError:
                    pass
        if numeric:
            best = max(numeric)
            local_glibc_max_label[name] = "GLIBC_" + ".".join(str(part) for part in best)

    plan = [
        "Obtain an independently sourced, authorized ARMv7-A EABI5 hard-float legacy sysroot containing the glibc 2.15 loader/libc (ld-2.15.so, libc-2.15.so, libm/libpthread/librt/libdl/libresolv 2.15) and libstdc++.so.6.0.14 with GCC 4.x C++ ABI; keep it under an ignored private path and never replace host libc or alias Debian libraries as F48.",
        "Verify every legacy sysroot file by provenance/hash and static ELF inspection with tools.runtime_elf/runtime_compat (PT_INTERP, DT_SONAME, EABI/VFP arguments, required/provided version labels); leave missing evidence unknown.",
        "Place the verified files in a separate disposable sysroot layout and resolve providers with tools.runtime_sysroot; generate tools.runtime_report and require zero missing/ambiguous providers and satisfied required labels before any original userspace test.",
        "Run only newly built lab probes with resource limits/timeouts first; keep original BMW binaries unexecuted until an independently approved disposable offline VM with read-only inputs is available.",
        "Track remaining non-glibc providers separately (X11/XCB, EGL/GLES2, LayerManager, vMOST, D-Bus, NVIDIA/Tegra libraries) and repeat the comparison without inferring F20 compatibility from F48 metadata.",
    ]

    return {
        "schema": SCHEMA,
        "target": {
            "glibc_version": target["glibc_version"],
            "glibc_files": target["glibc_files"],
            "libstdcxx_filename": target["libstdcxx_filename"],
            "libstdcxx_files": target["libstdcxx_files"],
            "candidate_files": target["candidate_files"],
        },
        "local": {
            "providers": local_providers,
            "glibc_provider_max_labels": local_glibc_max_label,
            "legacy_components": legacy_components,
        },
        "missing_providers": missing_providers,
        "ambiguous_providers": ambiguous_providers,
        "label_coverage": {
            "observed_labels": observed_labels,
            "observed_tags_are_requirements": False,
            "satisfied_by_local": satisfied_by_local,
            "missing_labels": missing_labels,
            "by_group": groups,
        },
        "conclusion": {
            "glibc_2_15_baseline_available": glibc_baseline_available,
            "libstdcxx_6_0_14_available": libstdcxx_baseline_available,
            "local_complete": not missing_providers and not ambiguous_providers and not missing_labels,
            "no_host_libc_replacement_or_blind_alias": True,
            "scope": "Static metadata assessment only; local Debian glibc 2.36 lab evidence is not a glibc 2.15 or F48 compatibility claim.",
        },
        "legacy_sysroot_plan": plan,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.runtime_legacy",
        description="Assess glibc 2.15/libstdc++ baseline against a local sysroot.",
    )
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--sysroot", required=True)
    parser.add_argument("--search-dir", action="append", dest="search_dirs")
    args = parser.parse_args(argv)
    try:
        result = assess_legacy_baseline(
            args.snapshot, args.sysroot, search_dirs=args.search_dirs
        )
    except (RuntimeInputError, InventoryError, RuntimeElfError, SysrootError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
