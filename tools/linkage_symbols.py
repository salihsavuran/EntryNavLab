"""Static pyelftools reader pairing dynamic symbols with GNU versions.

Pairs every ``.dynsym`` symbol with its ``.gnu.version`` index and maps that
index either to a ``.gnu.version_r`` provider/version requirement or a
``.gnu.version_d`` version definition.  Undefined, local, hidden/version-hidden,
weak and unversioned symbols are recorded explicitly.  Nothing is loaded or
executed.
"""
from __future__ import annotations

import hashlib
import io
import re
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile

MAX_ELF_BYTES = 64 * 1024 * 1024


class LinkageSymbolError(ValueError):
    """Raised for unreadable or malformed synthetic ELF input."""


@dataclass(frozen=True)
class DynamicSymbol:
    index: int
    name: str
    binding: str
    symbol_type: str
    visibility: str
    section_index: str | int
    defined: bool
    undefined: bool
    weak: bool
    local: bool
    visibility_hidden: bool
    version_hidden: bool
    unversioned: bool
    version_index: int | None
    raw_version_index: int | None
    version_name: str | None
    provider: str | None
    version_known: bool
    null_symbol: bool
    flags: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["flags"] = list(self.flags)
        return result


@dataclass(frozen=True)
class SymbolTableReport:
    sha256: str
    size: int
    soname: str | None
    interpreter: str | None
    symbols: tuple[DynamicSymbol, ...]
    provided_versions: tuple[str, ...]
    required_provider_names: tuple[str, ...]

    @property
    def defined_symbols(self) -> tuple[DynamicSymbol, ...]:
        return tuple(
            symbol
            for symbol in self.symbols
            if symbol.defined and not symbol.local and symbol.name
        )

    @property
    def undefined_symbols(self) -> tuple[DynamicSymbol, ...]:
        return tuple(
            symbol
            for symbol in self.symbols
            if symbol.undefined and not symbol.local and symbol.name
        )

    @property
    def local_symbols(self) -> tuple[DynamicSymbol, ...]:
        return tuple(symbol for symbol in self.symbols if symbol.local)

    @property
    def weak_symbols(self) -> tuple[DynamicSymbol, ...]:
        return tuple(symbol for symbol in self.symbols if symbol.weak)

    @property
    def hidden_symbols(self) -> tuple[DynamicSymbol, ...]:
        return tuple(
            symbol
            for symbol in self.symbols
            if symbol.visibility_hidden or symbol.version_hidden
        )

    @property
    def unversioned_symbols(self) -> tuple[DynamicSymbol, ...]:
        return tuple(symbol for symbol in self.symbols if symbol.unversioned)

    @property
    def versioned_symbols(self) -> tuple[DynamicSymbol, ...]:
        return tuple(
            symbol
            for symbol in self.symbols
            if not symbol.unversioned and symbol.version_known
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "size": self.size,
            "soname": self.soname,
            "interpreter": self.interpreter,
            "symbols": [symbol.to_dict() for symbol in self.symbols],
            "provided_versions": list(self.provided_versions),
            "required_provider_names": list(self.required_provider_names),
        }


def _read_interpreter(elf: ELFFile) -> str | None:
    names: list[str] = []
    for segment in elf.iter_segments():
        if segment["p_type"] == "PT_INTERP":
            name = segment.get_interp_name()
            if isinstance(name, bytes):
                name = name.decode("utf-8", "replace")
            if name:
                names.append(name)
    if len(names) > 1:
        raise LinkageSymbolError("multiple PT_INTERP entries")
    return names[0] if names else None


def _read_dynamic_identity(elf: ELFFile) -> tuple[str | None, tuple[str, ...]]:
    sonames: list[str] = []
    needed: list[str] = []
    dynamic = elf.get_section_by_name(".dynamic")
    if dynamic is not None:
        for tag in dynamic.iter_tags("DT_SONAME"):
            sonames.append(str(tag.soname))
        for tag in dynamic.iter_tags("DT_NEEDED"):
            needed.append(str(tag.needed))
    if len(set(sonames)) > 1:
        raise LinkageSymbolError("conflicting DT_SONAME entries")
    return (sonames[0] if sonames else None), tuple(needed)


