"""Original synthetic diagnostic scene and independent Python reference.

The scene is deliberately small (16x12 RGBA8888) and deterministic.  Fixed
synthetic timestamps 0, 100 and 200 ms move a 2x2 marker across a static
background while clipped rectangles and ignored zero-area/offscreen shapes
exercise edge handling.
"""
from __future__ import annotations

import hashlib
import tempfile
import time
from pathlib import Path
from typing import Any

from tools.gfx_build import ROOT, build_scene_probe, tool_environment, tool_paths
from tools.gfx_frame import HEADER_SIZE, FrameLimits, GfxFrameError, decode_stream
from tools.gfx_runner import capture_command, compare_frame_to_reference

SCENE_SCHEMA = "entrynav-gfx-scene/v1"
SCENE_WIDTH = 16
SCENE_HEIGHT = 12
SCENE_STRIDE = SCENE_WIDTH * 4
SCENE_PAYLOAD = SCENE_STRIDE * SCENE_HEIGHT
SCENE_TIMESTAMPS_MS = (0, 100, 200)
BACKGROUND_RGBA = (24, 32, 48, 255)

# name, x, y, width, height, RGBA.  Zero-area and fully offscreen shapes are
# intentionally ignored by rendering.
SCENE_RECTS = (
    ("upper_left_clipped", -3, -2, 7, 5, (180, 80, 40, 255)),
    ("lower_right_clipped", 12, 9, 8, 6, (40, 140, 200, 255)),
    ("zero_width", 5, 5, 0, 4, (99, 99, 99, 255)),
    ("zero_height", 6, 6, 3, 0, (99, 99, 99, 255)),
    ("fully_offscreen", 20, 20, 4, 4, (77, 66, 55, 255)),
)
MARKER_SIZE = 2
MARKER_RGBA = (230, 60, 40, 255)
UNTOUCHED_BACKGROUND_COORDINATES = ((8, 0), (15, 3), (0, 11), (8, 6), (14, 8))


class SceneError(ValueError):
    """Raised for invalid scene inputs or verification failures."""


