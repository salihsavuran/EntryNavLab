#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
mkdir -p .lab
for arch in arm aarch64; do
 target=armv7-linux-gnueabi
 if [[ $arch == aarch64 ]]; then target=aarch64-linux-gnu; fi
 clang --target="$target" -nostdlib -static -fuse-ld=lld emulator/qemu/exit.S -o ".lab/$arch"
 rc=0
 timeout 5 "qemu-$arch-static" ".lab/$arch" || rc=$?
 echo "$arch Linux exit=$rc"
 [[ $rc == 42 ]]
done
clang --target=armv7-none-eabi -nostdlib -fuse-ld=lld -Wl,--image-base=0x40000000,-Ttext=0x40010000 emulator/qemu/virt.S -o .lab/virt
out=$(timeout 8 qemu-system-arm -M virt -cpu cortex-a15 -accel tcg -nodefaults -display none -nic none -serial stdio -semihosting-config enable=on,target=native -kernel .lab/virt)
echo "virt UART=$out"
[[ $out == OK ]]
scripts/vfp.sh
bash scripts/interp.sh
if [[ ${1:-} == --smoke ]]; then
  .lab/venv/bin/python -m unittest -v tests/test_{lab,services,update_runtime,bus,controller,merge,metrics,recording}.py
else
  .lab/venv/bin/python -m unittest discover -s tests -v
fi
