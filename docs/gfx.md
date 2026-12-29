# Offline graphics and CPU rendering path

This document covers the lab-only CPU RGBA8888 rendering path, optional
headless EGL/GLES2 experiments and their prerequisites. All builds occur in
temporary directories from original synthetic sources. No original BMW HMI,
vehicle bus, network, firmware, host display server or private input is used,
and no GPU acceleration or BMW compatibility is inferred.

## DS-65 · Existing graphics checks, dependencies and outcome taxonomies

### Existing checks

| Existing path | What it actually checks | Gaps / limits |
|---|---|---|
| `emulator/runtime/graphics_probe.c` | Optional surfaceless EGL/GLES2 4x4 pbuffer: `eglGetPlatformDisplayEXT(EGL_PLATFORM_SURFACELESS_MESA)`, config/context, `glClearColor(64,128,192,255)`, `glReadPixels`, ±1 tolerance, FNV-1a line `GRAPHICS offscreen=egl_gles2 width=4 height=4 pixel=4080c0ff checksum=...`. No X11/Wayland or host display. | Needs real ARM EGL/GLES2 headers, libs and a surfaceless software driver; only clears a constant color (no CPU pixels, no shader draw). Local deps are absent so only fake-backend tests exist. |
| `tools/runtime_graphics.py` | File-presence scan for `EGL/egl.h`, `GLES2/gl2.h`, `libEGL.so`, `libGLESv2.so` (plus separate X11/XCB reporting); temp Clang/LLD build; `qemu-arm-static -L sysroot` with `DISPLAY`/`WAYLAND_DISPLAY` removed, timeout and strict 4x4 evidence parser. | Presence-only scan; no ABI/transitive/symbol/driver verification, no CPU framebuffer protocol, no shader draw. |
| `tools/linkage_graphics.py` | Static resolver/ELF inventory of EGL, GLESv2 and X11 providers, transitives, ABI status and untested-rendering status; no loading/display access. | No headers, loader, Mesa software-driver or link-name report; rendering remains explicitly untested. |

### Target versus host dependencies

- **Target ARM side:** ARMv7-A EABI5 hard-float static or dynamically linked
  probes; Debian glibc 2.36 loader/libc lab sysroot is read-only. Optional EGL
  path would require ARM headers (`EGL/egl.h`, `GLES2/gl2.h`, helper headers),
  ARM runtime providers (actual SONAMEs `libEGL.so.1`/`libGLESv2.so.2` or
  documented equivalents), loader/transitive closure and a surfaceless
  software Mesa driver such as `swrast_dri.so`.
- **Host side:** x86_64 Clang/LLD/qemu-arm-static/readelf and `.lab/venv`
  Python/pyelftools build, inspect and run only the newly built original
  probes. Host graphics headers/libraries/display are never linked into guest
  code.

### Actual local ARM inventory (read-only observation)

- `tools/linkage_graphics.py --sysroot .lab/guest/sysroot`: EGL, GLESv2 and
  X11 providers are all `absent` (0 present, 3 absent); 20 C library providers
  (glibc/loader/libgcc etc.) and 0 C++ providers exist.
- Guest sysroot contains no `EGL/egl.h`, `GLES2/gl2.h`, `libEGL*`,
  `libGLESv2*`, `libX11*`, `libxcb*`, Mesa/gallium/swrast files or include
  directory.
- Host `/usr/include/EGL/egl.h`, `/usr/include/GLES2/gl2.h` and
  `/usr/include/X11/Xlib.h` are absent; `.lab/root` contains no ARM EGL/GLES/X11
  headers/libraries either.
- CPU pixel path therefore has **no dependency** on EGL/GLES/X11/Mesa; optional
  EGL path must report `SKIPPED` with missing names in this workspace.

### Separate outcomes

| Outcome | Scope in this batch |
|---|---|
| `cpu_pixels` | Required lab path: original freestanding ARM probe writes deterministic framed RGBA8888 pixels; Python reference verifies every pixel, mutations and hashes (DS-66–71). |
| `egl_initialization` | Optional: only headless surfaceless EGL display/config/context creation after verified ARM prerequisites (DS-72–75). |
| `shader_draw` | Optional: separate GLES2 shader compile/link/draw and interior `glReadPixels` verification; never implied by EGL initialization or CPU pixels (DS-74–75). |
| `original_hmi` | **Out of scope**: no original BMW EntryNav HMI execution, rendering or compatibility claim. |

`tools/gfx_audit.py` exposes this taxonomy; `tests/test_gfx_audit.py` verifies
the audit document, outcome separation and local-missing-prerequisite facts.

## DS-66 · Framed RGBA8888 stream protocol and strict decoder

`tools/gfx_frame.py` defines a 36-byte little-endian header followed by
top-to-bottom rows:

