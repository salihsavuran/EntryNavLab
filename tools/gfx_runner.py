"""Bounded execution and pixel verification for original synthetic CPU probes.

Only probes built from the original sources under emulator/runtime/gfx/ are
executed.  Output and wall time are bounded, pipes are drained safely, and
temporary trees are removed on success and failure.
"""
from __future__ import annotations

import hashlib
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.gfx_build import (
    ROOT,
    BuiltProbe,
    build_cpu_probe,
    build_flood_probe,
    build_hang_probe,
    tool_environment,
    tool_paths,
)
from tools.gfx_frame import (
    HEADER_SIZE,
    MAX_PAYLOAD_BYTES,
    FrameLimits,
    GfxFrameError,
    decode_frame,
)
from tools.gfx_reference import cpu_pattern_rgba

CPU_RUN_SCHEMA = "entrynav-gfx-cpu-run/v1"
MAX_STDOUT_BYTES = HEADER_SIZE + MAX_PAYLOAD_BYTES
MAX_STDERR_BYTES = 64 * 1024


class GfxRunError(RuntimeError):
    """Raised when an original synthetic probe cannot be run safely."""


@dataclass(frozen=True)
class CaptureResult:
    returncode: int | None
    stdout: bytes
    stderr: str
    timed_out: bool
    output_limit_exceeded: bool
    stderr_limit_exceeded: bool
    stdout_length: int


class _BoundedReader(threading.Thread):
    def __init__(self, stream: Any, limit: int, *, kill_event: threading.Event, process: subprocess.Popen[bytes]) -> None:
        super().__init__(daemon=True)
        self.stream = stream
        self.limit = limit
        self.kill_event = kill_event
        self.process = process
        self.chunks: list[bytes] = []
        self.total = 0
        self.exceeded = False

    def run(self) -> None:
        try:
            while True:
                chunk = self.stream.read(65536)
                if not chunk:
                    break
                remaining = self.limit - self.total
                if remaining <= 0:
                    self.exceeded = True
                    self.kill_event.set()
                    self._kill_process()
                    break
                if len(chunk) > remaining:
                    self.chunks.append(chunk[:remaining])
                    self.total += remaining
                    self.exceeded = True
                    self.kill_event.set()
                    self._kill_process()
                    break
                self.chunks.append(chunk)
                self.total += len(chunk)
        except (OSError, ValueError):
            pass
        finally:
            try:
                self.stream.close()
            except OSError:
                pass

    def _kill_process(self) -> None:
        try:
            if self.process.poll() is None:
                self.process.kill()
        except OSError:
            pass


