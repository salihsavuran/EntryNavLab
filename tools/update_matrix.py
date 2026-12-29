"""Offline inventory and cross-update comparison for pinned EntryNav updates.

Only the reviewed BMW update files below are accepted. Nested archives are
read in memory; no payload is extracted to disk or executed.
"""
import hashlib
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path
import xml.etree.ElementTree as ET

from elftools.elf.elffile import ELFFile

try:
    from .update import linux_abi, platform_tokens, runtime_metadata, members
except ImportError:
    from update import linux_abi, platform_tokens, runtime_metadata, members

UPDATES = {
    "UPD07032": {
        "sha256": "c09d91b5d41337595a7c0cd81c55d09624bb143d028abe4560a8706c293d8277",
        "size": 38471680,
        "url": "https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07032.bin",
    },
    "UPD07041": {
        "sha256": "6669a51c8b75cb50d42256cf23735f11f8bafbd115a991d7116cf19b95a2a693",
        "size": 2775040,
        "url": "https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07041.bin",
    },
    "UPD07044": {
        "sha256": "15e2d46690b498992d7d0b2cbdec63a5ef6744345459f2dc0a44254e2175468a",
        "size": 11100160,
        "url": "https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07044.bin",
    },
    "UPD07052": {
        "sha256": "a1469047115a455a18d19bbfc04a7ac538f24f24f173efb83afb770b157c915f",
        "size": 9164800,
        "url": "https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07052.bin",
    },
}

README_PDFS = {
    "UPD07032": ("91edfc52714ab949521c698361bc6196e3c1ad1962c3510b41c81bcbc11ff390", 853360),
    "UPD07041": ("771d6552e7d5c16d6c27134c0c21372503ba1f0e09680a433c08f7ae5b7000b0", 2269916),
    "UPD07044": ("48d0f37713747a06252228e593202531153e00679fedbf4512e7b5dca1de1ee4", 995580),
    "UPD07052": ("93eb7dd8c07c59ace6c0dd2301c02be75d23a1adcebcbce0ea2f3aa93dd3bed5", 1384977),
}

# Fixed evidence strings avoid copying arbitrary embedded build paths.
EVIDENCE_TOKENS = (
    "HmiMain3D", "HMI.service", "HMIShadersCache.service",
    "libTegra2Renderer.so", "libAppFramework.A.so", "libCoreFramework.A.so",
    "libDevIL.so", "LayerManager", "libEGL.so", "libGLESv2.so",
    "libwal2d.so", "libgraphics_cximage.so", "libTegra2Renderer",
    "TEGRA_GST_OPENMAX", "TEGRA_ENG_", "TEGRA_linux-3.1.10",
    "3.1.10-WR3.0.2ax_standard", "tegra-ehci.0", "tegra-ehci.2",
    "tegra_drv.so", "/dev/tegra_sema", "/dev/tegra_rpc",
    "ehci-hcd.ko", "videoin_module.ko", "libmtp.so.9", "libusb-0.1.so.4",
    "libBMWiAP.so.0", "libAndroid_plugin", "CarPlay",
    "SwupdateManager::USB", "fPIM_NOTES_USB_EXPORT",
    "fENT_MC_AUTO_BACKUPRESTORE", "ESoC3", "MPC5668G",
)

USB_CONFIG_KEYS = {
    "KDZ_PORT_PATH", "SIA_PORT_PATH", "KDZ_PORT_ID", "SIA_PORT_ID",
    "MAX_NUM_PASSIVE_DEVICES", "MAX_NUM_ACTIVE_DEVICES", "MAX_DATA_LENGTH",
    "MTP", "APPLE", "MSD", "DUMMY", "MTP_PATH", "APPLE_PATH", "MSD_PATH",
    "ANDROID_PATH", "MOUNT_READONLY", "MOUNTPOINT_ROOT_DIRECTORY",
    "MASS_STORAGE_DIRECTORY_PREFIX", "FORCING_MOUNT", "MTP_MAX_NUM_ITEMS",
    "MTP_MAX_BUFFER_SIZE", "MIN_VERSION_PROTOCOL", "MAX_VERSION_PROTOCOL",
    "USB1_GPIO_FILE_PATH", "USB2_GPIO_FILE_PATH", "USB3_GPIO_FILE_PATH",
    "DTC_CHECK_ON_USB1", "DTC_CHECK_ON_USB2", "DTC_CHECK_ON_USB3",
    "HISTORY_FILEPATH", "HISTORY_FILEPATH_SWITCHED",
    "SIA_IDS_STORED_FILE", "KDZ_IDS_STORED_FILE", "BLACKLIST_CABLE_IDS",
}