| Field | Type | Rule |
|---|---|---|
| magic | 4 bytes | `ENGF` |
| version | u8 | `1` |
| pixel_format | u8 | `1` = RGBA8888, 4 bytes/pixel |
| header_size | u16 | `36` |
| frame_index | u32 | stream starts at 0 and increments by 1 |
| width / height | u32 each | non-zero, defaults ≤ 800 / 480 |
| stride | u32 | ≥ `width*4`, multiple of 4, defaults ≤ 3200 |
| origin_x / origin_y | i32 each | within ±4096 default |
| payload_length | u32 | exactly `stride * height`, ≤ 1,536,000 default |

Rows are top-to-bottom and pixels left-to-right; padding bytes in a larger
stride are carried in `raw_payload` and removed from compact `pixels`.
`parse_header()` validates magic/version/format/header size, arithmetic
overflow (`uint32`), zero dimensions, stride alignment/range, origin, limits,
payload length, truncation and trailing bytes before any payload copy or
allocation. `decode_frame()` returns `DecodedFrame` with explicit fields and
SHA-256; `FrameStreamDecoder.decode_stream()` enforces contiguous frame
indices 0,1,2,... and rejects partial trailing streams. `encode_rgba_frame()`
produces canonical frames including padded-stride support.

Tests (`tests/test_gfx_frame.py`, 5 tests) cover explicit roundtrip/padded
stride, 800x480 boundary and custom limits, truncation, arithmetic overflow,
oversized dimensions/stride/payload, invalid stride, payload mismatch,
trailing bytes, invalid origin/header fields, stream ordering errors
(start/duplicate/gap/decrease/extra) and encoder validation.

Verification: `.lab/venv/bin/python -m unittest tests.test_gfx_frame -v` -> 5
tests OK; `git diff --check` clean.

## DS-67 · Freestanding CPU RGBA8888 probe build

Original sources under `emulator/runtime/gfx/`: `gfx_common.h` provides raw ARM
write/exit syscalls, a bounded write-retry loop (`GFX_WRITE_MAX_ATTEMPTS=1024`,
handling partial writes and EINTR/EAGAIN), little-endian header packing and
frame header writing; `cpu_probe.c` compiles with `GFX_WIDTH`/`GFX_HEIGHT`
(defaults 2x3; supported up to 800x480), generates the deterministic asymmetric
pattern `R=(7x+3y+17)&255`, `G=(11x+5y+53)&255`, `B=(13x+7y+97)&255`,
`A=(19x+23y+193)&255` row-by-row and writes frame index 0, origin (0,0),
stride `width*4`, payload length `width*height*4` to stdout.

`tools/gfx_build.py` builds a freestanding static ARMv7-A hard-float probe in
a caller-provided temporary directory with local Clang/LLD
(`--target=armv7-linux-gnueabihf -mcpu=cortex-a9 -mfpu=vfpv3-d16
-mfloat-abi=hard -fPIE -nostdlib -ffreestanding -fno-builtin`, then
`ld.lld -static --build-id=sha1 --entry=_start`) and verifies readelf facts:
ELF32 little-endian ARM `EXEC`, `Version5 EABI, hard-float ABI`,
`Tag_ABI_VFP_args: VFP registers`, `Tag_FP_arch: VFPv3-D16`, no INTERP, no
dynamic section, no NEEDED/shared-library entry; pyelftools `inspect_elf`
agrees. Artifact hashes are deterministic across two temp builds; 800x480 probe
stays under 64 KiB because pixels are generated row-wise. `tools/gfx_reference.py`
holds the independent Python pattern reference/layout.

Tests: `.lab/venv/bin/python -m unittest tests.test_gfx_probe -v` -> 5 tests
OK; `git diff --check` clean.

## DS-68 · Bounded qemu-arm-static run and independent pixel comparison

`tools/gfx_runner.py` runs only freshly built original probes from
`emulator/runtime/gfx/` under local `qemu-arm-static` with `DISPLAY` and
`WAYLAND_DISPLAY` removed. `capture_command()` caps stdout
(header + 1,536,000 payload bytes max), stderr (64 KiB) and wall time; pipe
readers drain both streams and kill the child immediately on timeout or
output-cap overflow. Temporary tree cleanup runs in `finally` on success and
failure.

`run_cpu_experiment()` builds a fresh probe, decodes its single strict framed
output, compares every RGBA channel and all layout fields (dimensions, origin
(0,0), stride `width*4`, frame index 0) against `tools/gfx_reference.py`, and
reports `frame_sha256`, `expected_sha256`, mismatch count/first mismatch,
return code, stdout length and sanitized stderr. `hang_probe.c` and
`flood_probe.c` are original synthetic fixtures used to prove timeout and
output-cap cleanup without hanging the test suite.

Tests (`tests/test_gfx_cpu.py`, 5 tests) verify small 4x3 and 800x480 qemu runs
match the independent reference for all 12 and 384,000 pixels, SHA-256
equality, no temporary path leakage, swapped channels/inverted rows/corrupted
pixel/truncated/trailing failures with exact mismatch coordinates, layout
mismatch detection, and bounded timeout/output-cap behavior with empty temp
roots afterward.

