"""Determinism checks and layout pinning for the original CPU lab path."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from tools.gfx_build import ROOT
from tools.gfx_reference import cpu_pattern_rgba
from tools.gfx_runner import run_cpu_experiment
from tools.gfx_scene import SCENE_STRIDE, run_scene_experiment

DETERMINISM_SCHEMA = "entrynav-gfx-determinism/v1"
PIXEL_LAYOUT: dict[str, Any] = {
    "pixel_format": "RGBA8888",
    "channel_order": ["R", "G", "B", "A"],
    "bytes_per_pixel": 4,
    "origin": "top-left",
    "row_order": "top-to-bottom",
    "pixel_order": "left-to-right",
    "header_little_endian": True,
    "cpu_probe": {
        "width": 4,
        "height": 3,
        "stride": 16,
        "origin_x": 0,
        "origin_y": 0,
        "frame_index": 0,
    },
    "scene": {
        "width": 16,
        "height": 12,
        "stride": 64,
        "origin_x": 0,
        "origin_y": 0,
        "frame_indices": [0, 1, 2],
        "frame_count": 3,
    },
    "ppm": {
        "magic": "P6",
        "maxval": 255,
        "channels": ["R", "G", "B"],
        "alpha": "dropped",
    },
}

VOLATILE_KEYS = frozenset(
    {
        "elapsed_s",
        "timestamp_ms",
        "timestamps_ms",
        "timestamps",
        "stderr",
        "temp_root",
        "work_directory",
    }
)


def determinism_projection(
    value: Any,
    *,
    omitted_paths: tuple[str | Path, ...] = (),
) -> Any:
    """Return a stable JSON-compatible projection.

    Timing/timestamp metadata and temporary path strings are removed so two
    fresh builds/runs can be compared without nondeterministic noise.
    """
    path_strings = tuple(str(path) for path in omitted_paths if str(path))

    def clean(item: Any) -> Any:
        if isinstance(item, dict):
            result: dict[str, Any] = {}
            for key in sorted(item):
                if not isinstance(key, str):
                    continue
                normalized = key.lower().replace("_", "")
                if key in VOLATILE_KEYS or "timestamp" in normalized:
                    continue
                result[key] = clean(item[key])
            return result
        if isinstance(item, (list, tuple)):
            return [clean(entry) for entry in item]
        if isinstance(item, str):
            for path in sorted(path_strings, key=len, reverse=True):
                if path in item:
                    item = item.replace(path, "<temporary-path>")
            return item
        if isinstance(item, (bytes, bytearray, memoryview)):
            return hashlib.sha256(bytes(item)).hexdigest()
        return item

    return clean(value)


def _pinned_cpu_ok(result: dict[str, Any]) -> bool:
    expected = PIXEL_LAYOUT["cpu_probe"]
    layout = result.get("layout", {})
    dimensions = result.get("dimensions", {})
    return (
        result.get("schema") == "entrynav-gfx-cpu-run/v1"
        and layout.get("pixel_format") == PIXEL_LAYOUT["pixel_format"]
        and layout.get("origin") == PIXEL_LAYOUT["origin"]
        and layout.get("row_order") == PIXEL_LAYOUT["row_order"]
        and layout.get("stride") == expected["stride"]
        and layout.get("origin_x") == expected["origin_x"]
        and layout.get("origin_y") == expected["origin_y"]
        and layout.get("frame_index") == expected["frame_index"]
        and dimensions.get("width") == expected["width"]
        and dimensions.get("height") == expected["height"]
    )


def _pinned_scene_ok(result: dict[str, Any]) -> bool:
    expected = PIXEL_LAYOUT["scene"]
    verification = result.get("verification", {})
    frames = verification.get("frames", [])
    if (
        result.get("schema") != "entrynav-gfx-scene/v1"
        or result.get("status") != "passed"
        or verification.get("dimensions") != {
            "width": expected["width"],
            "height": expected["height"],
        }
        or verification.get("stride") != SCENE_STRIDE
        or len(frames) != expected["frame_count"]
    ):
        return False
    for index, frame in enumerate(frames):
        frame_info = frame.get("frame", {})
        if (
            frame_info.get("frame_index") != expected["frame_indices"][index]
            or frame_info.get("origin_x") != expected["origin_x"]
            or frame_info.get("origin_y") != expected["origin_y"]
            or frame_info.get("stride") != expected["stride"]
        ):
            return False
    return True


def run_determinism_check(
    *,
    project_root: str | Path = ROOT,
    temp_root: str | Path | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Build and run CPU + scene probes twice in fresh trees and compare."""
    root = Path(project_root)
    with tempfile.TemporaryDirectory(
        prefix="entrynav-gfx-determinism-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        base = Path(folder)
        cpu_a = run_cpu_experiment(
            width=PIXEL_LAYOUT["cpu_probe"]["width"],
            height=PIXEL_LAYOUT["cpu_probe"]["height"],
            project_root=root,
            work_directory=base / "cpu-a",
            timeout_s=timeout_s,
        )
        cpu_b = run_cpu_experiment(
            width=PIXEL_LAYOUT["cpu_probe"]["width"],
            height=PIXEL_LAYOUT["cpu_probe"]["height"],
            project_root=root,
            work_directory=base / "cpu-b",
            timeout_s=timeout_s,
        )
        scene_a = run_scene_experiment(
            project_root=root,
            work_directory=base / "scene-a",
            timeout_s=timeout_s,
        )
        scene_b = run_scene_experiment(
            project_root=root,
            work_directory=base / "scene-b",
            timeout_s=timeout_s,
        )
        cpu_a_projection = determinism_projection(cpu_a, omitted_paths=(base,))
        cpu_b_projection = determinism_projection(cpu_b, omitted_paths=(base,))
        scene_a_projection = determinism_projection(scene_a, omitted_paths=(base,))
        scene_b_projection = determinism_projection(scene_b, omitted_paths=(base,))
        cpu_hashes = {
            "artifact_runs": [
                cpu_a["probe"]["artifact_sha256"],
                cpu_b["probe"]["artifact_sha256"],
            ],
            "frame_runs": [cpu_a["frame_sha256"], cpu_b["frame_sha256"]],
            "expected": cpu_a["expected_sha256"],
            "reference": hashlib.sha256(
                cpu_pattern_rgba(
                    PIXEL_LAYOUT["cpu_probe"]["width"],
                    PIXEL_LAYOUT["cpu_probe"]["height"],
                )
            ).hexdigest(),
        }
        scene_hashes = {
            "artifact_runs": [
                scene_a["probe"]["artifact_sha256"],
                scene_b["probe"]["artifact_sha256"],
            ],
            "frame_runs": [
                [frame["frame_sha256"] for frame in scene_a["verification"]["frames"]],
                [frame["frame_sha256"] for frame in scene_b["verification"]["frames"]],
            ],
        }
        secret_path = str(base)
        serialized_raw = json.dumps(
            {"cpu": [cpu_a, cpu_b], "scene": [scene_a, scene_b]}, sort_keys=True
        )
        temporary_paths_excluded = (
            secret_path not in serialized_raw
            and "elapsed_s" not in json.dumps(cpu_a_projection, sort_keys=True)
            and "timestamp_ms" not in json.dumps(scene_a_projection, sort_keys=True)
        )
        checks = {
            "cpu_runs_passed": cpu_a["status"] == "passed" and cpu_b["status"] == "passed",
            "scene_runs_passed": scene_a["status"] == "passed"
            and scene_b["status"] == "passed",
            "cpu_artifact_hashes_equal": cpu_hashes["artifact_runs"][0]
            == cpu_hashes["artifact_runs"][1],
            "cpu_frame_hashes_equal": cpu_hashes["frame_runs"][0]
            == cpu_hashes["frame_runs"][1]
            == cpu_hashes["expected"]
            == cpu_hashes["reference"],
            "scene_artifact_hashes_equal": scene_hashes["artifact_runs"][0]
            == scene_hashes["artifact_runs"][1],
            "scene_frame_hashes_equal": scene_hashes["frame_runs"][0]
            == scene_hashes["frame_runs"][1],
            "cpu_projections_equal": cpu_a_projection == cpu_b_projection,
            "scene_projections_equal": scene_a_projection == scene_b_projection,
            "pinned_cpu_layout_ok": _pinned_cpu_ok(cpu_a)
            and _pinned_cpu_ok(cpu_b),
            "pinned_scene_layout_ok": _pinned_scene_ok(scene_a)
            and _pinned_scene_ok(scene_b),
            "temporary_paths_and_volatile_fields_excluded": temporary_paths_excluded,
        }
        status = "passed" if all(checks.values()) else "failed"
        return {
            "schema": DETERMINISM_SCHEMA,
            "status": status,
            "checks": checks,
            "pixel_layout": PIXEL_LAYOUT,
            "hashes": {"cpu": cpu_hashes, "scene": scene_hashes},
            "comparisons": {
                "cpu_projection_equal": cpu_a_projection == cpu_b_projection,
                "scene_projection_equal": scene_a_projection == scene_b_projection,
                "temporary_paths_excluded": temporary_paths_excluded,
            },
            "cpu_projection": cpu_a_projection,
            "scene_projection": scene_a_projection,
            "fresh_runs": 2,
        }