def evidence_tokens(data: bytes) -> list[str]:
    lower = data.lower()
    return [token for token in EVIDENCE_TOKENS
            if token.lower().encode("ascii") in lower]


def package_dependencies(swup):
    """Return dependency expressions as groups of OR-ed alternatives."""
    groups = []
    for dep in swup.findall("{*}compatibilitytable/{*}depends"):
        alternatives = []
        or_block = dep.find("{*}Or")
        source = or_block if or_block is not None else dep
        for item in source.findall("{*}dependedSWE"):
            def version(tag):
                node = item.find("{*}" + tag)
                return ".".join(node.findtext("{*}" + k) for k in
                                ("mainVersion", "subVersion", "patchVersion"))
            alternatives.append({
                "class": item.findtext("{*}processClass"),
                "id": item.findtext("{*}id"),
                "min": version("minVersion"),
                "max": version("maxVersion"),
            })
        groups.append(alternatives)
    return groups


def parse_config(blob: bytes) -> dict[str, str]:
    result = {}
    for line in blob.decode("utf-8", "replace").splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in USB_CONFIG_KEYS:
            result[key] = value
    return result


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inspect_update(name: str, data: bytes, pdf_path: Path | None = None) -> dict:
    expected = UPDATES[name]
    if len(data) != expected["size"] or sha256(data) != expected["sha256"]:
        raise ValueError(f"{name}: digest or size does not match pinned sample")
    result: dict[str, object] = {
        "name": name, "sha256": expected["sha256"], "size": expected["size"],
        "source_url": expected["url"], "container": "POSIX tar (GNU)",
        "packages": [], "payload_files": [], "elf": [],
        "evidence_tokens": {},
    }
    if pdf_path is not None and pdf_path.is_file():
        pdf = pdf_path.read_bytes()
        want_sha, want_size = README_PDFS[name]
        result["readme"] = {
            "sha256": sha256(pdf), "size": len(pdf),
            "matches_pinned": sha256(pdf) == want_sha and len(pdf) == want_size,
        }
    for member, payload in members(data):
        if member.endswith(".xml"):
            root = ET.fromstring(payload)
            header = root.find("{*}sweHeader")
            ident = root.find(".//{*}swipIdent")
            signature = root.find(".//{*}Signature")
            result["swip"] = {
                "file": member, "sha256": sha256(payload), "size": len(payload),
                "id": ident.findtext("{*}id") if ident is not None else None,
                "version": ".".join(ident.findtext("{*}" + k) for k in
                                    ("mainVersion", "subVersion", "patchVersion"))
                if ident is not None else None,
                "created": header.get("date") if header is not None else None,
                "comment": header.get("comment") if header is not None else None,
                "created_by": header.get("CreatedBy") if header is not None else None,
                "release_status": root.findtext(".//{*}releasestatus"),
                "vin_wildcard": root.findtext(".//{*}vinallow/{*}vin") == "*",
                "signature_algorithm": root.findtext(".//{*}SignatureMethod"),
                "digest_algorithm": root.findtext(".//{*}DigestMethod"),
            }
            result["ecu"] = sorted({e.get("name") for e in root.findall(".//{*}ECU")})
            result["subsystems"] = {
                e.attrib["subsystemID"]: {
                    "id": e.findtext("{*}id"),
                    "version": ".".join(e.findtext("{*}" + k) for k in
                                        ("mainVersion", "subVersion", "patchVersion")),
                }
                for e in root.findall(".//{*}SWUP") if "subsystemID" in e.attrib
            }
            xml_packages = {}
            for sw in root.findall(".//{*}SWUP"):
                ident = sw.findtext("{*}id")
                version = ".".join(sw.findtext("{*}" + k) for k in
                                   ("mainVersion", "subVersion", "patchVersion"))
                xml_packages[f"SWUP_{ident}_{version.replace('.', '_')}.bin"] = {
                    "id": ident, "version": version,
                    "subsystem": sw.attrib.get("subsystemID"),
                    "xml_hash": sw.attrib.get("HashValue"),
                    "res_reqs": sw.findtext("{*}resReqs"),
                    "install_time": sw.findtext("{*}installTime"),
                    "dependencies": package_dependencies(sw),
                }
            continue
        package = xml_packages.get(member)
        if package is None:
            raise ValueError(f"Package not described by SWIP: {member}")
        package = dict(package)
        package.update(file=member, file_sha256=sha256(payload), file_size=len(payload))
        package["xml_hash_matches"] = (
            __import__("base64").b64encode(
                hashlib.sha256(payload).digest()).decode() == package.pop("xml_hash")
        )
        package["payloads"] = {}
        for inner_name, inner in members(payload):
            if inner_name == "beschreibungstabelle.sgbm":
                package["descriptor_id"] = inner[1:5].hex().upper()
                package["hwel_word_present"] = any(
                    bytes.fromhex(word) in inner for word in ("00002747", "47270000"))
                continue
            if inner_name.endswith(".tar.gz"):
                with tarfile.open(fileobj=io.BytesIO(inner), mode="r:gz") as archive:
                    entries = archive.getmembers()
                package["payloads"][inner_name] = {
                    "regular": [e.name for e in entries if e.isfile()],
                    "symlinks": {e.name: e.linkname for e in entries if e.issym()},
                    "directories": sum(e.isdir() for e in entries),
                }
                for path, blob in members(inner, "r:gz"):
                    digest = sha256(blob)
                    file_record = {
                        "update": name, "package": member, "path": path,
                        "size": len(blob), "sha256": digest,
                        "elf": blob.startswith(b"\x7fELF"),
                    }
                    result["payload_files"].append(file_record)
                    if path.endswith((".conf", ".service", ".sh", ".txt", ".yml")):
                        if path.startswith("ceconn/etc/") and path.endswith(".conf"):
                            result.setdefault("usb_config", {})[path] = parse_config(blob)
                    hits = evidence_tokens(blob)
                    if hits:
                        result["evidence_tokens"][path] = hits
                    if hits := platform_tokens(blob):
                        result.setdefault("platform_tokens", {})[path] = hits
                    if not blob.startswith(b"\x7fELF"):
                        continue
                    elf = ELFFile(io.BytesIO(blob))
                    segments = list(elf.iter_segments())
                    result["elf"].append({
                        "update": name, "package": member, "path": path,
                        "sha256": digest, "size": len(blob),
                        "machine": elf["e_machine"], "bits": elf.elfclass,
                        "little": elf.little_endian, "flags": hex(elf["e_flags"]),
                        "etype": elf["e_type"], "osabi": elf["e_ident"]["EI_OSABI"],
                        "attributes": attributes_blob(blob),
                        "linux_abi": linux_abi(elf),
                        "interp": [s.get_interp_name() for s in segments
                                   if s["p_type"] == "PT_INTERP"],
                        "needed": [t.needed for s in segments
                                   if s["p_type"] == "PT_DYNAMIC"
                                   for t in s.iter_tags("DT_NEEDED")],
                        **runtime_metadata(elf),
                    })
            else:
                package.setdefault("auxiliary", []).append({
                    "name": inner_name, "size": len(inner), "sha256": sha256(inner),
                })
        result["packages"].append(package)
    return result


