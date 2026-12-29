# Visible ARM graphics, video and composition (DS-79–DS-94)

Lab-only original synthetic visuals. No original BMW software, vehicle access,
real device, network fetching, package installation, display capture or
external messages are used. All generated builds/media/previews stay in
temporary or explicit caller paths and are not committed to Git.

## DS-79 · Baseline Mesa environment reproduction

Command run from the repository root:

    bash scripts/check-mesa.sh

Observed result (exit 0):

    SHADER offscreen=egl_gles2 width=16 height=16 samples=5 checksum=288f79c5 pattern=asymmetric_quadrants_v1

### Separate `.lab/mesa/root` tree versus `.lab/guest/sysroot`

`.lab/mesa/root` is a separate, read-only ARM graphics runtime tree; it is not
the `.lab/guest/sysroot` guest simulator sysroot and is never overlaid onto it.
Observed contents include:

- ARM headers under `usr/include/`: `EGL/egl.h`, `EGL/eglext.h`,
  `EGL/eglplatform.h`, `GLES2/gl2.h`, `GLES2/gl2ext.h`, `GLES2/gl2platform.h`,
  `KHR/khrplatform.h`.
- ARM EGL/GLESv2 link names and runtime libraries under
  `usr/lib/arm-linux-gnueabihf/`: `libEGL.so` -> `libEGL.so.1` ->
  `libEGL.so.1.1.0`, `libEGL_mesa.so.0`, `libGLESv2.so` -> `libGLESv2.so.2`
  -> `libGLESv2.so.2.1.0`, `libGLdispatch.so.0`.
- Mesa software DRI drivers under `usr/lib/arm-linux-gnueabihf/dri/`,
  including `swrast_dri.so` and `kms_swrast_dri.so`.
- GLVND vendor file `usr/share/glvnd/egl_vendor.d/50_mesa.json` pointing to
  `libEGL_mesa.so.0`.
- ARM loader/glibc closure under `lib/` and `lib/arm-linux-gnueabihf/`
  (`ld-linux-armhf.so.3`, `libc.so.6`, etc.).
- `.lab/guest/sysroot` separately provides the ARM guest base runtime; it has
  no EGL/GLESv2/Mesa providers and remains unchanged.

`scripts/check-mesa.sh` builds the existing original
`emulator/runtime/gfx/gles2_shader_probe.c` on the host using cross
`clang`/`ld.lld` (`--target=armv7-linux-gnueabihf --sysroot=.lab/mesa/root
-mcpu=cortex-a9 -mfpu=vfpv3-d16 -mfloat-abi=hard -O2 -fomit-frame-pointer
-fPIE -nostdlib -fuse-ld=lld -Wl,-pie,--dynamic-linker=/lib/ld-linux-armhf.so.3`)
into a temporary directory. It then runs only that fresh ARM binary under
`qemu-arm-static -cpu cortex-a9 -L .lab/mesa/root` with a clean environment:
`LIBGL_ALWAYS_SOFTWARE=1`, `GALLIUM_DRIVER=softpipe`,
`MESA_SHADER_CACHE_DISABLE=true`, `LIBGL_DRIVERS_PATH=<mesa>/usr/lib/arm-linux-gnueabihf/dri`,
`__EGL_VENDOR_LIBRARY_FILENAMES=<mesa>/usr/share/glvnd/egl_vendor.d/50_mesa.json`
and guest `LD_LIBRARY_PATH` containing the Mesa ARM library directory and the
Mesa base runtime directory. It requires the exact evidence line above.

### Existing 16x16 frame format and checksum

The existing Mesa check is a headless surfaceless EGL pbuffer 16x16 ES2 render,
not a binary display stream. Its shader draws four colored quadrants plus a
top-right magenta notch; five interior samples are checked with `glReadPixels`
(±1) and one text evidence line is printed:
`SHADER offscreen=egl_gles2 width=16 height=16 samples=5 checksum=<8 hex>
pattern=asymmetric_quadrants_v1`. The checksum is FNV-1a 32-bit over the
16x16 RGBA8888 readback, pinned to `288f79c5`. No X11/Wayland window, host
display connection, GPU device or proprietary shim is used.

### Host/ARM boundaries and available host tools

- **Host side (x86_64):** local `.lab/root` cross Clang/LLD, `readelf`,
  `qemu-arm-static`, venv Python for orchestration/validation, and local
  `ffmpeg`/`ffprobe` and system Python for video/Tk viewer work. Host tools
  never link host graphics libraries into ARM probes.
- **ARM target side:** freshly built original ARMv7-A EABI5 hard-float probes
  execute under `qemu-arm-static` against `.lab/mesa/root` with Mesa softpipe
  (software rendering). No package setup, fetching or tree modification occurs.

Observed local host tool versions (from `tools/display_env.py`):
`clang 22.1.8`, `LLD 22.1.8`, `qemu-arm 10.2.2`, `GNU readelf 2.46.1`,
`ffmpeg 8.1.4`, `ffprobe 8.1.4`, system `/usr/bin/python3` 3.14.11 importing
Tkinter 9.0 (Tcl 9.0) by import-only probe without opening a display.

