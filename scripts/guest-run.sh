#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd .lab/guest
exec qemu-system-arm -M vexpress-a9 -cpu cortex-a9 -smp 2 -m 1024M -accel tcg \
    -nodefaults -nic none -display none -monitor none -serial stdio -no-reboot \
    -audio none -kernel kernel -dtb board.dtb -initrd initrd.gz \
    -append 'console=ttyAMA0,115200 rdinit=/init maxcpus=2 panic=1 quiet'
