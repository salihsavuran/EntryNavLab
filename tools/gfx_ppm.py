"""Strict binary PPM (P6) export and independent validation for lab frames.

RGBA8888 frames are converted to RGB by dropping the alpha channel; the lab
diagnostic scene uses opaque alpha everywhere.  Output requires an explicit
path, is created exclusively (no overwrite) and temporary build trees are
always removed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from tools.gfx_build import ROOT, build_scene_probe, tool_environment, tool_paths
from tools.gfx_frame import DecodedFrame, HEADER_SIZE, GfxFrameError, decode_stream
from tools.gfx_runner import capture_command
from tools.gfx_scene import (
    SCENE_HEIGHT,
    SCENE_PAYLOAD,
    SCENE_TIMESTAMPS_MS,
    SCENE_WIDTH,
    render_scene,
    verify_scene_frames,
)

PPM_SCHEMA = "entrynav-gfx-ppm/v1"
PPM_MAXVAL = 255
PPM_MAX_PIXELS = 800 * 480


class GfxPpmError(ValueError):
    """Raised for invalid PPM input, conversion or output path handling."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def rgba_to_rgb(pixels: bytes, width: int, height: int) -> bytes:
    """Drop alpha from compact RGBA8888 pixels after validating dimensions."""
    for name, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise GfxPpmError("invalid_dimensions", f"{name} must be a positive integer")
    if width * height > PPM_MAX_PIXELS:
        raise GfxPpmError("oversized", "frame exceeds PPM lab pixel limit")
    if not isinstance(pixels, (bytes, bytearray, memoryview)):
        raise GfxPpmError("invalid_pixels", "pixels must be bytes-like")
    expected = width * height * 4
    if len(pixels) != expected:
        raise GfxPpmError(
            "invalid_pixels",
            f"expected {expected} RGBA bytes, got {len(pixels)}",
        )
    view = memoryview(pixels)
    rgb = bytearray(width * height * 3)
    target = 0
    for source in range(0, len(view), 4):
        rgb[target] = view[source]
        rgb[target + 1] = view[source + 1]
        rgb[target + 2] = view[source + 2]
        target += 3
    return bytes(rgb)


def frame_to_ppm_bytes(frame: DecodedFrame) -> bytes:
    """Convert a verified decoded frame to a deterministic binary P6 PPM."""
    if not isinstance(frame, DecodedFrame):
        raise GfxPpmError("invalid_frame", "frame must be a DecodedFrame")
    if frame.width * 4 != frame.stride:
        # The decoder already compacts stride padding into pixels; this guard
        # documents the expected canonical export layout.
        if len(frame.pixels) != frame.width * frame.height * 4:
            raise GfxPpmError("invalid_frame", "decoded pixel layout mismatch")
    rgb = rgba_to_rgb(frame.pixels, frame.width, frame.height)
    header = f"P6\n{frame.width} {frame.height}\n{PPM_MAXVAL}\n".encode("ascii")
    return header + rgb


