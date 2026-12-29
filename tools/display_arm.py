"""Build, run and independently verify the original ARM display probe.

Uses only local cross Clang/LLD and the separate read-only .lab/mesa/root
runtime with qemu-arm-static/Mesa softpipe.  No GUI display is opened and no
CPU fallback is substituted for an EGL/build/runtime failure.
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from tools.display_reference import verify_display_records
from tools.display_stream import (
    DISPLAY_MAX_RECORD_BYTES,
    DisplayStreamError,
    DisplayStreamReader,
)
from tools.display_video import (
    VIDEO_FPS_DEN,
    VIDEO_FPS_NUM,
    VIDEO_FRAME_COUNT,
    VIDEO_HEIGHT,
    VIDEO_WIDTH,
    synthetic_video_frames,
    video_pixel_reference,
)
from tools.gfx_build import ROOT, tool_paths
from tools.gfx_runner import capture_command
from tools.runtime_elf import RuntimeElfError, inspect_elf

DISPLAY_ARM_SCHEMA = "entrynav-display-arm-run/v1"
DISPLAY_DETERMINISM_SCHEMA = "entrynav-display-arm-determinism/v1"
VIDEO_ARM_SCHEMA = "entrynav-display-video-arm/v1"
DISPLAY_PROBE_SOURCE = ROOT / "emulator/runtime/display/gles2_display_probe.c"
VIDEO_PROBE_SOURCE = ROOT / "emulator/runtime/display/gles2_video_probe.c"
MESA_ROOT_REL = ".lab/mesa/root"
EXPECTED_INTERP = "/lib/ld-linux-armhf.so.3"
MAX_STDERR_BYTES = 64 * 1024
EXPECTED_FRAMES = 3
EXPECTED_STDOUT_BYTES = EXPECTED_FRAMES * DISPLAY_MAX_RECORD_BYTES


class DisplayArmError(ValueError):
    """Raised when the ARM display build/run cannot proceed."""

    def __init__(self, code: str, message: str, *, missing: tuple[str, ...] = ()) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.missing = missing


@dataclass(frozen=True)
class DisplayBuildOutcome:
    status: str
    reason: str | None
    artifact_path: Path | None
    artifact_sha256: str | None
    elf: dict[str, Any] | None
    diagnostics: dict[str, Any]
    flags: list[str]
    missing_prerequisites: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "entrynav-display-arm-build/v1",
            "status": self.status,
            "reason": self.reason,
            "artifact_sha256": self.artifact_sha256,
            "elf": self.elf,
            "diagnostics": self.diagnostics,
            "flags": list(self.flags),
            "missing_prerequisites": list(self.missing_prerequisites),
        }


def _mesa_required_paths() -> tuple[str, ...]:
    return (
        "usr/include/EGL/egl.h",
        "usr/include/GLES2/gl2.h",
        "usr/lib/arm-linux-gnueabihf/libEGL.so",
        "usr/lib/arm-linux-gnueabihf/libGLESv2.so",
        "usr/lib/arm-linux-gnueabihf/dri/swrast_dri.so",
        "lib/arm-linux-gnueabihf/libc.so.6",
        "usr/share/glvnd/egl_vendor.d/50_mesa.json",
        "lib/ld-linux-armhf.so.3",
    )


def _sanitize(text: str, replacements: list[tuple[str, str]]) -> str:
    result = text
    for needle, placeholder in sorted(replacements, key=lambda item: len(item[0]), reverse=True):
        if needle:
            result = result.replace(needle, placeholder)
    if len(result) > 4000:
        result = result[-4000:]
    return result


def _run_stage(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_s: float,
    replacements: list[tuple[str, str]],
) -> dict[str, Any]:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {
            "attempted": True,
            "timed_out": True,
            "returncode": None,
            "succeeded": False,
            "stdout": "",
            "stderr": "",
        }
    except OSError as exc:
        return {
            "attempted": True,
            "timed_out": False,
            "returncode": None,
            "succeeded": False,
            "stdout": "",
            "stderr": _sanitize(f"exec_error: {exc.strerror}", replacements),
        }
    return {
        "attempted": True,
        "timed_out": False,
        "returncode": result.returncode,
        "succeeded": result.returncode == 0,
        "stdout": _sanitize(result.stdout, replacements),
        "stderr": _sanitize(result.stderr, replacements),
    }


def _host_tool_env(project_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = str(project_root / ".lab/root/usr/bin") + os.pathsep + env.get("PATH", "")
    lib_dir = str(project_root / ".lab/root/usr/lib64")
    existing = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing if existing else "")
    return env


def _build_arm_probe(
    source: Path,
    output_name: str,
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    timeout_s: float = 120.0,
) -> DisplayBuildOutcome:
    """Fresh temporary ARM build using the check-mesa flags/layout."""
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise DisplayArmError("invalid_input", "timeout_s must be positive")
    root = Path(project_root).resolve()
    mesa = Path(mesa_root) if mesa_root is not None else root / MESA_ROOT_REL
    missing = [rel for rel in _mesa_required_paths() if not (mesa / rel).exists()]
    if not mesa.is_dir():
        missing = [MESA_ROOT_REL, *_mesa_required_paths()]
    if missing:
        return DisplayBuildOutcome(
            "failed",
            "missing_mesa_prerequisites",
            None,
            None,
            None,
            {"missing": sorted(set(missing))},
            [],
            tuple(sorted(set(missing))),
        )
    if not source.is_file():
        return DisplayBuildOutcome(
            "failed", "missing_source", None, None, None, {}, [], (str(source),)
        )
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    tools = tool_paths(root)
    clang = tools["clang"]
    env = _host_tool_env(root)
    pie_flag = f"-Wl,-pie,--dynamic-linker={EXPECTED_INTERP}"
    lib = mesa / "usr/lib/arm-linux-gnueabihf"
    flags = [
        "--target=armv7-linux-gnueabihf",
        f"--sysroot={mesa}",
        "-mcpu=cortex-a9",
        "-mfpu=vfpv3-d16",
        "-mfloat-abi=hard",
        "-O2",
        "-fomit-frame-pointer",
        "-fPIE",
        "-nostdlib",
        "-fuse-ld=lld",
        pie_flag,
    ]
    artifact = work / output_name
    command = [
        clang,
        "--target=armv7-linux-gnueabihf",
        f"--sysroot={mesa}",
        "-mcpu=cortex-a9",
        "-mfpu=vfpv3-d16",
        "-mfloat-abi=hard",
        "-O2",
        "-fomit-frame-pointer",
        "-fPIE",
        "-nostdlib",
        "-fuse-ld=lld",
        pie_flag,
        str(source),
        str(lib / "libEGL.so"),
        str(lib / "libGLESv2.so"),
        str(mesa / "lib/arm-linux-gnueabihf/libc.so.6"),
        "-o",
        str(artifact),
    ]
    replacements = [
        (str(root), "<project-root>"),
        (str(work), "<temporary-path>"),
        (str(mesa), "<mesa-root>"),
    ]
    diagnostic = _run_stage(
        command, cwd=work, env=env, timeout_s=timeout_s, replacements=replacements
    )
    public_flags = [
        flag.replace(str(mesa), "<mesa-root>") for flag in flags
    ]
    diagnostics = {"compile_link": diagnostic}
    if diagnostic["timed_out"]:
        return DisplayBuildOutcome(
            "failed", "build_timeout", None, None, None, diagnostics,
            public_flags, (),
        )
    if not diagnostic.get("succeeded") or not artifact.is_file():
        return DisplayBuildOutcome(
            "failed", "compile_link_failed", None, None, None, diagnostics,
            public_flags, (),
        )
    try:
        info = inspect_elf(artifact)
    except RuntimeElfError:
        return DisplayBuildOutcome(
            "failed", "invalid_elf", None, None, None, diagnostics,
            public_flags, (),
        )
    data = artifact.read_bytes()
    elf_summary = {
        "class_bits": info.class_bits,
        "little_endian": info.little_endian,
        "machine": info.machine,
        "eabi_version": info.eabi_version,
        "float_abi": info.float_abi,
        "vfp_args": info.vfp_args,
        "interp": info.interp,
        "needed": list(info.needed),
        "sha256": info.sha256,
        "size": info.size,
    }
    verify_ok = (
        info.class_bits == 32
        and info.little_endian
        and info.machine == "EM_ARM"
        and info.eabi_version == 5
        and info.float_abi == "hard"
        and info.vfp_args == "vfp"
        and info.interp == EXPECTED_INTERP
        and "libEGL.so.1" in info.needed
        and "libGLESv2.so.2" in info.needed
        and "libc.so.6" in info.needed
    )
    if not verify_ok:
        diagnostics["verify"] = {"expected_interp": EXPECTED_INTERP}
        return DisplayBuildOutcome(
            "failed",
            "elf_contract_mismatch",
            None,
            hashlib.sha256(data).hexdigest(),
            elf_summary,
            diagnostics,
            public_flags,
            (),
        )
    return DisplayBuildOutcome(
        "built",
        None,
        artifact,
        hashlib.sha256(data).hexdigest(),
        elf_summary,
        diagnostics,
        public_flags,
        (),
    )


def build_display_probe(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    timeout_s: float = 120.0,
) -> DisplayBuildOutcome:
    return _build_arm_probe(
        DISPLAY_PROBE_SOURCE,
        "gles2_display_probe",
        work_directory,
        project_root=project_root,
        mesa_root=mesa_root,
        timeout_s=timeout_s,
    )


def build_video_probe(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    timeout_s: float = 120.0,
) -> DisplayBuildOutcome:
    return _build_arm_probe(
        VIDEO_PROBE_SOURCE,
        "gles2_video_probe",
        work_directory,
        project_root=project_root,
        mesa_root=mesa_root,
        timeout_s=timeout_s,
    )


def _qemu_env(
    *,
    mesa: Path,
    home: Path,
) -> dict[str, str]:
    lib = mesa / "usr/lib/arm-linux-gnueabihf"
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "LC_ALL": "C",
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "GALLIUM_DRIVER": "softpipe",
        "MESA_SHADER_CACHE_DISABLE": "true",
        "LIBGL_DRIVERS_PATH": str(lib / "dri"),
        "__EGL_VENDOR_LIBRARY_FILENAMES": str(
            mesa / "usr/share/glvnd/egl_vendor.d/50_mesa.json"
        ),
    }


def run_built_display_probe(
    built: DisplayBuildOutcome,
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    timeout_s: float = 60.0,
    max_output_bytes: int = EXPECTED_STDOUT_BYTES,
    max_stderr_bytes: int = MAX_STDERR_BYTES,
) -> dict[str, Any]:
    if built.status != "built" or built.artifact_path is None:
        raise DisplayArmError("not_built", "display probe build was not successful")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise DisplayArmError("invalid_input", "timeout_s must be positive")
    root = Path(project_root).resolve()
    mesa = Path(mesa_root) if mesa_root is not None else root / MESA_ROOT_REL
    tools = tool_paths(root)
    work = built.artifact_path.parent
    command = [
        tools["qemu_arm"],
        "-cpu",
        "cortex-a9",
        "-L",
        str(mesa),
        "-E",
        f"LD_LIBRARY_PATH={mesa / 'usr/lib/arm-linux-gnueabihf'}:{mesa / 'lib/arm-linux-gnueabihf'}",
        str(built.artifact_path),
    ]
    capture = capture_command(
        command,
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
        max_stderr_bytes=max_stderr_bytes,
        cwd=work,
        env=_qemu_env(mesa=mesa, home=work),
    )
    stderr = _sanitize(
        capture.stderr,
        [
            (str(work), "<temporary-path>"),
            (str(root), "<project-root>"),
            (str(mesa), "<mesa-root>"),
        ],
    )
    return {
        "returncode": capture.returncode,
        "timed_out": capture.timed_out,
        "output_limit_exceeded": capture.output_limit_exceeded,
        "stderr_limit_exceeded": capture.stderr_limit_exceeded,
        "stdout": capture.stdout,
        "stdout_length": capture.stdout_length,
        "expected_stdout_length": EXPECTED_STDOUT_BYTES,
        "max_output_bytes": max_output_bytes,
        "stderr": stderr,
    }


def validate_display_stdout(stdout: bytes) -> dict[str, Any]:
    """Decode bounded records from stdout and verify every frame pixel."""
    if len(stdout) != EXPECTED_STDOUT_BYTES:
        return {
            "ok": False,
            "status": "failed",
            "error_code": "incomplete_or_excess_output",
            "expected_stdout_length": EXPECTED_STDOUT_BYTES,
            "actual_stdout_length": len(stdout),
            "frames": [],
        }
    reader = DisplayStreamReader(io.BytesIO(stdout))
    try:
        records = tuple(reader.iter_records())
    except DisplayStreamError as exc:
        return {
            "ok": False,
            "status": "failed",
            "error_code": exc.code,
            "error": str(exc),
            "actual_stdout_length": len(stdout),
            "frames": [],
        }
    verification = verify_display_records(records)
    return verification


def run_display_validation(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    timeout_s: float = 120.0,
    include_records: bool = False,
) -> dict[str, Any]:
    """Build fresh, run under qemu/Mesa softpipe, and validate display stream."""
    started = time.monotonic()
    build = build_display_probe(
        Path(work_directory) / "build",
        project_root=project_root,
        mesa_root=mesa_root,
        timeout_s=timeout_s,
    )
    base: dict[str, Any] = {
        "schema": DISPLAY_ARM_SCHEMA,
        "build": build.to_dict(),
        "run": None,
        "verification": None,
    }
    if build.status != "built":
        base.update(
            {
                "status": "failed",
                "error_code": build.reason or "build_failed",
                "probe_executed": False,
                "elapsed_s": round(time.monotonic() - started, 6),
            }
        )
        base["build"]["diagnostics"] = build.diagnostics
        return base
    run = run_built_display_probe(
        build,
        project_root=project_root,
        mesa_root=mesa_root,
        timeout_s=min(timeout_s, 60.0),
    )
    run_public = {key: value for key, value in run.items() if key != "stdout"}
    if run["timed_out"]:
        status, error_code = "failed", "timeout"
        verification = None
    elif run["output_limit_exceeded"]:
        status, error_code = "failed", "output_limit"
        verification = None
    elif run["returncode"] != 0:
        status, error_code = "failed", "runtime_error"
        verification = None
    else:
        verification = validate_display_stdout(run["stdout"])
        status = "passed" if verification["ok"] else "failed"
        error_code = None if verification["ok"] else verification.get(
            "error_code", "pixel_or_layout_mismatch"
        )
    base.update(
        {
            "status": status,
            "error_code": error_code,
            "probe_executed": True,
            "run": run_public,
            "verification": verification,
            "probe_artifact_sha256": build.artifact_sha256,
            "elapsed_s": round(time.monotonic() - started, 6),
        }
    )
    if include_records and verification is not None and verification.get("ok"):
        base["records"] = tuple(
            DisplayStreamReader(io.BytesIO(run["stdout"])).iter_records()
        )
    return base


def run_fresh_display_validation(
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    temp_root: str | Path | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(
        prefix="entrynav-display-arm-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        return run_display_validation(
            folder,
            project_root=project_root,
            mesa_root=mesa_root,
            timeout_s=timeout_s,
        )


def check_display_determinism(
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    temp_root: str | Path | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Two fresh temp builds/runs; compare complete lengths and frame hashes."""
    with tempfile.TemporaryDirectory(
        prefix="entrynav-display-det-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        base = Path(folder)
        first = run_display_validation(
            base / "run-a",
            project_root=project_root,
            mesa_root=mesa_root,
            timeout_s=timeout_s,
        )
        second = run_display_validation(
            base / "run-b",
            project_root=project_root,
            mesa_root=mesa_root,
            timeout_s=timeout_s,
        )
        first_hashes = [
            frame.get("frame_sha256")
            for frame in (first.get("verification") or {}).get("frames", [])
        ]
        second_hashes = [
            frame.get("frame_sha256")
            for frame in (second.get("verification") or {}).get("frames", [])
        ]
        checks = {
            "both_passed": first["status"] == "passed" and second["status"] == "passed",
            "stdout_lengths_complete": (
                (first.get("run") or {}).get("stdout_length") == EXPECTED_STDOUT_BYTES
                and (second.get("run") or {}).get("stdout_length") == EXPECTED_STDOUT_BYTES
            ),
            "frame_hashes_equal": first_hashes == second_hashes and len(first_hashes) == 3,
            "artifact_sha256_equal": first.get("probe_artifact_sha256")
            == second.get("probe_artifact_sha256")
            and first.get("probe_artifact_sha256") is not None,
        }
        return {
            "schema": DISPLAY_DETERMINISM_SCHEMA,
            "status": "passed" if all(checks.values()) else "failed",
            "checks": checks,
            "first": {
                "status": first["status"],
                "error_code": first.get("error_code"),
                "frame_hashes": first_hashes,
                "stdout_length": (first.get("run") or {}).get("stdout_length"),
                "artifact_sha256": first.get("probe_artifact_sha256"),
            },
            "second": {
                "status": second["status"],
                "error_code": second.get("error_code"),
                "frame_hashes": second_hashes,
                "stdout_length": (second.get("run") or {}).get("stdout_length"),
                "artifact_sha256": second.get("probe_artifact_sha256"),
            },
        }


class _BoundedPipeReader(threading.Thread):
    def __init__(self, stream: Any, limit: int, process: Any, kill_event: threading.Event) -> None:
        super().__init__(daemon=True)
        self.stream = stream
        self.limit = limit
        self.process = process
        self.kill_event = kill_event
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
                    if self.process.poll() is None:
                        self.process.kill()
                    break
                if len(chunk) > remaining:
                    self.chunks.append(chunk[:remaining])
                    self.total += remaining
                    self.exceeded = True
                    self.kill_event.set()
                    if self.process.poll() is None:
                        self.process.kill()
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


def _capture_with_input(
    command: list[str],
    input_data: bytes,
    *,
    timeout_s: float,
    max_output_bytes: int,
    max_stderr_bytes: int,
    cwd: Path,
    env: dict[str, str],
) -> dict[str, Any]:
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
    )
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    kill_event = threading.Event()
    out_reader = _BoundedPipeReader(process.stdout, max_output_bytes, process, kill_event)
    err_reader = _BoundedPipeReader(process.stderr, max_stderr_bytes, process, kill_event)

    def write_input() -> None:
        try:
            view = memoryview(input_data)
            offset = 0
            while offset < len(view):
                chunk = view[offset : offset + 65536]
                process.stdin.write(chunk)
                offset += len(chunk)
            process.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            try:
                process.stdin.close()
            except OSError:
                pass

    writer = threading.Thread(target=write_input, daemon=True)
    out_reader.start()
    err_reader.start()
    writer.start()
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
        writer.join(timeout=5)
    return {
        "returncode": process.returncode,
        "timed_out": timed_out,
        "output_limit_exceeded": out_reader.exceeded,
        "stderr_limit_exceeded": err_reader.exceeded,
        "stdout": b"".join(out_reader.chunks),
        "stdout_length": out_reader.total,
        "stderr": b"".join(err_reader.chunks).decode("utf-8", "replace"),
    }


