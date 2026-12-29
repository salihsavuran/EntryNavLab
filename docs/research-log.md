# Public integration · 2026-12-29

Verified the public source tree with the Fedora lab toolchain, a rebuilt
guest sysroot and prepared Mesa dependencies. QEMU probes passed. Of 394
Python tests, 390 passed and four private-sample checks skipped. The private
agent journal test is excluded. Synthetic graphics test vectors are stored
as hex in the fixture manifest so the binary exclusion stays in place.
Live vehicle access and original HMI execution remain outside this run.

## Earlier results

# Engineering log, 2026-12-24

1. /etc/os-release, lscpu, free, nvidia-smi and podman --version showed
Fedora 44 KDE x86_64, Ryzen 5 7600, 12 logical CPUs, 30 GiB visible,
RTX 4060 Ti 8188 MiB and Podman 5.8.9. Fedora repoquery confirmed packages.
DNF rejected a combined architecture argument. Switched to x86_64 and
resolved dependencies. Repeated local bootstrap succeeded. See package lock.
2. ARM and AArch64 Linux probes returned 42. A virt ELF header overlapped the
DTB. Setting image base to 0x40000000 fixed it. PL011 printed OK. Probe
addresses belong only to virt. No GPU work required.
3. Six public source snapshots reviewed without executing upstream code.
See emulation.md and licenses.md. Host telemetry, Python analysis and a
trusted demo passed five initial tests. No bus or hardware integration.
4. Issue 68 led to BMW UPD07041. Offline nested tar inspection and readelf
found 22 ARMv7-A VFP objects. Added digest rejection and a hard-float C
probe. Six tests and all four QEMU probes passed. No original execution.
5. Added CI draft and documentation. Podman namespace creation failed.
Next compare ELF symbol versions with a permitted sysroot, test a synthetic
dynamic loader and establish independent isolation before guest work.
6. 2026-12-24. Rechecked pinned UPD07041 with tools/update.py and added
   GNU version requirements and SONAMEs. See [runtime evidence](update-runtime.md).
   scripts/run-tests.sh passed seven tests including the private sample and
   four synthetic probes. No HWEL match or milestone closure.
7. 2026-12-24. Ghidra 12.1.4 analyzeHeadless rejected a hidden project directory.
   A temporary non-hidden project succeeded with the synthetic ARM probe
   (import, analysis and save). No installation or firmware import.
8. 2026-12-24. Static inventory completed for the reviewed sample only.
   Corrected four ELF-bearing packages to five total. Parsed GNU ABI notes,
   inventoried symlinks and indexed direct consumers, versions and SONAMEs.
   All four PT_INTERP objects specify Linux ABI 3.1.10. See
   [runtime evidence](update-runtime.md). Eight tests and four synthetic
   probes passed. No original execution or roadmap milestone closure.
9. 2026-12-24. Phase 2 found nine Tegra markers across five payload files
   (see [hardware](hardware.md)). Compared owner identifiers and EN2 notes.
   QEMU rejected disabling NEON alone. Disabling VFP-D32 as well yielded
   exit 42 for the synthetic probe. Nine tests and five QEMU runs passed.
   No HWEL match or vehicle interaction. Physical SoC remains unknown.
10. 2026-12-24. Local HWEL review found no independent board record.
    Phase 2 remains open. Started Phase 3 with a lab-only PT_INTERP and
    AT_ENTRY test. scripts/run-tests.sh passed nine tests and seven QEMU
    runs, including rejection of an incorrect handshake. No ARM glibc
    loader located. No original execution or external access.
11. 2026-12-24. Checked XML, five SGBM descriptors and post-install text
    without execution. All five ID fields match software package names.
    Neither byte order of the target HWEL word appeared in those descriptors.
    Nine tests passed with the sample. Phase 2 awaits independent evidence.
12. 2026-12-24. Rechecked local inputs and project records. No new board
    evidence found. Nine tests passed again with interpreter exits 42 and 91.
13. Reviewed ten owner images. Photos 5–7 link the target HWEL to SWFL
    00002466-100.011.001. Confirmed mismatch against five XML entries.
    Ten tests passed. See hardware.md. No images or personal IDs copied.
14. Grouped 16 SWFL IDs from photos 5–7 and checked the local records.
    No board mapping found. Added XML subsystemID extraction and tested
    MV, TV and HV mappings. Ten tests passed. Only MV matches photo 4.
15. Parsed five embedded FIS databases. All 31 entity tags read T2.
    No mapping to the target board established. Ten tests passed.
16. Rechecked Phase 2 acceptance against photos and the sole local update.
    HWEL is documented but no parts-to-board mapping is available. Phase 3
    startup reconfirmed with seven synthetic QEMU runs and ten passing tests.
17. Public research authorized. BMW SI B65 15 19 confirms the HWEL family.
    Recorded Marelli EN2 RFQ specifications separately in hardware.md.
    No exact board match. No personal identifiers submitted.
18. Phase 3 simulator. Verified four pinned Debian package hashes, built
    a RAM-only armhf guest and booted VExpress A9 with two CPUs and 1 GiB.
    maxcpus=2 avoids attempts to start two extra DT CPUs. Timer and device
    link warnings remain. Runtime probe printed GLIBC 2.36. Serial replay
    passed. The desktop initially hid the Tk window. Added mapping fallback
    and verified seven generated mouse clicks on visible buttons through to
    guest playback. Twelve base tests passed. Debian provides six of 59
    required SONAME/version combinations. See guest.md for limits.
19. Recreated the photo 3 menu and photo 4 version layout with local drawing code.
    Rebuilt the seven-item guest. Twelve tests, serial replay and 13 desktop
    clicks passed. Radio, contacts and online functions remain placeholders.
20. Compared public CID references and controller manual against photos 3 and 4.
    Added perspective-derived geometry and offline label previews. Twelve base
    tests, two layout tests and nine guest clicks passed. See id4-layout.md.
21. Reviewed upstream emulator descriptions and RHMI layout notes. No
    skin or code imported. See id4-layout.md for scope and sources.
22. Found six HMI-related references in the pinned earlystarter. Empty BMP.
    Added reviewed image catalog and private preview. Twelve base tests, two
    layout tests and two import tests passed. See resources.md for limits.
23. Checked five FIS path lists, local sources and public ID searches.
    Owner confirms no additional export. Added version-separated manifest
    review. Twelve base and three resource tests passed. No SWFL assigned.
24. Verified nine graphics notices and the local preview font. RHMI app
    references do not establish native menu assets. Still zero matching
    manifests. Twelve base, three resource and two layout tests passed.
25. Compared public setup instructions and pinned IDEmu builder with BMW
    installation material. See firmware-sources.md. No BMW files fetched.
