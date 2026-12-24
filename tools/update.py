"""Offline BMW UPD07041 inventory. Only accept the reviewed sample."""
import hashlib
import io
import os
import subprocess
import json
from pathlib import Path
import tarfile
import xml.etree.ElementTree as ET

from elftools.elf.elffile import ELFFile

SHA = "6669a51c8b75cb50d42256cf23735f11f8bafbd115a991d7116cf19b95a2a693"


# Fixed tokens avoid copying arbitrary embedded build paths into the report.
PLATFORM_TOKENS = (
    "tegra-ehci.0", "tegra-ehci.2", "TEGRA_GST_OPENMAX", "TEGRA_ENG_",
    "TEGRA_linux-3.1.10", "/dev/tegra_sema", "/dev/tegra_rpc",
    "tegra_drv.so", "libTegra2Renderer.so", "ESoC3", "MPC5668G",
    "00002747", "00001ABA", "0000246E", "00000DED",
)


def platform_tokens(data):
    lower = data.lower()
    return [token for token in PLATFORM_TOKENS if token.lower().encode("ascii") in lower]


def members(data: bytes, mode: str = "r:") -> list[tuple[str, bytes]]:
    with tarfile.open(fileobj=io.BytesIO(data), mode=mode) as archive:
        files = []
        for entry in archive:
            if entry.isfile():
                stream = archive.extractfile(entry)
                if stream is None:
                    raise ValueError(entry.name)
                files.append((entry.name, stream.read()))
        return files


def attributes(blob: bytes) -> list[str]:
    fd = os.memfd_create("elf")
    with os.fdopen(fd, "wb") as file:
        file.write(blob)
        file.flush()
        text = subprocess.check_output(["readelf", "-A", f"/proc/self/fd/{fd}"],
            pass_fds=(fd,), text=True, timeout=5, env={"LC_ALL": "C", "PATH": "/usr/bin"})
    return [line.strip() for line in text.splitlines() if "Tag_" in line]


def linux_abi(elf):
    for section in elf.iter_sections():
        if section["sh_type"] != "SHT_NOTE":
            continue
        for note in section.iter_notes():
            if note["n_name"] != "GNU" or note["n_type"] != "NT_GNU_ABI_TAG":
                continue
            desc = note["n_desc"]
            if desc["abi_os"] == "ELF_NOTE_OS_LINUX":
                return ".".join(str(desc["abi_" + k]) for k in ("major", "minor", "tiny"))
    return None


def category(name):
    # Triage by library family only. No inference about licensing or availability.
    for family, prefixes in (
        ("runtime", ("ld-linux", "libc.", "libdl.", "libgcc_s.", "libm.",
                     "libpthread.", "librt.", "libstdc++.")),
        ("system-ipc", ("libblkid.", "libcap.", "libdbus", "libsystemd", "libudev.")),
        ("framework-data", ("libboost_", "libgio-", "libglib-", "libgmodule-",
                            "libgobject-", "libgthread-", "libicu", "libxml2.", "libz.")),
        ("media-device", ("libgif.", "libmtp.", "libtag", "libtracker-", "libusb-")),
        ("integration", ("libauxin-", "libceconn.", "libcodingdata.", "libdlt.",
                         "libsys_", "libvmost", "libbootwart.")),
    ):
        if name.startswith(prefixes):
            return family
    return "unclassified"


def dependency_index(objects):
    index = {}
    for name in sorted({n for obj in objects for n in obj["needed"]}):
        users = [obj for obj in objects if name in obj["needed"]]
        index[name] = {
            "category": category(name),
            "consumers": sorted(obj["path"] for obj in users),
            "soname_matches": sorted(obj["path"] for obj in objects if name in obj["sonames"]),
            "versions": sorted({v for obj in users for v in obj["version_needs"].get(name, [])}),
        }
    return index


def runtime_metadata(elf):
    versions = elf.get_section_by_name(".gnu.version_r")
    return {
        "linux_abi": linux_abi(elf),
        "version_needs": {
            lib.name: sorted(aux.name for aux in entries)
            for lib, entries in versions.iter_versions()
        } if versions is not None else {},
        "sonames": [tag.soname for segment in elf.iter_segments()
                    if segment["p_type"] == "PT_DYNAMIC"
                    for tag in segment.iter_tags("DT_SONAME")],
    }


