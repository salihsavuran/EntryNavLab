"""Offline deterministic runtime compatibility report (JSON and Markdown)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable

from tools.lab_dependencies import InventoryError, read_inventory
from tools.runtime_compat import TARGET_ABI, compare_abi
from tools.runtime_elf import RuntimeElfError, compare_loader_paths, inspect_elf
from tools.runtime_inputs import (
    RuntimeInputError,
    validate_snapshot,
)
from tools.runtime_sysroot import SysrootError, SysrootResolver

SCHEMA = "entrynav-runtime-report/v1"
DEFAULT_SEARCH_DIRS = ("/lib", "/usr/lib")
STATUS_ORDER = ("verified", "candidate-only", "ambiguous", "missing")


def _md_escape(value: object) -> str:
    text = str(value)
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _loader_summary(sysroot: Path) -> dict[str, Any]:
    loader = compare_loader_paths(
        sysroot, ("/lib/ld-linux.so.3", "/lib/ld-linux-armhf.so.3")
    )
    return {
        "requested_paths": [row["guest_path"] for row in loader["paths"]],
        "present_paths": [row["guest_path"] for row in loader["paths"] if row["exists"]],
        "same_target": loader["same_target"],
        "same_identity": loader["same_identity"],
        "actual_soname": loader["actual_soname"],
        "sonames": loader["sonames"],
        "sha256": sorted(
            {
                row["sha256"]
                for row in loader["paths"]
                if row.get("sha256")
            }
        ),
    }


def build_report(
    snapshot_directory: str | Path,
    sysroot_directory: str | Path,
    *,
    search_dirs: Iterable[str] | None = None,
    label: str = "offline-local",
) -> dict[str, Any]:
    snapshot = Path(snapshot_directory)
    sysroot = Path(sysroot_directory)
    search = tuple(search_dirs) if search_dirs is not None else DEFAULT_SEARCH_DIRS
    if not search:
        raise RuntimeInputError("at least one guest search directory is required")
    snapshot_summary = validate_snapshot(snapshot, verify_hashes=True)
    inventory = read_inventory(snapshot / "elf-dependencies.json")
    resolver = SysrootResolver(sysroot)
    recursive = inventory.recursive_inventory(include_interpreter=True)
    names = sorted(set(recursive.recursive_names) | set(inventory.candidates))

    records: list[dict[str, Any]] = []
    for name in names:
        inventory_candidates = len(inventory.candidates_for(name))
        lookup = resolver.lookup_provider(name, search)
        unique_targets = lookup.unique_targets
        provider_guest_paths = sorted(provider.guest_path for provider in lookup.providers)
        resolved_guest_paths = sorted(
            {provider.resolution.resolved_guest_path for provider in lookup.providers}
        )
        reasons: list[str] = []
        notes: list[str] = []
        soname: str | None = None
        abi_status: str | None = None
        provided_versions: list[str] = []
        inspect_error: str | None = None
        if unique_targets:
            try:
                info = inspect_elf(unique_targets[0])
            except RuntimeElfError as exc:
                inspect_error = f"{type(exc).__name__}: {exc}"
            else:
                soname = info.soname
                provided_versions = list(info.provided_versions)
                abi_status = compare_abi(info, TARGET_ABI)["status"]

        if inventory_candidates > 1:
            status = "ambiguous"
            reasons.append("multiple inventory candidates")
        elif lookup.ambiguous:
            status = "ambiguous"
            reasons.append("multiple distinct sysroot providers")
        elif not lookup.providers:
            if inventory_candidates == 0:
                status = "missing"
                reasons.append("no inventory candidate and no sysroot provider")
            else:
                status = "candidate-only"
                reasons.append("inventory candidate has no sysroot provider")
        else:
            # Exactly one distinct provider target (possibly several aliases).
            if inspect_error is not None:
                status = "candidate-only"
                reasons.append(f"sysroot provider could not be inspected: {inspect_error}")
            elif soname != name:
                status = "candidate-only"
                reasons.append(
                    f"sysroot provider SONAME {soname!r} does not match requested name"
                )
            elif abi_status != "match":
                status = "candidate-only"
                reasons.append(f"sysroot provider ABI status is {abi_status!r}")
            else:
                status = "verified"
        if inventory_candidates == 0 and status == "verified":
            notes.append("resolved only in local sysroot; no inventory candidate")
        if inventory_candidates > 0 and lookup.providers and status != "ambiguous":
            notes.append("inventory candidate(s) backed by local sysroot")
        records.append(
            {
                "name": name,
                "status": status,
                "inventory_candidates": inventory_candidates,
                "sysroot_provider_count": len(lookup.providers),
                "sysroot_unique_targets": len(unique_targets),
                "provider_guest_paths": provider_guest_paths,
                "resolved_guest_paths": resolved_guest_paths,
                "soname": soname,
                "abi_status": abi_status,
                "provided_versions": provided_versions,
                "reasons": reasons,
                "notes": notes,
            }
        )

    counts = {status: 0 for status in STATUS_ORDER}
    for record in records:
        counts[record["status"]] += 1

    snapshot_files = []
    role_by_name = {
        "package-map.json": "package-map",
        "elf-dependencies.json": "elf-dependencies",
        "runtime-compatibility.md": "runtime-compatibility",
    }
    for name in sorted(snapshot_summary["files"]):
        metadata = snapshot_summary["files"][name]
        snapshot_files.append(
            {
                "role": role_by_name[name],
                "name": name,
                "sha256": metadata["sha256"],
                "bytes": metadata["bytes"],
            }
        )

    return {
        "schema": SCHEMA,
        "label": label,
        "provenance": {
            "snapshot_files": snapshot_files,
            "hashes_verified": snapshot_summary["hashes_verified"],
            "package_count": snapshot_summary["package_count"],
            "inventory_version": inventory.version,
            "root": inventory.root,
            "interpreter": inventory.interpreter,
            "direct_names_count": len(inventory.direct_names),
            "recursive_names_count": snapshot_summary["recursive_names_count"],
            "observed_version_tag_objects": snapshot_summary["observed_version_tag_objects"],
            "observed_version_tags_are_requirements": False,
            "target_abi": TARGET_ABI.to_dict(),
            "search_dirs": list(search),
            "sysroot_loader": _loader_summary(sysroot),
        },
        "verification_scope": (
            "Status verified means local sysroot resolution to one unique target, "
            "matching DT_SONAME and matching target ABI metadata. Per-symbol and "
            "versioned-symbol satisfaction, runtime loading and behavior are not "
            "verified by this report."
        ),
        "summary": {**counts, "total": len(records)},
        "results": records,
    }


def render_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# EntryNavLab runtime compatibility report",
        "",
        f"Schema: `{report['schema']}`  ",
        f"Label: `{_md_escape(report['label'])}`",
        "",
        "## Scope",
        "",
        report["verification_scope"],
        "",
        "## Provenance manifest",
        "",
        "| Role | File | Bytes | SHA-256 |",
        "|---|---|---:|---|",
    ]
    for item in report["provenance"]["snapshot_files"]:
        lines.append(
            f"| {_md_escape(item['role'])} | {_md_escape(item['name'])} | "
            f"{item['bytes']} | `{item['sha256']}` |"
        )
    provenance = report["provenance"]
    loader = provenance["sysroot_loader"]
    lines.extend(
        [
            "",
            f"- Hashes verified: `{str(provenance['hashes_verified']).lower()}`",
            f"- Package count: `{provenance['package_count']}`",
            f"- Inventory version: `{_md_escape(provenance['inventory_version'])}`",
            f"- Root: `{_md_escape(provenance['root'])}`",
            f"- Interpreter: `{_md_escape(provenance['interpreter'])}`",
            f"- Direct / recursive names: `{provenance['direct_names_count']}` / "
            f"`{provenance['recursive_names_count']}`",
            f"- Observed version-tag objects: `{provenance['observed_version_tag_objects']}` "
            "(observed tags are not requirements)",
            f"- Search directories: `{_md_escape(', '.join(provenance['search_dirs']))}`",
            f"- Sysroot loader identity: `same_target={str(loader['same_target']).lower()}`, "
            f"`same_identity={str(loader['same_identity']).lower()}`, "
            f"`soname={_md_escape(loader['actual_soname'] or 'unknown')}`, "
            f"`sha256={_md_escape(', '.join(loader['sha256']) or 'unknown')}`",
            "",
            "## Summary",
            "",
            "| Status | Count |",
            "|---|---:|",
        ]
    )
    for status in STATUS_ORDER:
        lines.append(f"| {status} | {report['summary'][status]} |")
    lines.append(f"| **total** | **{report['summary']['total']}** |")
    lines.extend(
        [
            "",
            "## Results",
            "",
            "| Name | Status | Inventory candidates | Sysroot providers | SONAME | ABI | Provided versions | Reasons / notes |",
            "|---|---|---:|---:|---|---|---|---|",
        ]
    )
    for record in report["results"]:
        details = [*record["reasons"], *record["notes"]]
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_escape(record["name"]),
                    _md_escape(record["status"]),
                    str(record["inventory_candidates"]),
                    str(record["sysroot_provider_count"]),
                    _md_escape(record["soname"] or "unknown"),
                    _md_escape(record["abi_status"] or "unknown"),
                    _md_escape(", ".join(record["provided_versions"]) or "none"),
                    _md_escape("; ".join(details) or "-"),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "No absolute host paths or raw inventory bodies are included. "
            "The local Debian glibc 2.36 sysroot is comparative lab evidence "
            "and is not an EntryNav 2.15 or F20 compatibility claim.",
            "",
        ]
    )
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.runtime_report",
        description="Offline deterministic runtime compatibility report.",
    )
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--sysroot", required=True)
    parser.add_argument(
        "--search-dir",
        action="append",
        dest="search_dirs",
        help="guest library search directory (repeatable)",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown", "both"),
        default="json",
    )
    parser.add_argument("--json-out")
    parser.add_argument("--markdown-out")
    parser.add_argument("--label", default="offline-local")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        report = build_report(
            args.snapshot,
            args.sysroot,
            search_dirs=args.search_dirs,
            label=args.label,
        )
        json_text = render_json(report)
        markdown_text = render_markdown(report)
        if args.format == "json":
            if args.json_out:
                Path(args.json_out).write_text(json_text, encoding="utf-8")
            else:
                sys.stdout.write(json_text)
        elif args.format == "markdown":
            if args.markdown_out:
                Path(args.markdown_out).write_text(markdown_text, encoding="utf-8")
            else:
                sys.stdout.write(markdown_text)
        else:
            if not args.json_out or not args.markdown_out:
                parser.error("--format both requires --json-out and --markdown-out")
            Path(args.json_out).write_text(json_text, encoding="utf-8")
            Path(args.markdown_out).write_text(markdown_text, encoding="utf-8")
    except (RuntimeInputError, InventoryError, RuntimeElfError, SysrootError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
