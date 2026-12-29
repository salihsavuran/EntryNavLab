#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
r="$PWD/.lab/mesa/root"
lib="$r/usr/lib/arm-linux-gnueabihf"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
clang --target=armv7-linux-gnueabihf --sysroot="$r" -mcpu=cortex-a9 -mfpu=vfpv3-d16 -mfloat-abi=hard -O2 -fomit-frame-pointer -fPIE -nostdlib -fuse-ld=lld -Wl,-pie,--dynamic-linker=/lib/ld-linux-armhf.so.3 emulator/runtime/gfx/gles2_shader_probe.c "$lib/libEGL.so" "$lib/libGLESv2.so" "$r/lib/arm-linux-gnueabihf/libc.so.6" -o "$work/shader"
result=$( env -i PATH=/usr/bin:/bin HOME="$work" LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=softpipe MESA_SHADER_CACHE_DISABLE=true LIBGL_DRIVERS_PATH="$lib/dri" __EGL_VENDOR_LIBRARY_FILENAMES="$r/usr/share/glvnd/egl_vendor.d/50_mesa.json" timeout 60 "$(command -v qemu-arm-static)" -cpu cortex-a9 -L "$r" -E LD_LIBRARY_PATH="$lib:$r/lib/arm-linux-gnueabihf" "$work/shader" )

echo "$result"
[[ "$result" == 'SHADER offscreen=egl_gles2 width=16 height=16 samples=5 checksum=288f79c5 pattern=asymmetric_quadrants_v1' ]]
