# EntryNav menu comparison

[Contributor report](https://github.com/mahmoodali-01/entrynav1-carplay/issues/2#issuecomment-8120793801) · [Lab reply](https://github.com/mahmoodali-01/entrynav1-carplay/issues/2#issuecomment-8121194758)

## Local synthetic baseline

Run from the existing lab checkout with the DS-79–94 display modules, Mesa tree and synthetic guest already prepared. The ARM integration currently depends on work in the shared checkout still pending separate acceptance. The layout unit tests require only Python.

    python3 -m unittest tests.test_menu_baseline
    timeout 90 .lab/venv/bin/python -m tools.menu_baseline --arm

The first stage reads three fresh 800×480 ARM GLES2 test frames via qemu-arm-static and Mesa softpipe. It checks every channel after packing little-endian XRGB8888. Reference assumption pending confirmation: B,G,R,0 in memory, top row first, stride 3200. The normalized host stream is already top-down. Flip only raw bottom-up input. Hash comparisons require identical fixtures, padding and X bytes.

The second stage boots the separate offline vexpress-a9 lab guest with 2 Cortex-A9 cores and 1024 MiB. One lab right event changes menu index 0 to 1 without changing other state. There is no guest framebuffer connection between these stages. Neither test asserts BMW menu semantics.

## Separate target environment

The [pinned board source](https://github.com/digetx/tegra2_qemu/blob/dee0a0853c0cee3b88ed4a7ba96bd66466c624d8/hw/arm/tegra2/tegra2.c) registers tegra2-qemu and uses Cortex-A9. The [DTS](https://github.com/grate-driver/linux/blob/33fad3cba453102214138ed957ea35cd94601abc/arch/arm/boot/dts/tegra20-qemu.dts) declares grate,qemu and nvidia,tegra20. The installed lab QEMU does not list this machine. Keep external builds separate. Await the direct-boot and VirtIO changes, adapted DTS, launch configuration, controller bridge and display adapter license review. No upstream code imported.

Cemck reports an Arch ARM kernel and Debian armhf initramfs with local 130.016.001 inputs from 2465, 2466, 225E and 225F. His 246D check is build-time only. Stock HmiMain3D reference: 19018668 bytes, SHA-256 005c406bf77c6157bcb28d5aa98d37531677f3e2d0879dfd4d26bac93e18acc0. This is contributor evidence only. F20 225D equivalence is unknown.

## Joint test record

Use authorized local assets only, isolated and offline. Keep the optional development menu disabled. Record version and digest, emulator revision, display pitch and channel layout, initial selection, one controller event, final selection and evidence source. A stock pass requires observing Multimedia then Radio with one event on that same guest. Compare observations before comparing frame hashes, as clock and status elements can differ. Keep proprietary frames local.

| Evidence | Status |
| --- | --- |
| Synthetic display and independent menu step | Passed locally |
| Stock guest | Reported by cemck, local run pending |
| Physical head unit | Out of scope |
