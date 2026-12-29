#!/usr/bin/env bash
# Bounded headless display/video/composition verification.
# Default mode never opens a display. --gui-smoke is opt-in for Codex.
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    cat <<'EOF'
Usage: bash scripts/check-display.sh [--gui-smoke] [--out-dir DIR]

Runs bounded offline headless checks in fresh temporary storage: environment
inventory, existing check-mesa baseline, fresh ARM GLES2 800x480 display probe
under qemu-arm-static/Mesa softpipe, deterministic FFV1/Matroska generation and
ffprobe validation, bounded host RGBA decode, ARM GLES2 texture upload probe,
host CPU overlay composition on ARM-rendered frames, and headless viewer
adapter/controller checks. Produces deterministic evidence.json and evidence.md
separate from timing-only metrics.json. Required stage skips/failures fail the
script (no false success). Optional --gui-smoke runs the timed Tk viewer smoke
prepared for Codex; default headless runs never open a display or capture the
desktop. --out-dir copies evidence.json, evidence.md and metrics.json to an
explicit directory. No network fetch, upload, package install, guest rebuild,
original BMW software, vehicle/device access or media in Git.
EOF
    exit 0
fi

gui_smoke=0
out_dir=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --gui-smoke)
            gui_smoke=1
            shift
            ;;
        --out-dir)
            if [[ $# -lt 2 || -z "$2" ]]; then
                echo "error: --out-dir requires a path" >&2
                exit 2
            fi
            out_dir="$2"
            shift 2
            ;;
        *)
            echo "error: unknown argument: $1 (use --help)" >&2
            exit 2
            ;;
    esac
done

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
source scripts/env.sh

venv_py="$root/.lab/venv/bin/python"
if [[ ! -x "$venv_py" ]]; then
    echo "DISPLAY missing-prerequisites=missing-venv-python"
    echo "DISPLAY result=failed"
    exit 1
fi
if ! "$venv_py" -c 'import elftools' >/dev/null 2>&1; then
    echo "DISPLAY missing-prerequisites=missing-pyelftools"
    echo "DISPLAY result=failed"
    exit 1
fi
if [[ ! -f "$root/tools/display_check.py" ]]; then
    echo "DISPLAY missing-prerequisites=missing-tools/display_check.py"
    echo "DISPLAY result=failed"
    exit 1
fi

work="$(mktemp -d "${TMPDIR:-/tmp}/entrynav-display-check.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT

gui_arg=()
if [[ $gui_smoke -eq 1 ]]; then
    gui_arg=(--gui-smoke)
fi

set +e
timeout 300 "$venv_py" -m tools.display_check \
    --project-root "$root" \
    --json-out "$work/evidence.json" \
    --md-out "$work/evidence.md" \
    --metrics-out "$work/metrics.json" \
    --gui-smoke-seconds 8 \
    --timeout 120 \
    "${gui_arg[@]}" \
    >"$work/run.out" 2>"$work/run.err"
run_rc=$?
set -e
cat "$work/run.out"
if [[ -s "$work/run.err" ]]; then
    cat "$work/run.err" >&2
fi
if [[ $run_rc -ne 0 ]]; then
    echo "DISPLAY pipeline-exit=$run_rc"
fi

verify_rc=0
if [[ -s "$work/evidence.json" && -s "$work/evidence.md" && -s "$work/metrics.json" ]]; then
    set +e
    timeout 30 "$venv_py" - "$work/evidence.json" "$work/evidence.md" "$work/metrics.json" <<'PY'
import json
import pathlib
import sys

evidence_path = pathlib.Path(sys.argv[1])
markdown_path = pathlib.Path(sys.argv[2])
metrics_path = pathlib.Path(sys.argv[3])
evidence_text = evidence_path.read_text(encoding="utf-8")
markdown_text = markdown_path.read_text(encoding="utf-8")
metrics_text = metrics_path.read_text(encoding="utf-8")
evidence = json.loads(evidence_text)
metrics = json.loads(metrics_text)
if evidence.get("schema") != "entrynav-display-evidence/v1":
    print("DISPLAY evidence-schema=failed", file=sys.stderr)
    raise SystemExit(20)
summary = evidence.get("summary") or {}
if summary.get("ok") is not True or summary.get("overall_status") != "passed":
    print("DISPLAY required-stages=failed", file=sys.stderr)
    raise SystemExit(21)
if summary.get("required_skips") or summary.get("required_failures") or summary.get("required_not_run"):
    print("DISPLAY required-stages=failed", file=sys.stderr)
    raise SystemExit(21)
for stage in evidence.get("stages") or []:
    if stage.get("required") and stage.get("status") != "passed":
        print("DISPLAY required-stages=failed", file=sys.stderr)
        raise SystemExit(21)
if evidence.get("timing_data_separate") is not True:
    print("DISPLAY timing-separation=failed", file=sys.stderr)
    raise SystemExit(22)
for forbidden in ("elapsed_s", "measured_throughput_fps", "total_wall_elapsed_s"):
    if forbidden in evidence_text or forbidden in markdown_text:
        print("DISPLAY timing-separation=failed", file=sys.stderr)
        raise SystemExit(22)
if metrics.get("schema") != "entrynav-display-metrics/v1":
    print("DISPLAY metrics-schema=failed", file=sys.stderr)
    raise SystemExit(23)
if "elapsed_s" not in (metrics.get("headless") or {}):
    print("DISPLAY metrics-elapsed-missing=failed", file=sys.stderr)
    raise SystemExit(23)
if (metrics.get("gui") or {}).get("displayed") is not None:
    print("DISPLAY gui-unavailable-null=failed", file=sys.stderr)
    raise SystemExit(23)
print("DISPLAY required-stages=ok")
print("DISPLAY evidence-separate-timing=ok")
print("DISPLAY metrics-separate=ok")
PY
    verify_rc=$?
    set -e
    json_sha="$(sha256sum "$work/evidence.json" | awk '{print $1}')"
    md_sha="$(sha256sum "$work/evidence.md" | awk '{print $1}')"
    metrics_sha="$(sha256sum "$work/metrics.json" | awk '{print $1}')"
    echo "DISPLAY evidence-json-sha256=$json_sha"
    echo "DISPLAY evidence-markdown-sha256=$md_sha"
    echo "DISPLAY metrics-json-sha256=$metrics_sha"
    if [[ -n "$out_dir" ]]; then
        mkdir -p "$out_dir"
        cp "$work/evidence.json" "$out_dir/evidence.json"
        cp "$work/evidence.md" "$out_dir/evidence.md"
        cp "$work/metrics.json" "$out_dir/metrics.json"
        echo "DISPLAY out-dir=written"
    fi
else
    echo "DISPLAY evidence=failed-missing"
    verify_rc=1
fi

if [[ $run_rc -ne 0 || $verify_rc -ne 0 ]]; then
    echo "DISPLAY result=failed"
    exit 1
fi
echo "DISPLAY result=ok"