def _read_version_tables(
    elf: ELFFile,
) -> tuple[
    dict[int, tuple[str, str]],
    dict[int, str | None],
    tuple[str, ...],
    tuple[str, ...],
]:
    needed_versions: dict[int, tuple[str, str]] = {}
    verneed = elf.get_section_by_name(".gnu.version_r")
    if verneed is not None:
        for entry, auxiliaries in verneed.iter_versions():
            provider = str(entry.name)
            for auxiliary in auxiliaries:
                index = int(auxiliary["vna_other"]) & 0x7FFF
                version = str(auxiliary.name)
                if index in needed_versions and needed_versions[index] != (provider, version):
                    raise LinkageSymbolError(
                        f"conflicting version-need index {index}"
                    )
                needed_versions[index] = (provider, version)
    defined_versions: dict[int, str | None] = {}
    provided_labels: set[str] = set()
    verdef = elf.get_section_by_name(".gnu.version_d")
    if verdef is not None:
        for entry, auxiliaries in verdef.iter_versions():
            index = int(entry["vd_ndx"])
            flags = int(entry["vd_flags"])
            names = [str(auxiliary.name) for auxiliary in auxiliaries if auxiliary.name]
            if flags & 0x1:  # VER_FLG_BASE
                defined_versions[index] = None
                continue
            version_name = names[0] if names else None
            defined_versions[index] = version_name
            if version_name:
                provided_labels.add(version_name)
    required_providers = tuple(
        sorted({provider for provider, _ in needed_versions.values()})
    )
    return (
        needed_versions,
        defined_versions,
        tuple(sorted(provided_labels)),
        required_providers,
    )


def _flag_list(
    *,
    null_symbol: bool,
    local: bool,
    undefined: bool,
    defined: bool,
    weak: bool,
    visibility_hidden: bool,
    version_hidden: bool,
    unversioned: bool,
    version_known: bool,
) -> tuple[str, ...]:
    flags: list[str] = []
    if null_symbol:
        flags.append("null")
    if local:
        flags.append("local")
    if undefined:
        flags.append("undefined")
    if defined:
        flags.append("defined")
    if weak:
        flags.append("weak")
    if visibility_hidden:
        flags.append("visibility_hidden")
    if version_hidden:
        flags.append("version_hidden")
    if unversioned:
        flags.append("unversioned")
    else:
        flags.append("versioned")
    if not version_known:
        flags.append("unknown_version")
    return tuple(flags)


def read_dynamic_symbols(
    path: str | Path, *, max_bytes: int = MAX_ELF_BYTES
) -> SymbolTableReport:
    """Read .dynsym/.gnu.version* from a trusted synthetic ELF read-only."""
    file_path = Path(path)
    if not file_path.is_file():
        raise LinkageSymbolError(f"ELF path is not a regular file: {file_path.name}")
    try:
        data = file_path.read_bytes()
    except OSError as exc:
        raise LinkageSymbolError(f"cannot read ELF {file_path.name}: {exc}") from exc
    if len(data) > max_bytes:
        raise LinkageSymbolError(f"ELF exceeds {max_bytes} bytes: {file_path.name}")
    digest = hashlib.sha256(data).hexdigest()
    try:
        elf = ELFFile(io.BytesIO(data))
    except (ELFError, OSError, ValueError) as exc:
        raise LinkageSymbolError(f"not a valid ELF file: {file_path.name}: {exc}") from exc
    interp = _read_interpreter(elf)
    soname, _needed = _read_dynamic_identity(elf)
    needed_versions, defined_versions, provided_versions, required_providers = (
        _read_version_tables(elf)
    )
    dynsym = elf.get_section_by_name(".dynsym")
    versym_section = elf.get_section_by_name(".gnu.version")
    raw_versym = versym_section.data() if versym_section is not None else b""
    versym_entry_size = 2
    if versym_section is not None:
        size = int(versym_section["sh_entsize"] or 2)
        if size in (2, 4):
            versym_entry_size = size
    symbols: list[DynamicSymbol] = []
    if dynsym is not None:
        for index in range(dynsym.num_symbols()):
            symbol = dynsym.get_symbol(index)
            name = str(symbol.name)
            binding = str(symbol["st_info"]["bind"])
            symbol_type = str(symbol["st_info"]["type"])
            visibility = str(symbol["st_other"]["visibility"])
            section_index = symbol["st_shndx"]
            raw_value: int | None = None
            if index * versym_entry_size + 2 <= len(raw_versym):
                raw_value = struct.unpack_from("<H", raw_versym, index * versym_entry_size)[0]
            null_symbol = index == 0
            defined = (not null_symbol) and section_index != "SHN_UNDEF"
            undefined = (not null_symbol) and section_index == "SHN_UNDEF"
            if raw_value is None:
                version_index = None
                version_hidden = False
                unversioned = True
                version_known = True
                version_name = None
                provider = None
            else:
                version_index = raw_value & 0x7FFF
                version_hidden = bool(raw_value & 0x8000)
                if version_index in (0, 1):
                    unversioned = True
                    version_known = True
                    version_name = None
                    provider = None
                else:
                    unversioned = False
                    if version_index in needed_versions:
                        provider, version_name = needed_versions[version_index]
                        version_known = True
                    elif version_index in defined_versions:
                        version_name = defined_versions[version_index]
                        provider = soname
                        version_known = True
                        if version_name is None:
                            unversioned = True
                    else:
                        version_name = None
                        provider = None
                        version_known = False
            local = binding == "STB_LOCAL" or version_index == 0
            weak = binding == "STB_WEAK"
            visibility_hidden = visibility in ("STV_HIDDEN", "STV_INTERNAL")
            if provider is None and defined and not local:
                provider = soname
            flags = _flag_list(
                null_symbol=null_symbol,
                local=local,
                undefined=undefined,
                defined=defined,
                weak=weak,
                visibility_hidden=visibility_hidden,
                version_hidden=version_hidden,
                unversioned=unversioned,
                version_known=version_known,
            )
            symbols.append(
                DynamicSymbol(
                    index=index,
                    name=name,
                    binding=binding,
                    symbol_type=symbol_type,
                    visibility=visibility,
                    section_index=section_index,
                    defined=defined,
                    undefined=undefined,
                    weak=weak,
                    local=local,
                    visibility_hidden=visibility_hidden,
                    version_hidden=version_hidden,
                    unversioned=unversioned,
                    version_index=version_index,
                    raw_version_index=raw_value,
                    version_name=version_name,
                    provider=provider,
                    version_known=version_known,
                    null_symbol=null_symbol,
                    flags=flags,
                )
            )
    return SymbolTableReport(
        sha256=digest,
        size=len(data),
        soname=soname,
        interpreter=interp,
        symbols=tuple(symbols),
        provided_versions=provided_versions,
        required_provider_names=required_providers,
    )