def parse_ppm(data: bytes) -> dict[str, Any]:
    """Strict independent parser for the header+payload emitted above."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise GfxPpmError("invalid_input", "PPM data must be bytes-like")
    view = bytes(data)
    if len(view) < 9:
        raise GfxPpmError("truncated_header", "PPM data too short")
    lines: list[bytes] = []
    offset = 0
    for _field in range(3):
        newline = view.find(b"\n", offset)
        if newline < 0:
            raise GfxPpmError("truncated_header", "incomplete PPM header")
        lines.append(view[offset:newline])
        offset = newline + 1
    if lines[0] != b"P6":
        raise GfxPpmError("invalid_magic", "PPM must start with P6")
    try:
        width_text, height_text = lines[1].split(b" ")
        width = int(width_text)
        height = int(height_text)
        maxval = int(lines[2])
    except (ValueError, UnicodeDecodeError) as exc:
        raise GfxPpmError("invalid_header", "invalid PPM numeric fields") from exc
    if str(width).encode("ascii") != width_text or str(height).encode("ascii") != height_text:
        raise GfxPpmError("invalid_header", "non-canonical PPM dimensions")
    if str(maxval).encode("ascii") != lines[2]:
        raise GfxPpmError("invalid_header", "non-canonical PPM maxval")
    if width < 1 or height < 1 or width * height > PPM_MAX_PIXELS:
        raise GfxPpmError("invalid_dimensions", f"invalid PPM dimensions {width}x{height}")
    if maxval != PPM_MAXVAL:
        raise GfxPpmError("invalid_maxval", f"PPM maxval must be {PPM_MAXVAL}")
    payload_length = width * height * 3
    remaining = len(view) - offset
    if remaining < payload_length:
        raise GfxPpmError(
            "truncated_payload",
            f"need {payload_length} RGB bytes, got {remaining}",
        )
    if remaining > payload_length:
        raise GfxPpmError(
            "trailing_bytes",
            f"{remaining - payload_length} trailing byte(s) after PPM payload",
        )
    return {
        "width": width,
        "height": height,
        "maxval": maxval,
        "header_bytes": offset,
        "payload_length": payload_length,
        "total_bytes": len(view),
        "rgb": view[offset:],
        "sha256": hashlib.sha256(view).hexdigest(),
    }


def validate_ppm_against_frame(data: bytes, frame: DecodedFrame) -> dict[str, Any]:
    """Independently parse PPM bytes and compare every RGB pixel to RGBA input."""
    parsed = parse_ppm(data)
    dimensions_ok = (
        parsed["width"] == frame.width and parsed["height"] == frame.height
    )
    if not dimensions_ok:
        return {
            "ok": False,
            "dimensions_ok": False,
            "rgb_conversion_ok": False,
            "pixel_content_ok": False,
            "mismatch_count": None,
            "expected_pixel_count": frame.width * frame.height,
            "ppm": {k: v for k, v in parsed.items() if k != "rgb"},
        }
    mismatch_count = 0
    first_mismatch: dict[str, Any] | None = None
    rgb = parsed["rgb"]
    pixels = frame.pixels
    for pixel_index in range(frame.width * frame.height):
        rgba_offset = pixel_index * 4
        rgb_offset = pixel_index * 3
        expected = pixels[rgba_offset : rgba_offset + 3]
        actual = rgb[rgb_offset : rgb_offset + 3]
        if actual != expected:
            mismatch_count += 1
            if first_mismatch is None:
                first_mismatch = {
                    "x": pixel_index % frame.width,
                    "y": pixel_index // frame.width,
                    "expected_rgb": list(expected),
                    "actual_rgb": list(actual),
                    "source_alpha": pixels[rgba_offset + 3],
                }
    alpha_bytes_ignored = sum(1 for offset in range(3, len(pixels), 4))
    result = {
        "ok": mismatch_count == 0,
        "dimensions_ok": True,
        "dimensions": {"width": parsed["width"], "height": parsed["height"]},
        "maxval": parsed["maxval"],
        "rgb_conversion_ok": True,
        "pixel_content_ok": mismatch_count == 0,
        "mismatch_count": mismatch_count,
        "first_mismatch": first_mismatch,
        "expected_pixel_count": frame.width * frame.height,
        "verified_rgb_bytes": len(rgb),
        "alpha_bytes_dropped": alpha_bytes_ignored,
        "ppm_sha256": parsed["sha256"],
        "source_frame_sha256": frame.frame_sha256,
    }
    return result


def export_frame_ppm(frame: DecodedFrame, output_path: str | Path) -> dict[str, Any]:
    """Write a validated frame to an explicit new PPM path without overwrite."""
    if not isinstance(output_path, (str, Path)):
        raise GfxPpmError("invalid_output_path", "explicit output path required")
    path_text = str(output_path)
    if not path_text or path_text.strip() != path_text:
        raise GfxPpmError("invalid_output_path", "explicit non-empty output path required")
    path = Path(path_text)
    if path.exists():
        raise GfxPpmError("output_exists", "refusing to overwrite existing output path")
    if not path.parent.is_dir():
        raise GfxPpmError("output_parent_missing", "output parent directory must exist")
    if path.is_dir():
        raise GfxPpmError("output_is_directory", "output path is a directory")
    encoded = frame_to_ppm_bytes(frame)
    validation = validate_ppm_against_frame(encoded, frame)
    if not validation["ok"]:
        raise GfxPpmError("validation_failed", "generated PPM failed validation")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        descriptor = os.open(path, flags, 0o644)
    except FileExistsError as exc:
        raise GfxPpmError("output_exists", "refusing to overwrite existing output path") from exc
    except OSError as exc:
        raise GfxPpmError("output_error", f"cannot create output path: {exc.strerror}") from exc
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise GfxPpmError("output_error", f"cannot write output path: {exc.strerror}") from exc
    return {
        "schema": PPM_SCHEMA,
        "status": "exported",
        "output": str(path),
        "width": frame.width,
        "height": frame.height,
        "pixel_count": frame.width * frame.height,
        "file_bytes": len(encoded),
        "ppm_sha256": hashlib.sha256(encoded).hexdigest(),
        "source_frame_sha256": frame.frame_sha256,
        "validation": validation,
    }


def export_verified_scene_preview(
    output_path: str | Path,
    *,
    frame_index: int = 1,
    project_root: str | Path = ROOT,
    temp_root: str | Path | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Run fresh scene probe, verify all frames and export one PPM preview."""
    if isinstance(frame_index, bool) or not isinstance(frame_index, int):
        raise GfxPpmError("invalid_frame_index", "frame_index must be an integer")
    if not 0 <= frame_index < len(SCENE_TIMESTAMPS_MS):
        raise GfxPpmError(
            "invalid_frame_index",
            f"frame_index must be in 0..{len(SCENE_TIMESTAMPS_MS) - 1}",
        )
    root = Path(project_root)
    with tempfile.TemporaryDirectory(
        prefix="entrynav-gfx-preview-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        work = Path(folder)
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
        if capture.timed_out:
            raise GfxPpmError("timeout", "scene probe timed out")
        if capture.output_limit_exceeded:
            raise GfxPpmError("output_limit", "scene probe exceeded output cap")
        if capture.returncode != 0:
            raise GfxPpmError("nonzero_exit", f"scene probe exited {capture.returncode}")
        try:
            frames = decode_stream(capture.stdout)
        except GfxFrameError as exc:
            raise GfxPpmError(exc.code, str(exc)) from exc
        verification = verify_scene_frames(frames)
        if not verification["ok"]:
            raise GfxPpmError("scene_mismatch", "scene frames failed verification")
        frame = frames[frame_index]
        summary = export_frame_ppm(frame, output_path)
        summary.update(
            {
                "frame_index": frame.frame_index,
                "timestamp_ms": SCENE_TIMESTAMPS_MS[frame_index],
                "scene_frame_count": len(frames),
                "scene_verification_ok": verification["ok"],
                "probe_artifact_sha256": built.artifact_sha256,
                "expected_sha256": hashlib.sha256(
                    render_scene(SCENE_TIMESTAMPS_MS[frame_index])
                ).hexdigest(),
            }
        )
        return summary


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate the verified synthetic diagnostic scene PPM preview"
    )
    parser.add_argument("output", help="explicit new output path (.ppm), never overwritten")
    parser.add_argument("--frame-index", type=int, default=1, choices=(0, 1, 2))
    args = parser.parse_args(argv)
    try:
        summary = export_verified_scene_preview(
            args.output, frame_index=args.frame_index
        )
    except GfxPpmError as exc:
        print(json.dumps({"status": "failed", "error_code": exc.code, "error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
