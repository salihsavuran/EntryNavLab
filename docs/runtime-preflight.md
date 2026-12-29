# EntryNavLab runtime preflight (sanitized, offline)

This preflight covers **comparative compatibility checks only** using the
sanitized F48 ROUTE `130.026.001` metadata snapshot and the existing Debian
ARM lab sysroot. It does not boot the original HMI, execute BMW binaries,
connect to a vehicle/bus, flash hardware, install software, or send any
outbound message. The original EntryNav userspace and the F20 (non-navigation
100.x) baseline remain unverified.

## Inputs and provenance

- Sanitized F48 metadata cache: `.lab/runtime-input/01c2d924/`
  (`package-map.json`, `elf-dependencies.json`, `runtime-compatibility.md`,
  `SHA256SUMS`). The three hashes are verified before use; only these data
  files are read. Leading package IDs in file paths are provenance prefixes,
  not guest directories.
- Existing lab sysroot: `.lab/guest/sysroot` (Debian glibc 2.36 from the
  reviewed `scripts/guest.lock` packages). It is used read-only for comparison
  and synthetic probes; it is not an EntryNav/F48 sysroot.
- Local tools: `.lab/root/usr/bin/{clang,ld.lld,qemu-arm-static,readelf}`,
  `.lab/venv/bin/python` (pyelftools 0.32), and existing repository scripts.
  Generated build/report artifacts go only to a fresh temporary directory or
  ignored `.lab/runtime-work/`.

## Repeatable commands and observed evidence

Run from the repository root.

### 1. Validate the pinned metadata snapshot

```sh
python3 -m tools.runtime_inputs .lab/runtime-input/01c2d924
```

Observed: all three SHA-256 hashes verified; 18 package IDs (57 listed
files), 27/27 direct names covered, 48 recursive names with 47 covered and
one missing (`ld-linux-armhf.so.3`), one duplicate candidate name
(`libstdc++.so.6`, two entries), 48 candidate entries (one empty), 3 inspected
objects / 17 observed version tags.

### 2. Static inventory reader

```sh
python3 -m tools.lab_dependencies .lab/runtime-input/01c2d924/elf-dependencies.json
```

Observed: 27 direct names, 48 recursive names, 47 covered, 1 missing
(`ld-linux-armhf.so.3`), 0 incomplete parent relationships, 0 duplicate
candidate-path errors. Missing parent edges are never invented.

### 3. ELF metadata and lab loader comparison

```sh
.lab/venv/bin/python -m tools.runtime_elf --sysroot .lab/guest/sysroot
```

Observed: `/lib/ld-linux.so.3` and `/lib/ld-linux-armhf.so.3` both resolve to
`/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3`; same SHA-256
`8e92cb32a82f67783403bf4c5d9704e201fe1c15476f082655760a00205eee80`,
126500 bytes; ELF32 little-endian `EM_ARM`, EABI5, hard-float, VFPv3-D16,
VFP argument registers; actual DT_SONAME `ld-linux-armhf.so.3`; provided
labels include `GLIBC_2.4`, `GLIBC_PRIVATE`, `GLIBC_2.34`, `GLIBC_2.35`.
This is Debian glibc 2.36 lab evidence only; it says nothing conclusive about
the F48 loader or glibc 2.15.

### 4. Deterministic runtime report (local F48 comparison)

```sh
.lab/venv/bin/python -m tools.runtime_report \
  --snapshot .lab/runtime-input/01c2d924 \
  --sysroot .lab/guest/sysroot \
  --search-dir /lib --search-dir /usr/lib \
  --search-dir /lib/arm-linux-gnueabihf \
  --format both \
  --json-out .lab/runtime-work/f48-report.json \
  --markdown-out .lab/runtime-work/f48-report.md \
  --label F48-comparison-lab-Debian-2.36
```

Observed in the ignored local report: 48 names total -> 8 `verified` in the
local Debian sysroot, 39 `candidate-only`, 1 `ambiguous`
(`libstdc++.so.6` has two inventory candidates), 0 `missing`. The report
includes a provenance manifest (roles, SHA-256, bytes), loader identity and
explicit scope: `verified` means local sysroot resolution to one unique
target, matching DT_SONAME and target ABI metadata; per-symbol/versioned
satisfaction and runtime loading are **not** verified. Absolute host paths and
raw inventory bodies are omitted.

### 5. Synthetic probe and existing networkless guest

```sh
bash scripts/check-runtime.sh
```

Observed: `RUNTIME elf-metadata=ok`, `RUNTIME probe-exit=42`,
`RUNTIME missing-library-exit=127`, `RUNTIME guest-check=ok
artifacts-preserved`, exit 0. The script compiles only
`emulator/runtime/{libanswer,probe}.c` in a fresh temp directory with
timeouts, runs positive/negative checks in a disposable copy, runs the
pre-existing guest with `python3 emulator/panel.py --check`, and verifies
`kernel`, `board.dtb` and `initrd.gz` hashes are unchanged.

### 6. glibc 2.15 / libstdc++ baseline assessment

```sh
.lab/venv/bin/python -m tools.runtime_legacy \
  --snapshot .lab/runtime-input/01c2d924 \
  --sysroot .lab/guest/sysroot \
  --search-dir /lib --search-dir /usr/lib \
  --search-dir /lib/arm-linux-gnueabihf
```