`tools/display_env.py` reports separate root status, required Mesa/guest paths,
tool versions and system Tk, and distinguishes **missing** (binary/path/module
absent) from **failed** (tool exists but version/import probe exited nonzero or
timed out). `tests/test_display_env.py` covers both statuses and the baseline
document tokens. Verification: `.lab/venv/bin/python -m unittest
tests.test_display_env -v` -> 3 tests OK.

## DS-80 · Bounded streaming RGBA display protocol

`tools/display_stream.py` reuses `tools/gfx_frame.py` for strict ENGF frame
validation/encoding and adds a 32-byte little-endian `DSPL` metadata record
before each frame. Fields: magic `DSPL`, version 1, origin code 1 (host
top-left), metadata size 32, sequence uint32, row stride uint32, signed 64-bit
PTS numerator >= 0, uint32 PTS denominator 1..1,000,000,000 and reserved 0.
Canonical display records use tightly packed RGBA8888 rows (`row_stride ==
width*4`), ENGF origin `(0,0)`, ENGF `frame_index == sequence`, equal metadata
and frame stride, and default bounds 800x480/stride 3200/payload 1,536,000
bytes. Presentation timestamps are rational (non-decreasing, equal allowed).

`DisplayStreamReader(stream)` is the single streaming reader: `read_record()`
returns one `DisplayRecord` or `None` at clean EOF; `iter_records()` yields in
sequence order. It reads in chunks of at most 64 KiB (`read(n)` never larger),
handles partial `read()` results, validates metadata/sequence/timestamp/header
fields and bounds before requesting or allocating payload, then calls
`gfx_frame.decode_frame()` for full validation. Errors use explicit codes:
`truncated`, `invalid_magic`, `unsupported_version`, `invalid_origin`,
`invalid_header`, `invalid_order`, `invalid_timestamp`,
`invalid_timestamp_order`, `invalid_stride`, `oversized`,
`invalid_payload_length`, `invalid_dimensions`, `overflow`. `DisplayRecord`
exposes exact pixels, SHA-256, rational `pts_fraction`, `pts_seconds`, stride
and top-left origin.

Tests (`tests/test_display_stream.py`, 6 tests) cover 800x480 roundtrip with
partial reads and bounded read sizes, multi-frame sequence/rational timestamps/
clean empty EOF, truncation at every metadata/header/payload region and
trailing bytes, malformed metadata/header/stride/origin/payload/length cases
rejected before payload read requests, encoder/reader input validation and
noncanonical stride rejection.

Verification: `.lab/venv/bin/python -m unittest tests.test_display_stream -v`
-> 6 tests OK; `git diff --check` clean.

## DS-81 · Original ARMv7 GLES2 800x480 display probe

`emulator/runtime/display/gles2_display_probe.c` is an original freestanding
ARMv7 GLES2 program built with the existing check-mesa environment and EGL
headers: surfaceless EGL display via `eglGetPlatformDisplayEXT`, 800x480 ES2
pbuffer, full-screen quad, and a fragment shader drawing four asymmetric
top-left-referenced quadrants (host top-left red, top-right green,
bottom-left blue, bottom-right yellow) plus a moving 48x48 white marker at
marker centers `(100,240)`, `(400,240)`, `(700,240)` for fixed rational
presentation times `0/1`, `1/2`, `1/1` seconds (sequences 0,1,2). Fixed times
are therefore 0.0, 0.5, 1.0 s.

After `glReadPixels` (raw bottom-up GL rows), the probe normalizes orientation
**exactly once** by flipping rows to host top-left order into a separate
buffer, checks the four corner colors and marker sample, then emits three
complete binary records on stdout: the DS-80 32-byte `DSPL` metadata + 36-byte
`ENGF` frame header + 1,536,000-byte tightly packed RGBA payload per frame
(total 4,608,204 bytes). Structured diagnostics (`DISPLAY diagnostics=...`,
`DISPLAY error=...`) go to stderr only. On errors and success it deletes the
vertex buffer/program/shaders, releases current context/surface, destroys
context/surface and terminates EGL before exit.

`tools/display_arm.py` builds a fresh temporary ARM binary using the check-mesa
flags (`--target=armv7-linux-gnueabihf --sysroot=<mesa> -mcpu=cortex-a9
-mfpu=vfpv3-d16 -mfloat-abi=hard -O2 -fomit-frame-pointer -fPIE -nostdlib
-fuse-ld=lld -Wl,-pie,--dynamic-linker=/lib/ld-linux-armhf.so.3`) linked
against `.lab/mesa/root` `libEGL.so`, `libGLESv2.so`, `libc.so.6`, verifying
ELF32 ARM EABI5 hard-float VFP with interpreter `/lib/ld-linux-armhf.so.3` and
needed EGL/GLESv2/libc. Missing Mesa prerequisites return an explicit failed
build with missing names; no build artifact is left in Git. `tools/display_reference.py`
provides the independent top-left pixel reference. Source/cleanup checks are in
`tests/test_display_arm.py`.

## DS-82 · ARM display run under qemu-arm-static + Mesa softpipe

