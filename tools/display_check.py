"""Bounded headless display verification pipeline and deterministic evidence.

Default mode never opens a display or runs GUI smoke.  Deterministic JSON and
Markdown evidence contains hashes/stage results without timing data; monotonic
counts/elapsed/throughput live in a separate metrics report.  Any required
stage skip or failure rejects overall success.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from typing import Any

from tools.display_arm import build_display_probe, run_built_display_probe, run_display_validation, run_video_validation, validate_display_stdout
from tools.display_composite import composite_scene, composite_summary, make_solid_surface
from tools.display_env import inspect_display_environment
from tools.display_metrics import DisplayMetrics, build_metrics_report
from tools.display_player import BoundedFrameQueue
from tools.display_reference import expected_display_frame
from tools.display_scene import Rect, SceneModel
from tools.display_stream import DisplayStreamReader
from tools.display_video import (
    VIDEO_FRAME_COUNT,
    decode_clip_frames,
    generate_ffv1_clip,
    probe_clip,
    synthetic_video_frames,
    verify_decoded_against_reference,
)
from tools.display_viewer import DisplayViewerController, FrameImageAdapter

EVIDENCE_SCHEMA = "entrynav-display-evidence/v1"
EVIDENCE_MD_SCHEMA = "entrynav-display-evidence-markdown/v1"
EXPECTED_MESA_LINE = (
    "SHADER offscreen=egl_gles2 width=16 height=16 samples=5 "
    "checksum=288f79c5 pattern=asymmetric_quadrants_v1"
)
ROOT = Path(__file__).resolve().parents[1]
REQUIRED_STAGE_ORDER = (
    "environment",
    "check_mesa_baseline",
    "arm_display_probe",
    "ffv1_clip",
    "host_decode",
    "arm_video_texture_probe",
    "composition_overlay",
    "headless_viewer_adapter",
)
PRIVATE_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/(?:home|Users|root)/[^\s\"'`<>|]+")
TEMP_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/tmp/[^\s\"'`<>|]+")


class FakeText:
    def __init__(self) -> None:
        self.text = ""

    def set_text(self, text: str) -> None:
        self.text = text


class FakeImageArea:
    def __init__(self) -> None:
        self.images: list[Any] = []

    def set_image(self, image: Any) -> None:
        self.images.append(image)


def _fake_photo_factory(**kwargs: Any) -> dict[str, Any]:
    return {"format": kwargs.get("format"), "data_len": len(kwargs.get("data", ""))}


def _sanitize(text: str, root: Path) -> str:
    result = text.replace(str(root), "<project-root>")
    result = PRIVATE_PATH_RE.sub("<private-path>", result)
    result = TEMP_PATH_RE.sub("<temporary-path>", result)
    if len(result) > 2000:
        result = result[-2000:]
    return result


def stage(name: str, required: bool, status: str, *, error_code: str | None = None, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "required": bool(required),
        "status": status,
        "error_code": error_code,
        "details": details or {},
    }


def evaluate_stages(stages: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute overall status; reject false success on required skips."""
    required = [s for s in stages if s.get("required")]
    optional = [s for s in stages if not s.get("required")]
    required_skips = sorted(
        s["name"] for s in required if s.get("status") == "skipped"
    )
    required_failures = sorted(
        s["name"] for s in required if s.get("status") == "failed"
    )
    required_not_run = sorted(
        s["name"] for s in required if s.get("status") not in {"passed", "skipped", "failed"}
    )
    required_passed = sum(1 for s in required if s.get("status") == "passed")
    overall_ok = not (required_skips or required_failures or required_not_run)
    optional_skips = sorted(
        s["name"] for s in optional if s.get("status") == "skipped"
    )
    optional_failures = sorted(
        s["name"] for s in optional if s.get("status") == "failed"
    )
    return {
        "overall_status": "passed" if overall_ok else "failed",
        "ok": overall_ok,
        "required_total": len(required),
        "required_passed": required_passed,
        "required_skips": required_skips,
        "required_failures": required_failures,
        "required_not_run": required_not_run,
        "optional_skipped": optional_skips,
        "optional_failures": optional_failures,
        "required_stage_skip_rejected": bool(required_skips),
        "required_stage_failure_rejected": bool(required_failures or required_not_run),
        "error_code": (
            None
            if overall_ok
            else "required_stage_skipped"
            if required_skips
            else "required_stage_failed"
        ),
    }


