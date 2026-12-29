#!/usr/bin/env bash
# Fresh offline graphics checks in a temporary directory.
# Builds/runs only original synthetic lab probes; never touches host displays,
# network, guest images or the read-only lab guest sysroot.
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    cat <<'EOF'
Usage: bash scripts/check-gfx.sh [--require-egl]

Rebuilds and verifies the required offline CPU rendering path (CPU pattern
probe, diagnostic scene, determinism, and deterministic JSON/Markdown summary)
in fresh temporary storage with bounded commands. The CPU path must pass or the
script exits nonzero. Optional headless ARM EGL/GLES2 status is reported
separately as SKIPPED (with missing prerequisite names), passed or failed;
--require-egl makes a SKIPPED optional status exit nonzero. Fails on optional
EGL build/runtime/pixel errors. Verifies existing sysroot and guest artifact
fingerprints remain unchanged, removes temporary files, and never fetches
packages, accesses the network, rebuilds guest images or installs software.
EOF
    exit 0
fi
if [[ $# -gt 1 ]]; then
    echo "error: check-gfx.sh accepts only --require-egl or --help" >&2
    exit 2
fi
require_egl=0
if [[ $# -eq 1 ]]; then
    if [[ $1 != --require-egl ]]; then
        echo "error: unknown argument: $1 (use --help)" >&2
        exit 2
    fi
    require_egl=1
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
source scripts/env.sh

venv_py="$root/.lab/venv/bin/python"
if [[ ! -x "$venv_py" ]]; then
    echo "GFX cpu=SKIPPED reason=missing-venv-python"
    echo "GFX result=failed"
    exit 1
fi
for tool in clang ld.lld qemu-arm-static readelf; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "GFX cpu=SKIPPED reason=missing-$tool"
        echo "GFX result=failed"
        exit 1
    fi
done
if ! "$venv_py" -c 'import elftools' >/dev/null 2>&1; then
    echo "GFX cpu=SKIPPED reason=missing-pyelftools"
    echo "GFX result=failed"
    exit 1
fi
for required in \
    tools/gfx_summary.py \
    tools/gfx_egl.py \
    tools/gfx_prereq.py \
    tools/gfx_shader.py \
    tools/gfx_runner.py \
    emulator/runtime/gfx/cpu_probe.c \
    emulator/runtime/gfx/scene_probe.c \
    emulator/runtime/gfx/gles2_shader_probe.c; do
    if [[ ! -f "$required" ]]; then
        echo "GFX cpu=SKIPPED reason=missing-$required"
        echo "GFX result=failed"
        exit 1
    fi
done

work="$(mktemp -d "${TMPDIR:-/tmp}/entrynav-gfx-check.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT

cat > "$work/verify_summary.py" <<'PY'
import json
import sys

summary_path, root, require_egl_text = sys.argv[1:4]
require_egl = require_egl_text == "1"
raw = open(summary_path, encoding="utf-8").read()
if str(root) in raw or "/home/" in raw:
    print("GFX private-path-leak=failed", file=sys.stderr)
    raise SystemExit(13)
summary = json.loads(raw)
if summary.get("schema") != "entrynav-gfx-summary/v1":
    print("GFX summary-schema=failed", file=sys.stderr)
    raise SystemExit(13)
inferences = summary.get("inferences") or {}
if inferences.get("gpu_acceleration") is not False or inferences.get("bmw_compatibility") is not False or inferences.get("original_hmi_executed") is not False:
    print("GFX inference-policy=failed", file=sys.stderr)
    raise SystemExit(13)
verification = summary.get("verification") or {}
if not (
    verification.get("cpu_pixels_ok") is True
    and verification.get("scene_frames_ok") is True
    and verification.get("determinism_ok") is True
    and verification.get("required_cpu_path_ok") is True
):
    print("GFX cpu=failed", file=sys.stderr)
    print(json.dumps(verification, sort_keys=True), file=sys.stderr)
    raise SystemExit(10)
results = summary["results"]
cpu = results["cpu_pixels"]
scene = results["diagnostic_scene"]
print("GFX cpu=ok width=%s height=%s frame-sha256=%s" % (cpu["dimensions"]["width"], cpu["dimensions"]["height"], cpu["frame_sha256"]))
scene_hashes = ",".join(frame["frame_sha256"] for frame in scene["frames"])
print("GFX scene=ok frames=%d frame-sha256=%s" % (len(scene["frames"]), scene_hashes))
print("GFX determinism=ok fresh-runs=%s" % results["determinism"]["fresh_runs"])
print("GFX summary=ok")
egl = results.get("optional_egl") or {}
status = egl.get("status")
if status == "failed":
    print("GFX optional-egl=FAILED error-code=%s" % egl.get("error_code"))
    raise SystemExit(11)
if status == "skipped":
    names = ",".join(egl.get("missing_prerequisites") or [])
    print("GFX optional-egl=SKIPPED prerequisites=%s" % names)
    if require_egl:
        print("GFX require-egl=failed")
        raise SystemExit(12)
elif status == "passed":
    evidence = egl.get("evidence") or {}
    print("GFX optional-egl=ok checksum=%s" % evidence.get("checksum", ""))
else:
    print("GFX optional-egl=failed-missing-status", file=sys.stderr)
    raise SystemExit(13)
PY

guest_fingerprint() {
    timeout 90 "$venv_py" - "$root" <<'PY'
import hashlib
import os
import sys
from pathlib import Path

root = Path(sys.argv[1])
base = root / ".lab/guest"
if not base.exists():
    print("absent")
    raise SystemExit(0)
entries = []
for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
    dirnames.sort()
    filenames.sort()
    current = Path(dirpath)
    for name in list(dirnames):
        path = current / name
        if path.is_symlink():
            entries.append(f"L {path.relative_to(root).as_posix()} {os.readlink(path)}")
    for name in filenames:
        path = current / name
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            entries.append(f"L {rel} {os.readlink(path)}")
        elif path.is_file():
            with path.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            entries.append(f"F {rel} {path.stat().st_size} {digest}")
        else:
            entries.append(f"O {rel}")
digest = hashlib.sha256()
for entry in sorted(entries):
    digest.update((entry + "\n").encode("utf-8"))
print(digest.hexdigest())
PY
}

gfx_failed=0
sysroot="$root/.lab/guest/sysroot"
sysroot_present=0
sysroot_before=""
if [[ -d "$sysroot" ]]; then
    sysroot_present=1
    if ! sysroot_before="$(timeout 30 "$venv_py" -m tools.linkage_sysroot --sysroot "$sysroot" --fingerprint 2>"$work/sysroot-before.err")"; then
        echo "GFX sysroot-fingerprint=failed" >&2
        cat "$work/sysroot-before.err" >&2
        echo "GFX result=failed"
        exit 1
    fi
    echo "GFX sysroot-fingerprint=ok"
else
    echo "GFX sysroot-fingerprint=SKIPPED reason=lab-sysroot-absent"
fi

guest_before=""
if [[ -d "$root/.lab/guest" ]]; then
    if ! guest_before="$(guest_fingerprint)"; then
        echo "GFX guest-artifacts-fingerprint=failed" >&2
        echo "GFX result=failed"
        exit 1
    fi
    echo "GFX guest-artifacts-fingerprint=ok"
else
    echo "GFX guest-artifacts-fingerprint=SKIPPED reason=lab-guest-absent"
fi

if ! timeout 180 "$venv_py" -m tools.gfx_summary \
    --sysroot "$sysroot" \
    --json-out "$work/summary.json" \
    --markdown-out "$work/summary.md" \
    --timeout 20 \
    >"$work/summary.log" 2>&1; then
    echo "GFX summary-generation=failed" >&2
    tail -60 "$work/summary.log" >&2
    gfx_failed=1
else
    echo "GFX summary-generation=ok"
    set +e
    timeout 30 "$venv_py" "$work/verify_summary.py" \
        "$work/summary.json" "$root" "$require_egl" \
        >"$work/verify.out" 2>"$work/verify.err"
    verify_rc=$?
    set -e
    cat "$work/verify.out"
    if [[ $verify_rc -ne 0 ]]; then
        cat "$work/verify.err" >&2
        gfx_failed=1
    fi
    json_sha="$(sha256sum "$work/summary.json" | awk '{print $1}')"
    md_sha="$(sha256sum "$work/summary.md" | awk '{print $1}')"
    echo "GFX summary-json-sha256=$json_sha"
    echo "GFX summary-markdown-sha256=$md_sha"
fi

if [[ $sysroot_present -eq 1 ]]; then
    sysroot_after="$(timeout 30 "$venv_py" -m tools.linkage_sysroot --sysroot "$sysroot" --fingerprint)"
    if [[ "$sysroot_before" != "$sysroot_after" ]]; then
        echo "GFX sysroot-unchanged=failed"
        gfx_failed=1
    else
        echo "GFX sysroot-unchanged=ok"
    fi
else
    echo "GFX sysroot-unchanged=SKIPPED reason=lab-sysroot-absent"
fi
if [[ -d "$root/.lab/guest" ]]; then
    guest_after="$(guest_fingerprint)"
    if [[ "$guest_before" != "$guest_after" ]]; then
        echo "GFX guest-artifacts-unchanged=failed"
        gfx_failed=1
    else
        echo "GFX guest-artifacts-unchanged=ok"
    fi
else
    echo "GFX guest-artifacts-unchanged=SKIPPED reason=lab-guest-absent"
fi

if [[ $gfx_failed -ne 0 ]]; then
    echo "GFX result=failed"
    exit 1
fi
echo "GFX result=ok"