_READELF_ROW = re.compile(
    r"^\s*(?P<index>\d+):\s+"
    r"(?P<value>[0-9a-fA-F]+)\s+"
    r"(?P<size>\d+)\s+"
    r"(?P<type>\S+)\s+"
    r"(?P<bind>\S+)\s+"
    r"(?P<vis>\S+)\s+"
    r"(?P<ndx>\S+)\s*"
    r"(?P<name>.*)$"
)


def parse_readelf_dynsyms(text: str) -> list[dict[str, Any]]:
    """Parse GNU readelf ``--wide --dyn-syms`` rows for cross-checking."""
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        match = _READELF_ROW.match(line)
        if not match:
            continue
        raw_name = match.group("name").strip()
        raw_name = re.sub(r"\s+\(\d+\)$", "", raw_name)
        version_name: str | None = None
        version_hidden = False
        name = raw_name
        if "@@" in raw_name:
            name, version_name = raw_name.split("@@", 1)
        elif "@" in raw_name:
            name, version_name = raw_name.split("@", 1)
            version_hidden = True
        ndx = match.group("ndx")
        rows.append(
            {
                "index": int(match.group("index")),
                "name": name,
                "binding": "STB_" + match.group("bind"),
                "symbol_type": "STT_" + match.group("type"),
                "visibility": "STV_" + match.group("vis"),
                "section_index": "SHN_UNDEF" if ndx == "UND" else (
                    ndx if not ndx.isdigit() else int(ndx)
                ),
                "defined": ndx != "UND",
                "undefined": ndx == "UND",
                "weak": match.group("bind") == "WEAK",
                "local": match.group("bind") == "LOCAL",
                "version_name": version_name,
                "version_hidden": version_hidden,
            }
        )
    return rows


def cross_check_with_readelf(report: SymbolTableReport, readelf_text: str) -> dict[str, Any]:
    rows = {row["index"]: row for row in parse_readelf_dynsyms(readelf_text)}
    differences: list[str] = []
    for symbol in report.symbols:
        row = rows.get(symbol.index)
        if row is None:
            differences.append(f"symbol {symbol.index}: missing in readelf")
            continue
        expected = {
            "name": symbol.name,
            "binding": symbol.binding,
            "symbol_type": symbol.symbol_type,
            "visibility": symbol.visibility,
            "section_index": symbol.section_index,
            "defined": symbol.defined,
            "weak": symbol.weak,
            "local": symbol.local,
            "version_name": symbol.version_name,
        }
        if not symbol.null_symbol:
            expected["undefined"] = symbol.undefined
        for field, value in expected.items():
            if row[field] != value:
                differences.append(
                    f"symbol {symbol.index} {symbol.name!r} {field}: "
                    f"reader={value!r} readelf={row[field]!r}"
                )
        if symbol.defined and row["version_hidden"] != symbol.version_hidden:
            differences.append(
                f"symbol {symbol.index} {symbol.name!r} version_hidden: "
                f"reader={symbol.version_hidden!r} readelf={row['version_hidden']!r}"
            )
    if len(rows) != len(report.symbols):
        differences.append(
            f"symbol count: reader={len(report.symbols)} readelf={len(rows)}"
        )
    return {
        "match": not differences,
        "differences": differences,
        "reader_symbol_count": len(report.symbols),
        "readelf_symbol_count": len(rows),
    }
