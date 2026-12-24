"""Offline catalog for reviewed, unpacked resources. Never execute input files."""
import argparse
import hashlib
import io
import json
import re
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "firmware/local/resources"
CACHE = ROOT / "reports/private/resources"
TARGETS = {
    suffix.zfill(8): version
    for version, ids in (
        ("100.008.001", "22C4"),
        ("100.008.003", "245F 2250 2251 2460 2461 2462"),
        ("100.011.001", "225D 225F 245B 245C 245D 245E 246D 2465 2466"),
    ) for suffix in ids.split()
}
UNIT = re.compile(r"SWFL[-_]([0-9A-F]{8})[-_](\d{3})[._](\d{3})[._](\d{3})", re.I)
LIMIT = 16 * 1024 * 1024


def decode(data):
    with Image.open(io.BytesIO(data), formats=["PNG", "BMP", "JPEG"]) as image:
        if max(image.size) > 4096 or image.width * image.height > 4_000_000:
            raise ValueError("Oversized image")
        if getattr(image, "n_frames", 1) != 1:
            raise ValueError("Animated input")
        image.load()
        return image.convert("RGBA")


def catalog(source=SOURCE, cache=CACHE):
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Provide reviewed files under firmware/local/resources")
    cache.mkdir(parents=True, exist_ok=True)
    records = []
    for path in sorted(source.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(source)
        item = {"path": str(rel), "bytes": path.stat().st_size, "status": "unclassified"}
        records.append(item)
        matches = [UNIT.fullmatch(part) for part in rel.parts[:-1]]
        matches = [m for m in matches if m]
        if len(matches) == 1:
            unit, *version = matches[0].groups()
            item.update(unit=unit.upper(), version=".".join(version),
                        target_version_match=TARGETS.get(unit.upper()) == ".".join(version))
        if path.name in ("HmiMain3D", "HMI.service", "HMIShadersCache.service"):
            item["status"] = "hmi_filename_only"
            continue
        if not item["bytes"]:
            item["status"] = "empty"
            continue
        if path.suffix.lower() not in (".png", ".bmp", ".jpg", ".jpeg"):
            continue
        if item["bytes"] > LIMIT:
            item["status"] = "oversized"
            continue
        data = path.read_bytes()
        try:
            image = decode(data)
        except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
            item["status"] = "invalid"
            continue
        digest = hashlib.sha256(data).hexdigest()
        item.update(status="image", sha256=digest, size=list(image.size))
        target = cache / digest
        if not target.exists():
            with target.open("xb") as stream:
                stream.write(data)
    (cache / "catalog.json").write_text(json.dumps({"targets": TARGETS, "files": records}, indent=2))
    return records


def load_asset(digest, cache=CACHE):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Expected lowercase SHA-256")
    path = cache / digest
    if path.is_symlink() or path.stat().st_size > LIMIT:
        raise ValueError("Invalid resource")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Resource changed")
    return decode(data)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    SOURCE.mkdir(parents=True, exist_ok=True)
    entries = catalog()
    print(len(entries), "files,", sum(e["status"] == "image" for e in entries), "images")