`tools/display_arm.py` runs only the newly built probe under local
`qemu-arm-static -cpu cortex-a9 -L .lab/mesa/root -E LD_LIBRARY_PATH=...` with
Mesa softpipe software environment (`LIBGL_ALWAYS_SOFTWARE=1`,
`GALLIUM_DRIVER=softpipe`, `MESA_SHADER_CACHE_DISABLE=true`,
`LIBGL_DRIVERS_PATH`, `__EGL_VENDOR_LIBRARY_FILENAMES`), no host display,
bounded 64 KiB stderr, exact 4,608,204-byte stdout cap and timeout. Failures are
reported explicitly; CPU fixtures are never substituted for EGL failures.

Independent validation checks all 800x480 pixels of all three frames against
`tools/display_reference.py` (colors, four corner orientation, marker movement,
old marker restored to background) and checks exact complete frame lengths/
sequences/PTS rationals. Observed local result: `status=passed`, stdout length
`4608204`, zero pixel mismatches, frame SHA-256 hashes
`da3868d2f232c64eb44b54c3c6f29a667581f0baa739e99adf5f1cb3b75f00e7`,
`6d355cd8b66f91da35db62c5273f539761560dd74d51a62a574e8ffc5aa4770b`,
`cc09474e106cea0d786691ceed6487bf2bd1d6798bc0ce573177313ba881e50c`.
Two fresh temp builds and runs produced equal artifact SHA-256 and equal frame
hashes with complete lengths (`check_display_determinism` -> passed).

Tests (`tests/test_display_arm.py`, 5 tests) cover reference/orientation/marker
math, actual ARM three-frame validation, two fresh run hash stability, mutation
rejection (corrupted byte, incomplete length, vertically inverted frame) and
missing Mesa root failure without CPU fallback. Verification:
`.lab/venv/bin/python -m unittest tests.test_display_arm -v` -> 5 tests OK;
`git diff --check` clean.

## DS-83 · Host Tk viewer, image adapter and bounded queue

`tools/display_viewer.py` prepares a host Tk viewer with an explicit 800x480
Canvas image area and separate mode/source/status labels and controls. Importing
the module never imports `tkinter`, creates a Tk root or opens a display;
`tkinter` is imported lazily only inside `TkDisplayViewer`. The viewer labels
synthetic sources (`ARM GLES2/Mesa softpipe synthetic probe` or synthetic
video mode) and never claims original content.

`FrameImageAdapter` encodes top-left RGBA8888 frames to deterministic PNG
(8-bit RGBA, filter 0, zlib) and base64 Tk PhotoImage data through an injectable
photo factory. `tools/display_player.BoundedFrameQueue` stores at most
`maxsize` frames with oldest-drop accounting; `DisplayViewerController` polls
with timeout 0 on the GUI thread, renders through the adapter, updates the
image area and separate status label, and keeps all blocking child/stream I/O
in background `QueueStreamWorker` threads. Fake-widget tests exercise the
real adapter/controller/queue path without opening a display.

Tests (`tests/test_display_viewer.py`, 4 tests) cover deterministic PNG
roundtrip/pixel preservation and invalid inputs, bounded queue drop-oldest with
fake image/text widgets and synthetic/ARM source labels, video-mode labels plus
play/pause/restart/step/close controllers with fake widgets, and lazy import /
CLI help with no display opened.

## DS-84 · Playback controls, pacing, timeout and opt-in GUI smoke

`tools/display_player.py` adds `PlaybackPacer` with play, pause, restart,
single-step and close. It uses an injectable monotonic clock; repeated
pause/resume preserves the remaining presentation interval, restart rewinds,
single-step delivers one frame while paused, and close disables controls.
`advance(now)` delivers at most one frame per tick, drops earlier due frames
when several are late, and drops frames older than `max_late_seconds`; a
fake-clock test covers repeated pause/resume and bounded late catch-up/drop.

`QueueStreamWorker` reads a binary display stream on a background thread into
a bounded queue, concurrently drains stderr to a bounded buffer, detects early
EOF versus expected frame count, enforces a kill timeout, and on close kills
the child if needed, discards/closes the queue, joins bounded threads and
reaps the process. Tests cover repeated controls, fake-clock pacing, queue
drop/close, early EOF with stderr backpressure (256 KiB stderr drained and
truncated to cap), child timeout cleanup, and close while the queue is full.

The real Tk viewer has Play/Pause/Restart/Step/Close buttons and an opt-in
timed smoke path prepared for Codex:

    .lab/venv/bin/python -m tools.display_viewer --smoke-seconds 5

This opens a Tk window and runs a fresh ARM display probe; it was **not run**
by DeepSeek in this headless batch (no display was opened or desktop captured).
The headless CLI `--help` path is tested and does not create Tk.

Verification: `.lab/venv/bin/python -m unittest tests.test_display_viewer
tests.test_display_player -v` -> 10 tests OK; `git diff --check` clean.

## DS-85 · Local deterministic FFV1/Matroska input clip

`tools/display_video.py` generates an original deterministic 800x480 30 fps
three-frame RGBA pattern in a temporary directory and feeds it to local
`ffmpeg` as rawvideo, encoding FFV1/Matroska (`-c:v ffv1 -level 3 -pix_fmt bgra
-g 1 -fflags +bitexact -flags +bitexact -map_metadata -1`). The pattern uses
distinct top-left/top-right/bottom-left/bottom-right color blocks, an
asymmetric vertical/horizontal stripe pair and a frame-dependent moving 96x64
marker at `x=80,330,580`, `y=200`, plus frame-dependent corner colors. No media
is written to Git; explicit output filename refuses overwrite.

