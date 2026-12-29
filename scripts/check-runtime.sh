#!/usr/bin/env bash
# Repeatable offline checks for the synthetic runtime probes and lab guest.
# Builds only the lab probe sources in a fresh temporary directory.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
source scripts/env.sh

sysroot="$root/.lab/guest/sysroot"
libdir="$sysroot/lib/arm-linux-gnueabihf"
loader="$libdir/ld-linux-armhf.so.3"
libc="$libdir/libc.so.6"
venv_python="$root/.lab/venv/bin/python"
qemu_arm="$(command -v qemu-arm-static || true)"
clang_bin="$(command -v clang || true)"
lld_bin="$(command -v ld.lld || true)"

for required in "$loader" "$libc" "$venv_python" "$clang_bin" "$lld_bin" "$qemu_arm" \
    emulator/runtime/libanswer.c emulator/runtime/probe.c \
    scripts/guest-run.sh emulator/panel.py; do
    if [[ -z "$required" || ! -e "$required" ]]; then
        echo "check-runtime: missing prerequisite: $required" >&2
        exit 1
    fi
done

guest_artifacts=(
    .lab/guest/kernel
    .lab/guest/board.dtb
    .lab/guest/initrd.gz
)
for artifact in "${guest_artifacts[@]}"; do
    if [[ ! -f "$artifact" ]]; then
        echo "check-runtime: missing pre-existing guest artifact: $artifact" >&2
        exit 1
    fi
done
guest_before="$(sha256sum "${guest_artifacts[@]}")"

work="$(mktemp -d "${TMPDIR:-/tmp}/entrynav-runtime-check.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT

echo "check-runtime: building synthetic probe in fresh temporary directory"
timeout 30 "$clang_bin" --target=armv7-linux-gnueabihf -mcpu=cortex-a9 \
    -mfpu=vfpv3-d16 -mfloat-abi=hard -fPIC \
    -fno-asynchronous-unwind-tables -fno-unwind-tables \
    -c emulator/runtime/libanswer.c -o "$work/libanswer.o"
timeout 30 "$lld_bin" -shared -soname libanswer.so.1 "$work/libanswer.o" \
    -o "$work/libanswer.so.1"
timeout 30 "$clang_bin" --target=armv7-linux-gnueabihf -mcpu=cortex-a9 \
    -mfpu=vfpv3-d16 -mfloat-abi=hard -fPIE -nostdlib \
    -fno-asynchronous-unwind-tables -fno-unwind-tables -fuse-ld=lld \
    -Wl,-pie,--dynamic-linker=/lib/ld-linux.so.3 \
    emulator/runtime/probe.c -L"$work" -l:libanswer.so.1 "$libc" -o "$work/probe"

timeout 20 "$venv_python" - "$work/probe" "$work/libanswer.so.1" <<'PY'
import sys
from tools.runtime_elf import inspect_elf

probe = inspect_elf(sys.argv[1])
library = inspect_elf(sys.argv[2])
assert probe.interp == "/lib/ld-linux.so.3", probe.interp
assert "libanswer.so.1" in probe.needed, probe.needed
assert probe.machine == "EM_ARM" and probe.class_bits == 32
assert probe.little_endian and probe.eabi_version == 5
assert probe.float_abi == "hard" and probe.vfp_args == "vfp"
assert library.soname == "libanswer.so.1", library.soname
print("RUNTIME elf-metadata=ok")
PY

rootcopy="$work/root"
mkdir -p "$rootcopy/lib/arm-linux-gnueabihf" "$rootcopy/bin"
cp "$loader" "$rootcopy/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3"
cp "$libc" "$rootcopy/lib/arm-linux-gnueabihf/libc.so.6"
ln -s ld-linux-armhf.so.3 "$rootcopy/lib/ld-linux.so.3"
ln -s arm-linux-gnueabihf/ld-linux-armhf.so.3 "$rootcopy/lib/ld-linux-armhf.so.3"
ln -s arm-linux-gnueabihf/libc.so.6 "$rootcopy/lib/libc.so.6"
cp "$work/probe" "$rootcopy/bin/probe"
cp "$work/libanswer.so.1" "$rootcopy/lib/libanswer.so.1"

rc=0
timeout 10 "$qemu_arm" -L "$rootcopy" "$rootcopy/bin/probe" \
    >"$work/positive.out" 2>"$work/positive.err" || rc=$?
if [[ $rc -ne 42 ]]; then
    echo "check-runtime: positive probe expected exit 42, got $rc" >&2
    cat "$work/positive.err" >&2
    exit 1
fi
if [[ -s "$work/positive.out" || -s "$work/positive.err" ]]; then
    echo "check-runtime: positive probe produced unexpected output" >&2
    cat "$work/positive.out" "$work/positive.err" >&2
    exit 1
fi
echo "RUNTIME probe-exit=42"

rm "$rootcopy/lib/libanswer.so.1"
rc=0
timeout 10 "$qemu_arm" -L "$rootcopy" "$rootcopy/bin/probe" \
    >"$work/negative.out" 2>"$work/negative.err" || rc=$?
if [[ $rc -eq 0 || $rc -eq 42 ]]; then
    echo "check-runtime: negative missing-library probe unexpectedly exited $rc" >&2
    exit 1
fi
if ! grep -Fq "libanswer.so.1" "$work/negative.err" \
    || ! grep -Fq "cannot open shared object file" "$work/negative.err"; then
    echo "check-runtime: negative probe did not report missing libanswer.so.1" >&2
    cat "$work/negative.err" >&2
    exit 1
fi
echo "RUNTIME missing-library-exit=$rc"

echo "check-runtime: checking pre-existing networkless ARM guest"
guest_rc=0
timeout 120 python3 emulator/panel.py --check \
    >"$work/guest.log" 2>&1 || guest_rc=$?
if [[ $guest_rc -ne 0 ]]; then
    echo "check-runtime: panel --check failed with exit $guest_rc" >&2
    tail -60 "$work/guest.log" >&2
    exit 1
fi
guest_after="$(sha256sum "${guest_artifacts[@]}")"
if [[ "$guest_before" != "$guest_after" ]]; then
    echo "check-runtime: pre-existing guest artifacts changed" >&2
    exit 1
fi
echo "RUNTIME guest-check=ok artifacts-preserved"
