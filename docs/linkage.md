# Linkage evidence and runtime prerequisites

This document records the static and dynamic evidence for synthetic ARM
linkage probes, runtime prerequisite inventories and their limitations. All
build products are created in temporary directories. No original BMW
software, vehicle bus, network, firmware or private input is used, and no BMW
compatibility is inferred.

## DS-53 · Existing runtime API evidence audit

The earlier runtime tools answer useful metadata questions, but most claims
are deliberately weaker than actual symbol binding. The following table
records the evidence basis of each existing API as read from the repository.

| Existing API / claim | Filename / path | SONAME | Version labels | ABI metadata | Actual symbol binding | Finding / limitation |
|---|---|---|---|---|---|---|
| `tools/runtime_inputs.py` snapshot validation (`validate_snapshot`, `parse_elf_dependencies`) | Yes: package and candidate paths, candidate counts | No | Yes: observed label syntax and grouping | String only | No | Metadata and hash validation only; counts/duplicate candidates do not prove a provider or symbol. |
| `tools/runtime_sysroot.py` `SysrootResolver.resolve` / `lookup_provider` | Yes: guest path, symlink chain, supplied search dirs | No | No | No | No | Resolves names/symlinks inside a root and aliases by resolved host path; does not inspect ELF SONAME or symbols. |
| `tools/runtime_elf.py` `inspect_elf` | Path input | Yes: `DT_SONAME` | Yes: `.gnu.version_r`/`.gnu.version_d` labels grouped by object or provider file | Yes: ELF class, endianness, machine, `e_flags`/EABI, PT_INTERP, ARM VFP attributes | No: `.dynsym` symbol/version-index pairing is not read | Reports object metadata and label sets; a provider version definition does not prove it defines a requested symbol. |
| `tools/runtime_elf.py` `compare_loader_paths` | Guest loader paths/symlink chain | Yes: loader SONAME | Yes: provided labels | Yes | No | Compares resolved path/hash/SONAME/ABI of loader aliases; no symbol lookup. |
| `tools/runtime_compat.py` `compare_abi` | Path supplied by caller | No | No | Yes: class, endianness, machine, EABI, float ABI, VFP args | No | Header/attributes comparison only; unknown attributes stay unknown. |
| `tools/runtime_compat.py` `compare_versioned_symbols` | No | Provider key names | Yes: required labels vs provided definition labels | No | No | Labels are not symbol bindings; a label on one library or another symbol cannot prove a requested symbol. |
| `tools/runtime_compat.py` `compare_elf_pair` | Inspected paths | Yes: provider SONAME/name matching | Yes: label sets for provider | Yes | No | Combines ABI and label checks; no per-symbol requirement model. |
| `tools/runtime_report.py` `build_report` statuses | Yes: inventory candidates, sysroot path resolution | Yes: provider `DT_SONAME` compared with requested name | Yes: reported provided labels, not required-symbol proof | Yes: target ABI metadata | No | `verified` means unique local path + SONAME + ABI metadata only; it does not verify symbol-level/versioned satisfaction or runtime behavior. |
| `tools/runtime_legacy.py` `assess_legacy_baseline` | Yes: exact candidate filenames (`ld-2.15.so`, `libc-2.15.so`, `libstdc++.so.6.0.14`) and provider filenames | Yes: provider SONAME recorded | Yes: label coverage across local providers | Partial ABI status via `compare_abi` | No | Distinguishes exact legacy filenames from aliases, but label coverage is not per-symbol matching and no exact glibc release is proven required. |
| `tools/runtime_graphics.py` `inspect_graphics_prerequisites` / `graphics_smoke` | Yes: header/library filenames in supplied dirs | No | No | No (for prerequisites) | Runtime EGL/GLES2 calls only if probe is built/run | File presence is not provider symbol/ABI evidence; optional smoke uses fake/real backend evidence separately. |
| `emulator/runtime/libanswer.c`, `probe.c`, `emulator/guest/runtime.c` | Paths in build commands | Yes: `libanswer.so.1` by linker | No explicit script | Compiler target/ABI | Yes: runtime cross-library call or `gnu_get_libc_version` binding | Actual binding is exercised only for the newly built synthetic probe on the Debian 2.36 lab loader/sysroot; not a general static proof. |
| `scripts/check-runtime.sh` | Source/library paths | Yes: metadata assertions | Yes: ELF metadata check | Yes: probe metadata | Runtime exit 42 / missing-library 127 | Runtime check covers only own probe and disposable Debian lab copy; not EntryNav/BMW compatibility. |