Verification: `.lab/venv/bin/python -m unittest tests.test_gfx_cpu tests.test_gfx_probe -v`
-> 10 tests OK; `git diff --check` clean.

## DS-69 · Original diagnostic scene with clipped rectangles and moving marker

Original source `emulator/runtime/gfx/scene_probe.c` renders a 16x12 RGBA8888
framebuffer for fixed synthetic timestamps 0, 100 and 200 ms and writes three
strictly ordered frames (frame indices 0,1,2, origin (0,0), stride 64,
payload 768) to stdout through the shared bounded write loop. The scene has
background `(24,32,48,255)`, a static rectangle clipped at the left/top edge
`(-3,-2,7x5)`, one clipped at the right/bottom edge `(12,9,8x6)`, ignored
zero-width/zero-height/fully-offscreen shapes, and a 2x2 marker
`(230,60,40,255)` at `(2,4)`, `(6,4)`, `(10,4)`.

`tools/gfx_scene.py` is the independent Python clipping/reference renderer and
qemu runner. `clip_rectangle()` returns half-open intersections or `None` for
zero-area/negative/offscreen shapes; `draw_rectangle()` changes only clipped
in-bounds pixels. `verify_scene_frames()` compares every channel and layout
field for all three frames and explicitly checks untouched background pixels
`(8,0)`, `(15,3)`, `(0,11)`, `(8,6)`, `(14,8)`.

Tests (`tests/test_gfx_scene.py`, 4 tests) cover the three qemu frames against
independent expected marker positions/background pixels and SHA-256, offscreen
clipping and zero-area shapes, previous marker location restored to background,
and rejection of missing/extra/corrupted frames. Verification:
`.lab/venv/bin/python -m unittest tests.test_gfx_scene -v` -> 4 tests OK;
`git diff --check` clean.

## DS-70 · Verified PPM preview export without overwrite

`tools/gfx_ppm.py` exports a verified diagnostic scene frame as binary P6 PPM
(`P6\n<width> <height>\n255\n` plus RGB bytes), converting RGBA8888 to RGB by
dropping alpha. The scene is opaque (`alpha=255` everywhere). `parse_ppm()` is
a strict independent parser/validator checking magic, canonical dimensions,
maxval 255, payload length and absence of trailing bytes;
`validate_ppm_against_frame()` verifies every RGB pixel against the source
frame. Export uses `O_WRONLY|O_CREAT|O_EXCL` on an explicit path, refuses
existing files without modifying them, and validates the generated PPM before
writing. All build/run temporaries stay in `TemporaryDirectory` and are removed
in `finally`.

Tests (`tests/test_gfx_ppm.py`, 5 tests) validate the 16x12 scene preview's
dimensions/RGB/pixels against an independent reference and SHA-256, no-overwrite
for direct and scene export, alpha dropping, mutation detection, malformed PPM
cases and the CLI's successful regeneration + overwrite refusal.

Verification: `.lab/venv/bin/python -m unittest tests.test_gfx_ppm -v` -> 5
tests OK; `git diff --check` clean.

Reproducible preview command (run from the repository root; the output path
must not already exist; to regenerate, remove or choose a new temporary path):

    .lab/venv/bin/python -m tools.gfx_ppm /tmp/opencode/entrynav-gfx-preview.ppm --frame-index 1

## DS-71 · Determinism, pinned layout and local malformed/timeout fixtures

`tools/gfx_determinism.py` pins the lab pixel layout (RGBA8888, 4 bytes/pixel,
R-G-B-A channel order, top-left origin, top-to-bottom rows, left-to-right
pixels, little-endian header, CPU 4x3/stride 16, scene 16x12/stride 64 with
frame indices 0..2, PPM P6 maxval 255 alpha dropped). `run_determinism_check()`
performs two fresh temporary Clang/LLD builds and qemu runs for both the CPU
pattern probe and diagnostic scene, then verifies artifact hashes, frame
hashes, reference hashes, pinned layout fields and equality of
`determinism_projection()` outputs. The projection removes timing/timestamp
keys (`elapsed_s`, `timestamp_ms`, `timestamps_ms`, etc.), stderr and temporary
work paths and redacts provided temp prefixes, so diffs exclude timestamps and
temporary paths. The pinned layout is also stored in
`tests/fixtures/gfx/pixel_layout.json`.

Local fixtures under `tests/fixtures/gfx/`: `malformed_cases.json` plus seven
binary streams covering truncated header/payload, dimension multiplication
overflow, oversized width, invalid stride, trailing bytes and invalid frame
order; `timeout_fixture.json` configures the original `hang_probe.c` timeout.
Tests (`tests/test_gfx_determinism.py`, 4 tests) verify two-run determinism and
layout pinning, all malformed fixture error codes, bounded timeout cleanup with
empty temp root, and projection field exclusion/redaction/stable ordering.

