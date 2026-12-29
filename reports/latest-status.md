# Public integration · 2026-12-29

Verified the public source tree with the Fedora lab toolchain, a rebuilt
guest sysroot and prepared Mesa dependencies. QEMU probes passed. Of 394
Python tests, 390 passed and four private-sample checks skipped. The private
agent journal test is excluded. Synthetic graphics test vectors are stored
as hex in the fixture manifest so the binary exclusion stays in place.
Live vehicle access and original HMI execution remain outside this run.

## Earlier results

# Phase 3 · Synthetic simulator verified

[Launch and controls](../docs/guest.md). ARM Linux 6.1.0-50-armmp booted
on two Cortex-A9 cores with 1024 MiB configured and 1020732 KiB MemTotal.
The guest resolved GLIBC_2.4 via Debian glibc 2.36. Twelve base tests,
seven QEMU probes, full guest replay and a seven-click GUI test passed.
Clock and device-link warnings remain on the generic board.
Six of 59 direct names meet the requested version labels in this sysroot.
The other 53 are absent by SONAME. Original iDrive remains out of scope.
Phase 2 physical identification remains open.

## Earlier checkpoints

# Local feasibility, 2026-12-24

Synthetic Linux ARM, AArch64 and ARMv7 VFP probes exited 42. ARM virt
returned OK. Twelve unit/integration tests passed. Bootstrap ran twice.
UPD07041 has 22 ARMv7-A objects and 59 distinct direct dependency names.
HWEL match is unverified. No original execution, container validation,
CI run or publication. No complete milestone claimed.

Start with [the log](../docs/research-log.md), [compatibility](../docs/emulation.md)
and [acceptance ledger](../ROADMAP.md). Next focus on a dynamic synthetic
sysroot, missing middleware and rootless isolation.

[Static runtime profile](../docs/update-runtime.md) confirmed 18 Cortex-A9
compiler targets and four Linux interpreter entries. 54 dependency names
lack matching SONAMEs in the sample. Two tests require the private sample.

Ghidra 12.1.4 headless imported and analyzed the synthetic ARM probe.
No Ghidra MCP exposed in this session.

Phase 1 static inventory complete for the pinned update. Five SWUP packages,
35 regular payload files, 22 symlinks and four Linux 3.1.10 GNU ABI notes.
Installed kernel and board remain unknown. See the runtime profile above.

Phase 2 partial. [Tegra platform evidence](../docs/hardware.md) spans five
payload files. Synthetic Cortex-A9 D16 without NEON passed alongside the
default profile. Exact SoC and board unresolved.

Phase 2 remains open pending [board evidence](../docs/hardware.md).
Phase 3 started. [Synthetic interpreter](../docs/emulation.md) passed positive
and negative controls (42 and 91). Seven QEMU runs total. No ARM glibc
sysroot was located in the local search. Shared library resolution remains open.

Five descriptor IDs match SWUP filenames. No target HWEL word in those
descriptors. An independent board record is still needed for Phase 2.

Acceptance recheck: no new board evidence found. Both interpreter controls passed again.

Owner photos confirm the ENTRYNAV diagnostic HWEL. SWFL 00002466 at
100.011.001 fails the exact 110.002.002 prerequisite in all five entries.
Use UPD07041 for comparison only. Physical board mapping remains open.

Photos 5–7 yield 16 distinct SWFL identifiers. Of the three XML-labeled
display versions, only MV matches. See docs/hardware.md for the baseline.

All 31 FIS entities carry T2. Its hardware meaning is unverified.

Phase 2 blocked on physical board identification. Phase 3 startup verified with seven synthetic QEMU runs and ten passing tests.

BMW SI B65 15 19 confirms the ID4 Entry Nav / Entry Media family for 00002747. Revision and components remain open.

The ID4-style seven-item panel supersedes the initial three-item UI. Verified 13 clicks including the version page and simulated media playback.

ID4 mod preview uses a provisional 800×480 profile. Fourteen layouts and nine guest clicks checked. See docs/id4-layout.md.

Compared three emulator architectures in docs/id4-layout.md. No reusable first-generation EntryNav skin verified.

Phase 4 started. [Resource research](../docs/resources.md) found an HmiMain3D path reference and no usable original artwork. Synthetic import and preview verified.

Phase 4 file-list review found only a license under /hmi/ in the five FIS databases. Zero of 16 target manifests available.

Phase 4 blocked on matching SWFL manifests and original artwork. Nine graphic and font notices verified. No font or texture attributed to the installed HMI.

Compared four emulator repositories. No verified EntryNav1 source for the photographed versions. See docs/firmware-sources.md.