### Regression finding: label present, symbol absent

The existing label-only comparison in `tools/runtime_compat.py` can report a
version-label match when a provider advertises `LIB_1.0` but does not export
the symbol requested by a consumer. The regression fixture
`tests/fixtures/linkage/label_without_symbol.json` records a synthetic provider
that defines version `LIB_1.0` for `other_symbol` only, while the requirement
asks for `target_symbol@LIB_1.0`. The new linkage reader/matcher (DS-55/DS-56)
must classify the symbol-level result as missing; the old label-only API must
not be treated as proof of symbol binding.

### Needed edits to earlier files (reported, not edited in this batch)

- `tools/runtime_report.py`'s `verified` scope should stay metadata-only or
  delegate symbol-level checks to the new linkage matcher rather than
  implying binary compatibility.
- `tools/runtime_compat.py`'s version comparison could add an optional
  symbol-level pairing layer; existing callers must not silently change from
  label semantics.
- `tools/runtime_legacy.py` should keep filename/label evidence separate from
  per-symbol/provider matching and avoid any exact glibc-release assumption.
- `tools/runtime_elf.py` does not expose `.dynsym`/`.gnu.version` pairings;
  the new `tools/linkage_*` reader supplies that evidence without editing the
  existing API.

## DS-54 · Synthetic versioned probe matrix

Original sources live under `emulator/runtime/linkage/`:
`link_library.c` (returns 42 for `target_symbol` and 7 for `other_symbol`),
`link_consumer.c` (raw ARM `_start` calls `target_symbol`), and three GNU
version maps: `target_v1.map` (`LIB_1.0` matching), `target_v2.map`
(`LIB_2.0` wrong version), and `label_only.map` (`LIB_1.0` exporting only
`other_symbol`, the label-without-symbol variant). No built object is stored
in the repository.

`tools/linkage_probes.py` builds all three `libtarget.so.1` variants and a
consumer in a caller-provided temporary directory with Clang/LLD
(`--target=armv7-linux-gnueabihf`, Cortex-A9, hard-float, `-z now`,
`--build-id=sha1`), and verifies them with GNU readelf
(`--wide --dyn-syms --version-info --dynamic`). Observed readelf facts:
consumer `NEEDED [libtarget.so.1]`, `BIND_NOW`/`NOW`, undefined
`target_symbol@LIB_1.0`, version need `File: libtarget.so.1 / Name: LIB_1.0`;
matching provider exports `target_symbol@@LIB_1.0` and `other_symbol@@LIB_1.0`
with definition `LIB_1.0`; wrong-version provider exports `@@LIB_2.0` with
`LIB_2.0` and no `LIB_1.0`; wrong-symbol provider has definition `LIB_1.0`
and `other_symbol@@LIB_1.0` but no `target_symbol`. Artifact hashes were
identical across two fresh temporary builds.

Verification: `.lab/venv/bin/python -m unittest tests.test_linkage_probes -v`
-> 4 tests OK; `git diff --check` clean. Limits: synthetic probes only; no
runtime loading in this row (DS-57 runs qemu-arm-static) and no BMW/EntryNav
compatibility claim.

## DS-55 · Static dynamic-symbol/version reader

`tools/linkage_symbols.py` uses pyelftools only (read-only, never loads or
executes input) to iterate `.dynsym`, pair each symbol index with raw
`.gnu.version` (including the `0x8000` hidden bit), map version indices
through `.gnu.version_r` (`provider file` + version label) or `.gnu.version_d`
(non-base definition labels), and emit immutable `DynamicSymbol` records with
explicit fields/flags for `undefined`, `defined`, `local` (binding or index
0), `weak`, `visibility_hidden`, `version_hidden`, `unversioned`,
`versioned`, `unknown_version`, null/local entry and provider name.

