"""Synthetic video generation, ffprobe validation and bounded host decoding.

All media is original synthetic content generated in temporary directories.
FFmpeg/ffprobe are host tools; decoding here is host-only and never claimed as
ARM rendering.  No media is written to Git and no external inputs are used.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO

VIDEO_SCHEMA = "entrynav-display-video/v1"
VIDEO_PROBE_SCHEMA = "entrynav-display-video-probe/v1"
VIDEO_DECODE_SCHEMA = "entrynav-display-video-decode/v1"
VIDEO_WIDTH = 800
VIDEO_HEIGHT = 480
VIDEO_FPS_NUM = 30
VIDEO_FPS_DEN = 1
VIDEO_FRAME_COUNT = 3
VIDEO_MAX_FRAME_BYTES = VIDEO_WIDTH * VIDEO_HEIGHT * 4
VIDEO_READ_CHUNK = 64 * 1024


class DisplayVideoError(ValueError):
    """Raised for generation/probe/decode failures."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.details = details


@dataclass(frozen=True)
class GeneratedClip:
    path: Path
    filename: str
    width: int
    height: int
    fps_num: int
    fps_den: int
    frame_count: int
    file_bytes: int
    container_sha256: str
    reference_frame_sha256: tuple[str, ...]

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "schema": VIDEO_SCHEMA,
            "status": "generated",
            "filename": self.filename,
            "width": self.width,
            "height": self.height,
            "fps": f"{self.fps_num}/{self.fps_den}",
            "frame_count": self.frame_count,
            "file_bytes": self.file_bytes,
            "container_sha256": self.container_sha256,
            "reference_frame_sha256": list(self.reference_frame_sha256),
            "source": "original synthetic RGBA frames generated locally in temporary storage",
        }


@dataclass(frozen=True)
class DecodedClip:
    width: int
    height: int
    fps_num: int
    fps_den: int
    frames: tuple[bytes, ...]
    expected_frames: int
    returncode: int | None
    stderr: str
    stderr_truncated: bool
    elapsed_s: float

    @property
    def frame_count(self) -> int:
        return len(self.frames)

    @property
    def frame_hashes(self) -> list[str]:
        return [hashlib.sha256(frame).hexdigest() for frame in self.frames]

    @property
    def nominal_timestamps(self) -> list[str]:
        return [
            str(Fraction(index * self.fps_den, self.fps_num))
            for index in range(self.frame_count)
        ]

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "schema": VIDEO_DECODE_SCHEMA,
            "pipeline_stage": "host_ffmpeg_decode_only_not_arm_rendering",
            "width": self.width,
            "height": self.height,
            "fps": f"{self.fps_num}/{self.fps_den}",
            "frame_count": self.frame_count,
            "expected_frames": self.expected_frames,
            "frame_hashes": self.frame_hashes,
            "nominal_timestamps": self.nominal_timestamps,
            "returncode": self.returncode,
            "stderr_bytes": len(self.stderr.encode("utf-8")),
            "stderr_truncated": self.stderr_truncated,
            "source_timing": f"{self.fps_num}/{self.fps_den} fps nominal source timing",
        }


VIDEO_REGIONS = {
    "top_left": (0, 0, 80, 60),
    "top_right": (720, 0, 80, 60),
    "bottom_left": (0, 420, 80, 60),
    "bottom_right": (720, 420, 80, 60),
    "vertical_stripe": (200, 0, 40, 480),
    "horizontal_stripe": (0, 120, 800, 16),
    "marker": None,  # frame-specific: (80+f*250, 200, 96, 64)
}


def video_pixel_reference(
    x: int, y: int, frame_index: int
) -> tuple[int, int, int, int]:
    """Independent pixel formula for the original synthetic video pattern."""
    if frame_index not in range(VIDEO_FRAME_COUNT):
        raise DisplayVideoError("invalid_frame", "frame_index outside 0..2")
    if not (0 <= x < VIDEO_WIDTH and 0 <= y < VIDEO_HEIGHT):
        raise DisplayVideoError("invalid_coordinates", "pixel outside 800x480")
    marker_x = 80 + frame_index * 250
    if marker_x <= x < marker_x + 96 and 200 <= y < 264:
        return 255, 90 + frame_index * 40, 30, 255
    if x < 80 and y < 60:
        return 200 - frame_index * 25, 20, 30, 255
    if x >= 720 and y < 60:
        return 20, 200 - frame_index * 25, 40, 255
    if x < 80 and y >= 420:
        return 30, 40, 200 - frame_index * 25, 255
    if x >= 720 and y >= 420:
        return 220 - frame_index * 15, 180, 25, 255
    if 200 <= x < 240:
        return 90 + frame_index * 20, 60, 150, 255
    if 120 <= y < 136:
        return 50, 160, 80 + frame_index * 20, 255
    return 12, 18, 24, 255


