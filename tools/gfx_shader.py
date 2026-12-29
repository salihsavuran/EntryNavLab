"""Original headless GLES2 shader draw probe build/reference helpers.

No display server, GPU device access or proprietary shim is used.  Building is
performed in a caller-provided temporary directory; no built artifact is
stored in the repository.  Runtime execution is gated separately by DS-75.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from tools.gfx_build import (
    CPU_BUILD_FLAGS,
    ROOT,
    SOURCE_DIR,
    tool_environment,
    tool_paths,
)
from tools.runtime_elf import RuntimeElfError, inspect_elf

SHADER_PROBE_SOURCE = SOURCE_DIR / "gles2_shader_probe.c"
SHADER_WIDTH = 16
SHADER_HEIGHT = 16
SHADER_PATTERN = "asymmetric_quadrants_v1"
SHADER_LINK_NAMES = ("libEGL.so", "libGLESv2.so")
SHADER_RUNTIME_SONAMES = ("libEGL.so.1", "libGLESv2.so.2")
EXPECTED_INTERP = "/lib/ld-linux-armhf.so.3"
LINK_FLAGS = ("-pie", f"--dynamic-linker={EXPECTED_INTERP}")

SHADER_SAMPLES: tuple[tuple[int, int, tuple[int, int, int, int]], ...] = (
    (2, 2, (255, 0, 0, 255)),
    (11, 2, (0, 255, 0, 255)),
    (2, 11, (0, 0, 255, 255)),
    (11, 11, (255, 255, 0, 255)),
    (14, 14, (255, 0, 255, 255)),
)
SHADER_EVIDENCE_RE = re.compile(
    r"^SHADER offscreen=egl_gles2 width=16 height=16 samples=5 "
    r"checksum=(?P<checksum>[0-9a-f]{8}) pattern=asymmetric_quadrants_v1$"
)
SHADER_ERROR_RE = re.compile(r"^SHADER error=(?P<error>[A-Za-z0-9_]+)(?: (?P<detail>.*))?$")


class GfxShaderError(ValueError):
    """Raised for invalid shader probe inputs or reference data."""


@dataclass(frozen=True)
class ShaderCompileOutcome:
    status: str
    reason: str | None
    artifact_path: Path | None
    artifact_sha256: str | None
    elf: dict[str, Any] | None
    diagnostics: dict[str, Any]
    compile_flags: list[str]
    link_flags: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "entrynav-gfx-shader-build/v1",
            "status": self.status,
            "reason": self.reason,
            "artifact_sha256": self.artifact_sha256,
            "elf": self.elf,
            "diagnostics": self.diagnostics,
            "compile_flags": list(self.compile_flags),
            "link_flags": list(self.link_flags),
        }


def fnv1a(data: bytes) -> int:
    value = 2166136261
    for byte in data:
        value ^= byte
        value = (value * 16777619) & 0xFFFFFFFF
    return value


def expected_pixel(x: int, y: int, width: int = SHADER_WIDTH, height: int = SHADER_HEIGHT) -> tuple[int, int, int, int]:
    """Independent GLES2 fragment-shader pattern reference (bottom-up rows)."""
    if isinstance(x, bool) or not isinstance(x, int) or not 0 <= x < width:
        raise GfxShaderError("x outside shader framebuffer")
    if isinstance(y, bool) or not isinstance(y, int) or not 0 <= y < height:
        raise GfxShaderError("y outside shader framebuffer")
    if width < 1 or height < 1:
        raise GfxShaderError("shader dimensions must be positive")
    u = (x + 0.5) / width
    v = (y + 0.5) / height
    if u > 0.75 and v > 0.75:
        return 255, 0, 255, 255
    if u < 0.5:
        return (255, 0, 0, 255) if v < 0.5 else (0, 0, 255, 255)
    return (0, 255, 0, 255) if v < 0.5 else (255, 255, 0, 255)


def expected_shader_rgba(
    width: int = SHADER_WIDTH, height: int = SHADER_HEIGHT
) -> bytes:
    pixels = bytearray(width * height * 4)
    offset = 0
    for y in range(height):
        for x in range(width):
            pixels[offset : offset + 4] = bytes(expected_pixel(x, y, width, height))
            offset += 4
    return bytes(pixels)


def expected_shader_checksum() -> int:
    return fnv1a(expected_shader_rgba())


def parse_shader_evidence(text: str) -> dict[str, Any] | None:
    """Validate the single observable shader evidence line or return None."""
    if not isinstance(text, str):
        return None
    expected_checksum = expected_shader_checksum()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("SHADER "):
            continue
        match = SHADER_EVIDENCE_RE.fullmatch(line)
        if match is None:
            continue
        if int(match.group("checksum"), 16) != expected_checksum:
            continue
        return {
            "line": line,
            "offscreen": "egl_gles2",
            "width": SHADER_WIDTH,
            "height": SHADER_HEIGHT,
            "samples": len(SHADER_SAMPLES),
            "pattern": SHADER_PATTERN,
            "checksum": match.group("checksum"),
            "checksum_value": expected_checksum,
            "checksum_matches_reference": True,
        }
    return None


def parse_shader_error(text: str) -> dict[str, Any] | None:
    """Return the last structured SHADER error line if present."""
    found: dict[str, Any] | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        match = SHADER_ERROR_RE.fullmatch(line)
        if match:
            found = {
                "line": line,
                "error": match.group("error"),
                "detail": match.group("detail") or "",
            }
    return found


def verify_interior_samples(pixels: bytes, *, tolerance: int = 1) -> dict[str, Any]:
    """Check the five interior sample pixels and report reference checksum."""
    if not isinstance(pixels, (bytes, bytearray, memoryview)):
        raise GfxShaderError("pixels must be bytes-like")
    expected = expected_shader_rgba()
    if len(pixels) != len(expected):
        return {
            "ok": False,
            "error": "pixel_length",
            "expected_length": len(expected),
            "actual_length": len(pixels),
            "samples": [],
        }
    sample_results = []
    all_ok = True
    for x, y, expected_rgba in SHADER_SAMPLES:
        offset = (y * SHADER_WIDTH + x) * 4
        actual = tuple(pixels[offset : offset + 4])
        matches = all(
            abs(actual[index] - expected_rgba[index]) <= tolerance
            for index in range(4)
        )
        interior = 1 <= x <= SHADER_WIDTH - 2 and 1 <= y <= SHADER_HEIGHT - 2
        sample_results.append(
            {
                "x": x,
                "y": y,
                "interior": interior,
                "expected": list(expected_rgba),
                "actual": list(actual),
                "matches": matches,
            }
        )
        all_ok = all_ok and matches and interior
    return {
        "ok": all_ok,
        "tolerance": tolerance,
        "samples": sample_results,
        "reference_checksum": expected_shader_checksum(),
        "actual_checksum": fnv1a(bytes(pixels)),
        "checksum_matches": fnv1a(bytes(pixels)) == expected_shader_checksum(),
    }


def _sanitize_text(text: str, replacements: list[tuple[str, str]]) -> str:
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
    label: str,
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
    except subprocess.TimeoutExpired as exc:
        return {
            "attempted": True,
            "stage": label,
            "timed_out": True,
            "returncode": None,
            "stdout": _sanitize_text((exc.stdout or ""), replacements)
            if isinstance(exc.stdout, str)
            else "",
            "stderr": _sanitize_text((exc.stderr or ""), replacements)
            if isinstance(exc.stderr, str)
            else "",
        }
    except OSError as exc:
        return {
            "attempted": True,
            "stage": label,
            "timed_out": False,
            "returncode": None,
            "stdout": "",
            "stderr": _sanitize_text(f"cannot execute tool: {exc.strerror}", replacements),
        }
    return {
        "attempted": True,
        "stage": label,
        "timed_out": False,
        "returncode": result.returncode,
        "succeeded": result.returncode == 0,
        "stdout": _sanitize_text(result.stdout, replacements),
        "stderr": _sanitize_text(result.stderr, replacements),
    }


def _find_link_inputs(library_dirs: list[Path]) -> tuple[dict[str, Path], list[str]]:
    found: dict[str, Path] = {}
    missing: list[str] = []
    for name in SHADER_LINK_NAMES:
        match = None
        for directory in library_dirs:
            candidate = directory / name
            if candidate.is_file():
                match = candidate
                break
        if match is None:
            missing.append(name)
        else:
            found[name] = match
    return found, missing


def compile_shader_probe(
    work_directory: str | Path,
    *,
    include_dirs: Iterable[str | Path] = (),
    library_dirs: Iterable[str | Path] = (),
    project_root: str | Path = ROOT,
    timeout_s: float = 30.0,
    tool_overrides: dict[str, str] | None = None,
) -> ShaderCompileOutcome:
    """Compile/link the original GLES2 probe and capture bounded diagnostics."""
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise GfxShaderError("timeout_s must be a positive number")
    root = Path(project_root)
    includes = [Path(path) for path in include_dirs]
    libraries = [Path(path) for path in library_dirs]
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    tools = tool_paths(root)
    if tool_overrides:
        tools.update({str(k): str(v) for k, v in tool_overrides.items()})
    env = tool_environment(root)
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    replacements = [
        (str(root), "<project-root>"),
        (str(work), "<temporary-path>"),
    ]
    for index, path in enumerate(includes):
        replacements.append((str(path), f"<include-dir-{index}>"))
    for index, path in enumerate(libraries):
        replacements.append((str(path), f"<library-dir-{index}>"))

    object_path = work / "gles2_shader_probe.o"
    artifact_path = work / "gles2_shader_probe"
    compile_command = [
        tools["clang"],
        *CPU_BUILD_FLAGS,
        "-Wall",
        "-Wextra",
    ]
    for directory in includes:
        compile_command.extend(["-I", str(directory)])
    compile_command.extend(["-c", str(SHADER_PROBE_SOURCE), "-o", str(object_path)])
    compile_flags = [
        *CPU_BUILD_FLAGS,
        "-Wall",
        "-Wextra",
        *(f"-I<include-dir-{index}>" for index in range(len(includes))),
    ]
    compile_diag = _run_stage(
        compile_command,
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="compile",
        replacements=replacements,
    )
    diagnostics: dict[str, Any] = {"compile": compile_diag, "link": None}
    if compile_diag["timed_out"]:
        return ShaderCompileOutcome(
            "compile_failed",
            "compile_timeout",
            None,
            None,
            None,
            diagnostics,
            compile_flags,
            list(LINK_FLAGS),
        )
    if not compile_diag.get("succeeded"):
        return ShaderCompileOutcome(
            "compile_failed",
            "compile_error",
            None,
            None,
            None,
            diagnostics,
            compile_flags,
            list(LINK_FLAGS),
        )

    found_libs, missing_libs = _find_link_inputs(libraries)
    link_command = [
        tools["ld_lld"],
        *LINK_FLAGS,
        "-o",
        str(artifact_path),
        str(object_path),
        *(str(found_libs[name]) for name in SHADER_LINK_NAMES if name in found_libs),
    ]
    link_diag = _run_stage(
        link_command,
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="link",
        replacements=replacements,
    )
    link_diag["missing_link_inputs"] = list(missing_libs)
    diagnostics["link"] = link_diag
    if link_diag["timed_out"]:
        return ShaderCompileOutcome(
            "link_failed",
            "link_timeout",
            None,
            None,
            None,
            diagnostics,
            compile_flags,
            list(LINK_FLAGS),
        )
    if not link_diag.get("succeeded"):
        return ShaderCompileOutcome(
            "link_failed",
            "link_error",
            None,
            None,
            None,
            diagnostics,
            compile_flags,
            list(LINK_FLAGS),
        )
    try:
        info = inspect_elf(artifact_path)
    except RuntimeElfError:
        return ShaderCompileOutcome(
            "verify_failed",
            "invalid_elf",
            None,
            None,
            None,
            diagnostics,
            compile_flags,
            list(LINK_FLAGS),
        )
    data = artifact_path.read_bytes()
    elf_summary = {
        "class_bits": info.class_bits,
        "little_endian": info.little_endian,
        "machine": info.machine,
        "eabi_version": info.eabi_version,
        "float_abi": info.float_abi,
        "vfp_args": info.vfp_args,
        "interp": info.interp,
        "soname": info.soname,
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
        and all(soname in info.needed for soname in SHADER_RUNTIME_SONAMES)
    )
    if not verify_ok:
        diagnostics["verify"] = {
            "expected_interp": EXPECTED_INTERP,
            "expected_needed": list(SHADER_RUNTIME_SONAMES),
            "observed": elf_summary,
        }
        return ShaderCompileOutcome(
            "verify_failed",
            "elf_contract_mismatch",
            None,
            hashlib.sha256(data).hexdigest(),
            elf_summary,
            diagnostics,
            compile_flags,
            list(LINK_FLAGS),
        )
    return ShaderCompileOutcome(
        "built",
        None,
        artifact_path,
        hashlib.sha256(data).hexdigest(),
        elf_summary,
        diagnostics,
        compile_flags,
        list(LINK_FLAGS),
    )
