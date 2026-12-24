#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
for tool in git python3 gcc clang ld.lld readelf qemu-arm-static qemu-aarch64-static qemu-system-arm qemu-img dtc; do
 "$tool" --version | sed -n '1p'
done
qemu-system-arm -machine help | grep '^virt '
for tool in podman gh uv gdb r2 ghidra binwalk strace ltrace candump; do
 command -v "$tool" || echo "optional, unavailable: $tool"
done