Tests (`tests/test_linkage_symbols.py`, 6 tests) build the DS-54 matrix plus
original weak/unversioned/hidden symbol cases in temporary directories:
undefined consumer `target_symbol@LIB_1.0` pairs with provider
`libtarget.so.1`; matching/wrong-version/wrong-symbol providers expose the
expected symbol/version pairs; weak defined/undefined, hidden non-default
`old_symbol@LIB_1.0` (versym `0x8002`), local index 0 and unversioned symbols
are classified; a temp-patched local version-index symbol is excluded from
defined exports; malformed/missing/oversized inputs raise
`LinkageSymbolError`. Every built ELF is cross-checked against GNU readelf
`--wide --dyn-syms` via `parse_readelf_dynsyms`/`cross_check_with_readelf`
with zero differences.

Verification: `.lab/venv/bin/python -m unittest tests.test_linkage_symbols
tests.test_linkage_probes -v` -> 10 tests OK; `git diff --check` clean.
Limits: static dynamic-table evidence only; no runtime lookup semantics beyond
the symbol/version pairs in DS-56/57.

## DS-56 · Per-provider/symbol/version matching

`tools/linkage_match.py` extracts requirements from a consumer's undefined
symbols (provider + version from `.gnu.version_r`, weak binding retained) and
matches each requirement only against provider records with that exact
provider name and a defined non-local symbol with the exact version pairing.
Unversioned references match unversioned or default (`@@`, non-hidden)
symbols; hidden non-default (`@`) versions and version labels on other
libraries or other symbols do not satisfy them. Result statuses are separated
as `matched`, `missing` (with `provider_missing`/`symbol_missing`/
`version_missing` reason counts), `ambiguous` (multiple provider records
export the symbol/version), `weak_optional` (unresolved weak requirement) and
`unknown` (unversioned/unknown provider binding).

Tests (`tests/test_linkage_requirements.py`, 6 tests) cover the real DS-54
matrix predictions, DS-53 label-without-symbol fixture, wrong-library label
isolation, weak optional resolved/unresolved, unknown requirements, default vs
hidden vs unversioned matching, duplicate provider ambiguity vs single
exporting provider, shuffled requirement/provider input determinism and
invalid arguments. Verification: `.lab/venv/bin/python -m unittest
tests.test_linkage_requirements -v` -> 6 tests OK; `git diff --check` clean.
Limits: static symbol/version matching only; no runtime binding or BMW
compatibility inference.

## DS-57 · Runtime comparison under qemu-arm-static

`tools/linkage_runtime.py` builds the original synthetic probes in a fresh
temporary directory, predicts each variant with DS-56, copies `ld-linux.so.3` and
libc from the read-only lab sysroot plus the variant provider into a separate
temporary tree per variant, and runs only the freshly built consumer under
`qemu-arm-static -L <tree>` with guest `LD_LIBRARY_PATH=/lib`,
`LD_BIND_NOW=1` (and linker `-z now`) and a 10 s timeout. No caller-supplied
program or library path is executed.

Observed results compared with static predictions (3/3 consistent):

