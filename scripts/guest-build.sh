#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .lab/guest
while read -r hash path; do
    file=".lab/guest/${path##*/}"
    if [[ ! -f $file ]]; then
        curl -fLsS --retry 2 "https://deb.debian.org/debian/$path" -o "$file.part"
        echo "$hash  $file.part" | sha256sum -c -
        mv "$file.part" "$file"
    fi
    echo "$hash  $file" | sha256sum -c -
done < scripts/guest.lock
source scripts/env.sh
work=$(mktemp -d .lab/guest/build.XXXXXXXX)
mkdir -p "$work/root"/{bin,dev,sys,proc,lib,tmp}
while read -r hash path; do
    file=".lab/guest/${path##*/}"
    case "${path##*/}" in
        linux-image*) ar p "$file" data.tar.xz | tar -xJf - -C "$work" --wildcards './boot/vmlinuz-*' '*/vexpress-v2p-ca9.dtb' ;;
        busybox*) ar p "$file" data.tar.xz | tar -xJf - -C "$work/root" ./bin/busybox ;;
        *) ar p "$file" data.tar.xz | tar -xJf - -C "$work/root" ./lib ;;
    esac
done < scripts/guest.lock
cp "$work"/boot/vmlinuz-* .lab/guest/kernel
cp "$(find "$work" -name vexpress-v2p-ca9.dtb -print -quit)" .lab/guest/board.dtb
ln -s busybox "$work/root/bin/sh"
mkdir -p "$work/root"/{aufs/kisu,optmmc,opt,media,var/log}
install -m 644 emulator/guest/ceconn.sh "$work/root/ceconn.sh"
install -m 644 emulator/guest/services.sh "$work/root/services.sh"
install -m 644 emulator/guest/serial_handler.sh "$work/root/serial_handler.sh"
install -m 755 emulator/guest/init "$work/root/init"
ln -s ld-linux-armhf.so.3 "$work/root/lib/ld-linux.so.3"
clang --target=armv7-linux-gnueabihf -mcpu=cortex-a9 -mfpu=vfpv3-d16 -mfloat-abi=hard \
    -fPIE -nostdlib -fuse-ld=lld -Wl,-pie,--dynamic-linker=/lib/ld-linux.so.3 \
    emulator/guest/runtime.c "$work/root/lib/arm-linux-gnueabihf/libc.so.6" -o "$work/root/bin/runtime"
clang --target=armv7-linux-gnueabihf -mcpu=cortex-a9 -mfpu=vfpv3-d16 -mfloat-abi=hard \
    -fPIE -nostdlib -fuse-ld=lld -Wl,-pie,--dynamic-linker=/lib/ld-linux.so.3 \
    emulator/guest/vehicle_input_tool.c "$work/root/lib/arm-linux-gnueabihf/libc.so.6" \
    -o "$work/root/bin/vehicle-input"
(cd "$work/root"; find . -print0 | LC_ALL=C sort -z | cpio --null -o -H newc --owner=0:0 | gzip -n) > "$work/initrd.gz"
mv "$work/initrd.gz" .lab/guest/initrd.gz
ln -sfn "$(basename "$work")/root" .lab/guest/sysroot
echo "Build files in $work"