`probe_clip()` runs local `ffprobe` and verifies codec `ffv1`, Matroska format,
800x480 dimensions, `30/1` r/avg frame rate, exactly 3 frames and rational
presentation timestamps within 1 ms tolerance of `i/30` (Matroska 1 ms timebase
gives observed `0`, `0.033`, `0.067`). Generated clip is 8,415 bytes with
deterministic container SHA-256
`5d1cb8f4409898ebfe3a910ffc3243f949a830f895af8d509890592b010ba1de`
(identical across two temp generations). Reference frame SHA-256 values:
`051e8df67414042140500c88d40ae5e059fe58040f6b829928bcb9dab1b6a18d`,
`9bb3b40ae6de9de3b5e9b79e8771404775988e19aec2865241faf0f83f00385d`,
`17a94ee7ee1b53e0b1134c91ccc242dc274a8bc68335ad84c92539bd9e052df9`.

## DS-86 · Host bounded RGBA decode and lossless verification

`decode_clip_frames()` runs local `ffmpeg` on the host only (explicitly marked
`pipeline_stage=host_ffmpeg_decode_only_not_arm_rendering`, distinct from ARM
rendering). It decodes raw RGBA frames into bounded memory (800x480, max frame
size 1,536,000 bytes, chunked reads <=64 KiB), drains stderr concurrently into
a bounded 64 KiB buffer while discarding overflow, enforces a kill timeout, and
kills/reaps/closes the child on any error. Pure
`read_rgba_frames_from_stream()` rejects truncated partial frames, excessive
frames beyond the cap and early EOF relative to expected frames.
`verify_decoded_against_reference()` compares decoded bytes exactly with the
original uncompressed synthetic frames; normal decode returns 3 frames with
empty stderr and exact byte equality (lossless FFV1).

Tests (`tests/test_display_video.py`, 4 tests) cover the independent pattern
formula, deterministic generation/probe/lossless decode, missing/overwrite
errors, stream truncation/excess/early EOF/oversize, and fake-ffmpeg truncated
output, early termination, 256 KiB stderr backpressure (truncated to 1 KiB cap
without deadlock) and timeout cleanup. Verification:
`.lab/venv/bin/python -m unittest tests.test_display_video -v` -> 4 tests OK;
`git diff --check` clean.

## DS-87 · ARM GLES2 texture upload, nearest-neighbor samples and viewer video mode

`emulator/runtime/display/gles2_video_probe.c` is an original headless ARMv7
GLES2 probe reading three decoded host top-left 800x480 RGBA frames from stdin.
For each frame it uploads a `GL_TEXTURE_2D` texture (`GL_RGBA`,
`GL_UNSIGNED_BYTE`), explicitly sets `GL_NEAREST` min/mag filters and verifies
them with `glGetTexParameteriv`, draws a full-screen quad into a surfaceless
EGL pbuffer with an orientation-correcting shader (`1.0 - v_uv.y`), reads back
via `glReadPixels`, normalizes GL bottom-up rows once to host top-left and
emits DSPL+ENGF frames on stdout with rational PTS `0/30`, `1/30`, `2/30`
(sequence 0..2). It verifies corner/center channel+orientation equality against
input before writing. All texture/buffer/program/shader/EGL resources are
released on errors and success; diagnostics go to stderr.

`tools/display_arm.py` extends the fresh check-mesa-style build/run path for
this probe with bounded stdin writer, bounded stdout/stderr and timeout, plus
no CPU fallback. `validate_video_stdout()` checks independent samples at 11
positions per fixed timestamp against `tools.display_video.video_pixel_reference`,
channel order, vertical orientation, 3200-byte stride, complete length and the
final frame. Actual local ARM run under qemu-arm-static + Mesa softpipe passed:
input 4,608,000 bytes, stdout 4,608,204 bytes, 3 frames exact full-byte matches
with reference hashes
`051e8df67414042140500c88d40ae5e059fe58040f6b829928bcb9dab1b6a18d`,
`9bb3b40ae6de9de3b5e9b79e8771404775988e19aec2865241faf0f83f00385d`,
`17a94ee7ee1b53e0b1134c91ccc242dc274a8bc68335ad84c92539bd9e052df9`,
`final_frame_match=true`, `texture_filter=GL_NEAREST`.

The same viewer exposes `mode=video` labels/source descriptions and a
self-contained opt-in GUI smoke command (fresh synthetic FFV1 clip -> host
decode -> ARM texture probe -> Tk view), prepared for Codex but not run by
DeepSeek:

    .lab/venv/bin/python -m tools.display_viewer --mode video --smoke-seconds 8

Tests (`tests/test_display_video_arm.py`, 3 tests) cover the actual ARM
texture frames/samples/stride/final frame, rejection of swapped channels,
vertical flips, final-frame corruption and truncation, and missing Mesa failure
without CPU fallback. Verification: `.lab/venv/bin/python -m unittest
tests.test_display_video_arm tests.test_display_viewer tests.test_display_player -v`
-> 13 tests OK; `git diff --check` clean.

## DS-88 · Separate headless/GUI counters and timing

