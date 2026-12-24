# UPD07041 runtime evidence

On 2026-12-24 the local sample matched the pinned SHA-256 in
`tools/update.py`. This checks sample identity, not vendor authenticity.
Run `.lab/venv/bin/python tools/update.py` to regenerate the ignored inventory.
The parser reads regular files in memory from tar → SWUP tar → gzip tar.
The XML identifies EntryNav and references SWFL 00002466 110.002.002.
That software reference does not identify a board or the installed version.

Four of five SWUP packages contain 22 distinct ELF hashes among 35 regular payload
entries. All 22 are little-endian ARM32 with ARMv7-A and VFP register arguments.
18 CPU name attributes specify Cortex-A9, four specify 7-A. Use Cortex-A9
for synthetic tests. Compiler attributes cannot identify the physical SoC.

Four interpreter entries specify /lib/ld-linux.so.3. Together with GLIBC_2.4,
GLIBCXX_3.4.14 and LIBSYSTEMD_DAEMON_31 requirements this strongly supports
a Linux/glibc userspace for these components. Symbol versions do not pin
installed releases. The loader name alone does not determine the float ABI.

Only five of 59 distinct DT_NEEDED names match a DT_SONAME within the
combined sample. Even those matches do not guarantee package co-installation
or symbol compatibility. The other 54 include the loader, libc, D-Bus,
DSI service broker and MOST libraries. See the private inventory for each
object's version_needs and sonames. This update alone cannot supply the runtime.

Next test a dynamically linked synthetic ARM VFP program against an isolated
test root and compare loader path and version exports. Board, kernel, graphics
and boot chain remain unresolved. No BMW executable was launched.

## Phase 1 results for the reviewed update

The earlier four-package count covered ELF-bearing packages only. The outer
archive has five SWUP packages plus the SWIP XML. Each SWUP has a description
table and one compressed payload. Boot configuration also has a separate
post-install script. No scripts were run and symlinks were recorded without
following them.

| Payload | Regular files | Symlinks | ELF objects |
|---|---:|---:|---:|
| Multimedia | 10 | 6 | 9 |
| Connectivity | 5 | 0 | 3 |
| CE connection | 13 | 16 | 9 |
| HMI license | 2 | 0 | 0 |
| Boot configuration | 5 | 0 | 1 |

All five XML prerequisites constrain SWFL 00002466 to 110.002.002.
The HMI package supplies license text and metadata. The boot configuration
contains two systemd units, a shell script, metadata and earlystarter.
Neither payload establishes a bootable system or identifies a display driver.

All four executables with PT_INTERP carry GNU ABI tags for Linux 3.1.10.
This records a build-time kernel ABI baseline. The running kernel version,
distribution and init process remain unknown. The two media programs each
name 33 direct dependencies, ceconn names 18 and earlystarter names four.

| Name-based family | Direct names | Without matching SONAME |
|---|---:|---:|
| Runtime | 8 | 8 |
| System and IPC | 6 | 6 |
| Frameworks and data | 13 | 13 |
| Media and devices | 8 | 4 |
| Integration | 15 | 15 |
| Unclassified | 9 | 8 |
| Total | 59 | 54 |

The generated private dependencies.md summarizes every name. inventory.json
lists its consumers, candidate providers and version requirements. Families
are heuristic. Unknown names remain explicit. This analysis covers direct
dependencies only. Runtime plugins and transitive dependencies may add more.

Run scripts/run-tests.sh with the pinned sample present. Confirm that
test_runtime_profile runs without a skip. The static inventory is complete
for this sample. M2 still requires independent HWEL and runtime evidence.
