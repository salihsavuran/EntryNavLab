# Minimal Linux runtime probes

`libanswer.c` and `probe.c` are the original, lab-only ARMv7-A hard-float
probe pair used by DS-47/DS-48.  They are built with the local Clang/LLD
toolchain and the read-only Debian lab sysroot.  The executable requests
`/lib/ld-linux.so.3`, calls `lab_answer()` from `libanswer.so.1`, and exits
with the returned value (42).  No host display server, vehicle bus, network
or original BMW software is used.

Build products belong only in a fresh temporary directory or
`.lab/runtime-work/`.  `scripts/check-runtime.sh` performs the repeatable
positive and missing-library negative checks with timeouts and a disposable
copy of the loader/libc files.  This verifies only the synthetic probe and
Debian glibc 2.36 lab sysroot, not EntryNav 2.15 compatibility.
