"""Build and inspect tiny original versioned ARM linkage probes in temp trees.

No built objects are stored in the repository.  Every invocation writes only
under the caller-provided temporary work directory and runs local Clang/LLD or
GNU readelf on the newly built probes.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "emulator/runtime/linkage"
CONSUMER_SOURCE = SOURCE_DIR / "link_consumer.c"
LIBRARY_SOURCE = SOURCE_DIR / "link_library.c"
VERSION_MAPS = {
    "matching": SOURCE_DIR / "target_v1.map",
    "wrong_version": SOURCE_DIR / "target_v2.map",
    "wrong_symbol": SOURCE_DIR / "label_only.map",
}
SYMBOL_CASES_SOURCE = SOURCE_DIR / "link_symbol_cases.c"
SYMBOL_CASES_MAP = SOURCE_DIR / "symbol_cases.map"
WEAK_LIBRARY_SOURCE = SOURCE_DIR / "link_weak_library.c"
TIMEOUT_PROBE_SOURCE = SOURCE_DIR / "link_timeout_probe.c"
SONAME = "libtarget.so.1"


class LinkageBuildError(RuntimeError):
    """Raised when a trusted synthetic probe cannot be built or inspected."""


@dataclass(frozen=True)
class ProbeMatrix:
    work_directory: Path
    library_object: Path
    consumer_object: Path
    consumer: Path
    libraries: dict[str, Path]

    def artifact_paths(self) -> dict[str, tuple[Path, ...]]:
        return {
            "matching": (self.libraries["matching"],),
            "wrong_version": (self.libraries["wrong_version"],),
            "wrong_symbol": (self.libraries["wrong_symbol"],),
            "consumer": (self.consumer,),
        }

    def artifact_hashes(self) -> dict[str, dict[str, str]]:
        result: dict[str, dict[str, str]] = {}
        for variant, paths in self.artifact_paths().items():
            for path in paths:
                # Keep stable logical labels instead of temporary host paths.
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                result.setdefault(variant, {})[path.name] = sha
        return result


@dataclass(frozen=True)
class SymbolCases:
    work_directory: Path
    unversioned_library: Path
    versioned_library: Path
    weak_library: Path


def build_symbol_cases(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 30.0,
) -> SymbolCases:
    """Build synthetic weak/hidden/unversioned symbol fixtures in temp."""
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    objects = work / "objects"
    objects.mkdir(exist_ok=True)
    tools = tool_paths(project_root)
    env = tool_environment(project_root)
    common = [
        tools["clang"],
        "--target=armv7-linux-gnueabihf",
        "-mcpu=cortex-a9",
        "-mfpu=vfpv3-d16",
        "-mfloat-abi=hard",
        "-fno-asynchronous-unwind-tables",
        "-fno-unwind-tables",
        "-ffreestanding",
        "-fno-builtin",
    ]
    cases_o = objects / "link_symbol_cases.o"
    weak_o = objects / "link_weak_library.o"
    _run_checked(
        [*common, "-fPIC", "-c", str(SYMBOL_CASES_SOURCE), "-o", str(cases_o)],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="compile symbol cases",
    )
    _run_checked(
        [*common, "-fPIC", "-c", str(WEAK_LIBRARY_SOURCE), "-o", str(weak_o)],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="compile weak library",
    )
    versioned_library = work / "libsymbols.so.1"
    _run_checked(
        [
            tools["ld_lld"],
            "-shared",
            "-soname",
            "libsymbols.so.1",
            "--build-id=sha1",
            f"--version-script={SYMBOL_CASES_MAP}",
            str(cases_o),
            "-o",
            str(versioned_library),
        ],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="link symbol cases",
    )
    unversioned_library = work / "libunversioned.so.1"
    library_o = work / "objects/link_library.o"
    _run_checked(
        [*common, "-fPIC", "-c", str(LIBRARY_SOURCE), "-o", str(library_o)],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="compile unversioned library",
    )
    _run_checked(
        [
            tools["ld_lld"],
            "-shared",
            "-soname",
            "libunversioned.so.1",
            "--build-id=sha1",
            str(library_o),
            "-o",
            str(unversioned_library),
        ],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="link unversioned library",
    )
    weak_library = work / "libweakprobe.so.1"
    _run_checked(
        [
            tools["ld_lld"],
            "-shared",
            "-soname",
            "libweakprobe.so.1",
            "--build-id=sha1",
            str(weak_o),
            "-o",
            str(weak_library),
        ],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="link weak library",
    )
    return SymbolCases(
        work_directory=work,
        unversioned_library=unversioned_library,
        versioned_library=versioned_library,
        weak_library=weak_library,
    )


def build_timeout_probe(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 30.0,
) -> Path:
    """Build the original static synthetic infinite-loop probe in temp."""
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    tools = tool_paths(project_root)
    env = tool_environment(project_root)
    obj = work / "link_timeout_probe.o"
    _run_checked(
        [
            tools["clang"],
            "--target=armv7-linux-gnueabihf",
            "-mcpu=cortex-a9",
            "-mfpu=vfpv3-d16",
            "-mfloat-abi=hard",
            "-fPIE",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            "-ffreestanding",
            "-fno-builtin",
            "-c",
            str(TIMEOUT_PROBE_SOURCE),
            "-o",
            str(obj),
        ],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="compile timeout probe",
    )
    output = work / "timeout_probe"
    _run_checked(
        [
            tools["ld_lld"],
            "-static",
            "--build-id=sha1",
            "--entry=_start",
            "-o",
            str(output),
            str(obj),
        ],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="link timeout probe",
    )
    return output


def tool_paths(project_root: str | Path = ROOT) -> dict[str, str]:
    root = Path(project_root)
    toolchain = root / ".lab/root/usr/bin"
    names = {
        "clang": "clang",
        "ld_lld": "ld.lld",
        "readelf": "readelf",
        "qemu_arm": "qemu-arm-static",
    }
    result: dict[str, str] = {}
    for key, name in names.items():
        preferred = toolchain / name
        if preferred.is_file():
            result[key] = str(preferred)
            continue
        found = shutil.which(name)
        if not found:
            raise LinkageBuildError(f"required local tool is unavailable: {name}")
        result[key] = found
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


def _run_checked(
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
        raise LinkageBuildError(f"{label} timed out after {timeout_s}s") from exc
    if result.returncode != 0:
        raise LinkageBuildError(
            f"{label} failed ({result.returncode}): {result.stderr.strip()}"
        )
    return result


def build_probe_matrix(
    work_directory: str | Path,
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 30.0,
) -> ProbeMatrix:
    """Compile the original probe sources into ``work_directory`` only."""
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    objects = work / "objects"
    variants = work / "variants"
    objects.mkdir(exist_ok=True)
    variants.mkdir(exist_ok=True)
    tools = tool_paths(project_root)
    env = tool_environment(project_root)
    common = [
        tools["clang"],
        "--target=armv7-linux-gnueabihf",
        "-mcpu=cortex-a9",
        "-mfpu=vfpv3-d16",
        "-mfloat-abi=hard",
        "-fno-asynchronous-unwind-tables",
        "-fno-unwind-tables",
        "-ffreestanding",
        "-fno-builtin",
    ]
    library_object = objects / "link_library.o"
    consumer_object = objects / "link_consumer.o"
    _run_checked(
        [*common, "-fPIC", "-c", str(LIBRARY_SOURCE), "-o", str(library_object)],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="compile synthetic library",
    )
    _run_checked(
        [*common, "-fPIE", "-c", str(CONSUMER_SOURCE), "-o", str(consumer_object)],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="compile synthetic consumer",
    )
    libraries: dict[str, Path] = {}
    for variant in ("matching", "wrong_version", "wrong_symbol"):
        variant_dir = variants / variant
        variant_dir.mkdir(exist_ok=True)
        output = variant_dir / SONAME
        version_map = VERSION_MAPS[variant]
        if not version_map.is_file():
            raise LinkageBuildError(f"missing version map: {version_map.name}")
        _run_checked(
            [
                tools["ld_lld"],
                "-shared",
                "-soname",
                SONAME,
                "--build-id=sha1",
                f"--version-script={version_map}",
                str(library_object),
                "-o",
                str(output),
            ],
            cwd=work,
            env=env,
            timeout_s=timeout_s,
            label=f"link {variant} provider",
        )
        libraries[variant] = output
    consumer = work / "consumer"
    _run_checked(
        [
            tools["ld_lld"],
            "-pie",
            "--dynamic-linker=/lib/ld-linux.so.3",
            "-z",
            "now",
            "--build-id=sha1",
            "-o",
            str(consumer),
            str(consumer_object),
            str(libraries["matching"]),
        ],
        cwd=work,
        env=env,
        timeout_s=timeout_s,
        label="link synthetic consumer",
    )
    if not consumer.is_file():
        raise LinkageBuildError("synthetic consumer was not produced")
    return ProbeMatrix(
        work_directory=work,
        library_object=library_object,
        consumer_object=consumer_object,
        consumer=consumer,
        libraries=libraries,
    )


def readelf_output(
    path: str | Path,
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 15.0,
    arguments: tuple[str, ...] = ("--wide", "--dyn-syms", "--version-info", "--dynamic"),
) -> str:
    tools = tool_paths(project_root)
    env = tool_environment(project_root)
    result = _run_checked(
        [tools["readelf"], *arguments, str(path)],
        cwd=Path(path).resolve().parent,
        env=env,
        timeout_s=timeout_s,
        label=f"readelf {Path(path).name}",
    )
    return result.stdout


def verify_matrix_with_readelf(
    matrix: ProbeMatrix,
    *,
    project_root: str | Path = ROOT,
) -> dict[str, str]:
    """Run readelf on each newly built probe and return sanitized output."""
    outputs = {
        "consumer": readelf_output(matrix.consumer, project_root=project_root),
    }
    for variant, path in matrix.libraries.items():
        outputs[variant] = readelf_output(path, project_root=project_root)
    return outputs


def capture_tool_versions(
    project_root: str | Path = ROOT, *, allow_missing: bool = False
) -> dict[str, str]:
    root = Path(project_root)
    toolchain = root / ".lab/root/usr/bin"
    env = tool_environment(project_root)
    commands = {
        "clang": ("clang", ["--version"]),
        "ld.lld": ("ld.lld", ["--version"]),
        "qemu-arm-static": ("qemu-arm-static", ["--version"]),
        "readelf": ("readelf", ["--version"]),
    }
    versions: dict[str, str] = {}
    for name, (binary, arguments) in commands.items():
        preferred = toolchain / binary
        executable = preferred if preferred.is_file() else shutil.which(binary)
        if not executable:
            if allow_missing:
                versions[name] = "SKIPPED: unavailable"
                continue
            raise LinkageBuildError(f"required local tool is unavailable: {binary}")
        try:
            result = _run_checked(
                [str(executable), *arguments],
                cwd=root,
                env=env,
                timeout_s=10.0,
                label=f"{name} version",
            )
            versions[name] = result.stdout.splitlines()[0].strip() if result.stdout.strip() else ""
        except LinkageBuildError:
            if allow_missing:
                versions[name] = "SKIPPED: unavailable"
                continue
            raise
    return versions