`tools/display_metrics.py` collects `produced`, `decoded`, `submitted`,
`rendered`, `displayed` and `dropped` counts, elapsed monotonic time and queue
peak. Optional metric hooks are integrated into `QueueStreamWorker` (produced/
decoded/submitted/dropped/queue peak) and `DisplayViewerController`
(rendered/displayed). Nominal source timing (`30/1` fps) is stored separately
from measured throughput (`count / elapsed_s`); source fps is never presented
as measured performance. Headless runs keep `displayed=null` with an explicit
`unavailable` list; an unrun GUI check has all counts/timing null with an
explicit note. GUI measurements, when run by Codex, are a separate section.

`build_metrics_report()` marks `timing_is_separate_from_deterministic_evidence`
and `hardware_extrapolation=false`, and never infers hardware capability.
Tests (`tests/test_display_metrics.py`, 4 tests) cover fake-clock elapsed/
throughput/queue peak, null headless displayed field, separate GUI snapshot
with displayed counts, validation errors/backwards clock, and optional
controller/worker metric collection. Verification: `.lab/venv/bin/python -m
unittest tests.test_display_metrics -v` -> 4 tests OK; `git diff --check` clean.

## DS-89 · GENIVI LayerManager local research: observed names vs unknown interfaces

Reviewed local research notes only (`docs/hmi-acquisition-matrix.md`,
`docs/firmware-mining.md`, `docs/runtime-preflight.md`,
`knowledge/dependency-matrix.json`, `knowledge/findings.jsonl`,
`knowledge/tables.md`, `knowledge/sources.json`). No GENIVI/BMW code was
downloaded, linked or executed. `tools/display_research.py` records the
separation and validates that policies forbid invented protocols/IDs and
compatibility claims.

### Observed names (REPORTED in local notes; not verified target interfaces)

| Name | Kind | Reported location/role | Local evidence / limitation |
|---|---|---|---|
| `LayerManagerService` | binary/service | `/usr/bin/LayerManagerService` | REPORTED for external SWFL 00002465/130.026.001; target 100.011.001/110.005.011 presence/version/ABI unknown |
| `libLayerManagerCommands.so` | shared library | `/usr/lib/libLayerManagerCommands.so` | REPORTED LayerManager/WAL ecosystem name; headers/ABI missing |
| `libLayerManagerGraphicGLESv2.so` | shared library | `/usr/lib/libLayerManagerGraphicGLESv2.so` | REPORTED GLESv2 backend name; ABI/build relation unknown |
| `libTegra2Renderer.so` | shared library | `/usr/lib/layermanager/renderer/libTegra2Renderer.so` | REPORTED external renderer path; CPU/GPU mapping and compatibility unknown |
| `libwal2d.so` | shared library | `/usr/lib/libwal2d.so` | REPORTED dependency relationships (libilmClient, GLESv2, X11, EGL) in notes; no local binary |
| `libilmClient.so` | shared library | `/usr/lib/libilmClient.so` | REPORTED dependency name; API/ABI/IPC unknown |
| `org.genivi.layermanagementservice` | reported D-Bus service name | no live endpoint claimed | Only reported name string; no introspection/methods/signals/permissions proven |
| `/etc/lmparameters.par` | reported config path | 800x480/1280x480 parameters externally reported | Schema, keys, display/layer rights unknown |
| `LayerManager.service` | reported unit name | external service-ordering note | Startup/readiness/timeouts unknown |
| `GENIVI gdp-hmi` reference controller | public concept reference | surface/focus concept reference | No binary/ABI compatibility with EntryNav1 proven; not fetched/executed |

### Unknown interfaces and open questions

Explicit unknowns (`LM-UNK-01`..`LM-UNK-07`): target version/ABI and base
availability; D-Bus object paths/interfaces/method/signal signatures/auth;
`lmparameters.par` schema and display rights; EGL/GLESv2/X11 buffer and
renderer integration, shared-memory format/stride/orientation/alpha/z-order;
surface lifecycle/focus/input/error semantics; actual service startup/order/
timeouts; compatibility of GENIVI/public references with the target.

Open questions (`RQ-LM-01`..`RQ-LM-05`) require authorized target package
manifests/provenance, real service introspection or headers, actual config/
parser evidence, buffer/renderer ABI analysis and observed service definitions.
This batch implements no real IPC, service client, invented BMW IDs, method
signatures, wire protocol, downloads, uploads or compatibility claims.

Tests (`tests/test_display_research.py`, 3 tests) verify the structured model,
local source citations/document separation, and rejection of policy violations,
missing sources, duplicate names, empty unknowns and fabricated interface fields.
Verification: `.lab/venv/bin/python -m unittest tests.test_display_research -v`
-> 3 tests OK; `git diff --check` clean.

## DS-90 · Independent in-memory lab scene model

`tools/display_scene.py` defines `Rect`, immutable `Surface` (handle, 800x480
bounds, tightly packed top-left RGBA pixels, SHA-256) and `Layer` (handle,
surface handle, crop, destination, z-order, visibility, integer alpha 0..255).
`SceneModel` (default 800x480 canvas) manages surface/layer handles and lifecycle
independently of Tk/BMW: duplicate/invalid handles, unknown handles, surface
destruction while referenced (`surface_in_use`), crop bounds outside the surface,
invalid dimensions/alpha/visibility/z-order, destination clipping offsets and
closed-scene operations raise explicit `SceneError` codes. Layers order by
`(z_order, handle)` deterministically; visibility/alpha/z-order updates and
atomic `apply_updates()` batches are supported. Batches are staged on copies;
if any operation fails (for example an invalid handle or in-use surface), no
earlier update, creation, handle counter or destruction is committed.
`snapshot()` exposes deterministic metadata/pixel hashes without raw pixels and
fails after `close()`.