def render_evidence_json(evidence: dict[str, Any]) -> str:
    return json.dumps(evidence, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _escape_md(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\\", "\\\\").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = text.replace("|", "\\|").replace("`", "\\`")
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "&#10;")
    return text


def render_evidence_markdown(evidence: dict[str, Any]) -> str:
    summary = evidence["summary"]
    lines = [
        "# EntryNavLab display verification evidence",
        "",
        f"- Schema: {_escape_md(evidence['schema'])}",
        f"- Overall status: {_escape_md(summary['overall_status'])}",
        f"- Required passed: {summary['required_passed']}/{summary['required_total']}",
        f"- Timing data separate: {'yes' if evidence['timing_data_separate'] else 'no'}",
        f"- Hardware extrapolation: {'yes' if evidence['hardware_extrapolation'] else 'no'}",
        f"- Source policy: {_escape_md(evidence['source_permissions'])}",
        "",
        "## Stages",
        "",
        "| Stage | Required | Status | Error code | Key details |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in evidence["stages"]:
        details = item["details"]
        compact = ", ".join(f"{key}={details[key]}" for key in sorted(details) if key in {
            "frame_count", "stdout_length", "verification_ok", "artifact_sha256",
            "container_sha256", "file_bytes", "lossless_ok", "final_frame_match",
            "pixel_sha256", "texture_filter", "reason",
        })
        lines.append(
            "| "
            + " | ".join(
                _escape_md(value)
                for value in (
                    item["name"],
                    "yes" if item["required"] else "no",
                    item["status"],
                    item["error_code"] or "",
                    compact,
                )
            )
            + " |"
        )
    lines.extend(["", "## Blockers", ""])
    blockers = evidence.get("blockers") or []
    if blockers:
        lines.extend(f"- {_escape_md(blocker)}" for blocker in blockers)
    else:
        lines.append("_None._")
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {_escape_md(item)}" for item in evidence["limitations"])
    lines.append("")
    return "\n".join(lines)


def _compact_display_verification(result: dict[str, Any]) -> dict[str, Any]:
    verification = result.get("verification") or {}
    frames = []
    for frame in verification.get("frames", []):
        frames.append(
            {
                "sequence": frame.get("sequence"),
                "pts_fraction": frame.get("pts_fraction"),
                "frame_sha256": frame.get("frame_sha256"),
                "expected_sha256": frame.get("expected_sha256"),
                "ok": frame.get("ok"),
                "mismatch_count": frame.get("mismatch_count"),
                "corners_ok": frame.get("corners_ok"),
                "old_marker_restored": frame.get("old_marker_restored"),
            }
        )
    return {
        "frame_count": verification.get("actual_frame_count"),
        "expected_frame_count": verification.get("expected_frame_count"),
        "stdout_length": (result.get("run") or {}).get("stdout_length"),
        "expected_stdout_length": (result.get("run") or {}).get("expected_stdout_length"),
        "verification_ok": verification.get("ok"),
        "frames": frames,
    }


def _compact_clip(public: dict[str, Any], probe: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "passed" if probe.get("status") == "passed" else "failed",
        "filename": public.get("filename"),
        "width": public.get("width"),
        "height": public.get("height"),
        "fps": public.get("fps"),
        "frame_count": public.get("frame_count"),
        "file_bytes": public.get("file_bytes"),
        "container_sha256": public.get("container_sha256"),
        "codec": probe.get("codec"),
        "pix_fmt": probe.get("pix_fmt"),
        "format_name": probe.get("format_name"),
        "probe_timestamps": [
            {
                "index": item.get("index"),
                "pts_fraction": item.get("pts_fraction"),
                "expected_fraction": item.get("expected_fraction"),
            }
            for item in (probe.get("timestamps") or [])
        ],
        "probe_errors": list(probe.get("errors") or []),
    }


def _compact_video_verification(result: dict[str, Any]) -> dict[str, Any]:
    verification = result.get("verification") or {}
    frames = []
    for frame in verification.get("frames", []):
        frames.append(
            {
                "sequence": frame.get("sequence"),
                "pts_rational": frame.get("pts_rational"),
                "frame_sha256": frame.get("frame_sha256"),
                "expected_sha256": frame.get("expected_sha256"),
                "exact_match": frame.get("exact_match"),
                "channel_order_ok": frame.get("channel_order_ok"),
                "orientation_ok": frame.get("orientation_ok"),
                "samples_ok": frame.get("samples_ok"),
                "ok": frame.get("ok"),
            }
        )
    return {
        "frame_count": verification.get("frame_count"),
        "expected_frame_count": verification.get("expected_frame_count"),
        "stdout_length": (result.get("run") or {}).get("stdout_length"),
        "expected_stdout_length": (result.get("run") or {}).get("expected_stdout_length"),
        "verification_ok": verification.get("ok"),
        "final_frame_match": verification.get("final_frame_match"),
        "texture_filter": verification.get("texture_filter"),
        "frames": frames,
    }


def _run_composition(base_frame: bytes) -> dict[str, Any]:
    scene = SceneModel()
    base_surface = scene.create_surface(800, 480, base_frame)
    base_layer = scene.create_layer(
        base_surface, Rect(0, 0, 800, 480), Rect(0, 0, 800, 480), z_order=0
    )
    overlay_surface = make_solid_surface(scene, 100, 80, (255, 200, 0, 128))
    hidden_surface = make_solid_surface(scene, 80, 60, (240, 240, 240, 255))
    overlay_layer = scene.create_layer(
        overlay_surface,
        Rect(10, 5, 60, 40),
        Rect(-20, 400, 140, 100),
        z_order=10,
        alpha=255,
    )
    hidden_layer = scene.create_layer(
        hidden_surface,
        Rect(0, 0, 80, 60),
        Rect(300, 200, 80, 60),
        z_order=20,
        visible=False,
    )
    composed = composite_scene(scene)
    again = composite_scene(scene)
    hidden_pixel_before = composed[(220 * 800 + 320) * 4 : (220 * 800 + 320) * 4 + 4]
    scene.set_layer_visibility(hidden_layer, True)
    shown = composite_scene(scene)
    top_left = list(composed[0:4])
    changed = sum(
        1
        for offset in range(0, len(composed), 4)
        if composed[offset : offset + 4] != base_frame[offset : offset + 4]
    )
    summary = composite_summary(scene)
    checks = {
        "deterministic_repeat": composed == again,
        "arm_top_left_preserved": top_left == [255, 0, 0, 255],
        "hidden_layer_ignored": hidden_pixel_before == base_frame[(220 * 800 + 320) * 4 : (220 * 800 + 320) * 4 + 4],
        "shown_layer_changes_image": shown != composed,
        "overlay_changes_in_bounds_pixels": changed > 0,
    }
    return {
        "schema": summary["schema"],
        "width": summary["width"],
        "height": summary["height"],
        "pixel_count": summary["pixel_count"],
        "pixel_sha256": summary["pixel_sha256"],
        "base_arm_frame_sha256": hashlib.sha256(base_frame).hexdigest(),
        "visible_layer_handles": summary["visible_layer_handles"],
        "hidden_layer_handles": summary["hidden_layer_handles"],
        "host_side_operations": summary["host_side_operations"],
        "arm_role": summary["arm_role"],
        "changed_pixels_vs_arm_base": changed,
        "checks": checks,
        "ok": all(checks.values()),
    }


def _check_mesa_stage(project_root: Path, timeout_s: float) -> dict[str, Any]:
    script = project_root / "scripts/check-mesa.sh"
    if not script.is_file():
        return stage("check_mesa_baseline", True, "failed", error_code="missing_check_mesa", details={"script": "scripts/check-mesa.sh"})
    try:
        result = subprocess.run(
            ["bash", str(script)],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=min(timeout_s, 90.0),
        )
    except subprocess.TimeoutExpired:
        return stage("check_mesa_baseline", True, "failed", error_code="timeout", details={})
    except OSError:
        return stage("check_mesa_baseline", True, "failed", error_code="exec_error", details={})
    output_lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    ok = result.returncode == 0 and EXPECTED_MESA_LINE in output_lines
    details = {
        "evidence_line": EXPECTED_MESA_LINE,
        "checksum": "288f79c5",
        "returncode": result.returncode,
    }
    if not ok:
        details["stderr_excerpt"] = _sanitize(result.stderr, project_root)
    return stage("check_mesa_baseline", True, "passed" if ok else "failed", error_code=None if ok else "check_mesa_failed", details=details)


def run_headless_pipeline(
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    guest_sysroot: str | Path | None = None,
    temp_root: str | Path | None = None,
    timeout_s: float = 120.0,
    gui_smoke: bool = False,
    gui_smoke_seconds: float = 5.0,
) -> dict[str, Any]:
    """Run bounded headless stages and return evidence + separate metrics."""
    root = Path(project_root).resolve()
    metrics = DisplayMetrics(display_available=False)
    stages: list[dict[str, Any]] = []
    blockers: set[str] = set()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(
        prefix="entrynav-display-check-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        base = Path(folder)
        env = inspect_display_environment(
            root, mesa_root=mesa_root, guest_sysroot=guest_sysroot
        )
        env_details = {
            "schema": env["schema"],
            "ready_for_headless": env["ready_for_headless"],
            "ready_for_gui": env["ready_for_gui"],
            "roots": env["roots"],
            "mesa_missing": env["mesa_tree"]["missing"],
            "guest_missing": env["guest_sysroot"]["missing"],
            "tools": {
                name: {
                    "status": item["status"],
                    "version": item.get("version"),
                }
                for name, item in sorted(env["tools"].items())
            },
            "system_python_tk": {
                "status": env["system_python_tk"]["status"],
                "tk_version": env["system_python_tk"].get("tk_version"),
            },
            "missing_prerequisites": env["missing_prerequisites"],
            "failed_tools": env["failed_tools"],
        }
        if not env["ready_for_headless"]:
            blockers.update(env["missing_prerequisites"])
            blockers.update(env["failed_tools"])
            env_status = "failed" if env["failed_tools"] else "skipped"
            env_error = "environment_failed" if env["failed_tools"] else "missing_prerequisites"
            stages.append(stage("environment", True, env_status, error_code=env_error, details=env_details))
            for name in REQUIRED_STAGE_ORDER[1:]:
                stages.append(
                    stage(
                        name,
                        True,
                        "skipped",
                        error_code="prerequisite_missing",
                        details={"depends_on": "environment"},
                    )
                )
            gui_requested = bool(gui_smoke)
            stages.append(
                stage(
                    "gui_smoke",
                    gui_requested,
                    "skipped",
                    error_code="prerequisite_missing" if gui_requested else None,
                    details={"depends_on": "environment", "requested": gui_requested},
                )
            )
        else:
            stages.append(stage("environment", True, "passed", details=env_details))
            stages.append(_check_mesa_stage(root, timeout_s))

            display_result: dict[str, Any] | None = None
            display_records = ()
            try:
                display_result = run_display_validation(
                    base / "arm-display",
                    project_root=root,
                    mesa_root=mesa_root,
                    timeout_s=timeout_s,
                    include_records=True,
                )
                if display_result["status"] == "passed":
                    display_records = tuple(display_result.get("records", ()))
                    details = _compact_display_verification(display_result)
                    details["artifact_sha256"] = display_result.get("probe_artifact_sha256")
                    stages.append(stage("arm_display_probe", True, "passed", details=details))
                else:
                    blockers.add(f"arm_display_probe:{display_result.get('error_code')}")
                    stages.append(
                        stage(
                            "arm_display_probe",
                            True,
                            "failed",
                            error_code=display_result.get("error_code") or "failed",
                            details={
                                "build_status": display_result.get("build", {}).get("status"),
                                "probe_executed": display_result.get("probe_executed"),
                            },
                        )
                    )
            except Exception as exc:
                blockers.add(f"arm_display_probe:{type(exc).__name__}")
                stages.append(
                    stage(
                        "arm_display_probe",
                        True,
                        "failed",
                        error_code="exception",
                        details={"exception": _sanitize(str(exc), root)},
                    )
                )

            viewer_details: dict[str, Any] | None = None
            if display_result is not None and display_result["status"] == "passed":
                try:
                    queue = BoundedFrameQueue(maxsize=3)
                    adapter = FrameImageAdapter(_fake_photo_factory)
                    controller = DisplayViewerController(
                        queue,
                        adapter,
                        image_area=FakeImageArea(),
                        status_label=FakeText(),
                        mode_label=FakeText(),
                        source_label=FakeText(),
                        mode="probe",
                        metrics=metrics,
                    )
                    png_hashes = []
                    for record in display_records:
                        metrics.record_produced(1)
                        metrics.record_decoded(1)
                        queue.put(record)
                        metrics.record_submitted(1)
                        metrics.update_queue_peak(queue.qsize())
                        if not controller.poll(timeout=0.0):
                            raise RuntimeError("controller failed to display headless record")
                        png_hashes.append(adapter.last_png_sha256)
                    viewer_details = {
                        "rendered_count": controller.rendered_count,
                        "displayed_count": controller.displayed_count,
                        "displayed_measurement": None,
                        "png_frame_sha256": png_hashes,
                        "source_label_synthetic": "synthetic" in controller.source_label.text,
                    }
                    stages.append(
                        stage("headless_viewer_adapter", True, "passed", details=viewer_details)
                    )
                except Exception as exc:
                    stages.append(
                        stage(
                            "headless_viewer_adapter",
                            True,
                            "failed",
                            error_code="adapter_error",
                            details={"exception": _sanitize(str(exc), root)},
                        )
                    )
            else:
                stages.append(
                    stage(
                        "headless_viewer_adapter",
                        True,
                        "skipped",
                        error_code="dependency_failed",
                        details={"depends_on": "arm_display_probe"},
                    )
                )

            clip = None
            clip_probe = None
            try:
                clip = generate_ffv1_clip(base / "clip", filename="synthetic_clip.mkv")
                clip_probe = probe_clip(clip.path)
                ok = clip_probe.get("status") == "passed"
                details = _compact_clip(clip.to_public_dict(), clip_probe)
                stages.append(
                    stage(
                        "ffv1_clip",
                        True,
                        "passed" if ok else "failed",
                        error_code=None if ok else "ffprobe_validation_failed",
                        details=details,
                    )
                )
                if not ok:
                    blockers.add("ffv1_clip:ffprobe_validation_failed")
            except Exception as exc:
                blockers.add(f"ffv1_clip:{getattr(exc, 'code', type(exc).__name__)}")
                stages.append(
                    stage(
                        "ffv1_clip",
                        True,
                        "failed",
                        error_code=getattr(exc, "code", "exception"),
                        details={"error": _sanitize(str(exc), root)},
                    )
                )

            decoded = None
            if clip is not None and clip_probe is not None and clip_probe.get("status") == "passed":
                try:
                    decoded = decode_clip_frames(clip.path)
                    lossless = verify_decoded_against_reference(
                        decoded, synthetic_video_frames()
                    )
                    metrics.record_decoded(decoded.frame_count)
                    ok = bool(
                        decoded.frame_count == VIDEO_FRAME_COUNT
                        and lossless["ok"]
                        and not decoded.stderr_truncated
                    )
                    details = decoded.to_public_dict()
                    details["lossless_ok"] = lossless["ok"]
                    details["lossless_frames"] = [
                        {
                            "index": frame["index"],
                            "frame_sha256": frame["frame_sha256"],
                            "exact_match": frame["exact_match"],
                        }
                        for frame in lossless["frames"]
                    ]
                    stages.append(
                        stage(
                            "host_decode",
                            True,
                            "passed" if ok else "failed",
                            error_code=None if ok else "lossless_verification_failed",
                            details=details,
                        )
                    )
                    if not ok:
                        blockers.add("host_decode:lossless_verification_failed")
                except Exception as exc:
                    blockers.add(f"host_decode:{getattr(exc, 'code', type(exc).__name__)}")
                    stages.append(
                        stage(
                            "host_decode",
                            True,
                            "failed",
                            error_code=getattr(exc, "code", "exception"),
                            details={"error": _sanitize(str(exc), root)},
                        )
                    )
            else:
                stages.append(
                    stage(
                        "host_decode",
                        True,
                        "skipped",
                        error_code="dependency_failed",
                        details={"depends_on": "ffv1_clip"},
                    )
                )

            if decoded is not None:
                try:
                    video_result = run_video_validation(
                        base / "arm-video",
                        input_frames=decoded.frames,
                        project_root=root,
                        mesa_root=mesa_root,
                        timeout_s=timeout_s,
                    )
                    if video_result["status"] == "passed":
                        details = _compact_video_verification(video_result)
                        details["artifact_sha256"] = video_result.get("probe_artifact_sha256")
                        metrics.record_submitted(VIDEO_FRAME_COUNT)
                        metrics.record_produced(VIDEO_FRAME_COUNT)
                        metrics.record_decoded(VIDEO_FRAME_COUNT)
                        stages.append(
                            stage("arm_video_texture_probe", True, "passed", details=details)
                        )
                    else:
                        blockers.add(
                            f"arm_video_texture_probe:{video_result.get('error_code')}"
                        )
                        stages.append(
                            stage(
                                "arm_video_texture_probe",
                                True,
                                "failed",
                                error_code=video_result.get("error_code") or "failed",
                                details={
                                    "build_status": video_result.get("build", {}).get("status"),
                                    "probe_executed": video_result.get("probe_executed"),
                                },
                            )
                        )
                except Exception as exc:
                    blockers.add(
                        f"arm_video_texture_probe:{getattr(exc, 'code', type(exc).__name__)}"
                    )
                    stages.append(
                        stage(
                            "arm_video_texture_probe",
                            True,
                            "failed",
                            error_code=getattr(exc, "code", "exception"),
                            details={"error": _sanitize(str(exc), root)},
                        )
                    )
            else:
                stages.append(
                    stage(
                        "arm_video_texture_probe",
                        True,
                        "skipped",
                        error_code="dependency_failed",
                        details={"depends_on": "host_decode"},
                    )
                )

            if display_result is not None and display_result["status"] == "passed" and display_records:
                try:
                    composition = _run_composition(display_records[0].pixels)
                    metrics.record_submitted(1)
                    metrics.record_rendered(1)
                    stages.append(
                        stage(
                            "composition_overlay",
                            True,
                            "passed" if composition["ok"] else "failed",
                            error_code=None if composition["ok"] else "composition_check_failed",
                            details=composition,
                        )
                    )
                    if not composition["ok"]:
                        blockers.add("composition_overlay:composition_check_failed")
                except Exception as exc:
                    blockers.add(f"composition_overlay:{type(exc).__name__}")
                    stages.append(
                        stage(
                            "composition_overlay",
                            True,
                            "failed",
                            error_code="composition_error",
                            details={"exception": _sanitize(str(exc), root)},
                        )
                    )
            else:
                stages.append(
                    stage(
                        "composition_overlay",
                        True,
                        "skipped",
                        error_code="dependency_failed",
                        details={"depends_on": "arm_display_probe"},
                    )
                )

            if gui_smoke:
                gui_timeout = max(gui_smoke_seconds + timeout_s + 10.0, 15.0)
                try:
                    gui_result = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "tools.display_viewer",
                            "--mode",
                            "probe",
                            "--smoke-seconds",
                            str(gui_smoke_seconds),
                            "--timeout",
                            str(timeout_s),
                        ],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        timeout=gui_timeout,
                    )
                    payload = None
                    for line in gui_result.stdout.splitlines():
                        line = line.strip()
                        if line.startswith("{"):
                            try:
                                payload = json.loads(line)
                            except json.JSONDecodeError:
                                pass
                    ok = bool(
                        gui_result.returncode == 0
                        and isinstance(payload, dict)
                        and payload.get("displayed", 0) > 0
                    )
                    stages.append(
                        stage(
                            "gui_smoke",
                            True,
                            "passed" if ok else "failed",
                            error_code=None if ok else "gui_smoke_failed",
                            details={
                                "returncode": gui_result.returncode,
                                "displayed": payload.get("displayed") if isinstance(payload, dict) else None,
                                "status": payload.get("status") if isinstance(payload, dict) else None,
                            },
                        )
                    )
                    if not ok:
                        blockers.add("gui_smoke:gui_smoke_failed")
                except Exception as exc:
                    blockers.add("gui_smoke:exception")
                    stages.append(
                        stage(
                            "gui_smoke",
                            True,
                            "failed",
                            error_code="gui_smoke_error",
                            details={"exception": _sanitize(str(exc), root)},
                        )
                    )
            else:
                stages.append(
                    stage(
                        "gui_smoke",
                        False,
                        "skipped",
                        details={
                            "reason": "opt-in --gui-smoke not requested",
                            "display_opened": False,
                        },
                    )
                )
        # Keep stable stage order independent of exception/execution paths.
        order = {name: index for index, name in enumerate((*REQUIRED_STAGE_ORDER, "gui_smoke"))}
        stages.sort(key=lambda item: order.get(item["name"], 999))
        evaluation = evaluate_stages(stages)
        if env["missing_prerequisites"]:
            blockers.update(env["missing_prerequisites"])
        if env["failed_tools"]:
            blockers.update(env["failed_tools"])
        limitations = [
            "Headless mode never opens a display or captures the desktop; GUI smoke is opt-in for Codex.",
            "Official original BMW EntryNav HMI, vehicle/device access and real LayerManager IPC are out of scope.",
            "ARM probes run under qemu-arm-static with Mesa softpipe; no GPU acceleration or hardware performance is inferred.",
            "Evidence is separated from timing; deterministic evidence contains no elapsed/throughput timing fields.",
            "Required stage skips/failures reject overall success; unavailable GUI timing measurements are null.",
        ]
        evidence = {
            "schema": EVIDENCE_SCHEMA,
            "evidence_markdown_schema": EVIDENCE_MD_SCHEMA,
            "stages": stages,
            "summary": evaluation,
            "blockers": sorted(blockers),
            "limitations": limitations,
            "source_permissions": (
                "Original synthetic visuals only; no original BMW software, real device, "
                "external input, network fetch/upload or media in Git."
            ),
            "timing_data_separate": True,
            "hardware_extrapolation": False,
            "deterministic": True,
            "no_gui_display_opened_by_headless": not gui_smoke,
        }
        metrics_report = build_metrics_report(
            metrics.snapshot(),
            None,
            source_fps=Fraction(30, 1),
        )
        metrics_report["headless"]["total_wall_elapsed_s"] = round(
            time.monotonic() - started, 6
        )
        return {
            "evidence": evidence,
            "metrics": metrics_report,
            "evidence_json": render_evidence_json(evidence),
            "evidence_markdown": render_evidence_markdown(evidence),
            "metrics_json": json.dumps(metrics_report, sort_keys=True, indent=2) + "\n",
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.display_check",
        description="Bounded headless display verification with deterministic evidence.",
    )
    parser.add_argument("--project-root", default=str(ROOT))
    parser.add_argument("--mesa-root")
    parser.add_argument("--guest-sysroot")
    parser.add_argument("--json-out")
    parser.add_argument("--md-out")
    parser.add_argument("--metrics-out")
    parser.add_argument("--gui-smoke", action="store_true")
    parser.add_argument("--gui-smoke-seconds", type=float, default=5.0)
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args(argv)
    try:
        result = run_headless_pipeline(
            project_root=args.project_root,
            mesa_root=args.mesa_root,
            guest_sysroot=args.guest_sysroot,
            timeout_s=args.timeout,
            gui_smoke=args.gui_smoke,
            gui_smoke_seconds=args.gui_smoke_seconds,
        )
    except Exception as exc:
        print(json.dumps({"status": "failed", "error_code": "pipeline_exception", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 1
    if args.json_out:
        Path(args.json_out).write_text(result["evidence_json"], encoding="utf-8")
    if args.md_out:
        Path(args.md_out).write_text(result["evidence_markdown"], encoding="utf-8")
    if args.metrics_out:
        Path(args.metrics_out).write_text(result["metrics_json"], encoding="utf-8")
    evidence = result["evidence"]
    summary = evidence["summary"]
    print(f"DISPLAY overall-status={summary['overall_status']}")
    print(f"DISPLAY required-passed={summary['required_passed']}/{summary['required_total']}")
    gui_stage = next(s for s in evidence["stages"] if s["name"] == "gui_smoke")
    print(f"DISPLAY optional-gui={gui_stage['status']}")
    if evidence["blockers"]:
        print("DISPLAY missing-prerequisites=" + ",".join(evidence["blockers"]))
    for item in evidence["stages"]:
        print(
            f"DISPLAY stage={item['name']} required={'yes' if item['required'] else 'no'} "
            f"status={item['status']} error={item['error_code'] or '-'}"
        )
    if not args.json_out and not args.md_out:
        sys.stdout.write(result["evidence_json"])
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