def run_built_video_probe(
    built: DisplayBuildOutcome,
    input_frames: tuple[bytes, ...] | list[bytes],
    *,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    timeout_s: float = 90.0,
    max_output_bytes: int = EXPECTED_STDOUT_BYTES,
    max_stderr_bytes: int = MAX_STDERR_BYTES,
) -> dict[str, Any]:
    if built.status != "built" or built.artifact_path is None:
        raise DisplayArmError("not_built", "video probe build was not successful")
    if len(input_frames) != VIDEO_FRAME_COUNT:
        raise DisplayArmError("invalid_input", "video probe expects exactly 3 input frames")
    frame_bytes = VIDEO_WIDTH * VIDEO_HEIGHT * 4
    if any(len(frame) != frame_bytes for frame in input_frames):
        raise DisplayArmError("invalid_input", "input frame dimensions mismatch")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise DisplayArmError("invalid_input", "timeout_s must be positive")
    root = Path(project_root).resolve()
    mesa = Path(mesa_root) if mesa_root is not None else root / MESA_ROOT_REL
    tools = tool_paths(root)
    work = built.artifact_path.parent
    command = [
        tools["qemu_arm"],
        "-cpu",
        "cortex-a9",
        "-L",
        str(mesa),
        "-E",
        f"LD_LIBRARY_PATH={mesa / 'usr/lib/arm-linux-gnueabihf'}:{mesa / 'lib/arm-linux-gnueabihf'}",
        str(built.artifact_path),
    ]
    result = _capture_with_input(
        command,
        b"".join(input_frames),
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
        max_stderr_bytes=max_stderr_bytes,
        cwd=work,
        env=_qemu_env(mesa=mesa, home=work),
    )
    stderr = _sanitize(
        result["stderr"],
        [
            (str(work), "<temporary-path>"),
            (str(root), "<project-root>"),
            (str(mesa), "<mesa-root>"),
        ],
    )
    return {
        "returncode": result["returncode"],
        "timed_out": result["timed_out"],
        "output_limit_exceeded": result["output_limit_exceeded"],
        "stderr_limit_exceeded": result["stderr_limit_exceeded"],
        "stdout": result["stdout"],
        "stdout_length": result["stdout_length"],
        "expected_stdout_length": EXPECTED_STDOUT_BYTES,
        "input_bytes": len(b"".join(input_frames)),
        "max_output_bytes": max_output_bytes,
        "stderr": stderr,
    }


