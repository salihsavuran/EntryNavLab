"""Compare the static inventory with Debian ARM libraries, without guest execution."""
import json
from pathlib import Path
from elftools.elf.elffile import ELFFile
from update import SHA


def providers(folder):
    result = {}
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            elf = ELFFile(stream)
            if elf["e_machine"] != "EM_ARM" or elf.elfclass != 32 or not elf.little_endian:
                raise ValueError(f"Unexpected library architecture: {path.name}")
            section = elf.get_section_by_name(".gnu.version_d")
            versions = {next(names).name for _, names in section.iter_versions()} if section else set()
            for tag in elf.get_section_by_name(".dynamic").iter_tags("DT_SONAME"):
                result[tag.soname] = versions
    return result


if __name__ == "__main__":
    folder = Path("reports/private") / SHA
    report = json.loads((folder / "inventory.json").read_text())
    libs = providers(Path(".lab/guest/sysroot/lib/arm-linux-gnueabihf"))
    result = {"covered_names": [], "absent_names": [], "missing_versions": {}}
    for name, info in report["dependency_index"].items():
        if name not in libs:
            result["absent_names"].append(name)
        elif missing := set(info["versions"]) - libs[name]:
            result["missing_versions"][name] = sorted(missing)
        else:
            result["covered_names"].append(name)
    (folder / "guest-comparison.json").write_text(json.dumps(result, indent=2) + "\n")
    print({key: len(value) for key, value in result.items()})
