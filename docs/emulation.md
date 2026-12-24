# Feasibility and compatibility

**Proceed with Linux user-mode experiments.** The update supports ARMv7-A
VFP calling conventions. QEMU executes our static C probe on Cortex-A9.
The original loader, a matching libc, middleware and a secure execution
boundary are missing. First test dynamic linking on a synthetic sysroot,
then inventory symbol versions and missing services before considering any
original process. User mode alone offers no isolation.

For system mode, virt with Cortex-A15 and TCG emitted OK via PL011.
This tests RAM placement, UART and termination on a generic board.
A Linux guest would help with service startup and IPC. KVM cannot
accelerate ARM on this x86 host. Defer a custom board until MMIO, timers,
interrupts, memory and boot evidence exists. No direct EGL/GLES dependency
was found among the 22 objects. Inspect a real HMI before choosing Mesa,
NVIDIA forwarding, framebuffer or a software renderer.

## Source review

All six default branches were resolved locally. Dates and exact commit IDs
are in [revisions](../research/upstream/revisions.txt). These are source
observations and upstream claims. No upstream build or payload was run.

| Project | Evidence at revision | Decision for EntryNav 1 |
|---|---|---|
| herrbimmer/IDEmu b6bb808 | idemu/builder.py:3–21 builds QNX IFS, disks and service readiness for ID5. idemu/canbus.py:3–18 models signals and scenarios. README includes ARM QNX Evo and Linux MGU. | Reimplement scenario concepts independently. No verified target profile. |
| wizardengineer/IDEmuEx f3af168 | Same builder and CAN paths, README describes OMAP5 QNX and ARM64 virt among others. | No independent confirmation of EntryNav support. No image reuse. |
| NBTFoundry/simulator 7749c84 | Makefile:14–19 restricts targets to Evo, NBT and EntryNav2. QNX ARM, QNX x86 and Linux ARM respectively. guest/common/libegl.c:24 links the Linux path to Wayland. audio_smoke.c:17 uses PCM APIs. | Best architectural comparison. Evaluate smoke test design and EGL boundary once interfaces are known. EntryNav2 is distinct. |
| DAviS0d/BMW-NBT-Emulator 922f983 | README specifies HU_NBT 003_009_004, QNX 6.5 x86, HmiMain3D and GLES forwarding. launcher.py:19 selects the HMI runner. | Incompatible guest and restrictive license. |
| valinet/nbt-aacp 29b9e5f | README excludes EntryNav. experiments/hello-plugin/hello_plugin.cpp:1 describes an x86 RHMI prototype. | NBT integration only. |
| JayJay3071/nbt-android-auto 084faf4 | Same explicit exclusion and RHMI prototype. experiments/hwvideo-bringup/nbt_video_runner.c:7 describes HmiMain3D lifecycle. | No validated video or phone integration. Issue 68 supplied a useful update lead. |

No module cleared for unchanged reuse. Firmware coverage beyond the rows,
TerminalUI, decoder interfaces, transport protocols, sound routing and
service contracts remain open. No NBT CAN identifiers were imported.

## Phase 3 startup experiment

Run `bash scripts/interp.sh` after bootstrap. Clang and LLD build two original
relocation-free ARM objects. QEMU uses a temporary prefix for the exact
PT_INTERP path /lib/ld-linux.so.3. The lab interpreter walks the Linux
auxiliary vector to AT_ENTRY and transfers a test value to the probe.
The probe doubles 21 via VFP and exits 42. Rebuilding the interpreter with
20 instead must produce 91 from the same probe. This tests interpreter
selection and entry transfer. It does not resolve shared libraries, implement
glibc, emulate a board or isolate untrusted processes. Only use these fixtures.
Next compare a permitted ARM loader and glibc sysroot with the version inventory.

## Current synthetic runtime

The [ARM Linux guest](guest.md) supersedes the earlier startup-only
experiment for simulation. It provides a real dynamic loader and service
stubs. The original software runtime and physical board remain unverified.
