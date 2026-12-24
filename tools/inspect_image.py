"""Static single-file inventory. No extraction, loading or execution."""
import argparse
import hashlib
import json
from pathlib import Path

from elftools.elf.elffile import ELFFile
from elftools.common.exceptions import ELFError

MAGIC = {b"hsqs": "SquashFS", b"\x1f\x8b": "gzip", b"\xfd7zXZ\x00": "XZ",
         b"\xd0\x0d\xfe\xed": "FDT/FIT", b"070701": "CPIO newc", b"PK\x03\x04": "ZIP"}


def inspect(path: Path) -> dict[str, object]:
    if not path.is_file() or path.is_symlink():
        raise ValueError("Expected a regular file")
    with path.open("rb") as stream:
        result: dict[str, object] = {"sha256": hashlib.file_digest(stream, "sha256").hexdigest()}
        stream.seek(0)
        prefix = stream.read(16)
        result["magic_hint"] = next((name for sig, name in MAGIC.items()
                                     if prefix.startswith(sig)), "unknown")
        if prefix.startswith(b"\x7fELF"):
            stream.seek(0)
            elf = ELFFile(stream)
            result.update(magic_hint="ELF", machine=elf["e_machine"], bits=elf.elfclass,
                          endian="little" if elf.little_endian else "big",
                          osabi=elf["e_ident"]["EI_OSABI"], flags=elf["e_flags"])
            if elf.num_segments() > 1024:
                raise ValueError("Too many program headers")
            needed = []
            for segment in elf.iter_segments():
                if segment["p_type"] == "PT_INTERP":
                    result["interpreter"] = segment.get_interp_name()
                if segment["p_type"] == "PT_DYNAMIC":
                    needed.extend(t.needed for t in segment.iter_tags("DT_NEEDED"))
            result["needed"] = needed
        return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        data = inspect(args.input)
        folder = Path("reports/private") / str(data["sha256"])
        folder.mkdir(parents=True, exist_ok=True)
        body = json.dumps(data, indent=2, sort_keys=True)
        (folder / "inventory.json").write_text(body + "\n")
        (folder / "inventory.md").write_text("# Static inventory\n\n" +
            "\n".join(f"- **{k}** {json.dumps(v).replace('<', '&lt;')}" for k, v in data.items()) + "\n")
        print(folder)
    except (OSError, ValueError, ELFError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
