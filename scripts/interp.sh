#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
dir=$(mktemp -d .lab/entry-XXXXXXXX)
trap 'rm -f "$dir/probe" "$dir/lib/ld-linux.so.3"; rmdir "$dir/lib" "$dir"' EXIT
mkdir "$dir/lib"
flags=(--target=armv7-linux-gnueabihf -mcpu=cortex-a9 -mfpu=vfpv3-d16
       -mfloat-abi=hard -nostdlib -fuse-ld=lld)
clang "${flags[@]}" -DHANDSHAKE=21 -Wl,-shared,-e,_start emulator/qemu/interp.S -o "$dir/lib/ld-linux.so.3"
clang "${flags[@]}" -Wl,-pie,--dynamic-linker=/lib/ld-linux.so.3 emulator/qemu/entry.S -o "$dir/probe"
LC_ALL=C readelf -l "$dir/probe" | grep -F '[Requesting program interpreter: /lib/ld-linux.so.3]'
for file in "$dir/probe" "$dir/lib/ld-linux.so.3"; do
    LC_ALL=C readelf -r "$file" | grep -q 'There are no relocations'
done
rc=0
timeout 5 qemu-arm-static -cpu cortex-a9,neon=off,vfp-d32=off -L "$dir" "$dir/probe" test || rc=$?
echo "Synthetic ARM interpreter handoff exit=$rc"
[[ $rc == 42 ]]
# A changed interpreter cookie must reach the guest's rejection branch.
clang "${flags[@]}" -DHANDSHAKE=20 -Wl,-shared,-e,_start emulator/qemu/interp.S -o "$dir/lib/ld-linux.so.3"
rc=0
timeout 5 qemu-arm-static -cpu cortex-a9,neon=off,vfp-d32=off -L "$dir" "$dir/probe" test || rc=$?
echo "Synthetic ARM invalid handshake exit=$rc"
[[ $rc == 91 ]]
