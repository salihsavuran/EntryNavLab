"""Static inventory of guest EGL, GLESv2 and X11 providers.

Uses resolver/ELF metadata only; never loads libraries, connects to a display
or executes input.  Rendering is explicitly untested, and X11 is only part of
a provider's dependency closure when its observed DT_NEEDED graph requires it.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path
from typing import Any, Iterable

from tools.runtime_compat import TARGET_ABI, compare_abi
from tools.runtime_elf import RuntimeElfError, inspect_elf
from tools.runtime_sysroot import SysrootError, SysrootResolver

INVENTORY_SCHEMA = "entrynav-linkage-graphics-inventory/v1"
COMPONENTS = {
    "EGL": ("libEGL.so", "libEGL.so.1"),
    "GLESv2": ("libGLESv2.so", "libGLESv2.so.2"),
    "X11": ("libX11.so.6", "libX11.so"),
}
DEFAULT_SEARCH_DIRS = (
    "/lib",
    "/usr/lib",
    "/lib/arm-linux-gnueabihf",
    "/usr/lib/arm-linux-gnueabihf",
)
STATUSES = (
    "absent",
    "unresolved_transitives",
    "abi_mismatch",
    "untested_rendering",
)


class LinkageGraphicsError(ValueError):
    """Raised for invalid graphics inventory input."""


def _is_x11_name(name: str) -> bool:
    return name.startswith("libX11") or name.startswith("libxcb")


def _transitive_info(
    info: Any,
    provider_guest_path: str,
    resolver: SysrootResolver,
    search_dirs: tuple[str, ...],
    *,
    max_nodes: int,
) -> dict[str, Any]:
    queue: deque[tuple[str, str]] = deque(
        (needed, provider_guest_path) for needed in info.needed
    )
    seen: set[str] = set()
    missing: list[dict[str, str]] = []
    ambiguous: list[dict[str, Any]] = []
    abi_mismatches: list[dict[str, Any]] = []
    providers: list[str] = []
    requires_x11 = False
    traversal_limited = False
    while queue:
        if len(seen) >= max_nodes:
            traversal_limited = True
            break
        needed, requester = queue.popleft()
        if needed in seen:
            continue
        seen.add(needed)
        if _is_x11_name(needed):
            requires_x11 = True
        lookup = resolver.lookup_provider(needed, search_dirs)
        if not lookup.providers:
            missing.append({"soname": needed, "required_by": requester})
            continue
        if lookup.ambiguous:
            ambiguous.append(
                {
                    "soname": needed,
                    "required_by": requester,
                    "providers": sorted(
                        provider.guest_path for provider in lookup.providers
                    ),
                }
            )
            continue
        provider = lookup.providers[0]
        resolution = provider.resolution
        try:
            dependency_info = inspect_elf(resolution.host_path)
        except RuntimeElfError:
            missing.append(
                {
                    "soname": needed,
                    "required_by": requester,
                    "reason": "unreadable_elf",
                }
            )
            continue
        providers.append(resolution.resolved_guest_path)
        abi = compare_abi(dependency_info, TARGET_ABI)
        if abi["status"] != "match":
            abi_mismatches.append(
                {
                    "soname": needed,
                    "provider": resolution.resolved_guest_path,
                    "abi_status": abi["status"],
                }
            )
        for dependency in dependency_info.needed:
            if dependency not in seen:
                queue.append((dependency, resolution.resolved_guest_path))
    return {
        "providers": sorted(set(providers)),
        "missing": sorted(missing, key=lambda item: (item["soname"], item["required_by"])),
        "ambiguous": sorted(ambiguous, key=lambda item: (item["soname"], item["required_by"])),
        "abi_mismatches": sorted(abi_mismatches, key=lambda item: item["soname"]),
        "requires_x11": requires_x11,
        "traversal_limited": traversal_limited,
        "observed_dependency_count": len(seen),
    }


def inventory_graphics_components(
    sysroot: str | Path,
    *,
    search_dirs: Iterable[str] | None = None,
    max_nodes: int = 128,
) -> dict[str, Any]:
    if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or max_nodes < 1:
        raise LinkageGraphicsError("max_nodes must be a positive integer")
    search = tuple(search_dirs) if search_dirs is not None else DEFAULT_SEARCH_DIRS
    if not search:
        raise LinkageGraphicsError("at least one search directory is required")
    try:
        resolver = SysrootResolver(sysroot)
    except SysrootError as exc:
        raise LinkageGraphicsError(f"invalid sysroot: {exc}") from exc

    components: list[dict[str, Any]] = []
    counts = {status: 0 for status in STATUSES}
    for component, candidate_names in COMPONENTS.items():
        seen_targets: set[str] = set()
        providers: list[dict[str, Any]] = []
        inspection_errors: list[str] = []
        for candidate_name in candidate_names:
            try:
                lookup = resolver.lookup_provider(candidate_name, search)
            except SysrootError as exc:
                inspection_errors.append(str(exc))
                continue
            for provider in lookup.providers:
                resolution = provider.resolution
                internal_target = str(resolution.host_path)
                if internal_target in seen_targets:
                    continue
                seen_targets.add(internal_target)
                try:
                    info = inspect_elf(resolution.host_path)
                except RuntimeElfError:
                    inspection_errors.append(resolution.resolved_guest_path)
                    providers.append(
                        {
                            "requested_names": [candidate_name],
                            "provider_guest_path": provider.guest_path,
                            "resolved_guest_path": resolution.resolved_guest_path,
                            "soname": None,
                            "sha256": None,
                            "abi_status": "unreadable",
                            "abi_mismatched_fields": [],
                            "needed": [],
                            "transitive_providers": [],
                            "missing_transitives": [],
                            "ambiguous_transitives": [],
                            "transitive_abi_mismatches": [],
                            "requires_x11": False,
                            "traversal_limited": False,
                            "provider_status": "unresolved_transitives",
                            "rendering_tested": False,
                            "rendering_evidence": None,
                        }
                    )
                    continue
                abi = compare_abi(info, TARGET_ABI)
                mismatched_fields = sorted(
                    field
                    for field, result in abi["fields"].items()
                    if result["status"] != "match"
                )
                transitive = _transitive_info(
                    info,
                    resolution.resolved_guest_path,
                    resolver,
                    search,
                    max_nodes=max_nodes,
                )
                if abi["status"] != "match" or transitive["abi_mismatches"]:
                    provider_status = "abi_mismatch"
                elif (
                    transitive["missing"]
                    or transitive["ambiguous"]
                    or transitive["traversal_limited"]
                ):
                    provider_status = "unresolved_transitives"
                else:
                    provider_status = "untested_rendering"
                providers.append(
                    {
                        "requested_names": [candidate_name],
                        "provider_guest_path": provider.guest_path,
                        "resolved_guest_path": resolution.resolved_guest_path,
                        "soname": info.soname,
                        "sha256": info.sha256,
                        "abi_status": abi["status"],
                        "abi_mismatched_fields": mismatched_fields,
                        "needed": list(info.needed),
                        "transitive_providers": transitive["providers"],
                        "missing_transitives": transitive["missing"],
                        "ambiguous_transitives": transitive["ambiguous"],
                        "transitive_abi_mismatches": transitive["abi_mismatches"],
                        "requires_x11": transitive["requires_x11"],
                        "traversal_limited": transitive["traversal_limited"],
                        "provider_status": provider_status,
                        "rendering_tested": False,
                        "rendering_evidence": None,
                    }
                )
        provider_statuses = [provider["provider_status"] for provider in providers]
        if not providers:
            status = "absent"
        elif "untested_rendering" in provider_statuses:
            status = "untested_rendering"
        elif "unresolved_transitives" in provider_statuses:
            status = "unresolved_transitives"
        else:
            status = "abi_mismatch"
        counts[status] += 1
        components.append(
            {
                "component": component,
                "candidate_names": list(candidate_names),
                "status": status,
                "requires_x11": any(
                    provider["requires_x11"] for provider in providers
                ),
                "rendering_tested": False,
                "providers": providers,
                "inspection_errors": sorted(inspection_errors),
            }
        )
    return {
        "schema": INVENTORY_SCHEMA,
        "scope": (
            "Static ELF provider inventory only; rendering is untested and X11 "
            "is not required for every backend unless observed in NEEDED closure."
        ),
        "search_dirs": list(search),
        "summary": {**counts, "total": len(components)},
        "components": components,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.linkage_graphics",
        description="Static EGL/GLESv2/X11 provider inventory for a lab sysroot.",
    )
    parser.add_argument("--sysroot", required=True)
    parser.add_argument("--search-dir", action="append", dest="search_dirs")
    args = parser.parse_args(argv)
    try:
        result = inventory_graphics_components(
            args.sysroot, search_dirs=args.search_dirs
        )
    except (LinkageGraphicsError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
