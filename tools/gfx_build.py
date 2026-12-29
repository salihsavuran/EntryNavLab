"""Build and statically inspect original synthetic ARM graphics probes in temp.

No built object is stored in the repository.  Only local Clang/LLD/readelf and
the original sources under emulator/runtime/gfx/ are used.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.gfx_frame import MAX_HEIGHT, MAX_WIDTH
from tools.runtime_elf import RuntimeElfError, inspect_elf

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "emulator/runtime/gfx"
CPU_PROBE_SOURCE = SOURCE_DIR / "cpu_probe.c"
HANG_PROBE_SOURCE = SOURCE_DIR / "hang_probe.c"
FLOOD_PROBE_SOURCE = SOURCE_DIR / "flood_probe.c"
SCENE_PROBE_SOURCE = SOURCE_DIR / "scene_probe.c"
GFX_TARGET = "armv7-linux-gnueabihf"
CPU_BUILD_FLAGS = (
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
)


class GfxBuildError(RuntimeError):
    """Raised when a synthetic graphics probe cannot be built or verified."""


@dataclass(frozen=True)
class BuiltProbe:
    path: Path
    object_path: Path
    width: int | None
    height: int | None
    artifact_sha256: str
    elf: dict[str, Any]
    readelf: dict[str, Any]


def tool_paths(project_root: str | Path = ROOT) -> dict[str, str]:
    root = Path(project_root)
    toolchain = root / ".lab/root/usr/bin"
    result: dict[str, str] = {}
    for key, binary in {
        "clang": "clang",
        "ld_lld": "ld.lld",
        "qemu_arm": "qemu-arm-static",
        "readelf": "readelf",
    }.items():
        preferred = toolchain / binary
        executable = preferred if preferred.is_file() else shutil.which(binary)
        if not executable:
            raise GfxBuildError(f"required local tool unavailable: {binary}")
        result[key] = str(executable)
    return result


def tool_environment(project_root: str | Path = ROOT) -> dict[str, str]:
    root = Path(project_root)
    env = os.environ.copy()
    toolchain = str(root / ".lab/root/usr/bin")
    env["PATH"] = toolchain + os.pathsep + env.get("PATH", "")
    lib_dir = str(root / ".lab/root/usr/lib64")
    existing = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing if existing else "")
    return env


def run_checked(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_s: float,
    label: str,
) -> subprocess.CompletedProcess[str]:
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
        raise GfxBuildError(f"{label} timed out after {timeout_s}s") from exc
    if result.returncode != 0:
        raise GfxBuildError(
            f"{label} failed ({result.returncode}): {result.stderr.strip()}"
        )
    return result


def readelf_attributes(
    path: str | Path,
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 15.0,
) -> str:
    tools = tool_paths(project_root)
    env = tool_environment(project_root)
    result = run_checked(
        [
            tools["readelf"],
            "--wide",
            "--file-header",
            "--program-headers",
            "--dynamic",
            "--arch-specific",
            "--sections",
            str(path),
        ],
        cwd=Path(path).resolve().parent,
        env=env,
        timeout_s=timeout_s,
        label=f"readelf {Path(path).name}",
    )
    return result.stdout


def verify_static_binary(
    path: str | Path,
    *,
    project_root: str | Path = ROOT,
) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.is_file():
        raise GfxBuildError("built probe is missing")
    data = file_path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    text = readelf_attributes(file_path, project_root=project_root)
    checks = {
        "class_elf32": bool(re.search(r"Class:\s+ELF32", text)),
        "little_endian": bool(re.search(r"Data:.*little endian", text)),
        "machine_arm": bool(re.search(r"Machine:\s+ARM\b", text)),
        "type_exec": bool(re.search(r"Type:\s+EXEC\b", text)),
        "eabi5_hard_float": bool(
            re.search(r"Flags:.*Version5 EABI.*hard-float ABI", text)
        ),
        "vfp_args_vfp": "Tag_ABI_VFP_args: VFP registers" in text,
        "fp_arch_vfpv3_d16": "Tag_FP_arch: VFPv3-D16" in text,
        "no_interp": "INTERP" not in text,
        "no_dynamic": "There is no dynamic section in this file." in text
        and "DYNAMIC" not in text,
        "no_needed": "NEEDED" not in text and "Shared library:" not in text,
    }
    try:
        info = inspect_elf(file_path)
    except RuntimeElfError as exc:
        raise GfxBuildError(f"built probe is not valid ELF: {exc}") from exc
    checks["elf_inspector_consistent"] = (
        info.class_bits == 32
        and info.little_endian
        and info.machine == "EM_ARM"
        and info.eabi_version == 5
        and info.float_abi == "hard"
        and info.vfp_args == "vfp"
        and info.interp is None
        and info.soname is None
        and info.needed == ()
    )
    return {
        "artifact_sha256": digest,
        "size": len(data),
        "checks": checks,
        "all_ok": all(checks.values()),
        "elf": {
            "class_bits": info.class_bits,
            "little_endian": info.little_endian,
            "machine": info.machine,
            "eabi_version": info.eabi_version,
            "float_abi": info.float_abi,
            "vfp_args": info.vfp_args,
            "interp": info.interp,
            "soname": info.soname,
            "needed": list(info.needed),
        },
        "readelf": {
            "has_dynamic_section": "DYNAMIC" in text,
            "has_interp": "INTERP" in text,
        },
    }


def _compile_and_link_static(
    source: Path,
    output_name: str,
    work: Path,
    *,
    project_root: Path,
    definitions: dict[str, int] | None = None,
    timeout_s: float = 30.0,
) -> tuple[Path, Path]:
    tools = tool_paths(project_root)
    env = tool_environment(project_root)
    objects = work / "objects"
    objects.mkdir(parents=True, exist_ok=True)
    include_dir = project_root / "emulator/runtime/gfx"
    object_path = objects / f"{output_name}.o"
    output_path = work / output_name
    compile_command = [
        tools["clang"],
        *CPU_BUILD_FLAGS,
        "-I",
        str(include_dir),
    ]
    for name, value in sorted((definitions or {}).items()):
        compile_command.append(f"-D{name}={value}")
    compile_command.extend(["-c", str(source), "-o", str(object_path)])
    run_checked(
        compile_command,
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label=f"compile {source.name}",
    )
    run_checked(
        [
            tools["ld_lld"],
            "-static",
            "--build-id=sha1",
            "--entry=_start",
            "-o",
            str(output_path),
            str(object_path),
        ],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label=f"link {output_name}",
    )
    return output_path, object_path


def build_cpu_probe(
    work_directory: str | Path,
    *,
    width: int = 2,
    height: int = 3,
    project_root: str | Path = ROOT,
    timeout_s: float = 30.0,
) -> BuiltProbe:
    root = Path(project_root)
    if isinstance(width, bool) or not isinstance(width, int) or not 1 <= width <= MAX_WIDTH:
        raise GfxBuildError(f"width must be an integer in 1..{MAX_WIDTH}")
    if isinstance(height, bool) or not isinstance(height, int) or not 1 <= height <= MAX_HEIGHT:
        raise GfxBuildError(f"height must be an integer in 1..{MAX_HEIGHT}")
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    output, object_path = _compile_and_link_static(
        CPU_PROBE_SOURCE,
        "cpu_probe",
        work,
        project_root=root,
        definitions={"GFX_WIDTH": width, "GFX_HEIGHT": height},
        timeout_s=timeout_s,
    )
    verification = verify_static_binary(output, project_root=root)
    if not verification["all_ok"]:
        failed = sorted(k for k, v in verification["checks"].items() if not v)
        raise GfxBuildError(f"static ELF verification failed: {failed}")
    return BuiltProbe(
        path=output,
        object_path=object_path,
        width=width,
        height=height,
        artifact_sha256=verification["artifact_sha256"],
        elf=verification["elf"],
        readelf=verification["readelf"],
    )


def build_hang_probe(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 30.0,
) -> BuiltProbe:
    root = Path(project_root)
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    output, object_path = _compile_and_link_static(
        HANG_PROBE_SOURCE,
        "hang_probe",
        work,
        project_root=root,
        timeout_s=timeout_s,
    )
    verification = verify_static_binary(output, project_root=root)
    if not verification["all_ok"]:
        failed = sorted(k for k, v in verification["checks"].items() if not v)
        raise GfxBuildError(f"static ELF verification failed: {failed}")
    return BuiltProbe(
        path=output,
        object_path=object_path,
        width=None,
        height=None,
        artifact_sha256=verification["artifact_sha256"],
        elf=verification["elf"],
        readelf=verification["readelf"],
    )


def build_flood_probe(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 30.0,
) -> BuiltProbe:
    root = Path(project_root)
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    output, object_path = _compile_and_link_static(
        FLOOD_PROBE_SOURCE,
        "flood_probe",
        work,
        project_root=root,
        timeout_s=timeout_s,
    )
    verification = verify_static_binary(output, project_root=root)
    if not verification["all_ok"]:
        failed = sorted(k for k, v in verification["checks"].items() if not v)
        raise GfxBuildError(f"static ELF verification failed: {failed}")
    return BuiltProbe(
        path=output,
        object_path=object_path,
        width=None,
        height=None,
        artifact_sha256=verification["artifact_sha256"],
        elf=verification["elf"],
        readelf=verification["readelf"],
    )


def build_scene_probe(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 30.0,
) -> BuiltProbe:
    root = Path(project_root)
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    output, object_path = _compile_and_link_static(
        SCENE_PROBE_SOURCE,
        "scene_probe",
        work,
        project_root=root,
        timeout_s=timeout_s,
    )
    verification = verify_static_binary(output, project_root=root)
    if not verification["all_ok"]:
        failed = sorted(k for k, v in verification["checks"].items() if not v)
        raise GfxBuildError(f"static ELF verification failed: {failed}")
    return BuiltProbe(
        path=output,
        object_path=object_path,
        width=16,
        height=12,
        artifact_sha256=verification["artifact_sha256"],
        elf=verification["elf"],
        readelf=verification["readelf"],
    )