VIDEO_SAMPLE_POINTS = (
    (0, 0),
    (799, 0),
    (0, 479),
    (799, 479),
    (10, 10),
    (790, 10),
    (10, 470),
    (790, 470),
    (220, 60),
    (300, 128),
    (650, 350),
)


def validate_video_stdout(
    stdout: bytes, input_frames: tuple[bytes, ...] | list[bytes]
) -> dict[str, Any]:
    """Validate uploaded texture frames against independent samples/final frame."""
    if len(input_frames) != VIDEO_FRAME_COUNT:
        raise DisplayArmError("invalid_input", "expected 3 input frames")
    if len(stdout) != EXPECTED_STDOUT_BYTES:
        return {
            "ok": False,
            "status": "failed",
            "pipeline_stage": "arm_gles2_texture_render",
            "error_code": "incomplete_or_excess_output",
            "expected_stdout_length": EXPECTED_STDOUT_BYTES,
            "actual_stdout_length": len(stdout),
            "frames": [],
        }
    reader = DisplayStreamReader(io.BytesIO(stdout))
    try:
        records = tuple(reader.iter_records())
    except DisplayStreamError as exc:
        return {
            "ok": False,
            "status": "failed",
            "pipeline_stage": "arm_gles2_texture_render",
            "error_code": exc.code,
            "error": str(exc),
            "frames": [],
        }
    frame_reports: list[dict[str, Any]] = []
    all_ok = len(records) == VIDEO_FRAME_COUNT
    for index, expected_input in enumerate(input_frames):
        if index >= len(records):
            all_ok = False
            frame_reports.append({"sequence": index, "ok": False, "error_code": "missing_frame"})
            continue
        record = records[index]
        frame_hashes_ok = record.frame_sha256 == hashlib.sha256(expected_input).hexdigest()
        exact_match = record.pixels == expected_input
        layout_ok = (
            record.sequence == index
            and record.pts_fraction == Fraction(index * VIDEO_FPS_DEN, VIDEO_FPS_NUM)
            and record.width == VIDEO_WIDTH
            and record.height == VIDEO_HEIGHT
            and record.row_stride == VIDEO_WIDTH * 4
            and record.origin_x == 0
            and record.origin_y == 0
            and len(record.pixels) == len(expected_input)
        )
        sample_reports = []
        for sample_index, (sx, sy) in enumerate(VIDEO_SAMPLE_POINTS):
            marker_x = 80 + index * 250
            if sample_index == 9:
                sx = marker_x + 10
                sy = 210
            expected_rgba = video_pixel_reference(sx, sy, index)
            offset = (sy * VIDEO_WIDTH + sx) * 4
            actual_rgba = (
                tuple(record.pixels[offset : offset + 4])
                if len(record.pixels) == len(expected_input)
                else None
            )
            sample_reports.append(
                {
                    "x": sx,
                    "y": sy,
                    "expected": list(expected_rgba),
                    "actual": list(actual_rgba) if actual_rgba is not None else None,
                    "matches": actual_rgba == expected_rgba,
                }
            )
        channel_order_ok = bool(
            len(record.pixels) == len(expected_input)
            and tuple(record.pixels[0:4]) == video_pixel_reference(0, 0, index)
            and tuple(record.pixels[(0 * VIDEO_WIDTH + 720) * 4 : (0 * VIDEO_WIDTH + 720) * 4 + 4])
            == video_pixel_reference(720, 0, index)
        )
        orientation_ok = bool(
            len(record.pixels) == len(expected_input)
            and tuple(record.pixels[0:4]) == video_pixel_reference(0, 0, index)
            and tuple(record.pixels[(479 * VIDEO_WIDTH) * 4 : (479 * VIDEO_WIDTH) * 4 + 4])
            == video_pixel_reference(0, 479, index)
        )
        samples_ok = all(sample["matches"] for sample in sample_reports)
        frame_ok = bool(
            layout_ok
            and exact_match
            and frame_hashes_ok
            and samples_ok
            and channel_order_ok
            and orientation_ok
        )
        all_ok = all_ok and frame_ok
        frame_reports.append(
            {
                "sequence": record.sequence,
                "pts_rational": f"{record.pts_numerator}/{record.pts_denominator}",
                "pts_fraction": str(record.pts_fraction),
                "layout_ok": layout_ok,
                "exact_match": exact_match,
                "frame_sha256": record.frame_sha256,
                "expected_sha256": hashlib.sha256(expected_input).hexdigest(),
                "samples_ok": samples_ok,
                "samples": sample_reports,
                "channel_order_ok": channel_order_ok,
                "orientation_ok": orientation_ok,
                "stride_ok": record.row_stride == VIDEO_WIDTH * 4 and len(record.pixels) == VIDEO_WIDTH * VIDEO_HEIGHT * 4,
                "ok": frame_ok,
            }
        )
    final_frame_match = bool(
        len(records) == VIDEO_FRAME_COUNT
        and len(input_frames) == VIDEO_FRAME_COUNT
        and records[-1].pixels == input_frames[-1]
    )
    all_ok = all_ok and final_frame_match
    return {
        "ok": all_ok,
        "status": "passed" if all_ok else "failed",
        "pipeline_stage": "arm_gles2_texture_render",
        "error_code": None if all_ok else "video_pixel_or_layout_mismatch",
        "frame_count": len(records),
        "expected_frame_count": VIDEO_FRAME_COUNT,
        "dimensions": {"width": VIDEO_WIDTH, "height": VIDEO_HEIGHT},
        "stride": VIDEO_WIDTH * 4,
        "origin": "top-left",
        "texture_filter": "GL_NEAREST",
        "final_frame_match": final_frame_match,
        "frames": frame_reports,
    }