Tests (`tests/test_display_scene.py`, 3 tests) cover bounds/duplicate/invalid
handles, destruction/in-use, visibility/alpha/z-order, failed and successful
atomic batches, deterministic snapshot, close lifecycle and absence of Tk/D-Bus
dependencies. Verification: `.lab/venv/bin/python -m unittest
tests.test_display_scene -v` -> 3 tests OK; `git diff --check` clean.

## DS-91 · Host CPU overlay composition and ARM-rendered base exercise

`tools/display_composite.py` composites a validated `SceneModel` over a
configurable RGBA background or base layer using host CPU code only. Visible
layers are applied in `(z_order, handle)` order with crop->destination
nearest-neighbor mapping, destination clipping to the lab canvas, layer alpha
combined with source alpha using integer blending
`eff_a=(src_a*layer_alpha+127)//255`,
`out_c=(src_c*eff_a+dst_c*(255-eff_a)+127)//255`,
`out_a=(eff_a*255+dst_a*(255-eff_a)+127)//255`. Hidden layers and alpha 0/fully
offscreen layers have no effect; toggling visibility changes only the layer
region. `composite_summary()` reports hashes, visible/hidden handles and the
host-side operations.

Host-side operations (remain CPU/Tk-independent): overlay surface storage/scene
validation, z-order sorting, crop and nearest-neighbor mapping, canvas clipping,
visibility hide/show, alpha blending. The ARM probe only renders the base frame
(or video texture frame); overlay composition does not run in ARM, LayerManager
or Tk, and no original HMI/BMW code is used.

Tests (`tests/test_display_composite.py`, 3 tests) compare compositing against
an independent CPU reference for overlap, clipping, alpha, hidden/shown layers,
zero alpha and crop scaling; verify invalid background/closed-scene failures;
and exercise actual ARM display probe output as the base frame composed with
partially clipped/alpha overlays and a hidden overlay (show/hide verified,
untouched ARM corners preserved, repeated composition hash stable).
Verification: `.lab/venv/bin/python -m unittest tests.test_display_composite -v`
-> 3 tests OK; `git diff --check` clean.

## DS-92 · `scripts/check-display.sh` headless verification and evidence separation

`tools/display_check.py` implements the bounded headless pipeline and
`scripts/check-display.sh` wraps it with offline tool/venv preflight, a fresh
`mktemp -d` work directory + EXIT cleanup trap, `timeout 300`, deterministic
JSON/Markdown evidence and timing-only metrics. Options: `--help`,
`--gui-smoke`, `--out-dir DIR`. Default mode never opens a display or captures
the desktop. `--gui-smoke` is prepared for Codex only and passes through to the
timed viewer smoke.

Required stages (all must pass; any required skip/failure rejects success):
1. `environment` — separate Mesa/guest roots, required headers/libs/driver,
   host tool presence/versions, Tk import-only status; missing names listed.
2. `check_mesa_baseline` — reruns `scripts/check-mesa.sh`, checks exact
   `checksum=288f79c5` line.
3. `arm_display_probe` — fresh ARM GLES2 800x480 probe under qemu/Mesa
   softpipe, complete 3-frame stream and hash/layout/corner/marker validation.
4. `ffv1_clip` — fresh deterministic FFV1/Matroska clip and ffprobe validation.
5. `host_decode` — bounded host RGBA decode and lossless byte comparison.
6. `arm_video_texture_probe` — decoded frames uploaded as ARM GLES2 textures,
   GL_NEAREST/channel/orientation/stride/final-frame validation.
7. `composition_overlay` — host CPU overlay composition over actual ARM output
   with clipping/alpha/hide-show/determinism checks.
8. `headless_viewer_adapter` — PNG/PhotoImage adapter + bounded queue/
   controller with fake widgets over actual ARM streams.
Optional `gui_smoke` is `skipped` unless `--gui-smoke` is supplied.

`evidence.json` (`entrynav-display-evidence/v1`) contains deterministic stage
results, hashes, blockers, limitations, source permissions and stage summaries;
it contains **no** `elapsed_s`, throughput or wall timing fields.
`metrics.json` (`entrynav-display-metrics/v1`) is written separately and holds
monotonic elapsed/counters/throughput, headless `displayed=null`, unavailable
GUI null fields, nominal 30/1 source timing and `hardware_extrapolation=false`.
The script independently validates evidence: a required stage skip/failure,
missing evidence/metrics, timing leakage into evidence or GUI fabricated values
make it exit nonzero (`required-stages=failed` etc). It prints evidence JSON/
Markdown SHA-256 and metrics SHA-256; `--out-dir` copies the three files to an
explicit directory.

