"""Static ELF inspection with pyelftools; data is read as bytes only."""
from __future__ import annotations

import hashlib
import io
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile

from tools.runtime_sysroot import SysrootError, SysrootResolver

MAX_ELF_BYTES = 64 * 1024 * 1024

_FP_ARCH_NAMES = {
    0: "none",
    1: "vfpv1",
    2: "vfpv2",
    3: "vfpv3",
    4: "vfpv3-d16",
    5: "vfpv4",
    6: "vfpv4-d16",
    7: "fp-armv8",
    8: "fpv5-d16",
}
_VFP_ARGS_NAMES = {
    0: "aapcs",
    1: "vfp",
    2: "custom",
    3: "compatible",
}


class RuntimeElfError(ValueError):
    """Raised for unreadable or malformed ELF input."""


@dataclass(frozen=True)
class ElfInfo:
    sha256: str
    size: int
    class_bits: int
    little_endian: bool
    machine: str
    e_flags: int
    eabi_version: int | None
    float_abi: str | None
    interp: str | None
    soname: str | None
    needed: tuple[str, ...]
    required_versions: Mapping[str, tuple[str, ...]]
    provided_versions: tuple[str, ...]
    arm_attributes_present: bool
    vfp_args: str | None
    fp_arch: str | None
    cpu_name: str | None
    cpu_arch: int | None
    arm_attributes_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["required_versions"] = {
            key: list(value) for key, value in sorted(self.required_versions.items())
        }
        result["needed"] = list(self.needed)
        result["provided_versions"] = list(self.provided_versions)
        return result


def _parse_arm_attributes(elf: ELFFile) -> dict[str, Any]:
    section = elf.get_section_by_name(".ARM.attributes")
    if section is None:
        return {
            "present": False,
            "vfp_args": None,
            "fp_arch": None,
            "cpu_name": None,
            "cpu_arch": None,
            "error": None,
        }
    values: dict[str, Any] = {}
    try:
        for subsection in section.iter_subsections():
            vendor = subsection["vendor_name"]
            if isinstance(vendor, bytes):
                vendor = vendor.decode("ascii", "replace")
            if vendor != "aeabi":
                continue
            for subsubsection in subsection.iter_subsubsections():
                if subsubsection.header.tag != "TAG_FILE":
                    continue
                for attribute in subsubsection.attributes:
                    values[attribute.tag] = attribute.value
    except Exception as exc:  # malformed vendor attributes must stay unknown
        return {
            "present": True,
            "vfp_args": None,
            "fp_arch": None,
            "cpu_name": None,
            "cpu_arch": None,
            "error": f"{type(exc).__name__}: {exc}",
        }
    fp_raw = values.get("TAG_FP_ARCH")
    vfp_raw = values.get("TAG_ABI_VFP_ARGS")
    cpu_arch = values.get("TAG_CPU_ARCH")
    return {
        "present": True,
        "vfp_args": _VFP_ARGS_NAMES.get(vfp_raw, f"unknown:{vfp_raw}") if vfp_raw is not None else None,
        "fp_arch": _FP_ARCH_NAMES.get(fp_raw, f"unknown:{fp_raw}") if fp_raw is not None else None,
        "cpu_name": values.get("TAG_CPU_NAME"),
        "cpu_arch": cpu_arch if isinstance(cpu_arch, int) else None,
        "error": None,
    }


def inspect_elf(path: str | Path, *, max_bytes: int = MAX_ELF_BYTES) -> ElfInfo:
    file_path = Path(path)
    if not file_path.is_file():
        raise RuntimeElfError(f"ELF path is not a regular file: {file_path.name}")
    try:
        data = file_path.read_bytes()
    except OSError as exc:
        raise RuntimeElfError(f"cannot read ELF {file_path.name}: {exc}") from exc
    if len(data) > max_bytes:
        raise RuntimeElfError(f"ELF exceeds {max_bytes} bytes: {file_path.name}")
    digest = hashlib.sha256(data).hexdigest()
    try:
        elf = ELFFile(io.BytesIO(data))
    except (ELFError, OSError, ValueError) as exc:
        raise RuntimeElfError(f"not a valid ELF file: {file_path.name}: {exc}") from exc

    header = elf.header
    class_bits = int(elf.elfclass)
    little_endian = bool(elf.little_endian)
    machine = str(header["e_machine"])
    e_flags = int(header["e_flags"])
    if machine == "EM_ARM":
        eabi_version: int | None = (e_flags & 0xFF000000) >> 24
        if e_flags & 0x400:
            float_abi: str | None = "hard"
        elif e_flags & 0x200:
            float_abi = "soft"
        else:
            float_abi = "unknown"
    else:
        eabi_version = None
        float_abi = None

    interpreters: list[str] = []
    for segment in elf.iter_segments():
        if segment["p_type"] == "PT_INTERP":
            name = segment.get_interp_name()
            if isinstance(name, bytes):
                name = name.decode("utf-8", "replace")
            if name:
                interpreters.append(name)
    if len(interpreters) > 1:
        raise RuntimeElfError(f"multiple PT_INTERP entries in {file_path.name}")
    interp = interpreters[0] if interpreters else None

    sonames: list[str] = []
    needed: list[str] = []
    dynamic = elf.get_section_by_name(".dynamic")
    if dynamic is not None:
        for tag in dynamic.iter_tags("DT_SONAME"):
            sonames.append(str(tag.soname))
        for tag in dynamic.iter_tags("DT_NEEDED"):
            needed.append(str(tag.needed))
    if len(sonames) > 1 and len(set(sonames)) > 1:
        raise RuntimeElfError(f"conflicting DT_SONAME entries in {file_path.name}")
    soname = sonames[0] if sonames else None

    required: dict[str, set[str]] = {}
    version_need = elf.get_section_by_name(".gnu.version_r")
    if version_need is not None:
        for verneed, auxiliaries in version_need.iter_versions():
            provider = str(verneed.name)
            bucket = required.setdefault(provider, set())
            for auxiliary in auxiliaries:
                name = str(auxiliary.name)
                if name:
                    bucket.add(name)
    required_versions = {
        provider: tuple(sorted(labels))
        for provider, labels in sorted(required.items())
    }

    provided: set[str] = set()
    version_def = elf.get_section_by_name(".gnu.version_d")
    if version_def is not None:
        for verdef, auxiliaries in version_def.iter_versions():
            # VER_FLG_BASE (0x1) names the object itself, not a version label.
            if int(verdef["vd_flags"]) & 0x1:
                continue
            for auxiliary in auxiliaries:
                name = str(auxiliary.name)
                if name:
                    provided.add(name)

    arm = _parse_arm_attributes(elf)
    return ElfInfo(
        sha256=digest,
        size=len(data),
        class_bits=class_bits,
        little_endian=little_endian,
        machine=machine,
        e_flags=e_flags,
        eabi_version=eabi_version,
        float_abi=float_abi,
        interp=interp,
        soname=soname,
        needed=tuple(needed),
        required_versions=required_versions,
        provided_versions=tuple(sorted(provided)),
        arm_attributes_present=bool(arm["present"]),
        vfp_args=arm["vfp_args"],
        fp_arch=arm["fp_arch"],
        cpu_name=arm["cpu_name"],
        cpu_arch=arm["cpu_arch"],
        arm_attributes_error=arm["error"],
    )