| Variant | Static prediction | Runtime result |
|---|---|---|
| matching | `matched` | exit `42`, empty stdout/stderr |
| wrong_version | `missing` / `version_missing` | exit `1`, stderr ``version `LIB_1.0' not found`` for `libtarget.so.1` |
| wrong_symbol | `missing` / `symbol_missing` | exit `127`, stderr `symbol lookup error: ... undefined symbol: target_symbol, version LIB_1.0` |

The original static infinite-loop probe `link_timeout_probe.c` is killed by
the bounded timeout (0.2 s test) and reported as `timed_out=true`. Temporary tree
paths are sanitized to `<temporary-tree>`/`<temporary-work>` in diagnostics;
lab sysroot loader/libc hashes are unchanged.

Verification: `.lab/venv/bin/python -m unittest tests.test_linkage_runtime
tests.test_linkage_probes -v` -> 8 tests OK; `git diff --check` clean. Limits:
synthetic probes on Debian glibc 2.36 lab loader only; no BMW/EntryNav runtime
compatibility inferred.

## DS-58 · Deterministic linkage experiment report

`tools/linkage_report.py` builds the fixed synthetic probe matrix, runs the
DS-57 runtime experiment and bounded timeout probe, and emits sorted canonical
JSON (`entrynav-linkage-report/v1`) and Markdown. The report contains:

- source SHA-256 hashes for all files in `emulator/runtime/linkage/`;
- provider/consumer artifact SHA-256 hashes, sysroot loader/libc SHA-256 hashes
  and `readelf_verified` flags;
- local tool versions (Clang, LLD, qemu-arm-static, readelf), Python and
  pyelftools versions;
- predicted status/reason versus observed exit code/diagnostic for all three
  variants, consistency flags and summary counts;
- explicit limitations (synthetic probes, Debian glibc 2.36 lab loader, no
  BMW/EntryNav compatibility or exact glibc-release inference).

Host build/temp/repo paths are redacted to placeholders; `/lib/...` guest
diagnostics remain readable. Two independent temp builds produced equal JSON
and Markdown strings. CLI:
`python3 -m tools.linkage_report --format both --json-out ... --markdown-out ...`.

Verification: `.lab/venv/bin/python -m unittest tests.test_linkage_report -v`
-> 4 tests OK; `git diff --check` clean.

## DS-59 · Lab sysroot C/C++ provider audit

`tools/linkage_sysroot.py` scans the supplied sysroot read-only (regular ELF
files with a `DT_SONAME`, no symlink following, no loading/execution) and
reports C/C++ providers plus `GLIBC_*`, `GLIBCXX_*` and `CXXABI_*` version
definitions. Requirements are validated synthetic metadata and distinguish
`satisfied`, `missing_library`, `missing_symbol`, `missing_version`, `unknown`
(provider/evidence unknown) and `ambiguous_provider`; a provider advertising a
version label but lacking the requested symbol/version pairing is classified
as missing symbol/version rather than satisfied. `sysroot_fingerprint()`
hashes the complete read-only tree for the repeatable check script.

Observed on the existing lab sysroot (unchanged before/after): 20 C provider
libraries (including `libc.so.6`, `libgcc_s.so.1`, loader), 0 C++ providers;
33 `GLIBC_*` labels (including `GLIBC_2.4`), no `GLIBCXX_*`/`CXXABI_*`
definitions. With `tests/fixtures/linkage/sysroot_requirements.json`:
`GLIBC_2.4`/`gnu_get_libc_version` and library-only libc satisfied;
`libstdc++.so.6` missing_library; absent `libc` symbol missing_symbol;
`GLIBC_99.0` on existing symbol missing_version; provider-less requirement
unknown. No exact glibc release is assumed (`exact_glibc_release_required=false`).

Verification: `.lab/venv/bin/python -m unittest tests.test_linkage_sysroot -v`
-> 4 tests OK (also synthetic sysroot status/fingerprint and CLI);
`git diff --check` clean.

## DS-60 · Local sysroot manifest validator

`tools/linkage_manifest.py` validates synthetic metadata for a future separate
ARM sysroot. Top-level fields are **provenance** (non-empty descriptive
string), **architecture** (exact ARM 32-bit little-endian `EM_ARM`, EABI5,
hard-float fields), and **files**; each file requires a clean relative **path**,
a 64-character lowercase SHA-256 **digest** and a non-empty printable **license**
field. Duplicate JSON keys, duplicate paths, unsafe paths (absolute, traversal,
backslash, drive/URL, control characters), malformed digests/licenses,
architecture mismatches and unknown personal fields are rejected.
`verify_manifest_files()` resolves each local file inside the supplied root
read-only, rejects escapes/missing files and compares SHA-256 digests.
`tests/fixtures/linkage/sysroot_manifest.json` is a tiny synthetic manifest.

Verification: `.lab/venv/bin/python -m unittest tests.test_linkage_manifest -v`
-> 5 tests OK; `git diff --check` clean. No package fetching, installation or
network access is implemented.

## DS-61 · Guest graphics provider inventory

`tools/linkage_graphics.py` statically inventories `EGL` (`libEGL.so`/
`libEGL.so.1`), `GLESv2` (`libGLESv2.so`/`libGLESv2.so.2`) and `X11`
(`libX11.so.6`/`libX11.so`) providers per component using the offline resolver
and ELF metadata only. For each provider it records ABI status/mismatched
fields, DT_NEEDED transitive providers, missing/ambiguous transitives,
transitive ABI mismatches, observed X11 dependency and bound traversal
(`max_nodes=128`). Component statuses are separated as `absent`,
`unresolved_transitives`, `abi_mismatch` and `untested_rendering` (with
`rendering_tested=false` and no rendering evidence). X11 is required only when
observed in a provider's own dependency closure, never globally for every
backend.

Observed on the existing lab sysroot: EGL, GLESv2 and X11 are all `absent`
(3 absent, 0 other), `rendering_tested=false`. Synthetic temp tests cover a
headless EGL+GLESv2 tree without X11 (both `untested_rendering`, X11 `absent`,
`requires_x11=false`), unresolved GLESv2->EGL edge, soft-float X11
`abi_mismatch`, all-absent/CLI and static-only source checks.

Verification: `.lab/venv/bin/python -m unittest tests.test_linkage_graphics -v`
-> 5 tests OK; `git diff --check` clean.

## DS-62 · Synthetic dependency blocker report

`tools/linkage_dependency.py` traverses an explicit synthetic
`entrynav-linkage-dependency/v1` fixture (`roots` + `nodes` with optional
`needed`) and reports per root the **first unresolved edge**, all blocker paths,
expanded node count and limit flag. Blocker reasons are `missing_provider`,
`ambiguous_provider` (duplicate provider names, candidate IDs listed),
`cycle` (path includes repeated node), `missing_edges` (node lacks a `needed`
field; no leaf/edges are guessed) and `traversal_limit` (`max_depth`/
`max_nodes` bounds stop traversal). Node order is sorted by ID, so shuffled
input node order gives identical deterministic JSON.

The fixture `tests/fixtures/linkage/dependency_graph.json` exercises a resolved
diamond (shared/leaf are explored twice without a false cycle), nested missing
provider, cycle, ambiguous provider, missing-edge inventory and a deep chain.
Tests (`tests/test_linkage_dependency.py`, 5 tests) verify exact first edges/
paths, depth/node limits, shuffle determinism, malformed graph rejection, CLI
and static no-execution source. Verification: `.lab/venv/bin/python -m unittest
tests.test_linkage_dependency -v` -> 5 tests OK; `git diff --check` clean.

## DS-63 · Repeatable linkage check script

`scripts/check-linkage.sh` (executable; `--help` side-effect-free) runs offline
in a fresh `mktemp -d` temporary directory with a trap cleanup. Every build,
report, verification, audit and fingerprint command is wrapped in `timeout`
(20–120 s); failures propagate with `LINKAGE result=failed` and nonzero exit.
It requires Venv Python+pyelftools, Clang, LLD and readelf, reports explicit
`SKIPPED` lines if optional `qemu-arm-static` or the read-only lab sysroot is
absent (using `--skip-runtime` report mode), and never fetches packages,
accesses the network, builds guest images or runs third-party programs.

The script rebuilds/verifies the original synthetic probe matrix/report,
validates the report summary/diagnostics and stable SHA-256 lines, runs the
DS-59 sysroot audit, and compares `sysroot_fingerprint` before/after to prove
`.lab/guest/sysroot` is unchanged. Observed run:

```text
LINKAGE sysroot-fingerprint=ok
LINKAGE report=ok consistent=3 variants=3
LINKAGE report-json-sha256=82b67a3a5cf3490d2bebf3deb68e7f5d7effa7b70e6b7d5b3f6a909d8fa5a2b0
LINKAGE report-markdown-sha256=1b46425d3939ad101ad98e8b5bee917c38dfa893695bd5a724b2313dce521702
LINKAGE sysroot-audit=ok c_providers=20 cxx_providers=0
LINKAGE sysroot-unchanged=ok
LINKAGE result=ok
```

Tests: `.lab/venv/bin/python -m unittest tests.test_linkage_script
tests.test_linkage_report -v` -> 7 tests OK; `git diff --check` clean.

## DS-64 · Final linkage verification and remaining prerequisites

Exact new-test command:

```sh
.lab/venv/bin/python -m unittest -v \
  tests.test_linkage_audit tests.test_linkage_probes \
  tests.test_linkage_symbols tests.test_linkage_requirements \
  tests.test_linkage_runtime tests.test_linkage_report \
  tests.test_linkage_sysroot tests.test_linkage_manifest \
  tests.test_linkage_graphics tests.test_linkage_dependency \
  tests.test_linkage_script
