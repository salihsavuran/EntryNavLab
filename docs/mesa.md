# Headless ARM shader check

2026-12-26 · ARMv7 Cortex-A9 QEMU user-mode EGL/GLES2 shader passed twice and after fresh setup. Mesa softpipe 16x16, five samples, checksum 288f79c5. Corrected EGL_PLATFORM_SURFACELESS_MESA from 0x313D to 0x31DD per Debian EGL/eglext.h. 343 Python tests passed. No BMW execution or GPU acceleration. See docs/mesa.md.

Run from the project root with the lab toolchain and rootless Podman.

    bash scripts/prepare-mesa.sh
    bash scripts/check-mesa.sh

The first command downloads signed Debian Bookworm package metadata and packages in a disposable container. Only the 84 archives listed in scripts/mesa.lock are extracted after hash verification. The live mirror may rotate packages. If checksums or names change, review a new lock before rebuilding. Existing trees only undergo a lock comparison. The second command runs offline against .lab/mesa/root. The baseline guest and check-gfx.sh keep their original sysroot and may still report EGL skipped.

The original lab shader draws four quadrants and a notch into an EGL pbuffer. Next compare the display service requirements with sanitized HMI metadata. No X11 window, Tegra driver, original HMI or physical device was tested.