def attributes_blob(blob):
    fd = os.memfd_create("elf")
    with os.fdopen(fd, "wb") as stream:
        stream.write(blob)
        stream.flush()
        try:
            text = subprocess.check_output(
                ["readelf", "-A", f"/proc/self/fd/{fd}"],
                pass_fds=(fd,), text=True, timeout=5,
                env={"LC_ALL": "C", "PATH": "/usr/bin"})
        except subprocess.CalledProcessError:
            return []
    return [line.strip() for line in text.splitlines() if "Tag_" in line]


def build_catalog(firmware_dir: Path) -> dict:
    updates = []
    for name in sorted(UPDATES):
        path = firmware_dir / f"{name}.bin"
        updates.append(inspect_update(name, path.read_bytes(),
                                      firmware_dir / f"Readme_{name}_en.pdf"))
    package_hashes = {}
    file_hashes = {}
    elf_hashes = {}
    for update in updates:
        for package in update["packages"]:
            package_hashes.setdefault(package["file_sha256"], []).append(
                {"update": update["name"], "package": package["file"]})
        for item in update["payload_files"]:
            file_hashes.setdefault(item["sha256"], []).append(
                {"update": item["update"], "package": item["package"], "path": item["path"]})
        for item in update["elf"]:
            elf_hashes.setdefault(item["sha256"], []).append(
                {"update": item["update"], "package": item["package"], "path": item["path"]})
    unique_elf = {}
    for update in updates:
        for item in update["elf"]:
            unique_elf.setdefault(item["sha256"], item)
    needed = sorted({n for item in unique_elf.values() for n in item["needed"]})
    provided = sorted({n for item in unique_elf.values() for n in item["sonames"]})
    return {
        "updates": updates,
        "summary": {
            "updates": len(updates),
            "packages_total": sum(len(u["packages"]) for u in updates),
            "packages_unique": len(package_hashes),
            "payload_file_entries": sum(len(u["payload_files"]) for u in updates),
            "payload_files_unique": len(file_hashes),
            "elf_entries": sum(len(u["elf"]) for u in updates),
            "elf_unique": len(unique_elf),
            "needed_names_union": len(needed),
            "provided_sonames_union": len(provided),
            "needed_without_provider": len(set(needed) - set(provided)),
            "interpreter_count_unique": sum(
                bool(item["interp"]) for item in unique_elf.values()),
            "cortex_a9": sum(
                any('Tag_CPU_name: "Cortex-A9"' in a for a in item["attributes"])
                for item in unique_elf.values()),
            "cpu_7a": sum(
                any('Tag_CPU_name: "7-A"' in a for a in item["attributes"])
                for item in unique_elf.values()),
        },
        "duplicates": {
            "packages": {h: loc for h, loc in package_hashes.items() if len(loc) > 1},
            "files": {h: loc for h, loc in file_hashes.items() if len(loc) > 1},
            "elfs": {h: loc for h, loc in elf_hashes.items() if len(loc) > 1},
        },
        "union": {
            "needed_names": needed,
            "provided_sonames": provided,
            "needed_without_provider": sorted(set(needed) - set(provided)),
        },
    }