Observed local command:
`TMPDIR=/tmp/opencode bash scripts/check-display.sh --out-dir /tmp/opencode/display-out`
-> exit 0, `overall-status=passed`, `required-passed=8/8`,
`optional-gui=skipped`, all 8 required stages passed, `required-stages=ok`,
`evidence-separate-timing=ok`, `metrics-separate=ok`, evidence JSON SHA-256
`8565f958689822419ee0e5a7b6b7609cf4e114c90d051555c0c8bf243b3f3cc2`,
Markdown SHA-256
`1f1968da36f19650fb143b0ecec09256c59c46a10108fe7984f668107f969d9b`.
The explicit `--out-dir` files are temporary test output and must be removed
after inspection (`rm -rf /tmp/opencode/display-out`).

Tests (`tests/test_display_script.py`, 4 tests) cover required-skip/failure
rejection, missing-Mesa pipeline failure without false success, script
help/args/offline contents and an actual headless script run with separate
evidence/metrics and temp cleanup. Verification: `.lab/venv/bin/python -m
unittest tests.test_display_script -v` -> 4 tests OK; `git diff --check` clean.

## DS-93 · Launch, reproduction, cleanup and collaboration format

### Source permissions and boundaries

All visuals are original synthetic lab content generated locally. No original
BMW software/HMI, firmware, private input, vehicle/device access, network
fetch/upload, package installation or media in Git is used. The lab trees
`.lab/mesa/root` and `.lab/guest/sysroot` are read-only inputs. Generated
builds, clips, evidence, metrics and previews stay in temporary or explicit
`/tmp/opencode` paths. No external messages or uploads occur.

### Exact launch and reproduction commands (run from repository root)

Baseline Mesa shader check (16x16, checksum `288f79c5`):

    bash scripts/check-mesa.sh

Bounded headless display/video/composition check (never opens a display):

    bash scripts/check-display.sh

Headless check with explicit temporary evidence output (inspect, then clean):

    TMPDIR=/tmp/opencode bash scripts/check-display.sh --out-dir /tmp/opencode/display-out

All new display-related tests:

    .lab/venv/bin/python -m unittest discover -s tests -p 'test_display_*.py' -v

Opt-in timed GUI smoke for Codex only (opens a Tk window using the available
display; DeepSeek did not run these in the headless batch):

    TMPDIR=/tmp/opencode .lab/venv/bin/python -m tools.display_viewer --smoke-seconds 5 --timeout 20
    TMPDIR=/tmp/opencode .lab/venv/bin/python -m tools.display_viewer --mode video --smoke-seconds 8 --timeout 30

Optional explicit temporary FFV1 clip for video mode is generated/decoded by
`tools/display_video.py` in temporary storage; media is never written to the
repository.

### Cleanup commands

Explicit evidence/preview output directories/files are temporary:

    rm -rf /tmp/opencode/display-out
    rm -f /tmp/opencode/synthetic_clip.mkv

Headless/check-display `mktemp` directories are removed by EXIT trap; pipeline
and viewer `TemporaryDirectory` trees are removed automatically. If a GUI or
check is interrupted, remove only explicit temporary artifacts created by the
run (for example `/tmp/opencode/entrynav-display-*`). Existing `.lab/mesa/root`
and `.lab/guest/sysroot` must remain unchanged. No cleanup command touches Git
files or guest images.

### Small format description for future collaboration

- **Display stream:** binary stdout records = 32-byte little-endian `DSPL`
  metadata + 36-byte `ENGF` frame header + tightly packed top-left RGBA8888
  payload. `DSPL`: magic `DSPL`, version 1, origin code 1 (top-left), metadata
  size 32, sequence uint32 starting 0, row stride uint32 (3200 for 800x480),
  rational PTS numerator int64 >= 0, PTS denominator uint32 > 0, reserved 0.
  `ENGF`: magic `ENGF`, version 1, pixel format 1, header size 36,
  frame_index==sequence, width 800, height 480, stride 3200, origin (0,0),
  payload_length 1,536,000. Records are emitted top-to-bottom host rows;
  diagnostics are stderr only. Probe stream uses PTS `0/1,1/2,1/1`; video
  texture stream uses PTS `0/30,1/30,2/30`.
- **Host video:** FFV1 level 3 in Matroska, 800x480, 30/1 fps, 3 synthetic
  frames; rawvideo RGBA pipe in; host ffprobe checks dimensions/codec/frame
  count/timestamps (Matroska ms timebase observed 0/0.033/0.067 within 1 ms of
  i/30). Host raw decode uses bounded 64 KiB chunk reads and exact byte
  comparison against original RGBA; this stage is explicitly host decode, not
  ARM rendering.
- **Scene/composition:** in-memory surfaces/layers independent of Tk/BMW;
  crop within surface, destination may clip, z-order by `(z_order, handle)`,
  integer alpha blend `out=(src*eff+dst*(255-eff)+127)//255` with
  `eff=(src_a*layer_alpha+127)//255`. ARM renders only base/texture frames;
  overlay cropping/clipping/alpha/z-order/visibility remain host CPU.

### Measurement limits

`metrics.json` is separate from deterministic evidence and records host+qemu
softpipe elapsed time, counts and queue peak. Nominal 30/1 fps source timing is
not measured throughput; headless `displayed` is JSON null and GUI fields are
null until Codex runs GUI checks. No GPU acceleration, hardware performance,
real display latency or LayerManager/BMW compatibility is inferred. QEMU user
mode is not a sandbox or hardware timing benchmark.