Verification: `.lab/venv/bin/python -m unittest tests.test_gfx_determinism -v`
-> 4 tests OK; `git diff --check` clean.

## DS-72 · Separate ARM graphics prerequisite inventory and rejections

`tools/gfx_prereq.py` reuses `tools.runtime_sysroot.SysrootResolver`,
`tools.runtime_elf`/`tools.runtime_compat` ABI comparison and
`tools.linkage_graphics.inventory_graphics_components` (plus its transitive
helper) to report offline, separately:

- **`arm_headers`**: required `EGL/egl.h`, `GLES2/gl2.h`, `KHR/khrplatform.h`,
  `EGL/eglext.h` under `/usr/include` and `/usr/include/arm-linux-gnueabihf`
  with resolved guest path, symlink chain, size and SHA-256; core headers are
  `EGL/egl.h` and `GLES2/gl2.h`.
- **`link_names`**: linker names `libEGL.so`, `libGLESv2.so` across the default
  ARM search dirs with resolved target and ARM ELF facts.
- **`runtime_sonames`**: `libEGL.so.1`, `libGLESv2.so.2` with DT_SONAME checked
  against the requested runtime name.
- **`loader`**: ARM loader candidates (`/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3`,
  `/lib/ld-linux-armhf.so.3`, etc.) with ARM ABI verification.
- **`transitives`**: component summaries from the existing static inventory
  (transitive providers, missing/ambiguous transitives, ABI mismatches and
  `requires_x11`).
- **`mesa_software_driver`**: `swrast_dri.so`, `kms_swrast_dri.so`,
  `libgallium_dri.so` under ARM DRI dirs with ABI check and transitive closure.
- **`x11_separate`**: reported separately and never mandatory for surfaceless
  readiness (`x11_required_for_surfaceless=false`).

Host x86/x86_64 ELF objects are rejected as `host_object`, non-ARM objects as
`unsupported_architecture`, ARM ABI mismatches as `abi_mismatch`, wrong/missing
SONAMEs as `soname_mismatch`, symlinks escaping the sysroot as `root_escape`,
symlink cycles as `symlink_cycle`, and multiple distinct files claiming a name
as `ambiguous_provider`. Ambiguous candidates are never chosen. Unsafe search
dirs (`..`, non-absolute) raise `GfxPrereqError`. Reports contain guest paths
and digests only, never host/private absolute paths, and rendering stays
explicitly untested.

Actual local `.lab/guest/sysroot` observation:
`.lab/venv/bin/python -m tools.gfx_prereq --sysroot .lab/guest/sysroot` ->
`status=unavailable`, `available=false`, ARM loader accepted
(`/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3`), no rejections; blockers:
`header:EGL/egl.h:missing`, `header:GLES2/gl2.h:missing`,
`link_name:libEGL.so:missing`, `link_name:libGLESv2.so:missing`,
`runtime_soname:libEGL.so.1:missing`, `runtime_soname:libGLESv2.so.2:missing`,
`transitives:EGL:missing`, `transitives:GLESv2:missing`,
`mesa_software_driver:missing`; X11 absent and non-mandatory.

Tests (`tests/test_gfx_prereq.py`, 5 tests) build synthetic ARM sysroots in
temporary directories and cover a complete headless EGL/GLESv2+Mesa layout
without X11, host-object rejection, root-escape symlinks/unsafe dirs,
ambiguous providers, and the actual local sysroot report without private paths.

Verification: `.lab/venv/bin/python -m unittest tests.test_gfx_prereq -v` -> 5
tests OK; `git diff --check` clean.

## DS-73 · Separate future ARM graphics sysroot plan

The future optional EGL prerequisites will live in a **separate**
`.lab/gfx-sysroot-future` directory, never overlaid on the existing read-only
`.lab/guest/sysroot`. No fetching. No package installs. No changes to the
current sysroot occur in this batch; the future directory is not created.
`tools/gfx_sysroot_plan.py` stores this plan as machine-readable structured
data (`entrynav-gfx-sysroot-plan/v1`) with a validator; status is
`planned_not_created`.

### Target and acceptance requirements

- **Architecture:** ARMv7-A EABI5 little-endian hard-float (armhf), matching
  the Debian glibc 2.36 armhf lab guest baseline. Host headers, libraries or
  objects are never copied into the future sysroot.
- **Source:** exact upstream/package source, artifact names, versions and
  Debian revisions recorded per component; no network fetching in this lab.
- **Provenance:** offline archive/repository snapshot identity, import record
  and archive hashes retained; every file has guest path, size, SHA-256,
  symlink target and origin package in a manifest.
- **Digest:** SHA-256 of each archive, every imported file and the complete
  sysroot manifest; reproducible without network.
