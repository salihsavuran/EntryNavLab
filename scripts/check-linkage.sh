#!/usr/bin/env bash
# Offline repeatable linkage checks in a fresh temporary directory.
# Builds only original synthetic probes; never rebuilds or executes guest images.
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    cat <<'EOF'
Usage: bash scripts/check-linkage.sh

Rebuilds and validates the original synthetic linkage probes offline in a fresh
temporary directory with bounded commands. Reports explicit SKIPPED lines if
optional qemu-arm-static or the read-only lab sysroot is unavailable, propagates
errors, and verifies the lab sysroot fingerprint remains unchanged. Does not
fetch packages, access the network, build guest images or execute third-party
programs.
EOF
    exit 0
fi
if [[ $# -ne 0 ]]; then
    echo "error: check-linkage.sh takes no arguments (use --help)" >&2
    exit 2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
source scripts/env.sh

venv_py="$root/.lab/venv/bin/python"
if [[ ! -x "$venv_py" ]]; then
    echo "LINKAGE build=SKIPPED reason=missing-venv-python"
    echo "LINKAGE result=blocked"
    exit 1
fi
for tool in clang ld.lld readelf; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "LINKAGE build=SKIPPED reason=missing-$tool"
        echo "LINKAGE result=blocked"
        exit 1
    fi
done
if ! "$venv_py" -c 'import elftools' >/dev/null 2>&1; then
    echo "LINKAGE build=SKIPPED reason=missing-pyelftools"
    echo "LINKAGE result=blocked"
    exit 1
fi
for required in \
    emulator/runtime/linkage/link_library.c \
    emulator/runtime/linkage/link_consumer.c \
    tools/linkage_report.py \
    tools/linkage_sysroot.py \
    tests/fixtures/linkage/sysroot_requirements.json; do
    if [[ ! -f "$required" ]]; then
        echo "LINKAGE build=SKIPPED reason=missing-$required"
        echo "LINKAGE result=blocked"
        exit 1
    fi
done

work="$(mktemp -d "${TMPDIR:-/tmp}/entrynav-linkage-check.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT

cat > "$work/verify_report.py" <<'PY'
import json
import sys

report = json.load(open(sys.argv[1], encoding="utf-8"))
assert report["schema"] == "entrynav-linkage-report/v1"
summary = report["summary"]
assert summary["consistent"] == 3, summary
assert summary["positive_return"] == 1, summary
assert summary["expected_failures"] == 2, summary
assert summary["timeouts"] == 0, summary
for row in report["predicted_vs_observed"]:
    assert row["consistent"] is True, row
    assert row["observed"]["isolated_tree"] is True, row
    assert row["observed"]["immediate_binding"] is True, row
print("LINKAGE report=ok consistent=3 variants=3")
PY

cat > "$work/verify_static_report.py" <<'PY'
import json
import sys

report = json.load(open(sys.argv[1], encoding="utf-8"))
assert report["schema"] == "entrynav-linkage-report/v1"
assert report["limits"]["runtime_skipped"] is True
assert report["summary"].get("skipped") == 3, report["summary"]
for row in report["predicted_vs_observed"]:
    assert row["observed"]["skipped"] is True, row
    assert row["outcome"] == "skipped", row
print("LINKAGE static-report=ok skipped=3")
PY

cat > "$work/verify_audit.py" <<'PY'
import json
import sys

report = json.load(open(sys.argv[1], encoding="utf-8"))
assert report["schema"] == "entrynav-linkage-sysroot-audit/v1"
assert report["exact_glibc_release_required"] is False
summary = report["summary"]
expected = {
    "satisfied": 2,
    "missing_library": 1,
    "missing_symbol": 1,
    "missing_version": 1,
    "unknown": 1,
    "total": 6,
}
for key, value in expected.items():
    assert summary[key] == value, (key, summary)
print(
    "LINKAGE sysroot-audit=ok c_providers=%d cxx_providers=%d"
    % (report["providers"]["c_count"], report["providers"]["cxx_count"])
)
PY

sysroot="$root/.lab/guest/sysroot"
sysroot_present=0
sysroot_before=""
if [[ -d "$sysroot" ]]; then
    sysroot_present=1
    if ! sysroot_before="$(timeout 30 "$venv_py" -m tools.linkage_sysroot \
        --sysroot "$sysroot" --fingerprint)"; then
        echo "LINKAGE sysroot-fingerprint=failed"
        echo "LINKAGE result=failed"
        exit 1
    fi
    echo "LINKAGE sysroot-fingerprint=ok"
else
    echo "LINKAGE sysroot-fingerprint=SKIPPED reason=lab-sysroot-absent"
fi

qemu_present=0
if command -v qemu-arm-static >/dev/null 2>&1; then
    qemu_present=1
fi

if [[ $qemu_present -eq 1 && $sysroot_present -eq 1 ]]; then
    if ! timeout 120 "$venv_py" -m tools.linkage_report \
        --format both \
        --json-out "$work/report.json" \
        --markdown-out "$work/report.md" \
        --work-directory "$work/report-work" \
        >"$work/report.log" 2>&1; then
        echo "LINKAGE report=failed" >&2
        tail -60 "$work/report.log" >&2
        echo "LINKAGE result=failed"
        exit 1
    fi
    if ! timeout 20 "$venv_py" "$work/verify_report.py" "$work/report.json"; then
        echo "LINKAGE result=failed"
        exit 1
    fi
    json_sha="$(sha256sum "$work/report.json" | awk '{print $1}')"
    md_sha="$(sha256sum "$work/report.md" | awk '{print $1}')"
    echo "LINKAGE report-json-sha256=$json_sha"
    echo "LINKAGE report-markdown-sha256=$md_sha"
else
    echo "LINKAGE runtime=SKIPPED reason=missing-qemu-arm-static-or-lab-sysroot"
    echo "LINKAGE timeout-check=SKIPPED reason=missing-qemu-arm-static-or-lab-sysroot"
    if ! timeout 120 "$venv_py" -m tools.linkage_report \
        --skip-runtime \
        --format both \
        --json-out "$work/report.json" \
        --markdown-out "$work/report.md" \
        --work-directory "$work/report-work" \
        >"$work/report.log" 2>&1; then
        echo "LINKAGE static-report=failed" >&2
        tail -60 "$work/report.log" >&2
        echo "LINKAGE result=failed"
        exit 1
    fi
    if ! timeout 20 "$venv_py" "$work/verify_static_report.py" "$work/report.json"; then
        echo "LINKAGE result=failed"
        exit 1
    fi
    json_sha="$(sha256sum "$work/report.json" | awk '{print $1}')"
    md_sha="$(sha256sum "$work/report.md" | awk '{print $1}')"
    echo "LINKAGE static-report-json-sha256=$json_sha"
    echo "LINKAGE static-report-markdown-sha256=$md_sha"
fi

if [[ $sysroot_present -eq 1 ]]; then
    if ! timeout 60 "$venv_py" -m tools.linkage_sysroot \
        --sysroot "$sysroot" \
        --requirements tests/fixtures/linkage/sysroot_requirements.json \
        >"$work/audit.json" 2>"$work/audit.err"; then
        echo "LINKAGE sysroot-audit=failed" >&2
        cat "$work/audit.err" >&2
        echo "LINKAGE result=failed"
        exit 1
    fi
    if ! timeout 20 "$venv_py" "$work/verify_audit.py" "$work/audit.json"; then
        echo "LINKAGE result=failed"
        exit 1
    fi
    sysroot_after="$(timeout 30 "$venv_py" -m tools.linkage_sysroot \
        --sysroot "$sysroot" --fingerprint)"
    if [[ "$sysroot_before" != "$sysroot_after" ]]; then
        echo "LINKAGE sysroot-unchanged=failed"
        echo "LINKAGE result=failed"
        exit 1
    fi
    echo "LINKAGE sysroot-unchanged=ok"
else
    echo "LINKAGE sysroot-audit=SKIPPED reason=lab-sysroot-absent"
    echo "LINKAGE sysroot-unchanged=SKIPPED reason=lab-sysroot-absent"
fi

echo "LINKAGE result=ok"
