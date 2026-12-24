"""Classify reviewed file lists without accessing any listed path."""
import json
from pathlib import PurePosixPath
from resources import CACHE, SOURCE, TARGETS, UNIT

MAIN = "/optmmc/hmi/bin/HmiMain3D"


def classify(line):
    if not line.startswith("/") or "//" in line or "\\" in line:
        return None
    path = PurePosixPath(line)
    if ".." in path.parts or str(path) != line:
        return None
    if line == MAIN:
        return "main_application"
    if line in ("/lib/systemd/system/HMI.service", "/lib/systemd/system/HMIShadersCache.service"):
        return "service"
    if not line.startswith(("/opt/hmi/", "/optmmc/hmi/")):
        return None
    if path.name.lower() == "license.txt":
        return "license"
    if path.suffix.lower() in (".png", ".bmp", ".jpg", ".jpeg", ".dds", ".ktx"):
        return "image_candidate"
    if path.suffix.lower() in (".ttf", ".otf", ".ttc"):
        return "font_candidate"
    return "other_hmi_path"


def review(source=SOURCE):
    result = {key: {"expected": value, "lists": []} for key, value in TARGETS.items()}
    for file in sorted(source.glob("*/files.txt")):
        match = UNIT.fullmatch(file.parent.name)
        if not match or file.is_symlink() or file.parent.is_symlink() or not file.is_file():
            continue
        key, *parts = match.groups()
        key = key.upper()
        if key not in result:
            continue
        if file.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("File list exceeds 8 MiB")
        evidence = {}
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            kind = classify(line)
            if kind:
                evidence.setdefault(kind, set()).add(line)
        result[key]["lists"].append({
            "version": ".".join(parts), "matches": ".".join(parts) == TARGETS[key],
            "paths": {k: sorted(v) for k, v in evidence.items()},
        })
    return result


if __name__ == "__main__":
    report = review()
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / "manifest.json").write_text(json.dumps(report, indent=2) + "\n")
    print(sum(any(x["matches"] for x in row["lists"]) for row in report.values()),
          "of", len(report), "target versions have file lists")