- **Licensing:** upstream licenses and Debian copyright/license texts retained
  for every package; redistribution obligations reviewed before use/distribution.
- **Validation:** `tools.gfx_prereq` must report all categories available with
  zero blockers/rejections before an optional EGL run; host objects, root
  escapes, ambiguous providers and unsupported architectures stay rejected.

### Component requirements

| Component | Source / architecture requirement | Provenance & digest | Licensing |
|---|---|---|---|
| `arm_headers` | ARM `EGL/egl.h`, `GLES2/gl2.h`, `KHR/khrplatform.h`, matching EGL extension headers from exact package version | Offline package origin, per-header SHA-256 + manifest | Upstream license and Debian copyright/license texts retained |
| `link_names` | ARM dev package `libEGL.so`, `libGLESv2.so`, matching runtime versions | Dev package provenance, symlink targets and target SHA-256 | Dev package license/copyright retained |
| `runtime_sonames` | ARM `libEGL.so.1`, `libGLESv2.so.2` with verified DT_SONAME | Exact runtime package version/provenance, per-ELF SHA-256, closure manifest | Runtime/implementation licenses and copyright retained |
| `loader_and_base_runtime` | ARM loader/glibc matching ARMv7-A EABI5 hard-float baseline | Package identities/versions, loader+library SHA-256 manifest | glibc/LGPL/GPL texts and source-offer obligations reviewed |
| `mesa_software_driver` | ARM Mesa package providing `swrast_dri.so` (or `kms_swrast_dri.so`/`libgallium_dri.so` equivalent) with build options recorded | Mesa version/provenance, driver+dependency SHA-256, ABI/closure manifest | Mesa and dependency licenses/copyright retained |
| `transitive_dependencies` | Exact packages for every observed DT_NEEDED dependency of chosen EGL/GLESv2/Mesa | Per-provider provenance and SHA-256 closure manifest | License/copyright retained for every transitive package |

### Missing evidence (explicit)

- Current `.lab/guest/sysroot` has no ARM EGL/GLES2 headers
  (`EGL/egl.h`, `GLES2/gl2.h`, `KHR/khrplatform.h`, `EGL/eglext.h`).
- No ARM `libEGL.so`/`libGLESv2.so` link names or runtime SONAME providers
  (`libEGL.so.1`, `libGLESv2.so.2`) exist locally.
- No ARM Mesa software driver (`swrast_dri.so`, `kms_swrast_dri.so` or
  `libgallium_dri.so`) exists locally.
- No offline source package list with exact versions/Debian revisions.
- No provenance records (offline archive/repository snapshot identity and
  import record) for future graphics packages.
- No archive/file SHA-256 digests or generated sysroot manifest.
- No licensing/copyright bundle or redistribution review.
- No observed complete ARM transitive dependency closure for EGL/GLESv2/Mesa.
- No independent verification that a future separate sysroot passes
  `tools.gfx_prereq` with zero blockers.

Tests (`tests/test_gfx_sysroot_plan.py`, 3 tests) check the structured plan's
separation/required fields, the document's requirements and explicit missing
evidence, and validator rejection of malformed/unsafe plans (missing fields,
non-separate path, fetch/install enabled, current-sysroot mutation allowed,
wrong architecture, duplicate component, missing evidence, missing licensing).
The proposed future directory is absent and `.lab/guest/sysroot` is unchanged.

Verification: `.lab/venv/bin/python -m unittest tests.test_gfx_sysroot_plan -v`
-> 3 tests OK; `git diff --check` clean.

## DS-74 · Original GLES2 offscreen shader draw probe (prepared)

`emulator/runtime/gfx/gles2_shader_probe.c` is an original headless GLES2
probe modeled on the existing surfaceless EGL reference: it uses only
`eglGetPlatformDisplayEXT(EGL_PLATFORM_SURFACELESS_MESA)`, a 16x16 pbuffer,
an ES2 context, a fullscreen quad, original vertex/fragment shaders and
`glReadPixels`. It has no X11/Wayland, device/DRM access, `dlopen` or
proprietary shim. The fragment shader draws an asymmetric pattern: lower-left
red, lower-right green, upper-left blue, upper-right yellow and a magenta
top-right interior notch (`u>0.75 && v>0.75`). Shader compile/link failures
query and emit `glGetShaderInfoLog`/`glGetProgramInfoLog` diagnostics plus a
structured `SHADER error=...` line. On error and success it deletes the vertex
buffer/program/shaders, makes no surface/context current, destroys context and
surface, and terminates EGL. Success prints one line:
`SHADER offscreen=egl_gles2 width=16 height=16 samples=5 checksum=<hex8> pattern=asymmetric_quadrants_v1`.

