"""Deterministic JSON/Markdown report for the synthetic linkage experiment."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

import elftools

from tools.linkage_match import (
    match_requirements,
    provider_from_elf,
    requirements_from_report,
)
from tools.linkage_probes import (
    ROOT,
    SOURCE_DIR,
    build_probe_matrix,
    capture_tool_versions,
    verify_matrix_with_readelf,
)
from tools.linkage_runtime import run_runtime_experiment, run_timeout_experiment
from tools.linkage_symbols import read_dynamic_symbols
from tools.runtime_sysroot import SysrootError, SysrootResolver

SCHEMA = "entrynav-linkage-report/v1"
_HOST_PATH_RE = re.compile(r"/(?:home|tmp|var/tmp|root)/[^\s\"'<>|,;)]*")
LIMITATIONS = [
    "All probes are original synthetic ARMv7-A hard-float programs built in temporary directories with local Clang/LLD.",
    "Runtime observations use the Debian glibc 2.36 lab loader/libc under qemu-arm-static with isolated temporary trees and immediate binding; this is not an EntryNav or BMW runtime.",
    "Static matching covers the synthetic symbol/version pairs and variants in this experiment only; it does not prove general ELF interposition, dlopen, preload, weak-runtime or plugin behavior.",
    "No original BMW software, vehicle bus, network, firmware, private input or package installation was used; no BMW compatibility or glibc-release requirement is inferred.",
]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def redact_host_paths(text: str, *, known_paths: tuple[str, ...] = ()) -> str:
    result = text
    for known in sorted((item for item in known_paths if item), key=len, reverse=True):
        result = result.replace(known, "<redacted-path>")
    return _HOST_PATH_RE.sub("<redacted-path>", result)


def _sysroot_hashes(project_root: Path) -> dict[str, Any]:
    try:
        resolver = SysrootResolver(project_root / ".lab/guest/sysroot")
        loader = resolver.resolve("/lib/ld-linux.so.3").host_path
        libc = resolver.resolve("/lib/arm-linux-gnueabihf/libc.so.6").host_path
    except SysrootError:
        return {"available": False, "loader_sha256": None, "libc_sha256": None}
    return {
        "available": True,
        "loader_sha256": _sha256_file(loader),
        "libc_sha256": _sha256_file(libc),
    }


def _source_hashes(project_root: Path) -> dict[str, str]:
    source_dir = project_root / "emulator/runtime/linkage"
    result = {}
    for path in sorted(source_dir.iterdir()):
        if path.is_file():
            result[f"emulator/runtime/linkage/{path.name}"] = _sha256_file(path)
    return result


def _sanitize_observation(observed: dict[str, Any], *, work: Path, root: Path) -> dict[str, Any]:
    known = (str(root), str(work))
    return {
        "returncode": observed["returncode"],
        "stdout": redact_host_paths(observed["stdout"], known_paths=known),
        "stderr": redact_host_paths(observed["stderr"], known_paths=known),
        "diagnostic": redact_host_paths(observed["diagnostic"], known_paths=known),
        "timed_out": observed["timed_out"],
        "isolated_tree": observed["isolated_tree"],
        "immediate_binding": observed["immediate_binding"],
    }


def _skipped_runtime_rows(
    matrix: Any, *, root: Path, timeout_s: float
) -> dict[str, Any]:
    consumer_report = read_dynamic_symbols(matrix.consumer)
    requirements = requirements_from_report(consumer_report)
    consumer_sha = hashlib.sha256(matrix.consumer.read_bytes()).hexdigest()
    rows = []
    for variant in ("matching", "wrong_version", "wrong_symbol"):
        provider = provider_from_elf("libtarget.so.1", matrix.libraries[variant])
        prediction = match_requirements(requirements, [provider])
        predicted_row = prediction["results"][0]
        rows.append(
            {
                "variant": variant,
                "artifact": {
                    "provider_sha256": provider.report.sha256,
                    "consumer_sha256": consumer_sha,
                },
                "predicted": {
                    "status": predicted_row["status"],
                    "reason": predicted_row["reason"],
                    "matched_provider": predicted_row["matched_provider"],
                    "available_symbol_versions": predicted_row["available_symbol_versions"],
                },
                "expected_observation": {"kind": "skipped"},
                "observed": {
                    "skipped": True,
                    "reason": "qemu-arm-static or lab sysroot unavailable",
                    "returncode": None,
                    "stdout": "",
                    "stderr": "",
                    "diagnostic": "",
                    "timed_out": False,
                    "isolated_tree": False,
                    "immediate_binding": False,
                },
                "diagnostic_matches": False,
                "consistent": False,
                "outcome": "skipped",
            }
        )
    return {
        "summary": {
            "variants": len(rows),
            "consistent": 0,
            "positive_return": 0,
            "expected_failures": 0,
            "timeouts": 0,
            "skipped": len(rows),
        },
        "variants": rows,
    }


def build_linkage_report(
    *,
    project_root: str | Path = ROOT,
    work_directory: str | Path | None = None,
    timeout_s: float = 10.0,
    skip_runtime: bool = False,
) -> dict[str, Any]:
    root = Path(project_root)
    temporary: tempfile.TemporaryDirectory[str] | None = None
    if work_directory is None:
        temporary = tempfile.TemporaryDirectory(prefix="entrynav-linkage-report-")
        work = Path(temporary.name)
        work.mkdir(parents=True, exist_ok=True)
    else:
        work = Path(work_directory)
        work.mkdir(parents=True, exist_ok=True)
    try:
        matrix = build_probe_matrix(work / "build", project_root=root)
        readelf_outputs = verify_matrix_with_readelf(matrix, project_root=root)
        readelf_verified = {
            variant: bool(text and ("Symbol table" in text))
            for variant, text in sorted(readelf_outputs.items())
        }
        if skip_runtime:
            runtime = _skipped_runtime_rows(
                matrix, root=root, timeout_s=timeout_s
            )
            timeout_result = {
                "timeout_s": 0.2,
                "timed_out": None,
                "skipped": True,
            }
        else:
            runtime = run_runtime_experiment(
                project_root=root,
                timeout_s=timeout_s,
                work_directory=work / "runtime",
            )
            timeout_result = run_timeout_experiment(
                project_root=root,
                work_directory=work / "timeout",
                timeout_s=0.2,
            )
        artifact_hashes = matrix.artifact_hashes()
        if not skip_runtime:
            for row in runtime["variants"]:
                row["observed"] = _sanitize_observation(
                    row["observed"], work=work, root=root
                )
            for row in runtime["variants"]:
                row["predicted"]["matched_provider"] = redact_host_paths(
                    row["predicted"]["matched_provider"] or "", known_paths=(str(root), str(work))
                ) or None
        schema = {
            "schema": SCHEMA,
            "scope": (
                "Synthetic linkage experiment only; observed versus predicted "
                "results do not imply BMW/EntryNav compatibility."
            ),
            "provenance": {
                "source_hashes": _source_hashes(root),
                "artifact_hashes": artifact_hashes,
                "sysroot_hashes": _sysroot_hashes(root),
                "readelf_verified": readelf_verified,
                "tool_versions": capture_tool_versions(root, allow_missing=skip_runtime),
                "python_version": sys.version.split()[0],
                "pyelftools_version": str(getattr(elftools, "__version__", "unknown")),
            },
            "timeout_check": {
                "probe": "link_timeout_probe.c",
                "timeout_s": timeout_result["timeout_s"],
                "timed_out": timeout_result["timed_out"],
                **({"skipped": True} if timeout_result.get("skipped") else {}),
            },
            "limits": {
                "runtime_timeout_s": timeout_s,
                "isolated_per_variant": not skip_runtime,
                "immediate_binding": not skip_runtime,
                "runtime_skipped": skip_runtime,
            },
            "summary": runtime["summary"],
            "predicted_vs_observed": runtime["variants"],
            "limitations": list(LIMITATIONS),
        }
        # Final known-path redaction pass over diagnostic strings.
        for row in schema["predicted_vs_observed"]:
            for key in ("stdout", "stderr", "diagnostic"):
                row["observed"][key] = redact_host_paths(
                    row["observed"][key],
                    known_paths=(str(root), str(work)),
                )
        return schema
    finally:
        if temporary is not None:
            temporary.cleanup()


def render_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def _md_escape(value: Any) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def render_markdown(report: dict[str, Any]) -> str:
    provenance = report["provenance"]
    lines = [
        "# EntryNavLab synthetic linkage experiment",
        "",
        f"Schema: `{report['schema']}`",
        "",
        "## Scope",
        "",
        report["scope"],
        "",
        "## Summary",
        "",
        "| Variants | Consistent | Positive return | Expected failures | Timeouts | Skipped |",
        "|---:|---:|---:|---:|---:|---:|",
        f"| {report['summary']['variants']} | {report['summary']['consistent']} | "
        f"{report['summary']['positive_return']} | {report['summary']['expected_failures']} | "
        f"{report['summary']['timeouts']} | {report['summary'].get('skipped', 0)} |",
        "",
        "## Predicted versus observed",
        "",
        "| Variant | Predicted | Observed | Consistent | Diagnostic |",
        "|---|---|---|---|---|",
    ]
    for row in report["predicted_vs_observed"]:
        predicted = row["predicted"]["status"]
        if row["predicted"].get("reason"):
            predicted += " / " + str(row["predicted"]["reason"])
        if row["observed"].get("skipped"):
            observed = "skipped"
            diagnostic = row["observed"].get("reason") or "-"
            consistent = "skipped"
        else:
            observed = f"exit {row['observed']['returncode']}"
            if row["observed"]["timed_out"]:
                observed = "timed out"
            diagnostic = row["observed"]["diagnostic"] or "-"
            consistent = "yes" if row["consistent"] else "no"
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_escape(row["variant"]),
                    _md_escape(predicted),
                    _md_escape(observed),
                    _md_escape(consistent),
                    _md_escape(diagnostic),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## Provenance",
            "",
            "### Source hashes",
            "",
            "| Source | SHA-256 |",
            "|---|---|",
        ]
    )
    for name, digest in provenance["source_hashes"].items():
        lines.append(f"| {_md_escape(name)} | `{digest}` |")
    lines.extend(
        [
            "",
            "### Artifact hashes",
            "",
            "| Variant | Artifact | SHA-256 |",
            "|---|---|---|",
        ]
    )
    for variant, artifacts in provenance["artifact_hashes"].items():
        for name, digest in artifacts.items():
            lines.append(
                f"| {_md_escape(variant)} | {_md_escape(name)} | `{digest}` |"
            )
    lines.extend(
        [
            "",
            "### Sysroot and tools",
            "",
            f"- Loader SHA-256: `{provenance['sysroot_hashes']['loader_sha256'] or 'unknown'}`",
            f"- libc SHA-256: `{provenance['sysroot_hashes']['libc_sha256'] or 'unknown'}`",
            f"- Python: `{_md_escape(provenance['python_version'])}`",
            f"- pyelftools: `{_md_escape(provenance['pyelftools_version'])}`",
        ]
    )
    for name, version in provenance["tool_versions"].items():
        lines.append(f"- {_md_escape(name)}: {_md_escape(version)}")
    timeout_display = (
        "skipped"
        if report["timeout_check"].get("skipped")
        else f"timed_out={str(report['timeout_check']['timed_out']).lower()}"
    )
    lines.extend(
        [
            "",
            f"- Readelf verified: `{str(all(provenance['readelf_verified'].values())).lower()}`",
            f"- Timeout check ({report['timeout_check']['probe']}, "
            f"{report['timeout_check']['timeout_s']}s): `{timeout_display}`",
            "",
            "## Limitations",
            "",
        ]
    )
    for limitation in report["limitations"]:
        lines.append(f"- {_md_escape(limitation)}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.linkage_report",
        description="Build the deterministic synthetic linkage experiment report.",
    )
    parser.add_argument("--format", choices=("json", "markdown", "both"), default="json")
    parser.add_argument("--json-out")
    parser.add_argument("--markdown-out")
    parser.add_argument("--work-directory")
    parser.add_argument("--timeout-s", type=float, default=10.0)
    parser.add_argument("--skip-runtime", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = build_linkage_report(
            work_directory=args.work_directory,
            timeout_s=args.timeout_s,
            skip_runtime=args.skip_runtime,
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
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