def compatibility_map(catalog: dict) -> list[dict]:
    rows = []
    for update in catalog["updates"]:
        for package in update["packages"]:
            rows.append({
                "update": update["name"], "package": package["file"],
                "id": package["id"], "version": package["version"],
                "subsystem": package["subsystem"],
                "dependencies": package["dependencies"],
            })
    return rows


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    catalog = build_catalog(root / "firmware/local")
    out = root / "reports/private/updates"
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalog.json").write_text(json.dumps(catalog, indent=2, sort_keys=True) + "\n")
    (root / "reports/private" / UPDATES["UPD07041"]["sha256"] /
     "matrix.json").write_text(json.dumps(catalog["updates"][1], indent=2, sort_keys=True) + "\n")
    summary = catalog["summary"]
    lines = ["# Pinned EntryNav update matrix", "",
             "| Update | SHA-256 | Bytes | Packages | Payload files | ELFs |",
             "|---|---|---:|---:|---:|---:|"]
    for update in catalog["updates"]:
        lines.append(f"| {update['name']} | `{update['sha256']}` | {update['size']} | "
                     f"{len(update['packages'])} | {len(update['payload_files'])} | "
                     f"{len(update['elf'])} |")
    lines += ["", "## Summary", "",
              f"- Packages: {summary['packages_total']} entries, "
              f"{summary['packages_unique']} unique hashes",
              f"- Payload files: {summary['payload_file_entries']} entries, "
              f"{summary['payload_files_unique']} unique hashes",
              f"- ELF objects: {summary['elf_entries']} entries, "
              f"{summary['elf_unique']} unique hashes",
              f"- Union DT_NEEDED: {summary['needed_names_union']} names, "
              f"{summary['needed_without_provider']} without SONAME provider in corpus",
              "", "## Compatibility gates for SWFL 00002466 100.011.001", ""]
    target = "100.011.001"
    for row in compatibility_map(catalog):
        accepted = any(alt["id"] == "00002466" and
                       alt["min"] <= target <= alt["max"]
                       for group in row["dependencies"] for alt in group)
        if accepted:
            lines.append(f"- {row['update']} {row['package']} ({row['id']} "
                         f"{row['version']}, {row['subsystem'] or 'no-subsystem'})")
    (out / "matrix.md").write_text("\n".join(lines) + "\n")
    print(out)