### Stages actually run locally

| Stage | Required | Local headless result | Notes |
|---|---|---|---|
| environment | yes | passed | `.lab/mesa/root`, `.lab/guest/sysroot`, tools, Tk import-only |
| check_mesa_baseline | yes | passed | 16x16 `checksum=288f79c5` |
| arm_display_probe | yes | passed | 3x800x480 complete 4,608,204 bytes, frames `da3868d2.../6d355cd8.../cc09474e...` |
| ffv1_clip | yes | passed | 8,415-byte FFV1/MKV sha `5d1cb8f4...`, ffprobe 3 frames/30fps/timestamps |
| host_decode | yes | passed | lossless 3-frame exact RGBA match; host-only stage |
| arm_video_texture_probe | yes | passed | ARM texture upload 3x800x480 exact frames `051e8df6.../9bb3b40a.../17a94ee7...`, GL_NEAREST, final frame ok |
| composition_overlay | yes | passed | ARM frame base + clipped/alpha/hidden overlays vs CPU reference |
| headless_viewer_adapter | yes | passed | PNG/PhotoImage adapter + bounded queue/controller fake widgets |
| gui_smoke | no | skipped | opt-in timed Tk smoke prepared for Codex; no display opened locally |

Remaining live checks for Codex: run the two opt-in GUI smoke commands above,
visually verify 800x480 probe/video modes and Play/Pause/Restart/Step/Close
controls, and optionally inspect timing in the separate `metrics.json`. Real
LayerManager IPC/original BMW HMI remains out of scope and unimplemented.

## DS-94 · Final repeated validation, Mesa rerun and remaining live checks

### Commands and observed results

- `.lab/venv/bin/python -m unittest discover -s tests -p 'test_display_*.py' -v`
  -> **48 tests in 27.356 s, OK** (exit 0). No failures or skipped tests in the
  suite; expected negative cases (truncation, excess/early EOF, channel/vertical
  flip/final corruption, missing Mesa, invalid scene/plan/metrics/research
  states, required-stage skip rejection, overwrite errors) are covered as
  passing assertions.
- `TMPDIR=/tmp/opencode bash scripts/check-display.sh` run **twice** -> run 1
  exit 0, run 2 exit 0. All 8 required stages passed in both runs; optional GUI
  smoke remained `skipped` (opt-in only). Stable output lines (all lines except
  timing-only `metrics-json-sha256`) were byte-identical (`diff -u` no output,
  `stable_identical=yes`):
  - `DISPLAY evidence-json-sha256=8565f958689822419ee0e5a7b6b7609cf4e114c90d051555c0c8bf243b3f3cc2`
  - `DISPLAY evidence-markdown-sha256=1f1968da36f19650fb143b0ecec09256c59c46a10108fe7984f668107f969d9b`
  - Timing-only metrics SHA-256 differed as expected between runs
    (`7affd58d...` vs `814a2acd...`), confirming timing is separate from
    deterministic evidence.
- `bash scripts/check-mesa.sh` -> exit 0:
  `SHADER offscreen=egl_gles2 width=16 height=16 samples=5 checksum=288f79c5 pattern=asymmetric_quadrants_v1`.

### Failures, skips and remaining live checks

- No local headless test/stage failures. No GUI was opened and no desktop was
  captured by DeepSeek; optional `gui_smoke` is intentionally skipped in
  headless runs. Missing-prerequisite and required-skip behavior was exercised
  with a synthetic empty Mesa root and exits failed without false success.
- Remaining live checks for Codex: run the two opt-in Tk GUI smoke commands
  (probe mode and video mode) on an available display, visually check the
  800x480 image/status/controls (Play/Pause/Restart/Step/Close), and optionally
  inspect timing counters in separate `metrics.json`. GUI displayed counts/timing
  remain null in headless reports.
- Out of scope/never claimed: original BMW HMI/software, real LayerManager IPC/
  service, physical device/vehicle, GPU acceleration, hardware performance or
  real device timing. No network fetch/upload, package installation, guest
  image rebuild or media in Git.

### New file list (all within allowed paths; docs/progress appended)

    docs/display.md
    scripts/check-display.sh
    emulator/runtime/display/gles2_display_probe.c
    emulator/runtime/display/gles2_video_probe.c
    tools/display_arm.py
    tools/display_check.py
    tools/display_composite.py
    tools/display_env.py
    tools/display_metrics.py
    tools/display_player.py
    tools/display_reference.py
    tools/display_research.py
    tools/display_scene.py
    tools/display_stream.py
    tools/display_video.py
    tools/display_viewer.py
    tests/test_display_arm.py
    tests/test_display_composite.py
    tests/test_display_env.py
    tests/test_display_metrics.py
    tests/test_display_player.py
    tests/test_display_research.py
    tests/test_display_scene.py
    tests/test_display_script.py
    tests/test_display_stream.py
    tests/test_display_video.py
    tests/test_display_video_arm.py
    tests/test_display_viewer.py

No media, built ELF/objects/shared libraries or temp outputs remain in the
repository or explicit `/tmp/opencode` output paths. `git diff --check` clean.
Submitted through DS-94 `REVIEW`; stopping for independent Codex review.
