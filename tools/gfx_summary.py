"""Deterministic JSON and Markdown summaries for offline graphics checks.

No generation timestamp is included.  Private host paths are redacted, keys
and list ordering are stable, and the summary always records that no GPU
acceleration or original BMW/HMI compatibility is inferred.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from tools.gfx_build import CPU_BUILD_FLAGS, ROOT, tool_environment, tool_paths
from tools.gfx_determinism import PIXEL_LAYOUT, run_determinism_check
from tools.gfx_egl import run_optional_egl
from tools.gfx_prereq import inspect_arm_graphics_prerequisites
from tools.gfx_runner import run_cpu_experiment
from tools.gfx_scene import (
    SCENE_HEIGHT,
    SCENE_STRIDE,
    SCENE_WIDTH,
    run_scene_experiment,
)
from tools.gfx_shader import (
    LINK_FLAGS as SHADER_LINK_FLAGS,
    SHADER_HEIGHT,
    SHADER_SAMPLES,
    SHADER_WIDTH,
)

SUMMARY_SCHEMA = "entrynav-gfx-summary/v1"
CPU_LINK_FLAGS = ("-static", "--build-id=sha1", "--entry=_start")
DEFAULT_SHADER_COMPILE_FLAGS = (*CPU_BUILD_FLAGS, "-Wall", "-Wextra")
PRIVATE_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/(?:home|Users|root)/[^\s\"'`<>|]+")
TEMP_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/tmp/[^\s\"'`<>|]+")


class GfxSummaryError(ValueError):
    """Raised for summary generation input failures."""


def _sanitize_text(value: str, project_root: Path) -> str:
    result = value
    root_text = str(project_root)
    if root_text:
        result = result.replace(root_text, "<project-root>")
    result = PRIVATE_PATH_RE.sub("<private-path>", result)
    result = TEMP_PATH_RE.sub("<temporary-path>", result)
    return result


def sanitize_private_paths(value: Any, project_root: str | Path = ROOT) -> Any:
    """Recursively redact private host and temporary absolute paths."""
    root = Path(project_root)
    if isinstance(value, dict):
        return {
            sanitize_private_paths(key, root)
            if isinstance(key, str)
            else key: sanitize_private_paths(item, root)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_private_paths(item, root) for item in value]
    if isinstance(value, str):
        return _sanitize_text(value, root)
    if isinstance(value, Path):
        return _sanitize_text(str(value), root)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return value


def collect_tool_versions(
    project_root: str | Path = ROOT, *, timeout_s: float = 10.0
) -> dict[str, str]:
    root = Path(project_root)
    tools = tool_paths(root)
    env = tool_environment(root)
    versions: dict[str, str] = {}
    for key in ("clang", "ld_lld", "qemu_arm", "readelf"):
        command = [tools[key], "--version"]
        try:
            result = subprocess.run(
                command,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            output = (result.stdout or result.stderr or "").strip().splitlines()
            line = output[0].strip() if output else "unknown"
        except (OSError, subprocess.TimeoutExpired):
            line = "unknown"
        versions[key] = line
    versions["python"] = sys.version.split()[0]
    try:
        versions["pyelftools"] = importlib.metadata.version("pyelftools")
    except importlib.metadata.PackageNotFoundError:
        versions["pyelftools"] = "unknown"
    return {key: _sanitize_text(versions[key], root) for key in sorted(versions)}


def _compact_cpu_result(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if result is None:
        return None
    verification = result.get("verification") or {}
    run = result.get("run") or {}
    probe = result.get("probe") or {}
    return {
        "status": result.get("status"),
        "error_code": result.get("error_code"),
        "dimensions": result.get("dimensions"),
        "layout": result.get("layout"),
        "frame_sha256": result.get("frame_sha256"),
        "expected_sha256": result.get("expected_sha256"),
        "artifact_sha256": probe.get("artifact_sha256"),
        "returncode": run.get("returncode"),
        "timed_out": run.get("timed_out"),
        "output_limit_exceeded": run.get("output_limit_exceeded"),
        "verification": {
            "ok": verification.get("ok"),
            "layout_ok": verification.get("layout_ok"),
            "mismatch_count": verification.get("mismatch_count"),
            "verified_pixel_count": verification.get("verified_pixel_count"),
            "expected_pixel_count": verification.get("expected_pixel_count"),
            "expected_sha256": verification.get("expected_sha256"),
            "actual_sha256": verification.get("actual_sha256"),
        },
    }


def _compact_scene_result(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if result is None:
        return None
    probe = result.get("probe") or {}
    verification = result.get("verification") or {}
    raw_frames = verification.get("frames") or []
    frames = []
    for frame in sorted(raw_frames, key=lambda item: item.get("frame_index", 0)):
        frames.append(
            {
                "frame_index": frame.get("frame_index"),
                "marker_position": frame.get("marker_position"),
                "frame_sha256": frame.get("frame_sha256"),
                "expected_sha256": frame.get("expected_sha256"),
                "ok": frame.get("ok"),
                "untouched_background_ok": frame.get("untouched_background_ok"),
                "error_code": frame.get("error_code"),
            }
        )
    return {
        "status": result.get("status"),
        "error_code": result.get("error_code"),
        "artifact_sha256": probe.get("artifact_sha256"),
        "dimensions": verification.get("dimensions"),
        "stride": verification.get("stride"),
        "frame_count": verification.get("actual_frame_count"),
        "expected_frame_count": verification.get("expected_frame_count"),
        "frames": frames,
    }


def _compact_determinism(
    result: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if result is None:
        return None
    return {
        "status": result.get("status"),
        "fresh_runs": result.get("fresh_runs"),
        "checks": result.get("checks"),
        "hashes": result.get("hashes"),
        "comparisons": result.get("comparisons"),
    }


def _compact_prereq(report: dict[str, Any] | None) -> dict[str, Any] | None:
    if report is None:
        return None
    rejections = report.get("rejections") or []
    sorted_rejections = sorted(
        rejections,
        key=lambda item: json.dumps(item, sort_keys=True)
        if isinstance(item, dict)
        else str(item),
    )
    return {
        "status": report.get("status"),
        "available": report.get("available"),
        "blockers": sorted(set(report.get("blockers") or [])),
        "rejections": sorted_rejections,
        "x11_required_for_surfaceless": report.get(
            "x11_required_for_surfaceless", False
        ),
        "rendering_tested": report.get("rendering_tested", False),
    }


def _compact_egl(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if result is None:
        return None
    build = result.get("build")
    compact_build = None
    if isinstance(build, dict):
        compact_build = {
            "status": build.get("status"),
            "reason": build.get("reason"),
            "artifact_sha256": build.get("artifact_sha256"),
            "compile_flags": build.get("compile_flags"),
            "link_flags": build.get("link_flags"),
            "diagnostics": build.get("diagnostics"),
        }
    evidence = result.get("evidence")
    compact_evidence = None
    if isinstance(evidence, dict):
        compact_evidence = {
            "offscreen": evidence.get("offscreen"),
            "width": evidence.get("width"),
            "height": evidence.get("height"),
            "samples": evidence.get("samples"),
            "pattern": evidence.get("pattern"),
            "checksum": evidence.get("checksum"),
            "checksum_value": evidence.get("checksum_value"),
            "checksum_matches_reference": evidence.get(
                "checksum_matches_reference"
            ),
        }
    shader_error = result.get("shader_error")
    return {
        "status": result.get("status"),
        "reason": result.get("reason"),
        "error_code": result.get("error_code"),
        "execution": result.get("execution"),
        "missing_prerequisites": sorted(
            set(result.get("missing_prerequisites") or [])
        ),
        "build": compact_build,
        "run": result.get("run"),
        "evidence": compact_evidence,
        "shader_error": shader_error,
    }


def build_summary(
    *,
    cpu_result: dict[str, Any] | None = None,
    scene_result: dict[str, Any] | None = None,
    determinism_result: dict[str, Any] | None = None,
    prereq_report: dict[str, Any] | None = None,
    egl_result: dict[str, Any] | None = None,
    tool_versions: dict[str, str] | None = None,
    project_root: str | Path = ROOT,
) -> dict[str, Any]:
    """Assemble a deterministic, path-sanitized summary dict."""
    root = Path(project_root)
    versions = (
        dict(tool_versions)
        if tool_versions is not None
        else collect_tool_versions(root)
    )
    cpu_section = _compact_cpu_result(cpu_result)
    scene_section = _compact_scene_result(scene_result)
    determinism_section = _compact_determinism(determinism_result)
    prereq_section = _compact_prereq(prereq_report)
    egl_section = _compact_egl(egl_result)

    shader_compile_flags: list[str] = list(DEFAULT_SHADER_COMPILE_FLAGS)
    shader_link_flags: list[str] = list(SHADER_LINK_FLAGS)
    if isinstance(egl_result, dict):
        build = egl_result.get("build")
        if isinstance(build, dict):
            if isinstance(build.get("compile_flags"), list):
                shader_compile_flags = [str(item) for item in build["compile_flags"]]
            if isinstance(build.get("link_flags"), list):
                shader_link_flags = [str(item) for item in build["link_flags"]]

    blockers: set[str] = set()
    if prereq_report is not None:
        for blocker in prereq_report.get("blockers") or []:
            blockers.add(str(blocker))
        for rejection in prereq_report.get("rejections") or []:
            if isinstance(rejection, dict):
                blockers.add(
                    f"{rejection.get('category', 'prerequisite')}:"
                    f"{rejection.get('candidate', 'unknown')}:"
                    f"{rejection.get('reason', 'rejected')}"
                )
    if egl_result is not None:
        if egl_result.get("status") == "skipped":
            for name in egl_result.get("missing_prerequisites") or []:
                blockers.add(str(name))
        elif egl_result.get("status") == "failed":
            blockers.add(f"optional_egl:{egl_result.get('error_code', 'failed')}")
    if cpu_result is not None and cpu_result.get("status") != "passed":
        blockers.add(f"cpu:{cpu_result.get('error_code', 'failed')}")
    if scene_result is not None and scene_result.get("status") != "passed":
        blockers.add(f"scene:{scene_result.get('error_code', 'failed')}")
    if determinism_result is not None and determinism_result.get("status") != "passed":
        blockers.add("determinism:failed")

    cpu_ok = bool(
        cpu_result is not None
        and cpu_result.get("status") == "passed"
        and (cpu_result.get("verification") or {}).get("ok") is True
    )
    scene_verification = (scene_result or {}).get("verification") or {}
    scene_ok = bool(
        scene_result is not None
        and scene_result.get("status") == "passed"
        and scene_verification.get("ok") is True
    )
    determinism_ok = (
        bool(determinism_result is not None and determinism_result.get("status") == "passed")
        if determinism_result is not None
        else None
    )
    required_cpu_ok = cpu_ok and scene_ok and (
        determinism_ok if determinism_ok is not None else True
    )

    cpu_dimensions = (
        cpu_result.get("dimensions")
        if isinstance(cpu_result, dict) and isinstance(cpu_result.get("dimensions"), dict)
        else {
            "width": PIXEL_LAYOUT["cpu_probe"]["width"],
            "height": PIXEL_LAYOUT["cpu_probe"]["height"],
        }
    )
    scene_dimensions = (
        scene_verification.get("dimensions")
        if isinstance(scene_verification.get("dimensions"), dict)
        else {"width": SCENE_WIDTH, "height": SCENE_HEIGHT}
    )
    dimensions = {
        "cpu_probe": {
            "width": cpu_dimensions.get("width"),
            "height": cpu_dimensions.get("height"),
            "stride": PIXEL_LAYOUT["cpu_probe"]["stride"],
            "origin": [
                PIXEL_LAYOUT["cpu_probe"]["origin_x"],
                PIXEL_LAYOUT["cpu_probe"]["origin_y"],
            ],
            "pixel_format": PIXEL_LAYOUT["pixel_format"],
        },
        "scene": {
            "width": scene_dimensions.get("width"),
            "height": scene_dimensions.get("height"),
            "stride": scene_verification.get("stride", SCENE_STRIDE),
            "frame_count": len(scene_section["frames"]) if scene_section else 3,
            "pixel_format": PIXEL_LAYOUT["pixel_format"],
        },
        "shader_target": {
            "width": SHADER_WIDTH,
            "height": SHADER_HEIGHT,
            "samples": len(SHADER_SAMPLES),
            "pixel_format": "RGBA8888",
        },
    }

    summary: dict[str, Any] = {
        "schema": SUMMARY_SCHEMA,
        "deterministic": True,
        "build_flags": {
            "cpu_probe_compile": list(CPU_BUILD_FLAGS),
            "cpu_probe_link": list(CPU_LINK_FLAGS),
            "gles2_shader_compile": shader_compile_flags,
            "gles2_shader_link": shader_link_flags,
        },
        "tool_versions": {key: versions[key] for key in sorted(versions)},
        "pixel_layout": PIXEL_LAYOUT,
        "dimensions": dimensions,
        "results": {
            "cpu_pixels": cpu_section,
            "diagnostic_scene": scene_section,
            "determinism": determinism_section,
            "prerequisites": prereq_section,
            "optional_egl": egl_section,
        },
        "verification": {
            "cpu_pixels_ok": cpu_ok,
            "scene_frames_ok": scene_ok,
            "determinism_ok": determinism_ok,
            "optional_egl_status": (egl_result or {}).get("status"),
            "required_cpu_path_ok": required_cpu_ok,
        },
        "blockers": sorted(blockers),
        "limitations": [
            "Optional headless EGL/GLES2 execution is skipped when verified local ARM prerequisites are missing.",
            "No GPU acceleration is inferred from CPU pixels, EGL initialization or shader draw evidence.",
            "No original BMW EntryNav HMI execution or BMW compatibility is inferred.",
            "All builds and generated preview files remain in temporary storage or explicit caller paths.",
        ],
        "inferences": {
            "gpu_acceleration": False,
            "bmw_compatibility": False,
            "original_hmi_executed": False,
        },
        "private_paths_excluded": True,
    }
    sanitized = sanitize_private_paths(summary, root)
    sanitized["blockers"] = sorted(set(sanitized["blockers"]))
    return sanitized


def render_json(summary: dict[str, Any]) -> str:
    """Render deterministic pretty JSON with sorted keys and trailing newline."""
    return json.dumps(summary, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _escape_md(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\\", "\\\\")
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = text.replace("|", "\\|")
    text = text.replace("`", "\\`")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\n", "&#10;")
    return text


def _md_table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    lines = [
        "| " + " | ".join(_escape_md(header) for header in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_escape_md(cell) for cell in row) + " |")
    return lines


def render_markdown(summary: dict[str, Any]) -> str:
    """Render deterministic Markdown with escaped table/list content."""
    lines: list[str] = [
        "# EntryNavLab offline graphics summary",
        "",
        f"- Schema: {_escape_md(summary.get('schema'))}",
        f"- GPU acceleration inferred: {'yes' if summary.get('inferences', {}).get('gpu_acceleration') else 'no'}",
        f"- BMW compatibility inferred: {'yes' if summary.get('inferences', {}).get('bmw_compatibility') else 'no'}",
        f"- Original HMI executed: {'yes' if summary.get('inferences', {}).get('original_hmi_executed') else 'no'}",
        f"- Private paths excluded: {'yes' if summary.get('private_paths_excluded') else 'no'}",
        "",
        "## Build flags",
        "",
    ]
    flags = summary.get("build_flags") or {}
    for key in sorted(flags):
        lines.append(f"### {_escape_md(key)}")
        lines.append("")
        values = flags[key] if isinstance(flags[key], list) else [flags[key]]
        if not values:
            lines.append("- (none)")
        for value in values:
            lines.append(f"- {_escape_md(value)}")
        lines.append("")

    lines.extend(["## Tool versions", ""])
    versions = summary.get("tool_versions") or {}
    lines.extend(
        _md_table(
            ["Tool", "Version"],
            [[key, versions[key]] for key in sorted(versions)],
        )
    )
    lines.append("")

    lines.extend(["## Dimensions", ""])
    dims = summary.get("dimensions") or {}
    dimension_rows = []
    for key in sorted(dims):
        value = dims[key] if isinstance(dims[key], dict) else {}
        dimension_rows.append(
            [
                key,
                value.get("width"),
                value.get("height"),
                value.get("stride", ""),
                value.get("frame_count", ""),
                value.get("origin", ""),
                value.get("pixel_format", ""),
            ]
        )
    lines.extend(
        _md_table(
            ["Target", "Width", "Height", "Stride", "Frames", "Origin", "Format"],
            dimension_rows,
        )
    )
    lines.append("")

    lines.extend(["## Verification results", ""])
    verification = summary.get("verification") or {}
    lines.extend(
        _md_table(
            ["Check", "Result"],
            [[key, verification[key]] for key in sorted(verification)],
        )
    )
    lines.append("")

    lines.extend(["## Hashes", ""])
    results = summary.get("results") or {}
    hash_rows: list[list[Any]] = []
    cpu = results.get("cpu_pixels") or {}
    if cpu:
        hash_rows.append(["cpu_probe artifact_sha256", cpu.get("artifact_sha256")])
        hash_rows.append(["cpu_probe frame_sha256", cpu.get("frame_sha256")])
        hash_rows.append(["cpu_probe expected_sha256", cpu.get("expected_sha256")])
    scene = results.get("diagnostic_scene") or {}
    if scene:
        hash_rows.append(["scene artifact_sha256", scene.get("artifact_sha256")])
        for frame in scene.get("frames") or []:
            hash_rows.append(
                [
                    f"scene frame {frame.get('frame_index')} frame_sha256",
                    frame.get("frame_sha256"),
                ]
            )
    egl = results.get("optional_egl") or {}
    if egl:
        build = egl.get("build") or {}
        if build.get("artifact_sha256"):
            hash_rows.append(["optional_egl artifact_sha256", build.get("artifact_sha256")])
        evidence = egl.get("evidence") or {}
        if evidence.get("checksum"):
            hash_rows.append(["optional_egl evidence checksum", evidence.get("checksum")])
    if hash_rows:
        lines.extend(_md_table(["Item", "SHA-256 / checksum"], hash_rows))
    else:
        lines.append("_No hashes recorded._")
    lines.append("")

    lines.extend(["## Blockers", ""])
    blockers = summary.get("blockers") or []
    if blockers:
        for blocker in blockers:
            lines.append(f"- {_escape_md(blocker)}")
    else:
        lines.append("_None._")
    lines.append("")

    lines.extend(["## Limitations", ""])
    limitations = summary.get("limitations") or []
    if limitations:
        for limitation in limitations:
            lines.append(f"- {_escape_md(limitation)}")
    else:
        lines.append("_None recorded._")
    lines.append("")
    return "\n".join(lines)


def generate_live_summary(
    *,
    sysroot: str | Path = ROOT / ".lab/guest/sysroot",
    project_root: str | Path = ROOT,
    temp_root: str | Path | None = None,
    egl_timeout_s: float = 20.0,
) -> dict[str, Any]:
    root = Path(project_root)
    with tempfile.TemporaryDirectory(
        prefix="entrynav-gfx-summary-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        base = Path(folder)
        cpu = run_cpu_experiment(
            width=PIXEL_LAYOUT["cpu_probe"]["width"],
            height=PIXEL_LAYOUT["cpu_probe"]["height"],
            project_root=root,
            work_directory=base / "cpu",
        )
        scene = run_scene_experiment(
            project_root=root,
            work_directory=base / "scene",
        )
        determinism = run_determinism_check(
            project_root=root,
            temp_root=base,
        )
        prereq = inspect_arm_graphics_prerequisites(sysroot)
        egl = run_optional_egl(
            sysroot,
            project_root=root,
            temp_root=base,
            run_timeout_s=egl_timeout_s,
        )
        return build_summary(
            cpu_result=cpu,
            scene_result=scene,
            determinism_result=determinism,
            prereq_report=prereq,
            egl_result=egl,
            project_root=root,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.gfx_summary",
        description="Produce deterministic JSON and Markdown graphics summaries.",
    )
    parser.add_argument("--sysroot", default=str(ROOT / ".lab/guest/sysroot"))
    parser.add_argument("--json-out")
    parser.add_argument("--markdown-out")
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args(argv)
    try:
        summary = generate_live_summary(
            sysroot=args.sysroot, egl_timeout_s=args.timeout
        )
    except Exception as exc:  # keep CLI failures structured and path-safe
        print(
            json.dumps(
                {
                    "schema": SUMMARY_SCHEMA,
                    "status": "failed",
                    "error": str(exc),
                },
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 1
    json_text = render_json(summary)
    markdown_text = render_markdown(summary)
    if args.json_out:
        Path(args.json_out).write_text(json_text, encoding="utf-8")
    if args.markdown_out:
        Path(args.markdown_out).write_text(markdown_text, encoding="utf-8")
    if not args.json_out and not args.markdown_out:
        sys.stdout.write(json_text)
    return 0 if summary["verification"]["required_cpu_path_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