```

Result: **49 tests passed in 2.965s (OK)**, no failures or skips (audit 3,
probes 4, symbols 6, requirements 6, runtime 4, report 5, sysroot 4,
manifest 5, graphics 5, dependency 5, script 2). `git diff --check` is clean.
No earlier implementation or test file was edited by this batch; only the
allowed new paths were created and `docs/deepseek-progress.md` appended.

Repeatable check: `bash scripts/check-linkage.sh` was run twice with logs
captured outside Git; both exit 0 and logs were identical (`diff -u` no
differences), including:

```text
LINKAGE sysroot-fingerprint=ok
LINKAGE report=ok consistent=3 variants=3
LINKAGE report-json-sha256=82b67a3a5cf3490d2bebf3deb68e7f5d7effa7b70e6b7d5b3f6a909d8fa5a2b0
LINKAGE report-markdown-sha256=1b46425d3939ad101ad98e8b5bee917c38dfa893695bd5a724b2313dce521702
LINKAGE sysroot-audit=ok c_providers=20 cxx_providers=0
LINKAGE sysroot-unchanged=ok
LINKAGE result=ok
```

No final test failures. Development fixes before the final run were limited to
the timeout probe link mode (object + `ld.lld -static`), preserving `skipped`
observations in `--skip-runtime` reports and adjusting test expectations for
the synthetic diamond expansion count.

Changed/created paths in this batch:

- `tools/linkage_{probes,symbols,match,runtime,report,sysroot,manifest,graphics,dependency}.py`
- `emulator/runtime/linkage/{link_library.c,link_consumer.c,
  link_symbol_cases.c,link_weak_library.c,link_timeout_probe.c,target_v1.map,
  target_v2.map,label_only.map,symbol_cases.map}`
- `tests/test_linkage_{audit,probes,symbols,requirements,runtime,report,sysroot,
  manifest,graphics,dependency,script}.py`
- `tests/fixtures/linkage/{label_without_symbol.json,sysroot_requirements.json,
  sysroot_manifest.json,dependency_graph.json}`
- `scripts/check-linkage.sh`, `docs/linkage.md` (and appended
  `docs/deepseek-progress.md`).

Remaining prerequisites / limits (not claimed passed):

- No original BMW/EntryNav software, HMI assets, vehicle bus, network,
  firmware or private inputs were used; no BMW compatibility or exact glibc
  release requirement is inferred.
- The only runtime provider available is the Debian glibc 2.36 lab sysroot;
  glibc 2.15 and `libstdc++.so.6.0.14` remain missing (documented in DS-59).
- EGL, GLESv2 and X11 are absent in the lab sysroot; no rendering/display test
  is possible and rendering remains explicitly untested.
- The runtime probes run only under QEMU user mode with isolated temporary
  trees; QEMU user mode is not a security sandbox and no original userspace,
  Tk/desktop, USB or physical-board validation is part of this batch.
- Earlier-file findings (metadata-only `runtime_report` scope,
  label-level `runtime_compat`, filename-level `runtime_legacy`) remain
  reported findings only; editing them was outside this batch's ownership.
- Codex independent review/acceptance, Git integration and shared reports
  remain outstanding. DS-64 ends this assignment.