Five interior samples (2,2), (11,2), (2,11), (11,11), (14,14) are checked
against expected RGBA values with ±1 tolerance in the probe and independently
in `tools/gfx_shader.py`, which also computes the independent 16x16 reference
pattern/FNV-1a checksum, parses the strict evidence line and structured error
lines. `compile_shader_probe()` performs a fresh temporary ARMv7 hard-float
Clang/LLD build (`-fPIE -nostdlib -ffreestanding` plus `-Wall -Wextra`,
`-pie --dynamic-linker=/lib/ld-linux-armhf.so.3`), captures bounded/sanitized
compile/link stdout/stderr diagnostics, records flags, and verifies ELF32 ARM
EABI5 hard-float VFP, interpreter and DT_NEEDED closure
`libEGL.so.1`/`libGLESv2.so.2`.

Local real ARM headers/libraries are absent (DS-72), so no real EGL execution
was performed or claimed. Tests (`tests/test_gfx_shader.py`, 5 tests) cover the
reference pattern/samples/checksum/evidence/error parsers, source constraints
(surfaceless, readback, cleanup), actual compile diagnostics when EGL headers
are missing, successful compile + link diagnostics with synthetic headers and
missing libs, and fresh deterministic compile+link against temporary synthetic
ARM stub libraries verifying the ELF contract. The stubs are only compile/link
fixtures and are never executed. Runtime gating is DS-75.

Verification: `.lab/venv/bin/python -m unittest tests.test_gfx_shader -v` -> 5
tests OK; `git diff --check` clean.

## DS-75 · Gated optional ARM EGL/GLES2 run

`tools/gfx_egl.py` gates the optional run on
`tools.gfx_prereq.inspect_arm_graphics_prerequisites()`. If prerequisites are
unavailable/rejected it returns `status=skipped` with
`error_code=missing_prerequisites` or `prerequisites_rejected` and explicit
`missing_prerequisites` names (headers, link names, SONAMEs, loader, transitive
components, Mesa software driver, and category:candidate:reason rejection
entries). It builds/runs nothing in that case (`build=null`, `run=null`,
`probe_executed=false`, `real_execution=false`).

Only when every prerequisite is verified (`available=true`) does it create a
fresh temporary directory, build the original probe through
`compile_shader_probe()`, and run the newly built binary under local
`qemu-arm-static -L <sysroot>` with `DISPLAY`/`WAYLAND_DISPLAY` removed,
software-rendering hints `LIBGL_ALWAYS_SOFTWARE=1` and
`MESA_LOADER_DRIVER_OVERRIDE=swrast`, a wall timeout (20 s default), and
bounded stdout/stderr (64 KiB each, pipe-drain kill). Build failures, timeouts,
output-cap overflows, nonzero runtime exits/EGL errors, interior sample/pixel
mismatches and invalid evidence all return `status=failed` with distinct
`error_code` values (`build_error`, `timeout`, `output_limit`,
`runtime_error`, `pixel_error`, `evidence_error`); missing/wrong checksum
evidence fails as `evidence_error`. Temporary builds are removed on every path.

`classify_gate_outcome()` is pure status handling used by both real and fixture
paths. Fixture tests load
`tests/fixtures/gfx/egl_gate_cases.json` (explicitly marked synthetic, no
binary built/executed by fixtures) and call it with `source="fixture"`; results
carry `execution.source="fixture"`, `probe_executed=false` and
`real_execution=false`, making them clearly distinct from real execution.
`tests/test_gfx_egl.py` (6 tests) cover all fixture statuses, real actual
`.lab/guest/sysroot` skip with named missing prerequisites/empty temp root/no
private paths, rejected-prerequisite skip (symlink root escape), blocker name
mapping, software/no-display/timeout/cap configuration and CLI real skip.

Actual local observation: `.lab/venv/bin/python -m tools.gfx_egl --sysroot
.lab/guest/sysroot --timeout 1` -> exit 0, `status=skipped`,
`error_code=missing_prerequisites`, names include `EGL/egl.h`, `GLES2/gl2.h`,
`libEGL.so`, `libGLESv2.so`, `libEGL.so.1`, `libGLESv2.so.2`,
`transitives:EGL`, `transitives:GLESv2`, `mesa_software_driver`; no probe was
built or executed.

Verification: `.lab/venv/bin/python -m unittest tests.test_gfx_egl -v` -> 6
tests OK; `git diff --check` clean.

## DS-76 · Deterministic JSON and Markdown summaries

`tools/gfx_summary.py` builds `entrynav-gfx-summary/v1` summaries containing:

- **Build flags:** CPU compile flags, CPU static link flags, GLES2 shader compile
  flags (`-Wall -Wextra`, include placeholders) and shader link flags from the
  probe build result (or documented defaults).
- **Tool versions:** local `clang`, `ld.lld`, `qemu-arm-static`, `readelf`,
  Python and `pyelftools` version lines, path-sanitized and key-sorted.
- **Dimensions/pixel layout:** CPU probe 4x3/stride 16, diagnostic scene
  16x12/stride 64/3 frames, shader target 16x16/5 interior samples and pinned
  RGBA8888 layout.