def _paint_rect(
    buffer: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    rect_width: int,
    rect_height: int,
    rgba: tuple[int, int, int, int],
) -> None:
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(width, x + rect_width)
    y1 = min(height, y + rect_height)
    if x0 >= x1 or y0 >= y1:
        return
    pixel = bytes(rgba)
    segment = pixel * (x1 - x0)
    for row in range(y0, y1):
        start = (row * width + x0) * 4
        buffer[start : start + len(segment)] = segment


@lru_cache(maxsize=8)
def synthetic_video_frame(
    frame_index: int,
    width: int = VIDEO_WIDTH,
    height: int = VIDEO_HEIGHT,
) -> bytes:
    """Create one original deterministic top-left RGBA frame."""
    if frame_index not in range(VIDEO_FRAME_COUNT):
        raise DisplayVideoError("invalid_frame", "frame_index outside 0..2")
    if width != VIDEO_WIDTH or height != VIDEO_HEIGHT:
        # General path uses independent formula for non-lab sizes.
        pixels = bytearray(width * height * 4)
        offset = 0
        for y in range(height):
            for x in range(width):
                sx = min(VIDEO_WIDTH - 1, (x * VIDEO_WIDTH) // width)
                sy = min(VIDEO_HEIGHT - 1, (y * VIDEO_HEIGHT) // height)
                pixels[offset : offset + 4] = bytes(
                    video_pixel_reference(sx, sy, frame_index)
                )
                offset += 4
        return bytes(pixels)
    background = (12, 18, 24, 255)
    buffer = bytearray(bytes(background) * (width * height))
    _paint_rect(buffer, width, height, 0, 0, 80, 60, (200 - frame_index * 25, 20, 30, 255))
    _paint_rect(buffer, width, height, 720, 0, 80, 60, (20, 200 - frame_index * 25, 40, 255))
    _paint_rect(buffer, width, height, 0, 420, 80, 60, (30, 40, 200 - frame_index * 25, 255))
    _paint_rect(buffer, width, height, 720, 420, 80, 60, (220 - frame_index * 15, 180, 25, 255))
    _paint_rect(buffer, width, height, 0, 120, 800, 16, (50, 160, 80 + frame_index * 20, 255))
    _paint_rect(buffer, width, height, 200, 0, 40, 480, (90 + frame_index * 20, 60, 150, 255))
    _paint_rect(
        buffer,
        width,
        height,
        80 + frame_index * 250,
        200,
        96,
        64,
        (255, 90 + frame_index * 40, 30, 255),
    )
    return bytes(buffer)


def synthetic_video_frames(
    frame_count: int = VIDEO_FRAME_COUNT,
) -> tuple[bytes, ...]:
    if frame_count != VIDEO_FRAME_COUNT:
        raise DisplayVideoError("invalid_frame_count", "lab clip uses exactly 3 frames")
    return tuple(synthetic_video_frame(index) for index in range(frame_count))


def _ffmpeg_env() -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "LC_ALL": "C",
    }


def generate_ffv1_clip(
    work_directory: str | Path,
    *,
    filename: str = "synthetic_clip.mkv",
    ffmpeg: str = "ffmpeg",
    timeout_s: float = 60.0,
) -> GeneratedClip:
    """Generate a deterministic 800x480 30 fps FFV1/Matroska temp clip."""
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise DisplayVideoError("invalid_timeout", "timeout_s must be positive")
    if not filename or Path(filename).name != filename or filename in {".", ".."}:
        raise DisplayVideoError("invalid_filename", "filename must be a plain file name")
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    output = work / filename
    if output.exists():
        raise DisplayVideoError("output_exists", "refusing to overwrite existing clip")
    frames = synthetic_video_frames()
    raw_input = b"".join(frames)
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-n",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{VIDEO_WIDTH}x{VIDEO_HEIGHT}",
        "-r",
        f"{VIDEO_FPS_NUM}/{VIDEO_FPS_DEN}",
        "-i",
        "pipe:0",
        "-frames:v",
        str(VIDEO_FRAME_COUNT),
        "-c:v",
        "ffv1",
        "-level",
        "3",
        "-pix_fmt",
        "bgra",
        "-g",
        "1",
        "-fflags",
        "+bitexact",
        "-flags",
        "+bitexact",
        "-map_metadata",
        "-1",
        str(output),
    ]
    try:
        result = subprocess.run(
            command,
            input=raw_input,
            capture_output=True,
            timeout=timeout_s,
            env=_ffmpeg_env(),
        )
    except FileNotFoundError as exc:
        raise DisplayVideoError("missing_ffmpeg", "ffmpeg executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise DisplayVideoError("ffmpeg_timeout", "ffmpeg generation timed out") from exc
    except OSError as exc:
        raise DisplayVideoError("ffmpeg_exec_error", str(exc)) from exc
    if result.returncode != 0 or not output.is_file():
        stderr = result.stderr.decode("utf-8", "replace")[-1000:]
        raise DisplayVideoError(
            "ffmpeg_failed",
            f"ffmpeg generation failed ({result.returncode})",
            stderr=stderr,
        )
    data = output.read_bytes()
    return GeneratedClip(
        path=output,
        filename=filename,
        width=VIDEO_WIDTH,
        height=VIDEO_HEIGHT,
        fps_num=VIDEO_FPS_NUM,
        fps_den=VIDEO_FPS_DEN,
        frame_count=VIDEO_FRAME_COUNT,
        file_bytes=len(data),
        container_sha256=hashlib.sha256(data).hexdigest(),
        reference_frame_sha256=tuple(
            hashlib.sha256(frame).hexdigest() for frame in frames
        ),
    )


def probe_clip(
    path: str | Path,
    *,
    ffprobe: str = "ffprobe",
    expected_width: int = VIDEO_WIDTH,
    expected_height: int = VIDEO_HEIGHT,
    expected_frames: int = VIDEO_FRAME_COUNT,
    expected_fps: Fraction = Fraction(VIDEO_FPS_NUM, VIDEO_FPS_DEN),
    timestamp_tolerance: Fraction = Fraction(1, 1000),
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Check dimensions, codec, frame count and timestamps via ffprobe."""
    clip_path = Path(path)
    if not clip_path.is_file():
        raise DisplayVideoError("missing_clip", "clip file does not exist")
    command = [
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate,nb_frames:"
        "format=format_name,duration:"
        "frame=pts_time,best_effort_timestamp_time,pkt_duration_time,width,height,pix_fmt",
        "-of",
        "json",
        str(clip_path),
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=_ffmpeg_env(),
        )
    except FileNotFoundError as exc:
        raise DisplayVideoError("missing_ffprobe", "ffprobe executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise DisplayVideoError("ffprobe_timeout", "ffprobe timed out") from exc
    except OSError as exc:
        raise DisplayVideoError("ffprobe_exec_error", str(exc)) from exc
    if result.returncode != 0:
        raise DisplayVideoError(
            "ffprobe_failed", f"ffprobe exited {result.returncode}", stderr=result.stderr[-1000:]
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise DisplayVideoError("ffprobe_invalid_json", "ffprobe output invalid") from exc
    streams = payload.get("streams") or []
    frames = payload.get("frames") or []
    if len(streams) != 1:
        raise DisplayVideoError("stream_count", f"expected 1 video stream, got {len(streams)}")
    stream = streams[0]
    fmt = payload.get("format") or {}
    errors: list[str] = []
    if stream.get("codec_name") != "ffv1":
        errors.append("codec_not_ffv1")
    if "matroska" not in str(fmt.get("format_name", "")):
        errors.append("format_not_matroska")
    if stream.get("width") != expected_width or stream.get("height") != expected_height:
        errors.append("dimensions_mismatch")
    if stream.get("r_frame_rate") != f"{expected_fps.numerator}/{expected_fps.denominator}":
        errors.append("r_frame_rate_mismatch")
    if stream.get("avg_frame_rate") != f"{expected_fps.numerator}/{expected_fps.denominator}":
        errors.append("avg_frame_rate_mismatch")
    if len(frames) != expected_frames:
        errors.append("frame_count_mismatch")
    timestamps: list[dict[str, Any]] = []
    for index, frame in enumerate(frames):
        raw_pts = frame.get("best_effort_timestamp_time") or frame.get("pts_time")
        if raw_pts is None:
            errors.append(f"missing_timestamp_{index}")
            continue
        actual = Fraction(str(raw_pts))
        expected = Fraction(index * expected_fps.denominator, expected_fps.numerator)
        if frame.get("width") != expected_width or frame.get("height") != expected_height:
            errors.append(f"frame_dimensions_mismatch_{index}")
        if abs(actual - expected) > timestamp_tolerance:
            errors.append(f"timestamp_mismatch_{index}")
        timestamps.append(
            {
                "index": index,
                "pts_time": str(raw_pts),
                "pts_fraction": str(actual),
                "expected_fraction": str(expected),
                "delta_seconds": float(abs(actual - expected)),
            }
        )
    return {
        "schema": VIDEO_PROBE_SCHEMA,
        "status": "passed" if not errors else "failed",
        "ok": not errors,
        "errors": errors,
        "codec": stream.get("codec_name"),
        "pix_fmt": stream.get("pix_fmt"),
        "format_name": fmt.get("format_name"),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "r_frame_rate": stream.get("r_frame_rate"),
        "avg_frame_rate": stream.get("avg_frame_rate"),
        "frame_count": len(frames),
        "timestamps": timestamps,
        "timestamp_tolerance_seconds": str(timestamp_tolerance),
        "duration": fmt.get("duration"),
        "source_timing": f"{expected_fps.numerator}/{expected_fps.denominator} fps container metadata",
    }


def read_rgba_frames_from_stream(
    stream: BinaryIO,
    *,
    width: int,
    height: int,
    max_frames: int,
    expected_frames: int | None = None,
    max_read_chunk: int = VIDEO_READ_CHUNK,
) -> tuple[bytes, ...]:
    """Bounded RGBA frame reader with EOF/truncation/excess validation."""
    for name, value in (("width", width), ("height", height), ("max_frames", max_frames)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise DisplayVideoError("invalid_input", f"{name} must be positive")
    if width > VIDEO_WIDTH or height > VIDEO_HEIGHT:
        raise DisplayVideoError("oversized", "video frame exceeds 800x480 bound")
    if max_read_chunk < 1 or max_read_chunk > VIDEO_READ_CHUNK:
        raise DisplayVideoError("invalid_input", "max_read_chunk out of bounds")
    frame_size = width * height * 4
    frames: list[bytes] = []
    while len(frames) < max_frames:
        buffer = bytearray(frame_size)
        offset = 0
        while offset < frame_size:
            chunk = stream.read(min(max_read_chunk, frame_size - offset))
            if chunk is None or chunk == b"":
                if offset == 0:
                    break
                raise DisplayVideoError(
                    "truncated_frame",
                    f"partial frame {len(frames)}: {offset}/{frame_size} bytes",
                    frames_read=len(frames),
                )
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise DisplayVideoError("invalid_stream", "read() must return bytes-like")
            if len(chunk) > frame_size - offset:
                chunk = chunk[: frame_size - offset]
            buffer[offset : offset + len(chunk)] = chunk
            offset += len(chunk)
        if offset == 0:
            break
        frames.append(bytes(buffer))
    if len(frames) == max_frames:
        extra = stream.read(1)
        if extra:
            raise DisplayVideoError(
                "excessive_frames",
                f"more than max_frames={max_frames} decoded frames",
                frames_read=len(frames),
            )
    if expected_frames is not None and len(frames) < expected_frames:
        raise DisplayVideoError(
            "early_eof",
            f"decoded {len(frames)} frames, expected {expected_frames}",
            frames_read=len(frames),
        )
    return tuple(frames)


def decode_clip_frames(
    path: str | Path,
    *,
    width: int = VIDEO_WIDTH,
    height: int = VIDEO_HEIGHT,
    fps_num: int = VIDEO_FPS_NUM,
    fps_den: int = VIDEO_FPS_DEN,
    expected_frames: int = VIDEO_FRAME_COUNT,
    max_frames: int | None = None,
    max_stderr_bytes: int = 64 * 1024,
    timeout_s: float = 60.0,
    ffmpeg: str = "ffmpeg",
) -> DecodedClip:
    """Decode a clip on the host with bounded output/stderr/time."""
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise DisplayVideoError("invalid_timeout", "timeout_s must be positive")
    if isinstance(max_stderr_bytes, bool) or not isinstance(max_stderr_bytes, int) or max_stderr_bytes < 0:
        raise DisplayVideoError("invalid_input", "max_stderr_bytes must be non-negative")
    clip_path = Path(path)
    if not clip_path.is_file():
        raise DisplayVideoError("missing_clip", "clip file does not exist")
    frame_limit = max_frames if max_frames is not None else expected_frames
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(clip_path),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "pipe:1",
    ]
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            env=_ffmpeg_env(),
        )
    except FileNotFoundError as exc:
        raise DisplayVideoError("missing_ffmpeg", "ffmpeg executable not found") from exc
    except OSError as exc:
        raise DisplayVideoError("ffmpeg_exec_error", str(exc)) from exc
    stderr_buffer = bytearray()
    stderr_lock = threading.Lock()
    stderr_truncated = [False]
    timed_out = [False]

    def kill_process() -> None:
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass

    def drain_stderr() -> None:
        assert process.stderr is not None
        try:
            while True:
                chunk = process.stderr.read(4096)
                if not chunk:
                    break
                with stderr_lock:
                    remaining = max_stderr_bytes - len(stderr_buffer)
                    if remaining > 0:
                        stderr_buffer.extend(chunk[:remaining])
                    if len(chunk) > max(remaining, 0):
                        stderr_truncated[0] = True
        except (OSError, ValueError):
            pass

    def on_timeout() -> None:
        timed_out[0] = True
        kill_process()

    stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
    stderr_thread.start()
    timer = threading.Timer(timeout_s, on_timeout)
    timer.daemon = True
    timer.start()
    error: DisplayVideoError | None = None
    frames: tuple[bytes, ...] = ()
    try:
        assert process.stdout is not None
        frames = read_rgba_frames_from_stream(
            process.stdout,
            width=width,
            height=height,
            max_frames=frame_limit,
            expected_frames=expected_frames,
        )
    except DisplayVideoError as exc:
        error = exc
    except (OSError, ValueError) as exc:
        error = DisplayVideoError("decode_io_error", f"{type(exc).__name__}: {exc}")
    finally:
        timer.cancel()
        if error is not None:
            kill_process()
        try:
            returncode = process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            kill_process()
            returncode = process.wait(timeout=5.0)
        stderr_thread.join(timeout=5.0)
        for stream in (process.stdout, process.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
    elapsed = round(time.monotonic() - started, 6)
    with stderr_lock:
        stderr_text = bytes(stderr_buffer).decode("utf-8", "replace")
        truncated = stderr_truncated[0]
    if timed_out[0]:
        raise DisplayVideoError(
            "decode_timeout",
            f"ffmpeg decode timed out after {timeout_s}s",
            elapsed_s=elapsed,
        )
    if error is not None:
        error.details.setdefault("returncode", returncode)
        error.details.setdefault("stderr", stderr_text)
        error.details.setdefault("elapsed_s", elapsed)
        raise error
    if returncode != 0:
        raise DisplayVideoError(
            "ffmpeg_decode_failed",
            f"ffmpeg decode exited {returncode}",
            stderr=stderr_text,
            elapsed_s=elapsed,
        )
    return DecodedClip(
        width=width,
        height=height,
        fps_num=fps_num,
        fps_den=fps_den,
        frames=frames,
        expected_frames=expected_frames,
        returncode=returncode,
        stderr=stderr_text,
        stderr_truncated=truncated,
        elapsed_s=elapsed,
    )


def verify_decoded_against_reference(
    decoded: DecodedClip, reference_frames: tuple[bytes, ...] | list[bytes]
) -> dict[str, Any]:
    """Compare host-decoded frames byte-for-byte with original reference."""
    reports: list[dict[str, Any]] = []
    all_ok = len(decoded.frames) == len(reference_frames)
    for index, reference in enumerate(reference_frames):
        actual = decoded.frames[index] if index < len(decoded.frames) else None
        expected_sha = hashlib.sha256(reference).hexdigest()
        actual_sha = hashlib.sha256(actual).hexdigest() if actual is not None else None
        exact = actual == reference
        all_ok = all_ok and exact
        reports.append(
            {
                "index": index,
                "frame_sha256": actual_sha,
                "expected_sha256": expected_sha,
                "exact_match": exact,
                "byte_count": len(actual) if actual is not None else None,
            }
        )
    return {
        "schema": "entrynav-display-video-lossless-verify/v1",
        "pipeline_stage": "host_ffmpeg_decode_not_arm_rendering",
        "ok": all_ok,
        "status": "passed" if all_ok else "failed",
        "frame_count": len(decoded.frames),
        "expected_frame_count": len(reference_frames),
        "frames": reports,
    }
