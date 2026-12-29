"""Optional headless synthetic graphics smoke probe and prerequisite detector.

The probe uses surfaceless EGL/GLES2 offscreen rendering only and requires
observable readback evidence.  If local headers/libraries are absent, the
check reports exact missing prerequisites and skips the probe.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable

from tools.runtime_sysroot import SysrootError, SysrootResolver

SCHEMA = "entrynav-graphics-prereqs/v1"
REQUIRED_HEADERS = ("EGL/egl.h", "GLES2/gl2.h")
REQUIRED_LIBRARIES = ("libEGL.so", "libGLESv2.so")
X11_XCB_LIBRARIES = ("libX11.so.6", "libxcb.so.1")
EVIDENCE_RE = re.compile(
    r"^GRAPHICS offscreen=egl_gles2 width=(?P<width>\d+) height=(?P<height>\d+) "
    r"pixel=(?P<pixel>[0-9a-f]{8}) checksum=(?P<checksum>[0-9a-f]{8})$"
)


def fnv1a(data: bytes) -> int:
    value = 2166136261
    for byte in data:
        value ^= byte
        value = (value * 16777619) & 0xFFFFFFFF
    return value


def expected_checksum() -> int:
    return fnv1a(bytes([64, 128, 192, 255]) * 16)


def parse_graphics_evidence(text: str) -> dict[str, Any] | None:
    """Validate the observable rendering evidence line, or return None."""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("GRAPHICS "):
            continue
        match = EVIDENCE_RE.fullmatch(line)
        if not match:
            continue
        if (
            int(match.group("width")) != 4
            or int(match.group("height")) != 4
            or match.group("pixel") != "4080c0ff"
            or int(match.group("checksum"), 16) != expected_checksum()
        ):
            continue
        return {
            "line": line,
            "width": 4,
            "height": 4,
            "pixel": match.group("pixel"),
            "checksum": match.group("checksum"),
            "checksum_value": int(match.group("checksum"), 16),
        }
    return None


def inspect_graphics_prerequisites(
    include_dirs: Iterable[str | Path],
    library_dirs: Iterable[str | Path],
) -> dict[str, Any]:
    include_paths = [Path(path) for path in include_dirs]
    library_paths = [Path(path) for path in library_dirs]
    present_headers: list[str] = []
    missing_headers: list[str] = []
    for header in REQUIRED_HEADERS:
        if any((directory / header).is_file() for directory in include_paths):
            present_headers.append(header)
        else:
            missing_headers.append(header)
    present_libraries: list[str] = []
    missing_libraries: list[str] = []
    for library in (*REQUIRED_LIBRARIES, *X11_XCB_LIBRARIES):
        if any((directory / library).is_file() for directory in library_paths):
            present_libraries.append(library)
        else:
            missing_libraries.append(library)
    x11_present = [name for name in X11_XCB_LIBRARIES if name in present_libraries]
    x11_missing = [name for name in X11_XCB_LIBRARIES if name in missing_libraries]
    required_libraries_present = all(
        name in present_libraries for name in REQUIRED_LIBRARIES
    )
    return {
        "schema": SCHEMA,
        "required_headers": list(REQUIRED_HEADERS),
        "required_libraries": list(REQUIRED_LIBRARIES),
        "present_headers": present_headers,
        "missing_headers": missing_headers,
        "present_libraries": present_libraries,
        "missing_libraries": missing_libraries,
        "x11_xcb_present": x11_present,
        "x11_xcb_missing": x11_missing,
        "available": not missing_headers and required_libraries_present,
    }


def _find_sysroot_loader(sysroot: Path) -> Path | None:
    resolver = SysrootResolver(sysroot)
    for guest_path in ("/lib/ld-linux.so.3", "/lib/ld-linux-armhf.so.3"):
        try:
            resolution = resolver.resolve(guest_path)
        except SysrootError:
            continue
        if resolution.host_path.is_file():
            return resolution.host_path
    return None


def graphics_smoke(
    project_root: str | Path,
    sysroot: str | Path,
    include_dirs: Iterable[str | Path],
    library_dirs: Iterable[str | Path],
    *,
    work_directory: str | Path | None = None,
    timeout_s: int = 20,
) -> dict[str, Any]:
    """Build/run the optional probe only when prerequisites are present."""
    root = Path(project_root)
    sysroot_path = Path(sysroot)
    include_paths = [Path(path) for path in include_dirs]
    library_paths = [Path(path) for path in library_dirs]
    prerequisites = inspect_graphics_prerequisites(include_paths, library_paths)
    if not prerequisites["available"]:
        return {
            "status": "skipped",
            "reason": "missing graphics prerequisites",
            "prerequisites": prerequisites,
            "evidence": None,
        }
    loader = _find_sysroot_loader(sysroot_path)
    if loader is None:
        return {
            "status": "skipped",
            "reason": "sysroot has no synthetic guest loader",
            "prerequisites": prerequisites,
            "evidence": None,
        }
    toolchain = root / ".lab/root/usr/bin"
    clang = toolchain / "clang"
    lld = toolchain / "ld.lld"
    qemu = toolchain / "qemu-arm-static"
    if not clang.exists():
        clang = shutil.which("clang")  # type: ignore[assignment]
    if not lld.exists():
        lld = shutil.which("ld.lld")  # type: ignore[assignment]
    if not qemu.exists():
        qemu = shutil.which("qemu-arm-static")  # type: ignore[assignment]
    if not clang or not lld or not qemu:
        return {
            "status": "skipped",
            "reason": "missing clang/ld.lld/qemu-arm-static",
            "prerequisites": prerequisites,
            "evidence": None,
        }
    library_paths_found: dict[str, Path] = {}
    for name in REQUIRED_LIBRARIES:
        for directory in library_paths:
            candidate = directory / name
            if candidate.is_file():
                library_paths_found[name] = candidate
                break
    if len(library_paths_found) != len(REQUIRED_LIBRARIES):
        return {
            "status": "skipped",
            "reason": "required library path unavailable",
            "prerequisites": prerequisites,
            "evidence": None,
        }
    temporary: tempfile.TemporaryDirectory[str] | None = None
    if work_directory is None:
        temporary = tempfile.TemporaryDirectory(prefix="entrynav-graphics-")
        work = Path(temporary.name)
    else:
        work = Path(work_directory)
        work.mkdir(parents=True, exist_ok=True)
    try:
        env = os.environ.copy()
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        env["PATH"] = str(toolchain) + os.pathsep + env.get("PATH", "")
        lib_dir = str(root / ".lab/root/usr/lib64")
        existing_lib = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing_lib if existing_lib else "")

        obj = work / "graphics_probe.o"
        probe = work / "graphics_probe"
        compile_cmd = [
            str(clang),
            "--target=armv7-linux-gnueabihf",
            "-mcpu=cortex-a9",
            "-mfpu=vfpv3-d16",
            "-mfloat-abi=hard",
            "-fPIE",
            "-nostdlib",
            "-ffreestanding",
            "-fno-builtin",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            "-c",
            str(root / "emulator/runtime/graphics_probe.c"),
            "-o",
            str(obj),
        ]
        for directory in include_paths:
            compile_cmd.extend(["-I", str(directory)])
        compiled = subprocess.run(
            compile_cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if compiled.returncode != 0:
            return {
                "status": "failed",
                "reason": "compile failed",
                "prerequisites": prerequisites,
                "error": compiled.stderr[-2000:],
                "evidence": None,
            }
        linked = subprocess.run(
            [
                str(lld),
                "-pie",
                "--dynamic-linker=/lib/ld-linux.so.3",
                "-o",
                str(probe),
                str(obj),
                *(str(library_paths_found[name]) for name in REQUIRED_LIBRARIES),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if linked.returncode != 0:
            return {
                "status": "failed",
                "reason": "link failed",
                "prerequisites": prerequisites,
                "error": linked.stderr[-2000:],
                "evidence": None,
            }
        try:
            run = subprocess.run(
                [str(qemu), "-L", str(sysroot_path), str(probe)],
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {
                "status": "failed",
                "reason": "probe timeout",
                "prerequisites": prerequisites,
                "evidence": None,
            }
        evidence = parse_graphics_evidence(run.stdout)
        if run.returncode != 0 or evidence is None:
            return {
                "status": "failed",
                "reason": "missing or invalid rendering evidence",
                "prerequisites": prerequisites,
                "returncode": run.returncode,
                "stdout": run.stdout[-2000:],
                "stderr": run.stderr[-2000:],
                "evidence": None,
            }
        return {
            "status": "passed",
            "reason": "observable offscreen pixel evidence",
            "prerequisites": prerequisites,
            "returncode": run.returncode,
            "evidence": evidence,
        }
    finally:
        if temporary is not None:
            temporary.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.runtime_graphics",
        description="Inspect optional headless graphics prerequisites.",
    )
    parser.add_argument("--include-dir", action="append", dest="include_dirs", default=[])
    parser.add_argument("--library-dir", action="append", dest="library_dirs", default=[])
    args = parser.parse_args(argv)
    result = inspect_graphics_prerequisites(args.include_dirs, args.library_dirs)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