- **Verification results:** CPU pixel verification, scene frame verification,
  determinism checks, optional EGL status and required CPU path result.
- **Hashes:** CPU/scene artifact SHA-256 and frame/expected SHA-256 hashes,
  optional EGL artifact/evidence checksum when present.
- **Blockers and limitations:** sorted/deduplicated prerequisite/optional EGL
  blockers plus explicit statements that optional EGL is skipped when missing,
  no GPU acceleration is inferred, and no original BMW EntryNav HMI execution
  or BMW compatibility is inferred. `inferences.gpu_acceleration`,
  `inferences.bmw_compatibility` and `inferences.original_hmi_executed` are
  always `false`.

No generation timestamp is emitted. `render_json()` uses sorted keys and stable
indentation; `render_markdown()` uses fixed section/key order and escapes
backslashes, `&`, `<`, `>`, `|`, backticks and newlines in table/list cells.
`sanitize_private_paths()` recursively replaces the project root with
`<project-root>`, `/home|Users|root/...` paths with `<private-path>` and
`/tmp/...` paths with `<temporary-path>`. `generate_live_summary()` runs fresh
CPU/scene/determinism/prerequisite/optional-EGL checks in a temporary directory
and returns the sanitized summary; the CLI can write explicit JSON/Markdown
output paths or stdout.

Tests (`tests/test_gfx_summary.py`, 3 tests) cover live summary content and
JSON/Markdown determinism with no private paths, hostile fixture escaping and
stable ordering regardless of input insertion order, private-path sanitization,
and that a fixture EGL pass still never infers GPU acceleration/BMW
compatibility/original HMI execution. Verification:
`.lab/venv/bin/python -m unittest tests.test_gfx_summary -v` -> 3 tests OK;
`git diff --check` clean.

## DS-77 · `scripts/check-gfx.sh` fresh offline checks and fingerprints

`scripts/check-gfx.sh` (executable, `set -euo pipefail`, `source
scripts/env.sh`) accepts only `--help` or `--require-egl`. It verifies local
tool availability/venv/pyelftools and required original sources, creates a
fresh `mktemp -d` work directory with an EXIT cleanup trap, and runs bounded
`timeout` commands offline. It never fetches packages, accesses the network,
installs software, rebuilds guest images, runs guest images or touches host
displays.

The script fingerprints the read-only `.lab/guest/sysroot` via
`tools.linkage_sysroot --fingerprint` and all existing `.lab/guest` files/links
via a read-only SHA-256 traversal before and after checks; it fails if either
changes and reports `GFX sysroot-unchanged=ok` and
`GFX guest-artifacts-unchanged=ok`.

It runs `tools.gfx_summary` to perform fresh CPU probe/scene/determinism
builds+runs and produce deterministic JSON/Markdown summaries, validates the
summary schema/CPU verification/inference flags/no private path leak, and
reports CPU frame SHA-256, scene frame hashes, determinism status, summary file
SHA-256s and separate optional EGL status:

- CPU/scene/determinism failure or summary failure -> `GFX result=failed`,
  exit nonzero.
- Optional EGL status `failed` (build/runtime/pixel/evidence/timeout) -> exit
  nonzero.
- Optional EGL status `skipped` -> prints `GFX optional-egl=SKIPPED
  prerequisites=<comma-separated names>`; without `--require-egl` CPU path can
  still return `GFX result=ok`, with `--require-egl` it prints
  `GFX require-egl=failed` and exits nonzero while still checking fingerprints.
- Optional EGL status `passed` -> prints checksum and supports exit 0.

Observed local commands:
- `TMPDIR=/tmp/opencode bash scripts/check-gfx.sh` -> exit 0, CPU 4x3 frame
  `1b1ffb0152cc537018c12a71a503d4ea247b1e57205263cf650bb6bdc7f1e8fa`,
  scene 3 frames ok, determinism ok, optional EGL SKIPPED with
  `EGL/egl.h,GLES2/gl2.h,libEGL.so,libEGL.so.1,libGLESv2.so,libGLESv2.so.2,mesa_software_driver,transitives:EGL,transitives:GLESv2`,
  sysroot/guest unchanged ok.
- `TMPDIR=/tmp/opencode bash scripts/check-gfx.sh --require-egl` -> exit 1,
  `optional-egl=SKIPPED`, `require-egl=failed`, `result=failed`, sysroot/guest
  unchanged ok.

Tests (`tests/test_gfx_script.py`, 2 tests) check strategy/syntax/help/
arguments/forbidden operations, normal run contract and cleanup, and
`--require-egl` failure with identical deterministic summary hashes and empty
temp dir. Verification: `.lab/venv/bin/python -m unittest
tests.test_gfx_script -v` -> 2 tests OK; `git diff --check` clean.

## DS-78 · Final validation, repeated hash comparison and preview command