def run_video_validation(
    work_directory: str | Path,
    *,
    input_frames: tuple[bytes, ...] | list[bytes] | None = None,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Build fresh video texture probe, run via qemu/Mesa and validate frames."""
    started = time.monotonic()
    frames = tuple(input_frames) if input_frames is not None else synthetic_video_frames()
    build = build_video_probe(
        Path(work_directory) / "build",
        project_root=project_root,
        mesa_root=mesa_root,
        timeout_s=timeout_s,
    )
    base: dict[str, Any] = {
        "schema": VIDEO_ARM_SCHEMA,
        "pipeline_stage": "arm_gles2_texture_render",
        "build": build.to_dict(),
        "run": None,
        "verification": None,
    }
    if build.status != "built":
        base.update(
            {
                "status": "failed",
                "error_code": build.reason or "build_failed",
                "probe_executed": False,
                "elapsed_s": round(time.monotonic() - started, 6),
            }
        )
        return base
    run = run_built_video_probe(
        build,
        frames,
        project_root=project_root,
        mesa_root=mesa_root,
        timeout_s=min(timeout_s, 90.0),
    )
    run_public = {key: value for key, value in run.items() if key != "stdout"}
    if run["timed_out"]:
        status, error_code, verification = "failed", "timeout", None
    elif run["output_limit_exceeded"]:
        status, error_code, verification = "failed", "output_limit", None
    elif run["returncode"] != 0:
        status, error_code, verification = "failed", "runtime_error", None
    else:
        verification = validate_video_stdout(run["stdout"], frames)
        status = "passed" if verification["ok"] else "failed"
        error_code = None if verification["ok"] else verification.get(
            "error_code", "video_pixel_or_layout_mismatch"
        )
    base.update(
        {
            "status": status,
            "error_code": error_code,
            "probe_executed": True,
            "run": run_public,
            "verification": verification,
            "probe_artifact_sha256": build.artifact_sha256,
            "elapsed_s": round(time.monotonic() - started, 6),
        }
    )
    return base


def run_fresh_video_validation(
    *,
    input_frames: tuple[bytes, ...] | list[bytes] | None = None,
    project_root: str | Path = ROOT,
    mesa_root: str | Path | None = None,
    temp_root: str | Path | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(
        prefix="entrynav-display-video-arm-",
        dir=str(temp_root) if temp_root is not None else None,
    ) as folder:
        return run_video_validation(
            folder,
            input_frames=input_frames,
            project_root=project_root,
            mesa_root=mesa_root,
            timeout_s=timeout_s,
        )