Observed target: glibc `2.15` (`ld-2.15.so`, `libc-2.15.so`) and
`libstdc++.so.6.0.14`. Missing local providers: `libstdc++.so.6` and
`libstdc++.so.6.0.14`. Missing observed labels: `CXXABI_1.3`,
`GLIBCXX_3.4`, `GLIBCXX_3.4.14`, `GLIBCXX_3.4.5`, `GLIBCXX_3.4.9`.
`GLIBC_2.4`/`GLIBC_2.7` are provided by the Debian lab libc 2.36 and
`GCC_3.4`/`GCC_3.5` by local `libgcc_s.so.1`, but the exact legacy glibc
2.15 files and libstdc++ 6.0.14 are absent. Conclusion:
`glibc_2_15_baseline_available=false`,
`libstdcxx_6_0_14_available=false`, `local_complete=false`. Do **not** replace
host libc or treat Debian libraries as F48 evidence.

### 7. Service prerequisite model

```sh
python3 -m tools.runtime_services --model
```

The local model separates X11/XCB, EGL/GLES2, LayerManager, vMOST, D-Bus
(and support/DLT plus the HMI consumer) and models only public unit
relationships. Fake runtime tests cover readiness ordering, missing required
and optional services, cycle detection, hard timeout and optional failure
isolation with an injected clock and no sleeps. No systemd, D-Bus, X11,
LayerManager or vMOST protocol is started or guessed.

### 8. Optional headless graphics prerequisite check

```sh
.lab/venv/bin/python -m tools.runtime_graphics \
  --include-dir .lab/guest/sysroot/usr/include \
  --include-dir .lab/root/usr/include \
  --library-dir .lab/guest/sysroot/lib/arm-linux-gnueabihf \
  --library-dir .lab/guest/sysroot/usr/lib/arm-linux-gnueabihf \
  --library-dir .lab/guest/sysroot/lib \
  --library-dir .lab/guest/sysroot/usr/lib
```

Observed: `available=false`; missing headers `EGL/egl.h`, `GLES2/gl2.h`;
missing libraries `libEGL.so`, `libGLESv2.so`, `libX11.so.6`,
`libxcb.so.1`. The real graphics probe was skipped for missing prerequisites.
The optional surfaceless probe and strict observable-evidence parser were
verified only against a synthetic fake EGL/GLES2 backend in temporary tests
(expected `pixel=4080c0ff`, valid checksum passes; wrong-color backend fails
with `GRAPHICS error=pixel_mismatch`). It never connects to a host display.

## Limitations

- The F48 inventory is sanitized metadata, not the original binaries; the
  original F48 loader/libstdc++/GPU/service stack is unavailable locally.
- Debian glibc 2.36 and the synthetic ARM guest are lab substitutes, not
  EntryNav glibc 2.15 or F20 equivalence; ALIAS/SONAME matching is not
  binary compatibility.
- `runtime_report` verifies local resolution, SONAME and ABI metadata only;
  it does not verify symbol-level/versioned satisfaction, plugins, graphics,
  service behavior or original HMI startup.
- QEMU user mode is not a sandbox; only own lab probes and the existing
  networkless guest via `scripts/guest-run.sh`/`panel.py --check` are run.
- No vehicle/bus access, flashing, network, installation, private paths,
  credentials, firmware, `.lab` guest images outside the allowed checks, or
  outbound messages occur.

## Sanitized local preflight procedure

1. Verify the metadata cache hashes and re-run command 1. Confirm 18 packages,
   27/27 direct names, 47/48 recursive names, missing `ld-linux-armhf.so.3`
   and duplicate `libstdc++.so.6` before using any comparison result.
2. Inspect the local loader identity/SONAME with command 3 and generate the
   report with command 4 into an ignored output directory. Keep Debian lab
   evidence labelled separately from F48/F20 claims.
3. Run `bash scripts/check-runtime.sh` to confirm the synthetic probe pair and
   existing networkless guest still behave, without rebuilding or modifying
   guest artifacts.
4. Run command 6 and record missing legacy providers/labels. To prepare an
   independent legacy sysroot, obtain only an authorized, independently
   sourced ARMv7-A EABI5 hard-float sysroot containing glibc 2.15
   (`ld-2.15.so`, `libc-2.15.so`, `libm`/`libpthread`/`librt`/`libdl`/
   `libresolv` 2.15) and `libstdc++.so.6.0.14`; keep it under an ignored
   private path, hash/static-inspect every file, and run commands 1/3/4/6
   against a separate sysroot. Never overwrite host `/lib`, symlink Debian
   libraries as original F48 libraries, or infer compatibility from a shared
   prefix/filename.
5. Check the service model and graphics prerequisites (commands 7/8). If
   EGL/GLES2/X11 headers and libraries become available, run the optional
   probe only through `tools.runtime_graphics.graphics_smoke` in a disposable
   guest/root and require the exact observable pixel/checksum line; otherwise
   keep the row skipped and report the missing prerequisites.
6. Do not attempt original BMW userspace execution until the maintainer
   approves an isolated offline VM with read-only inputs and resource limits.
   Report remaining provider gaps separately and keep all generated artifacts
   out of Git.