def compare_loader_paths(
    sysroot: str | Path,
    paths: Iterable[str] = ("/lib/ld-linux.so.3", "/lib/ld-linux-armhf.so.3"),
) -> dict[str, Any]:
    """Resolve and inspect loader names in ``sysroot`` without executing them."""
    resolver = SysrootResolver(sysroot)
    requested = tuple(paths)
    records: list[dict[str, Any]] = []
    missing: list[str] = []
    inspect_errors: list[str] = []
    for guest_path in requested:
        record: dict[str, Any] = {"guest_path": guest_path, "exists": False}
        try:
            resolution = resolver.resolve(guest_path)
        except SysrootError as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            missing.append(guest_path)
            records.append(record)
            continue
        record["exists"] = True
        record["resolved_guest_path"] = resolution.resolved_guest_path
        record["symlink_chain"] = list(resolution.symlink_chain)
        try:
            info = inspect_elf(resolution.host_path)
        except RuntimeElfError as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            inspect_errors.append(guest_path)
            records.append(record)
            continue
        record.update(
            {
                "sha256": info.sha256,
                "size": info.size,
                "soname": info.soname,
                "interp": info.interp,
                "machine": info.machine,
                "class_bits": info.class_bits,
                "little_endian": info.little_endian,
                "eabi_version": info.eabi_version,
                "float_abi": info.float_abi,
                "vfp_args": info.vfp_args,
                "fp_arch": info.fp_arch,
                "provided_versions": list(info.provided_versions),
            }
        )
        records.append(record)

    existing = [record for record in records if record.get("sha256")]
    same_target = bool(existing) and len(existing) == len(records) and len(
        {record["resolved_guest_path"] for record in existing}
    ) == 1
    same_identity = bool(existing) and len(existing) == len(records) and len(
        {record["sha256"] for record in existing}
    ) == 1
    sonames = sorted({record["soname"] for record in existing if record.get("soname")})
    actual_soname = sonames[0] if len(sonames) == 1 and all(
        record.get("soname") for record in existing
    ) and len(existing) == len(records) else None
    return {
        "paths": records,
        "missing": missing,
        "inspection_errors": inspect_errors,
        "same_target": same_target,
        "same_identity": same_identity,
        "actual_soname": actual_soname,
        "sonames": sonames,
        "ambiguous_soname": len(sonames) > 1,
    }


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments == ["--help"]:
        print(
            "Usage: python3 -m tools.runtime_elf --sysroot DIR [--path GUEST_PATH ...]\n"
            "       python3 -m tools.runtime_elf ELF_FILE [ELF_FILE ...]"
        )
        return 0
    if not arguments:
        print("error: expected --sysroot or ELF paths", file=sys.stderr)
        return 2
    try:
        if arguments[0] == "--sysroot":
            if len(arguments) < 2:
                print("error: --sysroot requires a directory", file=sys.stderr)
                return 2
            sysroot = arguments[1]
            paths: list[str] = []
            rest = arguments[2:]
            while rest:
                if rest[0] == "--path" and len(rest) >= 2:
                    paths.append(rest[1])
                    rest = rest[2:]
                else:
                    print("error: expected --path GUEST_PATH", file=sys.stderr)
                    return 2
            result = compare_loader_paths(sysroot, paths or ("/lib/ld-linux.so.3", "/lib/ld-linux-armhf.so.3"))
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            output = [inspect_elf(path).to_dict() for path in arguments]
            print(json.dumps(output, indent=2, sort_keys=True))
    except (RuntimeElfError, SysrootError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