def clip_rectangle(
    x: int,
    y: int,
    width: int,
    height: int,
    screen_width: int = SCENE_WIDTH,
    screen_height: int = SCENE_HEIGHT,
) -> tuple[int, int, int, int] | None:
    """Intersect a rectangle with the framebuffer.

    Returns half-open ``(x0, y0, x1, y1)`` or ``None`` for zero-area, negative
    size or fully offscreen rectangles.
    """
    for name, value in (("x", x), ("y", y), ("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise SceneError(f"{name} must be an integer")
    if width <= 0 or height <= 0:
        return None
    x0 = max(x, 0)
    y0 = max(y, 0)
    x1 = min(x + width, screen_width)
    y1 = min(y + height, screen_height)
    if x0 >= x1 or y0 >= y1:
        return None
    return x0, y0, x1, y1


def draw_rectangle(
    framebuffer: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    rect_width: int,
    rect_height: int,
    rgba: tuple[int, int, int, int],
) -> int:
    """Draw one clipped rectangle; return number of pixels changed."""
    clipped = clip_rectangle(x, y, rect_width, rect_height, width, height)
    if clipped is None:
        return 0
    if len(rgba) != 4 or any(
        isinstance(channel, bool)
        or not isinstance(channel, int)
        or not 0 <= channel <= 255
        for channel in rgba
    ):
        raise SceneError("rgba must contain four uint8 channels")
    pixel = bytes(rgba)
    x0, y0, x1, y1 = clipped
    changed = 0
    for py in range(y0, y1):
        row = py * width * 4
        for px in range(x0, x1):
            offset = row + px * 4
            framebuffer[offset : offset + 4] = pixel
            changed += 1
    return changed


def marker_position_for_timestamp(timestamp_ms: int) -> tuple[int, int]:
    if isinstance(timestamp_ms, bool) or not isinstance(timestamp_ms, int):
        raise SceneError("timestamp_ms must be an integer")
    if timestamp_ms < 0:
        raise SceneError("timestamp_ms must be non-negative")
    step = timestamp_ms // 100
    return 2 + step * 4, 4


def render_scene(timestamp_ms: int) -> bytes:
    """Render the diagnostic scene at a fixed synthetic timestamp."""
    framebuffer = bytearray(SCENE_PAYLOAD)
    background = bytes(BACKGROUND_RGBA)
    for offset in range(0, SCENE_PAYLOAD, 4):
        framebuffer[offset : offset + 4] = background
    for _name, x, y, width, height, rgba in SCENE_RECTS:
        draw_rectangle(framebuffer, SCENE_WIDTH, SCENE_HEIGHT, x, y, width, height, rgba)
    marker_x, marker_y = marker_position_for_timestamp(timestamp_ms)
    draw_rectangle(
        framebuffer,
        SCENE_WIDTH,
        SCENE_HEIGHT,
        marker_x,
        marker_y,
        MARKER_SIZE,
        MARKER_SIZE,
        MARKER_RGBA,
    )
    return bytes(framebuffer)


def background_pixel(
    framebuffer: bytes, x: int, y: int, width: int = SCENE_WIDTH
) -> tuple[int, int, int, int]:
    offset = (y * width + x) * 4
    return tuple(framebuffer[offset : offset + 4])  # type: ignore[return-value]


def verify_scene_frames(
    frames: tuple[Any, ...] | list[Any],
    *,
    timestamps_ms: tuple[int, ...] = SCENE_TIMESTAMPS_MS,
) -> dict[str, Any]:
    """Verify decoded scene frames against the independent reference."""
    results: list[dict[str, Any]] = []
    all_ok = len(frames) == len(timestamps_ms)
    for index, timestamp_ms in enumerate(timestamps_ms):
        expected = render_scene(timestamp_ms)
        if index >= len(frames):
            all_ok = False
            results.append(
                {
                    "frame_index": index,
                    "timestamp_ms": timestamp_ms,
                    "marker_position": list(marker_position_for_timestamp(timestamp_ms)),
                    "ok": False,
                    "error_code": "missing_frame",
                    "verification": None,
                }
            )
            continue
        frame = frames[index]
        comparison = compare_frame_to_reference(
            frame,
            expected,
            SCENE_WIDTH,
            SCENE_HEIGHT,
            expected_frame_index=index,
            expected_origin=(0, 0),
            expected_stride=SCENE_STRIDE,
        )
        background_checks = []
        for x, y in UNTOUCHED_BACKGROUND_COORDINATES:
            actual = background_pixel(frame.pixels, x, y, frame.width)
            expected_color = background_pixel(expected, x, y)
            background_checks.append(
                {
                    "x": x,
                    "y": y,
                    "actual": list(actual),
                    "expected": list(expected_color),
                    "matches_background": actual == expected_color == BACKGROUND_RGBA,
                }
            )
        background_ok = all(check["matches_background"] for check in background_checks)
        frame_ok = comparison["ok"] and background_ok
        all_ok = all_ok and frame_ok
        marker = marker_position_for_timestamp(timestamp_ms)
        results.append(
            {
                "frame_index": index,
                "timestamp_ms": timestamp_ms,
                "marker_position": [marker[0], marker[1]],
                "marker_pixel": list(
                    background_pixel(frame.pixels, marker[0], marker[1], frame.width)
                )
                if frame.width == SCENE_WIDTH and frame.height == SCENE_HEIGHT
                else None,
                "expected_sha256": hashlib.sha256(expected).hexdigest(),
                "frame_sha256": frame.frame_sha256,
                "frame": frame.to_dict(),
                "verification": comparison,
                "background_checks": background_checks,
                "untouched_background_ok": background_ok,
                "ok": frame_ok,
                "error_code": None if frame_ok else "scene_mismatch",
            }
        )
    if len(frames) > len(timestamps_ms):
        all_ok = False
    return {
        "ok": all_ok,
        "status": "passed" if all_ok else "failed",
        "expected_frame_count": len(timestamps_ms),
        "actual_frame_count": len(frames),
        "dimensions": {"width": SCENE_WIDTH, "height": SCENE_HEIGHT},
        "stride": SCENE_STRIDE,
        "frames": results,
    }


def _sanitize(text: str, paths: tuple[Path, ...]) -> str:
    result = text
    for path in sorted((str(item) for item in paths), key=len, reverse=True):
        result = result.replace(path, "<temporary-path>")
    return result


def run_scene_experiment(
    *,
    project_root: str | Path = ROOT,
    work_directory: str | Path | None = None,
    temp_root: str | Path | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Build a fresh scene probe, run qemu-arm-static and verify 3 frames."""
    root = Path(project_root)
    temporary: tempfile.TemporaryDirectory[str] | None = None
    if work_directory is None:
        temporary = tempfile.TemporaryDirectory(
            prefix="entrynav-gfx-scene-",
            dir=str(temp_root) if temp_root is not None else None,
        )
        work = Path(temporary.name)
    else:
        work = Path(work_directory)
        work.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    try:
        built = build_scene_probe(work / "build", project_root=root)
        tools = tool_paths(root)
        env = tool_environment(root)
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        expected_output = len(SCENE_TIMESTAMPS_MS) * (HEADER_SIZE + SCENE_PAYLOAD)
        capture = capture_command(
            [tools["qemu_arm"], str(built.path)],
            timeout_s=timeout_s,
            max_output_bytes=expected_output,
            cwd=built.path.parent,
            env=env,
        )
        error_code: str | None = None
        frames: tuple[Any, ...] = ()
        if capture.timed_out:
            error_code = "timeout"
        elif capture.output_limit_exceeded:
            error_code = "output_limit"
        elif capture.returncode != 0:
            error_code = "nonzero_exit"
        else:
            try:
                frames = decode_stream(
                    capture.stdout, limits=FrameLimits(max_origin_abs=1)
                )
            except GfxFrameError as exc:
                error_code = exc.code
        verification = verify_scene_frames(frames)
        if error_code is None and not verification["ok"]:
            error_code = "scene_mismatch"
        status = "passed" if error_code is None and verification["ok"] else "failed"
        return {
            "schema": SCENE_SCHEMA,
            "status": status,
            "error_code": error_code,
            "verification": verification,
            "run": {
                "returncode": capture.returncode,
                "timed_out": capture.timed_out,
                "output_limit_exceeded": capture.output_limit_exceeded,
                "stdout_length": capture.stdout_length,
                "max_output_bytes": expected_output,
                "stderr": _sanitize(capture.stderr, (work, built.path)),
            },
            "probe": {
                "artifact_sha256": built.artifact_sha256,
                "elf": built.elf,
            },
            "elapsed_s": round(time.monotonic() - started, 6),
        }
    finally:
        if temporary is not None:
            temporary.cleanup()
