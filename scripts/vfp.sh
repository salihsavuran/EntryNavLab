#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
clang --target=armv7-linux-gnueabihf -mcpu=cortex-a9 -mfpu=vfpv3-d16 -mfloat-abi=hard \
 -O1 -ffreestanding -nostdlib -static -fuse-ld=lld emulator/qemu/vfp.c -o .lab/vfp
LC_ALL=C readelf -A .lab/vfp | grep 'Tag_ABI_VFP_args: VFP registers'
rc=0
timeout 5 qemu-arm-static -cpu cortex-a9 .lab/vfp || rc=$?
echo "ARMv7 VFP exit=$rc"
[[ $rc == 42 ]]
# Exercise the narrower ELF feature baseline independently of the default CPU.
rc=0
timeout 5 qemu-arm-static -cpu cortex-a9,neon=off,vfp-d32=off .lab/vfp || rc=$?
echo "ARMv7 VFP D16 without NEON exit=$rc"
[[ $rc == 42 ]]