def capture_command(
    command: list[str],
    *,
    timeout_s: float = 10.0,
    max_output_bytes: int = MAX_STDOUT_BYTES,
    max_stderr_bytes: int = MAX_STDERR_BYTES,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> CaptureResult:
    """Run one bounded child, capturing capped stdout/stderr bytes."""
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise GfxRunError("timeout_s must be a positive number")
    if isinstance(max_output_bytes, bool) or not isinstance(max_output_bytes, int) or max_output_bytes < 0:
        raise GfxRunError("max_output_bytes must be a non-negative integer")
    if isinstance(max_stderr_bytes, bool) or not isinstance(max_stderr_bytes, int) or max_stderr_bytes < 0:
        raise GfxRunError("max_stderr_bytes must be a non-negative integer")
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdout is not None and process.stderr is not None
    kill_event = threading.Event()
    out_reader = _BoundedReader(
        process.stdout, max_output_bytes, kill_event=kill_event, process=process
    )
    err_reader = _BoundedReader(
        process.stderr, max_stderr_bytes, kill_event=kill_event, process=process
    )
    out_reader.start()
    err_reader.start()
    timed_out = False
    try:
        try:
            process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            process.wait(timeout=5)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        out_reader.join(timeout=5)
        err_reader.join(timeout=5)
    stdout = b"".join(out_reader.chunks)
    stderr_bytes = b"".join(err_reader.chunks)
    return CaptureResult(
        returncode=process.returncode,
        stdout=stdout,
        stderr=stderr_bytes.decode("utf-8", "replace"),
        timed_out=timed_out,
        output_limit_exceeded=out_reader.exceeded,
        stderr_limit_exceeded=err_reader.exceeded,
        stdout_length=out_reader.total,
    )


def _sanitize(text: str, paths: tuple[Path, ...]) -> str:
    result = text
    for path in sorted((str(item) for item in paths), key=len, reverse=True):
        result = result.replace(path, "<temporary-path>")
    return result


def compare_frame_to_reference(
    frame: Any,
    expected_pixels: bytes,
    expected_width: int,
    expected_height: int,
    *,
    expected_frame_index: int = 0,
    expected_origin: tuple[int, int] = (0, 0),
    expected_stride: int | None = None,
) -> dict[str, Any]:
    """Compare every RGBA channel and explicit layout field to a reference."""
    if expected_stride is None:
        expected_stride = expected_width * 4
    expected_length = expected_width * expected_height * 4
    if len(expected_pixels) != expected_length:
        raise GfxRunError("expected reference pixel length mismatch")
    layout = {
        "dimensions_match": (
            frame.width == expected_width and frame.height == expected_height
        ),
        "origin_match": (
            frame.origin_x == expected_origin[0]
            and frame.origin_y == expected_origin[1]
        ),
        "stride_match": frame.stride == expected_stride,
        "frame_index_match": frame.frame_index == expected_frame_index,
        "pixel_format_match": True,
    }
    mismatch_count = 0
    first_mismatch: dict[str, Any] | None = None
    actual = frame.pixels
    if len(actual) != len(expected_pixels):
        first_mismatch = {
            "reason": "pixel_length",
            "expected_length": len(expected_pixels),
            "actual_length": len(actual),
        }
        mismatch_count = max(1, abs(len(expected_pixels) - len(actual)))
    else:
        for index in range(0, len(expected_pixels), 4):
            expected_pixel = expected_pixels[index : index + 4]
            actual_pixel = actual[index : index + 4]
            if actual_pixel != expected_pixel:
                mismatch_count += 1
                if first_mismatch is None:
                    pixel_index = index // 4
                    first_mismatch = {
                        "x": pixel_index % max(1, expected_width),
                        "y": pixel_index // max(1, expected_width),
                        "pixel_offset": pixel_index,
                        "byte_offset": index,
                        "expected": list(expected_pixel),
                        "actual": list(actual_pixel),
                    }
    layout_ok = all(layout.values())
    return {
        "ok": layout_ok and mismatch_count == 0,
        "layout": layout,
        "layout_ok": layout_ok,
        "mismatch_count": mismatch_count,
        "channel_mismatch_count": sum(
            1
            for index, value in enumerate(actual[: len(expected_pixels)])
            if value != expected_pixels[index]
        )
        if len(actual) == len(expected_pixels)
        else None,
        "first_mismatch": first_mismatch,
        "expected_pixel_count": expected_width * expected_height,
        "verified_pixel_count": (
            expected_width * expected_height if len(actual) == len(expected_pixels) else 0
        ),
        "expected_sha256": hashlib.sha256(expected_pixels).hexdigest(),
        "actual_sha256": hashlib.sha256(actual).hexdigest(),
    }


def validate_cpu_output(
    data: bytes,
    width: int,
    height: int,
    *,
    expected_pixels: bytes | None = None,
    limits: FrameLimits | None = None,
) -> dict[str, Any]:
    """Decode a one-frame CPU stream and verify every pixel/reference field."""
    expected = expected_pixels if expected_pixels is not None else cpu_pattern_rgba(width, height)
    try:
        frame = decode_frame(data, limits=limits)
    except GfxFrameError as exc:
        return {
            "ok": False,
            "status": "failed",
            "error_code": exc.code,
            "error": str(exc),
            "frame": None,
            "frame_sha256": None,
            "expected_sha256": hashlib.sha256(expected).hexdigest(),
            "verification": None,
        }
    verification = compare_frame_to_reference(frame, expected, width, height)
    return {
        "ok": verification["ok"],
        "status": "passed" if verification["ok"] else "failed",
        "error_code": None if verification["ok"] else "pixel_or_layout_mismatch",
        "error": None if verification["ok"] else "decoded frame differs from reference",
        "frame": frame.to_dict(),
        "frame_sha256": frame.frame_sha256,
        "expected_sha256": verification["expected_sha256"],
        "verification": verification,
    }


def _run_built_probe(
    built: BuiltProbe,
    *,
    project_root: Path,
    work: Path,
    timeout_s: float,
    max_output_bytes: int,
) -> CaptureResult:
    tools = tool_paths(project_root)
    env = tool_environment(project_root)
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    return capture_command(
        [tools["qemu_arm"], str(built.path)],
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
        cwd=built.path.parent,
        env=env,
    )


def run_cpu_experiment(
    width: int = 4,
    height: int = 3,
    *,
    project_root: str | Path = ROOT,
    work_directory: str | Path | None = None,
    temp_root: str | Path | None = None,
    timeout_s: float = 10.0,
    max_output_bytes: int = MAX_STDOUT_BYTES,
) -> dict[str, Any]:
    """Build one fresh CPU probe and verify its qemu-arm output and pixels."""
    root = Path(project_root)
    temporary: tempfile.TemporaryDirectory[str] | None = None
    if work_directory is None:
        temporary = tempfile.TemporaryDirectory(
            prefix="entrynav-gfx-cpu-",
            dir=str(temp_root) if temp_root is not None else None,
        )
        work = Path(temporary.name)
    else:
        work = Path(work_directory)
        work.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    try:
        built = build_cpu_probe(work / "build", width=width, height=height, project_root=root)
        capture = _run_built_probe(
            built,
            project_root=root,
            work=work,
            timeout_s=timeout_s,
            max_output_bytes=max_output_bytes,
        )
        validated = validate_cpu_output(capture.stdout, width, height)
        if capture.timed_out:
            status, error_code = "failed", "timeout"
        elif capture.output_limit_exceeded:
            status, error_code = "failed", "output_limit"
        elif capture.returncode != 0:
            status, error_code = "failed", "nonzero_exit"
        elif not validated["ok"]:
            status, error_code = "failed", validated["error_code"]
        else:
            status, error_code = "passed", None
        return {
            "schema": CPU_RUN_SCHEMA,
            "status": status,
            "error_code": error_code,
            "dimensions": {"width": width, "height": height},
            "layout": {
                "pixel_format": "RGBA8888",
                "origin": "top-left",
                "row_order": "top-to-bottom",
                "stride": width * 4,
                "origin_x": 0,
                "origin_y": 0,
                "frame_index": 0,
            },
            "frame_sha256": validated["frame_sha256"],
            "expected_sha256": validated["expected_sha256"],
            "verification": validated["verification"],
            "frame": validated["frame"],
            "run": {
                "returncode": capture.returncode,
                "timed_out": capture.timed_out,
                "output_limit_exceeded": capture.output_limit_exceeded,
                "stdout_length": capture.stdout_length,
                "stderr": _sanitize(capture.stderr, (work, built.path)),
            },
            "probe": {
                "artifact_sha256": built.artifact_sha256,
                "elf": built.elf,
            },
            "limits": {
                "timeout_s": timeout_s,
                "max_output_bytes": max_output_bytes,
            },
            "elapsed_s": round(time.monotonic() - started, 6),
        }
    finally:
        if temporary is not None:
            temporary.cleanup()


def run_timeout_fixture(
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 0.2,
    temp_root: str | Path | None = None,
) -> dict[str, Any]:
    """Build/run the original infinite-loop probe with a bounded timeout."""
    root = Path(project_root)
    with tempfile.TemporaryDirectory(
        prefix="entrynav-gfx-timeout-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        work = Path(folder)
        built = build_hang_probe(work / "build", project_root=root)
        started = time.monotonic()
        capture = _run_built_probe(
            built,
            project_root=root,
            work=work,
            timeout_s=timeout_s,
            max_output_bytes=1024,
        )
        return {
            "schema": "entrynav-gfx-timeout/v1",
            "timed_out": capture.timed_out,
            "timeout_s": timeout_s,
            "elapsed_s": round(time.monotonic() - started, 6),
            "returncode": capture.returncode,
            "stdout_length": capture.stdout_length,
            "stderr": _sanitize(capture.stderr, (work, built.path)),
            "artifact_sha256": built.artifact_sha256,
        }


def run_output_cap_fixture(
    *,
    project_root: str | Path = ROOT,
    max_output_bytes: int = 128,
    timeout_s: float = 2.0,
    temp_root: str | Path | None = None,
) -> dict[str, Any]:
    """Build/run the original output-flood probe with a bounded byte cap."""
    root = Path(project_root)
    with tempfile.TemporaryDirectory(
        prefix="entrynav-gfx-flood-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        work = Path(folder)
        built = build_flood_probe(work / "build", project_root=root)
        capture = _run_built_probe(
            built,
            project_root=root,
            work=work,
            timeout_s=timeout_s,
            max_output_bytes=max_output_bytes,
        )
        return {
            "schema": "entrynav-gfx-output-cap/v1",
            "output_limit_exceeded": capture.output_limit_exceeded,
            "max_output_bytes": max_output_bytes,
            "stdout_length": capture.stdout_length,
            "timed_out": capture.timed_out,
            "returncode": capture.returncode,
            "stderr": _sanitize(capture.stderr, (work, built.path)),
            "artifact_sha256": built.artifact_sha256,
        }