def inventory(data: bytes) -> dict[str, object]:
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("Unrecognized input. Only reviewed UPD07041 is supported.")
    binaries = []
    files = []
    result: dict[str, object] = {"sha256": SHA, "elf": binaries, "files": files}
    markers = {}
    result["platform_tokens"] = markers
    packages = {}
    result["packages"] = packages
    hmi = result["hmi_evidence"] = {}
    paths = result["fis_paths"] = {}
    fis = result["fis_entity_tags"] = {}
    outer = result["outer_evidence"] = {}
    for swup, payload in members(data):
        if swup.endswith(".xml"):
            outer[swup] = platform_tokens(payload)
            xml = ET.fromstring(payload)
            result["subsystems"] = {
                entry.attrib["subsystemID"]: {
                    "id": entry.findtext("{*}id"),
                    "version": ".".join(entry.findtext("{*}" + key) for key in
                                        ("mainVersion", "subVersion", "patchVersion")),
                }
                for entry in xml.findall(".//{*}SWUP") if "subsystemID" in entry.attrib
            }
            result["ecu"] = sorted({e.get("name") for e in xml.findall(".//{*}ECU")})
            result["dependencies"] = [list(e.itertext()) for e in xml.findall(".//{*}dependedSWE")]
            continue
        contents = members(payload)
        package = packages[swup] = {"members": [n for n, _ in contents], "payloads": {}}
        for archive, compressed in contents:
            if not archive.endswith(".tar.gz"):
                outer[f"{swup}/{archive}"] = platform_tokens(compressed)
                if archive == "beschreibungstabelle.sgbm":
                    package["descriptor_id"] = compressed[1:5].hex().upper()
                    package["hwel_word_present"] = any(
                        bytes.fromhex(word) in compressed for word in ("00002747", "47270000"))
                continue
            with tarfile.open(fileobj=io.BytesIO(compressed), mode="r:gz") as tar:
                entries = tar.getmembers()
            package["payloads"][archive] = {
                "regular": [e.name for e in entries if e.isfile()],
                "symlinks": {e.name: e.linkname for e in entries if e.issym()},
                "directories": sum(e.isdir() for e in entries),
            }
            for name, blob in members(compressed, "r:gz"):
                files.append(name)
                if name == "hmi/data/ro/license.txt":
                    lines = set(blob.splitlines())
                    result["graphics_notices"] = [label for label in (
                        "DevIL", "FontConfig", "FreeType", "HarfBuzz", "liberation-fonts",
                        "libjpeg", "libpng", "LibTIFF", "OpenGL ES"
                    ) if b"- " + label.encode("ascii") in lines]
                refs = [ref for ref in (
                    "/optmmc/hmi/bin/HmiMain3D", "/lib/systemd/system/HMI.service",
                    "/lib/systemd/system/HMIShadersCache.service",
                    "/optmmc/hmi/lib/libAppFramework.A.so",
                    "/optmmc/hmi/lib/libCoreFramework.A.so",
                    "/optmmc/hmi/lib/libDevIL.so",
                ) if ref.encode() in blob]
                if refs or name.endswith((".bmp", ".png", ".jpg", ".ttf", ".otf")):
                    hmi[name] = {"bytes": len(blob), "references": refs}
                if name.startswith("fisdb/") and name.endswith(".xml"):
                    root = ET.fromstring(blob)
                    paths[name] = [e.text for e in root.findall(".//{*}Path")]
                    fis[name] = [entity.get("tags") for entity in root.findall(".//{*}FisEntity")]
                if hits := platform_tokens(blob):
                    markers[name] = hits
                if not blob.startswith(b"\x7fELF"):
                    continue
                elf = ELFFile(io.BytesIO(blob))
                segments = list(elf.iter_segments())
                binaries.append(dict(**runtime_metadata(elf), attributes=attributes(blob), path=name, package=swup, sha256=hashlib.sha256(blob).hexdigest(),
                    machine=elf["e_machine"], bits=elf.elfclass, little=elf.little_endian,
                    flags=hex(elf["e_flags"]), osabi=elf["e_ident"]["EI_OSABI"],
                    interp=[s.get_interp_name() for s in segments if s["p_type"] == "PT_INTERP"],
                    needed=[t.needed for s in segments if s["p_type"] == "PT_DYNAMIC"
                            for t in s.iter_tags("DT_NEEDED")]))
    result["dependency_index"] = dependency_index(binaries)
    return result


if __name__ == "__main__":
    with Path("firmware/local/UPD07041.bin").open("rb") as stream:
        report = inventory(stream.read(2775041))
    folder = Path("reports/private") / SHA
    folder.mkdir(parents=True, exist_ok=True)
    body = json.dumps(report, indent=2, sort_keys=True)
    (folder / "inventory.json").write_text(body + "\n")
    (folder / "inventory.md").write_text("# UPD07041\n\n" + "\n".join(
        f"## {e['path']}\n\n{e['machine']} {e['bits']} bit, flags {e['flags']}\n\n"
        f"Loader {e['interp']}\n\nDependencies {', '.join(e['needed'])}\n" for e in report["elf"]))
    rows = ["# Direct dependency inventory", "",
            "| Name | Family | Consumers | SONAME matches | Required versions |",
            "|---|---|---:|---:|---|"]
    for name, item in report["dependency_index"].items():
        rows.append(f"| {name} | {item['category']} | {len(item['consumers'])} | "
                    f"{len(item['soname_matches'])} | {', '.join(item['versions'])} |")
    (folder / "dependencies.md").write_text("\n".join(rows) + "\n")
    print(folder)
