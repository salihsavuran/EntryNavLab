"""Separate offline prerequisite inventory for optional headless EGL tests.

Reuses the existing sysroot resolver, ELF/ABI comparison and static graphics
inventory code.  Reports ARM headers, linker names, runtime SONAMEs, loader,
transitive closure and Mesa software driver separately.  Host objects, symlink
root escapes, invalid paths and ambiguous providers are rejected explicitly;
X11 is optional for a surfaceless test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Iterable

from tools.linkage_graphics import (
    DEFAULT_SEARCH_DIRS,
    _transitive_info,
    inventory_graphics_components,
)
from tools.runtime_compat import TARGET_ABI, compare_abi
from tools.runtime_elf import RuntimeElfError, inspect_elf
from tools.runtime_sysroot import (
    BrokenSymlink,
    MissingGuestPath,
    SysrootError,
    SysrootEscape,
    SysrootResolver,
    SymlinkCycle,
)

PREREQ_SCHEMA = "entrynav-gfx-prereq/v1"
DEFAULT_INCLUDE_DIRS = (
    "/usr/include",
    "/usr/include/arm-linux-gnueabihf",
)
DEFAULT_DRI_DIRS = (
    "/usr/lib/arm-linux-gnueabihf/dri",
    "/usr/lib/dri",
    "/lib/arm-linux-gnueabihf/dri",
    "/lib/dri",
)
REQUIRED_HEADERS = (
    "EGL/egl.h",
    "GLES2/gl2.h",
    "KHR/khrplatform.h",
    "EGL/eglext.h",
)
CORE_HEADERS = ("EGL/egl.h", "GLES2/gl2.h")
LINK_NAMES = ("libEGL.so", "libGLESv2.so")
RUNTIME_SONAMES = ("libEGL.so.1", "libGLESv2.so.2")
LOADER_PATHS = (
    "/lib/ld-linux-armhf.so.3",
    "/lib/ld-linux.so.3",
    "/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3",
    "/lib/arm-linux-gnueabihf/ld-linux.so.3",
)
MESA_DRIVER_NAMES = (
    "swrast_dri.so",
    "kms_swrast_dri.so",
    "libgallium_dri.so",
)
HOST_MACHINES = {"EM_X86_64", "EM_386"}
MAX_HEADER_BYTES = 4 * 1024 * 1024


class GfxPrereqError(ValueError):
    """Raised for invalid prerequisite inventory requests."""


def _rejection(category: str, candidate: str, reason: str, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "category": category,
        "candidate": candidate,
        "reason": reason,
    }
    result.update(extra)
    return result


def _guest_join(directory: str, name: str) -> str:
    return "/" + "/".join([directory.strip("/"), name])


def _validate_dirs(dirs: Iterable[str], label: str) -> tuple[str, ...]:
    result: list[str] = []
    for directory in dirs:
        if not isinstance(directory, str) or not directory.startswith("/"):
            raise GfxPrereqError(f"{label} must be a guest-absolute path: {directory!r}")
        parts = directory[1:].split("/")
        if directory.startswith("//") or ".." in parts or any(part in ("", ".") for part in parts):
            raise GfxPrereqError(f"{label} is not canonical: {directory!r}")
        if directory not in result:
            result.append(directory)
    if not result:
        raise GfxPrereqError(f"at least one {label} is required")
    return tuple(result)


def _resolve_guest(
    resolver: SysrootResolver,
    guest_path: str,
    category: str,
    rejections: list[dict[str, Any]],
    candidate_label: str | None = None,
):
    label = candidate_label or guest_path
    try:
        resolution = resolver.resolve(guest_path)
    except (MissingGuestPath, BrokenSymlink):
        return None
    except SysrootEscape:
        extra = {"path": guest_path} if guest_path != label else {}
        rejections.append(_rejection(category, label, "root_escape", **extra))
        return None
    except SymlinkCycle:
        extra = {"path": guest_path} if guest_path != label else {}
        rejections.append(_rejection(category, label, "symlink_cycle", **extra))
        return None
    except SysrootError:
        extra = {"path": guest_path} if guest_path != label else {}
        rejections.append(_rejection(category, label, "invalid_path", **extra))
        return None
    if not resolution.host_path.is_file():
        extra = {"path": guest_path} if guest_path != label else {}
        rejections.append(_rejection(category, label, "not_regular_file", **extra))
        return None
    return resolution


def _collect_unique_resolution(
    resolver: SysrootResolver,
    guest_paths: Iterable[str],
    category: str,
    candidate_label: str,
    rejections: list[dict[str, Any]],
):
    unique: dict[str, tuple[Any, list[str]]] = {}
    for guest_path in guest_paths:
        resolution = _resolve_guest(
            resolver, guest_path, category, rejections, candidate_label
        )
        if resolution is None:
            continue
        key = str(resolution.host_path)
        if key not in unique:
            unique[key] = (resolution, [])
        unique[key][1].append(guest_path)
    if len(unique) > 1:
        providers = sorted(
            guest_path
            for _resolution, guests in unique.values()
            for guest_path in guests
        )
        rejections.append(
            _rejection(
                category,
                candidate_label,
                "ambiguous_provider",
                providers=providers,
            )
        )
        return None, providers
    if len(unique) == 1:
        resolution, guests = next(iter(unique.values()))
        return resolution, sorted(guests)
    return None, []


def _inspect_arm_candidate(
    resolution: Any,
    category: str,
    candidate_label: str,
    rejections: list[dict[str, Any]],
    *,
    require_soname: str | None = None,
    requested_paths: list[str] | None = None,
) -> dict[str, Any] | None:
    try:
        info = inspect_elf(resolution.host_path)
    except RuntimeElfError:
        rejections.append(_rejection(category, candidate_label, "unreadable_elf"))
        return None
    if info.machine in HOST_MACHINES:
        rejections.append(
            _rejection(
                category,
                candidate_label,
                "host_object",
                machine=info.machine,
                class_bits=info.class_bits,
            )
        )
        return None
    if info.machine != "EM_ARM":
        rejections.append(
            _rejection(
                category,
                candidate_label,
                "unsupported_architecture",
                machine=info.machine,
            )
        )
        return None
    abi = compare_abi(info, TARGET_ABI)
    if abi["status"] != "match":
        mismatched = sorted(
            field
            for field, field_result in abi["fields"].items()
            if field_result["status"] != "match"
        )
        rejections.append(
            _rejection(
                category,
                candidate_label,
                "abi_mismatch",
                abi_status=abi["status"],
                mismatched_fields=mismatched,
            )
        )
        return None
    if require_soname is not None and info.soname != require_soname:
        rejections.append(
            _rejection(
                category,
                candidate_label,
                "soname_mismatch",
                expected_soname=require_soname,
                observed_soname=info.soname,
            )
        )
        return None
    result = {
        "requested_paths": sorted(requested_paths or [resolution.guest_path]),
        "guest_path": resolution.guest_path,
        "resolved_guest_path": resolution.resolved_guest_path,
        "symlink_chain": list(resolution.symlink_chain),
        "sha256": info.sha256,
        "size": info.size,
        "machine": info.machine,
        "class_bits": info.class_bits,
        "eabi_version": info.eabi_version,
        "float_abi": info.float_abi,
        "vfp_args": info.vfp_args,
        "soname": info.soname,
        "needed": list(info.needed),
        "abi_status": abi["status"],
    }
    return result


def _header_inventory(
    resolver: SysrootResolver,
    include_dirs: tuple[str, ...],
    rejections: list[dict[str, Any]],
) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    missing: list[str] = []
    for header in REQUIRED_HEADERS:
        candidates = [_guest_join(directory, header) for directory in include_dirs]
        resolution, paths = _collect_unique_resolution(
            resolver, candidates, "arm_headers", header, rejections
        )
        if resolution is None:
            if not any(
                rejection["category"] == "arm_headers"
                and rejection["candidate"] == header
                for rejection in rejections
            ):
                missing.append(header)
            continue
        try:
            data = resolution.host_path.read_bytes()
        except OSError:
            rejections.append(_rejection("arm_headers", header, "unreadable_header"))
            continue
        if len(data) > MAX_HEADER_BYTES:
            rejections.append(_rejection("arm_headers", header, "header_too_large"))
            continue
        entries.append(
            {
                "header": header,
                "requested_paths": paths,
                "guest_path": resolution.guest_path,
                "resolved_guest_path": resolution.resolved_guest_path,
                "symlink_chain": list(resolution.symlink_chain),
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "status": "present",
            }
        )
    present_headers = {entry["header"] for entry in entries}
    return {
        "required_headers": list(REQUIRED_HEADERS),
        "core_headers": list(CORE_HEADERS),
        "search_dirs": list(include_dirs),
        "present": entries,
        "missing": sorted(missing),
        "core_ready": all(header in present_headers for header in CORE_HEADERS)
        and not any(
            rejection["category"] == "arm_headers"
            and rejection["candidate"] in CORE_HEADERS
            for rejection in rejections
        ),
    }


def _named_library_inventory(
    resolver: SysrootResolver,
    names: tuple[str, ...],
    search_dirs: tuple[str, ...],
    category: str,
    rejections: list[dict[str, Any]],
    *,
    require_soname: bool,
) -> tuple[list[dict[str, Any]], list[str]]:
    entries: list[dict[str, Any]] = []
    missing: list[str] = []
    for name in names:
        candidates = [_guest_join(directory, name) for directory in search_dirs]
        resolution, paths = _collect_unique_resolution(
            resolver, candidates, category, name, rejections
        )
        if resolution is None:
            if not any(
                rejection["category"] == category and rejection["candidate"] == name
                for rejection in rejections
            ):
                missing.append(name)
            continue
        entry = _inspect_arm_candidate(
            resolution,
            category,
            name,
            rejections,
            require_soname=name if require_soname else None,
            requested_paths=paths,
        )
        if entry is not None:
            entry["name"] = name
            entry["status"] = "present"
            entries.append(entry)
    return entries, sorted(missing)


def _loader_inventory(
    resolver: SysrootResolver,
    rejections: list[dict[str, Any]],
) -> dict[str, Any]:
    resolution, paths = _collect_unique_resolution(
        resolver, LOADER_PATHS, "loader", "ld-linux-armhf.so.3", rejections
    )
    if resolution is None:
        missing = not any(
            rejection["category"] == "loader" for rejection in rejections
        )
        return {
            "candidates": list(LOADER_PATHS),
            "present": None,
            "missing": missing,
            "ready": False,
        }
    entry = _inspect_arm_candidate(
        resolution,
        "loader",
        "ld-linux-armhf.so.3",
        rejections,
        requested_paths=paths,
    )
    if entry is None:
        return {
            "candidates": list(LOADER_PATHS),
            "present": None,
            "missing": False,
            "ready": False,
        }
    entry["interpreter"] = inspect_elf(resolution.host_path).interp
    entry["status"] = "present"
    return {
        "candidates": list(LOADER_PATHS),
        "present": entry,
        "missing": False,
        "ready": True,
    }


def _mesa_inventory(
    resolver: SysrootResolver,
    dri_dirs: tuple[str, ...],
    search_dirs: tuple[str, ...],
    rejections: list[dict[str, Any]],
    *,
    max_nodes: int,
) -> dict[str, Any]:
    drivers: list[dict[str, Any]] = []
    missing_names: list[str] = []
    for name in MESA_DRIVER_NAMES:
        candidates = [_guest_join(directory, name) for directory in dri_dirs]
        before = len(rejections)
        resolution, paths = _collect_unique_resolution(
            resolver, candidates, "mesa_software_driver", name, rejections
        )
        if resolution is None:
            if len(rejections) == before:
                missing_names.append(name)
            continue
        entry = _inspect_arm_candidate(
            resolution,
            "mesa_software_driver",
            name,
            rejections,
            requested_paths=paths,
        )
        if entry is None:
            continue
        try:
            info = inspect_elf(resolution.host_path)
        except RuntimeElfError:
            rejections.append(
                _rejection("mesa_software_driver", name, "unreadable_elf")
            )
            continue
        transitive = _transitive_info(
            info,
            resolution.resolved_guest_path,
            resolver,
            search_dirs,
            max_nodes=max_nodes,
        )
        if transitive["missing"] or transitive["ambiguous"] or transitive["traversal_limited"]:
            driver_status = "unresolved_transitives"
        elif transitive["abi_mismatches"]:
            driver_status = "abi_mismatch"
        else:
            driver_status = "complete_untested_rendering"
        entry.update(
            {
                "name": name,
                "status": driver_status,
                "transitive_providers": transitive["providers"],
                "missing_transitives": transitive["missing"],
                "ambiguous_transitives": transitive["ambiguous"],
                "transitive_abi_mismatches": transitive["abi_mismatches"],
                "traversal_limited": transitive["traversal_limited"],
                "observed_dependency_count": transitive["observed_dependency_count"],
                "rendering_tested": False,
            }
        )
        drivers.append(entry)
    complete = [
        driver for driver in drivers if driver["status"] == "complete_untested_rendering"
    ]
    return {
        "candidate_names": list(MESA_DRIVER_NAMES),
        "search_dirs": list(dri_dirs),
        "drivers": drivers,
        "missing_names": sorted(missing_names),
        "ready": bool(complete)
        and not any(
            rejection["category"] == "mesa_software_driver"
            for rejection in rejections
        ),
    }


def inspect_arm_graphics_prerequisites(
    sysroot: str | Path,
    *,
    search_dirs: Iterable[str] | None = None,
    include_dirs: Iterable[str] | None = None,
    dri_dirs: Iterable[str] | None = None,
    max_nodes: int = 128,
) -> dict[str, Any]:
    """Report each optional EGL prerequisite category separately (offline)."""
    if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or max_nodes < 1:
        raise GfxPrereqError("max_nodes must be a positive integer")
    search = _validate_dirs(
        tuple(search_dirs) if search_dirs is not None else DEFAULT_SEARCH_DIRS,
        "search directory",
    )
    includes = _validate_dirs(
        tuple(include_dirs) if include_dirs is not None else DEFAULT_INCLUDE_DIRS,
        "include directory",
    )
    dri = _validate_dirs(
        tuple(dri_dirs) if dri_dirs is not None else DEFAULT_DRI_DIRS,
        "DRI directory",
    )
    try:
        resolver = SysrootResolver(sysroot)
    except SysrootError as exc:
        raise GfxPrereqError("invalid sysroot directory") from exc
    rejections: list[dict[str, Any]] = []

    headers = _header_inventory(resolver, includes, rejections)
    link_entries, link_missing = _named_library_inventory(
        resolver,
        LINK_NAMES,
        search,
        "link_names",
        rejections,
        require_soname=False,
    )
    runtime_entries, runtime_missing = _named_library_inventory(
        resolver,
        RUNTIME_SONAMES,
        search,
        "runtime_sonames",
        rejections,
        require_soname=True,
    )
    loader = _loader_inventory(resolver, rejections)
    mesa = _mesa_inventory(
        resolver, dri, search, rejections, max_nodes=max_nodes
    )
    try:
        raw_inventory = inventory_graphics_components(
            sysroot, search_dirs=search, max_nodes=max_nodes
        )
        inventory_error = None
    except (ValueError, OSError):
        raw_inventory = None
        inventory_error = "inventory_failed"

    transitive_components: dict[str, Any] = {}
    if raw_inventory is not None:
        for component in raw_inventory["components"]:
            transitive_components[component["component"]] = {
                "status": component["status"],
                "requires_x11": component["requires_x11"],
                "rendering_tested": False,
                "providers": [
                    {
                        "guest_path": provider["provider_guest_path"],
                        "resolved_guest_path": provider["resolved_guest_path"],
                        "soname": provider["soname"],
                        "sha256": provider["sha256"],
                        "abi_status": provider["abi_status"],
                        "needed": provider["needed"],
                        "provider_status": provider["provider_status"],
                        "transitive_providers": provider["transitive_providers"],
                        "missing_transitives": provider["missing_transitives"],
                        "ambiguous_transitives": provider["ambiguous_transitives"],
                        "transitive_abi_mismatches": provider[
                            "transitive_abi_mismatches"
                        ],
                        "requires_x11": provider["requires_x11"],
                    }
                    for provider in component["providers"]
                ],
            }
    x11_component = transitive_components.get("X11")

    blockers: list[str] = []
    for header in CORE_HEADERS:
        if any(
            entry["header"] == header for entry in headers["present"]
        ):
            continue
        if any(
            rejection["category"] == "arm_headers"
            and rejection["candidate"] == header
            for rejection in rejections
        ):
            blockers.append(f"header:{header}:rejected")
        else:
            blockers.append(f"header:{header}:missing")
    for name in LINK_NAMES:
        if any(entry["name"] == name for entry in link_entries):
            continue
        if any(
            rejection["category"] == "link_names" and rejection["candidate"] == name
            for rejection in rejections
        ):
            blockers.append(f"link_name:{name}:rejected")
        else:
            blockers.append(f"link_name:{name}:missing")
    for name in RUNTIME_SONAMES:
        if any(entry["name"] == name for entry in runtime_entries):
            continue
        if any(
            rejection["category"] == "runtime_sonames"
            and rejection["candidate"] == name
            for rejection in rejections
        ):
            blockers.append(f"runtime_soname:{name}:rejected")
        else:
            blockers.append(f"runtime_soname:{name}:missing")
    if not loader["ready"]:
        if any(rejection["category"] == "loader" for rejection in rejections):
            blockers.append("loader:rejected")
        else:
            blockers.append("loader:missing")
    for component_name in ("EGL", "GLESv2"):
        component = transitive_components.get(component_name)
        if component is None:
            blockers.append(f"transitives:{component_name}:inventory_failed")
            continue
        if component["status"] == "absent" or not component["providers"]:
            blockers.append(f"transitives:{component_name}:missing")
        elif component["status"] != "untested_rendering":
            blockers.append(f"transitives:{component_name}:{component['status']}")
        elif any(
            provider["provider_status"] != "untested_rendering"
            for provider in component["providers"]
        ):
            blockers.append(f"transitives:{component_name}:unresolved_provider")
    if not mesa["ready"]:
        if any(
            rejection["category"] == "mesa_software_driver"
            for rejection in rejections
        ):
            blockers.append("mesa_software_driver:rejected")
        elif mesa["drivers"]:
            blockers.append("mesa_software_driver:unresolved_transitives")
        else:
            blockers.append("mesa_software_driver:missing")
    category_rejections = [
        rejection
        for rejection in rejections
        if rejection["category"]
        in {
            "arm_headers",
            "link_names",
            "runtime_sonames",
            "loader",
            "transitives",
            "mesa_software_driver",
        }
    ]
    sorted_rejections = sorted(
        rejections,
        key=lambda item: (
            item["category"],
            item["candidate"],
            item["reason"],
            json.dumps(item, sort_keys=True),
        ),
    )
    available = not blockers and not category_rejections
    return {
        "schema": PREREQ_SCHEMA,
        "scope": (
            "Offline separate prerequisite inventory for optional headless EGL; "
            "no library loading, display access or rendering. X11 is not "
            "mandatory for a surfaceless test. No GPU acceleration or BMW "
            "compatibility is inferred."
        ),
        "categories": {
            "arm_headers": headers,
            "link_names": {
                "required_names": list(LINK_NAMES),
                "search_dirs": list(search),
                "present": link_entries,
                "missing": link_missing,
            },
            "runtime_sonames": {
                "required_sonames": list(RUNTIME_SONAMES),
                "search_dirs": list(search),
                "present": runtime_entries,
                "missing": runtime_missing,
            },
            "loader": loader,
            "transitives": {
                "source": "tools.linkage_graphics.inventory_graphics_components",
                "components": transitive_components,
                "inventory_error": inventory_error,
            },
            "mesa_software_driver": mesa,
            "x11_separate": {
                "required_for_surfaceless": False,
                "component": x11_component,
            },
        },
        "rejections": sorted_rejections,
        "x11_required_for_surfaceless": False,
        "available": available,
        "status": (
            "available"
            if available
            else ("rejected" if category_rejections else "unavailable")
        ),
        "blockers": sorted(blockers),
        "rendering_tested": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.gfx_prereq",
        description="Separate offline ARM graphics prerequisite inventory.",
    )
    parser.add_argument("--sysroot", required=True)
    parser.add_argument("--search-dir", action="append", dest="search_dirs")
    parser.add_argument("--include-dir", action="append", dest="include_dirs")
    parser.add_argument("--dri-dir", action="append", dest="dri_dirs")
    args = parser.parse_args(argv)
    try:
        report = inspect_arm_graphics_prerequisites(
            args.sysroot,
            search_dirs=args.search_dirs,
            include_dirs=args.include_dirs,
            dri_dirs=args.dri_dirs,
        )
    except (GfxPrereqError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
