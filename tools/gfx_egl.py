"""Optional gated ARM EGL/GLES2 shader probe runner.

The optional run starts only when tools.gfx_prereq verifies every local ARM
prerequisite with no blockers/rejections.  Missing or rejected prerequisites
produce SKIPPED with explicit names and execute/build nothing.  Verified
prerequisites lead to a fresh temporary build and a bounded qemu-arm-static run
with no display, forced software-rendering hints and bounded output.  Build,
runtime and pixel/evidence errors fail; nothing is inferred from fixtures.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from tools.gfx_build import ROOT, tool_environment, tool_paths
from tools.gfx_prereq import (
    DEFAULT_DRI_DIRS,
    DEFAULT_INCLUDE_DIRS,
    DEFAULT_SEARCH_DIRS,
    GfxPrereqError,
    inspect_arm_graphics_prerequisites,
)
from tools.gfx_runner import capture_command
from tools.gfx_shader import (
    ShaderCompileOutcome,
    compile_shader_probe,
    parse_shader_error,
    parse_shader_evidence,
)

EGL_RUN_SCHEMA = "entrynav-gfx-egl-run/v1"
DEFAULT_RUN_TIMEOUT_S = 20.0
DEFAULT_BUILD_TIMEOUT_S = 30.0
DEFAULT_MAX_OUTPUT_BYTES = 64 * 1024
DEFAULT_MAX_STDERR_BYTES = 64 * 1024
SOFTWARE_RENDERING_ENV = {
    "LIBGL_ALWAYS_SOFTWARE": "1",
    "MESA_LOADER_DRIVER_OVERRIDE": "swrast",
}


def _prereq_summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": report.get("schema"),
        "status": report.get("status"),
        "available": bool(report.get("available", False)),
        "blockers": list(report.get("blockers", [])),
        "rejections": list(report.get("rejections", [])),
        "x11_required_for_surfaceless": bool(
            report.get("x11_required_for_surfaceless", False)
        ),
        "rendering_tested": bool(report.get("rendering_tested", False)),
    }


def _blocker_name(blocker: str) -> str:
    if not isinstance(blocker, str) or not blocker:
        return str(blocker)
    parts = blocker.split(":")
    if parts[0] in {"header", "link_name", "runtime_soname"} and len(parts) >= 2:
        return parts[1]
    if parts[0] == "transitives" and len(parts) >= 2:
        return f"transitives:{parts[1]}"
    if parts[0] in {"mesa_software_driver", "loader"}:
        return parts[0]
    return blocker


def prerequisite_names(report: dict[str, Any]) -> list[str]:
    """Return explicit missing/rejected prerequisite names for SKIPPED."""
    names: set[str] = set()
    for blocker in report.get("blockers", []):
        if isinstance(blocker, str):
            names.add(_blocker_name(blocker))
    for rejection in report.get("rejections", []):
        if isinstance(rejection, dict):
            category = rejection.get("category", "prerequisite")
            candidate = rejection.get("candidate", "unknown")
            reason = rejection.get("reason", "rejected")
            names.add(f"{category}:{candidate}:{reason}")
        else:
            names.add(str(rejection))
    if not names and not report.get("available", False):
        names.add("prerequisites")
    return sorted(names)


def _sanitize_text(text: str, replacements: tuple[str, ...] = ()) -> str:
    result = text
    for path in sorted((item for item in replacements if item), key=len, reverse=True):
        result = result.replace(path, "<temporary-path>")
    if len(result) > 4000:
        result = result[-4000:]
    return result


def classify_gate_outcome(
    prereq_report: dict[str, Any],
    *,
    build_result: ShaderCompileOutcome | dict[str, Any] | None = None,
    capture: dict[str, Any] | None = None,
    stdout: str = "",
    stderr: str = "",
    source: str = "fixture",
    probe_executed: bool = False,
    sanitize_paths: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Pure status classification used by real and fixture-tested paths."""
    if source not in {"real", "fixture"}:
        raise ValueError("source must be 'real' or 'fixture'")
    summary = _prereq_summary(prereq_report)
    base: dict[str, Any] = {
        "schema": EGL_RUN_SCHEMA,
        "execution": {
            "source": source,
            "probe_executed": bool(probe_executed),
            "real_execution": source == "real" and bool(probe_executed),
        },
        "prerequisites": summary,
        "missing_prerequisites": [],
        "build": None,
        "run": None,
        "evidence": None,
        "shader_error": None,
        "reason": None,
        "error_code": None,
    }
    if not prereq_report.get("available", False):
        rejected = prereq_report.get("status") == "rejected" or bool(
            prereq_report.get("rejections")
        )
        base.update(
            {
                "status": "skipped",
                "reason": (
                    "prerequisites rejected" if rejected else "missing prerequisites"
                ),
                "error_code": (
                    "prerequisites_rejected" if rejected else "missing_prerequisites"
                ),
                "missing_prerequisites": prerequisite_names(prereq_report),
            }
        )
        return base

    if isinstance(build_result, ShaderCompileOutcome):
        build_dict = build_result.to_dict()
    elif isinstance(build_result, dict):
        build_dict = build_result
    else:
        base.update(
            {
                "status": "failed",
                "reason": "build result missing",
                "error_code": "build_error",
            }
        )
        return base
    base["build"] = build_dict
    if build_dict.get("status") != "built":
        base.update(
            {
                "status": "failed",
                "reason": f"build {build_dict.get('status', 'failed')}",
                "error_code": "build_error",
            }
        )
        return base

    if not isinstance(capture, dict):
        base.update(
            {
                "status": "failed",
                "reason": "runtime capture missing",
                "error_code": "runtime_error",
            }
        )
        return base
    run_summary = {
        "returncode": capture.get("returncode"),
        "timed_out": bool(capture.get("timed_out", False)),
        "output_limit_exceeded": bool(capture.get("output_limit_exceeded", False)),
        "stderr_limit_exceeded": bool(capture.get("stderr_limit_exceeded", False)),
        "stdout_length": capture.get("stdout_length", len(stdout.encode("utf-8"))),
    }
    if not capture.get("timed_out", False):
        run_summary["stdout_excerpt"] = _sanitize_text(
            stdout[-2000:], sanitize_paths
        )
        run_summary["stderr_excerpt"] = _sanitize_text(
            stderr[-2000:], sanitize_paths
        )
    base["run"] = run_summary
    if capture.get("timed_out", False):
        base.update(
            {
                "status": "failed",
                "reason": "probe timeout",
                "error_code": "timeout",
            }
        )
        return base
    if capture.get("output_limit_exceeded", False) or capture.get(
        "stderr_limit_exceeded", False
    ):
        base.update(
            {
                "status": "failed",
                "reason": "probe output cap exceeded",
                "error_code": "output_limit",
            }
        )
        return base
    shader_error = parse_shader_error(stderr) or parse_shader_error(stdout)
    if shader_error is not None:
        base["shader_error"] = shader_error
    returncode = capture.get("returncode")
    if returncode != 0:
        if shader_error is not None and shader_error["error"] == "interior_sample_mismatch":
            base.update(
                {
                    "status": "failed",
                    "reason": "interior pixel sample mismatch",
                    "error_code": "pixel_error",
                }
            )
        else:
            base.update(
                {
                    "status": "failed",
                    "reason": f"probe exited {returncode}",
                    "error_code": "runtime_error",
                }
            )
        return base
    evidence = parse_shader_evidence(stdout)
    if evidence is None:
        base.update(
            {
                "status": "failed",
                "reason": "missing or invalid shader evidence",
                "error_code": "evidence_error",
            }
        )
        return base
    base["evidence"] = evidence
    base.update(
        {
            "status": "passed",
            "reason": "observable offscreen shader evidence",
            "error_code": None,
        }
    )
    return base