### Exact commands and observed results

- `.lab/venv/bin/python -m unittest discover -s tests -p 'test_gfx_*.py' -v`
  -> **55 tests in 3.641 s, OK** (exit 0). No final-run errors or skips in the
  test suite; expected failure paths are covered as passing tests (malformed
  streams, corrupt/swapped/inverted pixels, layout mismatch, timeout/output cap,
  fixture build/runtime/pixel/evidence errors, PPM overwrite refusal, host
  object/root escape/ambiguous-provider rejections, plan validator rejections).
- `TMPDIR=/tmp/opencode bash scripts/check-gfx.sh` run **twice** (run 1 exit 0,
  run 2 exit 0) -> both logs byte-identical (`diff -u` returned no differences,
  `runs_identical=yes`). Both runs reported `GFX result=ok`,
  `GFX optional-egl=SKIPPED` with prerequisites
  `EGL/egl.h,GLES2/gl2.h,libEGL.so,libEGL.so.1,libGLESv2.so,libGLESv2.so.2,mesa_software_driver,transitives:EGL,transitives:GLESv2`,
  `GFX sysroot-unchanged=ok` and `GFX guest-artifacts-unchanged=ok`.
- `.lab/venv/bin/python -m tools.gfx_ppm /tmp/opencode/entrynav-gfx-preview.ppm --frame-index 1`
  -> `status=exported`, 16x12 P6 PPM, 589 bytes, `pixel_count=192`,
  `mismatch_count=0`, `ppm_sha256=f5acbeb74ae380ed7edd59bcc70578ffbf10446455f433b47390d5243f33713c`;
  the temporary preview file was removed after verification so the documented
  command can regenerate it at the explicit new path.
- `git diff --check` -> clean. Repository `emulator/runtime/gfx/` contains only
  original source/header files; no built ELF/.o artifacts are left in the repo.

### Hash comparison across the two `check-gfx.sh` runs

| Item | Value (identical in run 1 and run 2) |
|---|---|
| `GFX summary-json-sha256` | `e31ad5696f30863672603af3c9935ecfd0df462a9ab160dfc204283e8ccfbaac` |
| `GFX summary-markdown-sha256` | `eb15f4c60468ffc0bd86f80815bf6ef24b945e5804e36b0c740792e3332d0408` |
| CPU frame SHA-256 | `1b1ffb0152cc537018c12a71a503d4ea247b1e57205263cf650bb6bdc7f1e8fa` |
| Scene frame 0 SHA-256 | `77ee4f6548c2c8eaa9079ff03e3e4457437aa64e4dacdb775b188f11662bc27e` |
| Scene frame 1 SHA-256 | `ce4d7ce4e4942fcbf87da0854348c16e0d08c71b81f6b6e4cffbf64f8d96ac66` |
| Scene frame 2 SHA-256 | `ead6cd2ec31a77127915be5fc2536ab87d1dcfa20e35b34c8de5b921703bca02` |

The preview frame 1 SHA-256 matches scene frame 1 above; alpha is dropped in
PPM export as documented. The pinned layout fixture
(`tests/fixtures/gfx/pixel_layout.json`) matched the runtime layout.

### Skipped steps, errors and limitations

- Optional real ARM EGL initialization and real GLES2 shader draw/readback
  remain **SKIPPED** in this workspace because armhf EGL/GLES2 headers, link
  names, runtime SONAMEs, transitive closure and a Mesa software driver are
  absent; no real EGL/GLES2 execution is claimed. DS-74/75 synthetic
  compile/link and status fixtures are explicitly distinct from real execution.
- `tools/runtime_graphics.py` and `emulator/runtime/graphics_probe.c` remain
  untouched; earlier review findings are documented in DS-65. No fetch, package
  install, network access, guest image rebuild/execution, vehicle access,
  original BMW binary execution or original EntryNav HMI execution occurred.
- No GPU acceleration, original HMI execution or BMW compatibility is inferred
  by any summary or test fixture. Future graphics sysroot plan
  (`tools/gfx_sysroot_plan.py`, `.lab/gfx-sysroot-future`) is not created.
- Known limits: CPU/scene coverage is synthetic lab content (4x3 and 800x480
  CPU patterns; 16x12 scene), optional EGL dependency absence blocks real GPU
  driver/shader validation locally, and the preview is a small 16x12 PPM.
- Expected error path observed in DS-77 verification: `--require-egl` exits 1
  (`GFX require-egl=failed`) while still reporting sysroot/guest unchanged.

### Reproducible preview command

Run from the repository root; the explicit output path must not already exist
(remove it or choose a new temporary path to regenerate):

    .lab/venv/bin/python -m tools.gfx_ppm /tmp/opencode/entrynav-gfx-preview.ppm --frame-index 1

Submitted through DS-78 `REVIEW`; stopping here for Codex review, integration
and acceptance.