def run_optional_egl(
    sysroot: str | Path,
    *,
    project_root: str | Path = ROOT,
    search_dirs: list[str] | tuple[str, ...] | None = None,
    include_dirs: list[str] | tuple[str, ...] | None = None,
    dri_dirs: list[str] | tuple[str, ...] | None = None,
    temp_root: str | Path | None = None,
    build_timeout_s: float = DEFAULT_BUILD_TIMEOUT_S,
    run_timeout_s: float = DEFAULT_RUN_TIMEOUT_S,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    max_stderr_bytes: int = DEFAULT_MAX_STDERR_BYTES,
) -> dict[str, Any]:
    """Gate on verified local prerequisites, then build/run fresh probe."""
    for name, value in (
        ("build_timeout_s", build_timeout_s),
        ("run_timeout_s", run_timeout_s),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise ValueError(f"{name} must be a positive number")
    for name, value in (
        ("max_output_bytes", max_output_bytes),
        ("max_stderr_bytes", max_stderr_bytes),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    report = inspect_arm_graphics_prerequisites(
        sysroot,
        search_dirs=search_dirs,
        include_dirs=include_dirs,
        dri_dirs=dri_dirs,
    )
    if not report["available"]:
        return classify_gate_outcome(
            report, source="real", probe_executed=False
        )
    root = Path(project_root)
    sysroot_path = Path(sysroot)
    include_guest = tuple(include_dirs) if include_dirs is not None else DEFAULT_INCLUDE_DIRS
    search_guest = tuple(search_dirs) if search_dirs is not None else DEFAULT_SEARCH_DIRS
    host_includes = [sysroot_path / directory.lstrip("/") for directory in include_guest]
    host_libraries = [sysroot_path / directory.lstrip("/") for directory in search_guest]
    with tempfile.TemporaryDirectory(
        prefix="entrynav-gfx-egl-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        work = Path(folder)
        build = compile_shader_probe(
            work / "build",
            include_dirs=host_includes,
            library_dirs=host_libraries,
            project_root=root,
            timeout_s=build_timeout_s,
        )
        if build.status != "built":
            return classify_gate_outcome(
                report,
                build_result=build,
                source="real",
                probe_executed=False,
                sanitize_paths=(str(work), str(root), str(sysroot_path)),
            )
        tools = tool_paths(root)
        env = tool_environment(root)
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        env.update(SOFTWARE_RENDERING_ENV)
        capture = capture_command(
            [
                tools["qemu_arm"],
                "-L",
                str(sysroot_path),
                str(build.artifact_path),
            ],
            timeout_s=run_timeout_s,
            max_output_bytes=max_output_bytes,
            max_stderr_bytes=max_stderr_bytes,
            cwd=build.artifact_path.parent if build.artifact_path else work,
            env=env,
        )
        stdout = capture.stdout.decode("utf-8", "replace")
        capture_summary = {
            "returncode": capture.returncode,
            "timed_out": capture.timed_out,
            "output_limit_exceeded": capture.output_limit_exceeded,
            "stderr_limit_exceeded": capture.stderr_limit_exceeded,
            "stdout_length": capture.stdout_length,
        }
        return classify_gate_outcome(
            report,
            build_result=build,
            capture=capture_summary,
            stdout=stdout,
            stderr=capture.stderr,
            source="real",
            probe_executed=True,
            sanitize_paths=(str(work), str(root), str(sysroot_path)),
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.gfx_egl",
        description="Gated optional headless ARM EGL/GLES2 shader probe run.",
    )
    parser.add_argument("--sysroot", required=True)
    parser.add_argument("--search-dir", action="append", dest="search_dirs")
    parser.add_argument("--include-dir", action="append", dest="include_dirs")
    parser.add_argument("--dri-dir", action="append", dest="dri_dirs")
    parser.add_argument("--timeout", type=float, default=DEFAULT_RUN_TIMEOUT_S)
    args = parser.parse_args(argv)
    try:
        result = run_optional_egl(
            args.sysroot,
            search_dirs=args.search_dirs,
            include_dirs=args.include_dirs,
            dri_dirs=args.dri_dirs,
            run_timeout_s=args.timeout,
        )
    except (GfxPrereqError, ValueError, OSError) as exc:
        print(
            json.dumps(
                {
                    "schema": EGL_RUN_SCHEMA,
                    "status": "failed",
                    "reason": "runner input error",
                    "error_code": "runner_error",
                    "error": str(exc),
                },
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] in {"passed", "skipped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
