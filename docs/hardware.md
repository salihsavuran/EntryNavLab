# Evidence by scope

Owner-supplied F20 target, diagnostic IDs corroborated by photo 5: ID4 HU_ENTRYNAV 1,
HWEL 00002747-004.001.007, CAFD 00000DED-003.013.025.

[Magneti Marelli's declaration](https://fccid.io/m/ae3d03597d7ee3fbfd4397e25e89ace25bb71a7bf28217cad86e5fee9f3238e5.pdf)
equates EN2 with Entrynav in its documentation. This supports a manufacturer
association only. EN2 alone does not establish a generation or HWEL match.

[Issue 68](https://github.com/JayJay3071/nbt-android-auto/issues/68#issuecomment-7327967343)
suggests Tegra II and Linux. We independently verified Linux userspace and
ARMv7-A evidence in [UPD07041](firmware.md). Compiler attributes name Cortex-A9
on 18 objects and 7-A on four. They identify build targets. Physical CPU,
Tegra variant including ESoC3, core count, 1 GHz, AUTOSAR Core 2.1, UART,
memory map and GPU remain unverified. No board or vehicle was inspected.

## Phase 2 · Platform evidence from UPD07041, 2026-12-24

The pinned update contains independent Tegra references across several
subsystems. This strongly supports a Tegra software target for the package.
The evidence does not establish which paths are active on an installed unit.

| Source | Observation | Interpretation |
|---|---|---|
| CE connection custom configuration | KDZ and SIA refer to tegra-ehci.0 and tegra-ehci.2 | Tegra USB platform paths |
| earlystarter | tegra_sema, tegra_rpc, tegra_drv.so and libTegra2Renderer.so | Device and graphics references. No driver implementation verified |
| USB media executable | TEGRA_GST_OPENMAX | Media backend hint |
| MP3 extractor | TEGRA_ENG_ | Build label only |
| HMI license | TEGRA_linux-3.1.10 | Consistent with four GNU ABI tags. No installed kernel measurement |

Run tools/update.py via the lab interpreter to regenerate platform_tokens.
The fixed case-insensitive ASCII search covers 35 regular payload files.
No literal ESoC3, MPC5668G or owner HWEL, BTLD, FLSL or CAFD base IDs
were detected there. Encoded identifiers and outer metadata are outside
that search. The local November research notes attribute ESoC3 and MPC5668G
to the Marelli EN2 reference design. Neither the renderer name nor the
EN2 naming declaration resolves the exact chip. The owner TV/MV values
coincide numerically with two SWUP versions (110.005.011). A version
coincidence cannot substitute for a catalog mapping of HWEL to SWFL.

All 22 objects advertise Thumb-2 and VFPv3-D16. scripts/vfp.sh now also
checks a synthetic Cortex-A9 with NEON and VFP-D32 disabled. Exit 42
demonstrates the floating point probe on that baseline only. Keep the
default CPU test too. Physical NEON support, RAM, GPU and board remain open.
The next discriminating evidence would be an authorized offline parts
catalog tied to this HWEL or a board record with a matching part number.

### Phase 2 acceptance review

Local project records and the November research note provide no independent
HWEL-to-board mapping. No matching catalog or board record was found in the
local search. Keep the following criteria open until evidence is available.

| Criterion | Required evidence |
|---|---|
| HWEL and board revision | Matching parts record or labeled assembly linked to the target |
| SoC, CPU cores, clock and GPU | Board-specific component identification and specifications |
| RAM and flash capacities | Board BOM, chip markings with capacity data or matching system record |
| Auxiliary controller and daughterboard | Matched schematic or board inspection record |

The synthetic CPU profile is usable for Phase 3 while all four rows remain open.

### Outer package cross-check

The regenerated inventory also covers the SWIP XML, five SGBM descriptors
and the post-install script as data. None contains a fixed ASCII token
from platform_tokens. In all five descriptors bytes [1:5] equal the
big-endian SWUP ID from the filename. The HWEL base word 00002747 was
absent in both byte orders in these descriptors. This identifies software
packages only. Other encodings and applicability to a given board remain open.

### Owner photo review

Photos 1 and 5 show MMI ENTRYNAV at 0x63 with HWEL 00002747-004.001.007,
BTLD 00001ABA-100.011.001, FLSL 0000246E-100.011.001 and CAFD
00000DED-003.013.025. Overlapping rows in photos 5–7 link this list to
SWFL 00002466-100.011.001. All five UPD07041 XML entries require exactly
110.002.002 for that ID. The photographed baseline fails the prerequisite.
Use the archive only as comparative evidence for this target.

| Photo 7 UNK ID | Displayed version | SWUP version by numeric ID |
|---|---|---|
| 00001E44 | 110.005.011 | 110.005.011 |
| 00001E45 | 110.005.011 | 110.005.030 |
| 0000244D | 110.005.011 | 110.005.011 |
| 00002450 | 130.017.021 | 130.017.032 |
| 00002452 | 110.005.010 | 110.005.010 |

UNK is the app label. Matching numbers do not prove package type or content.
Photo 3 shows the menu. Photo 4 confirms TV/MV 110.005.011 and HV 130.017.021.
Photos 2 and 8 identify the separate ZBEL20 controller at 0x67. Photos 9–10
show FEM_20 at 0x40. None identifies physical chips or board revision.

### Diagnostic baseline for local catalog comparison

Photos 5–7 show 16 distinct headunit SWFL IDs after overlap removal.
The following groups use the displayed version and omit four leading zeros.

| Version | SWFL suffixes |
|---|---|
| 100.008.001 | 22C4 |
| 100.008.003 | 245F, 2250, 2251, 2460, 2461, 2462 |
| 100.011.001 | 225D, 225F, 245B, 245C, 245D, 245E, 246D, 2465, 2466 |

The XML subsystemID field directly maps MV to 00001E44, TV to 00001E45
and HV to 00002450. Comparing photo 4 against those package versions,
only MV matches. The other two matching numeric rows in the table above
have no subsystemID. No local board record was identified for this baseline.

### Embedded XML review

All five payload XML roots are FisIntegrityDatabase. Their 31 FisEntity
elements carry the same tags value T2 (15, 3, 9, 1 and 3 by package in
archive order). The files describe file integrity. No local definition
links this tag to a processor or board. Do not infer Tegra 2 from T2.

### Public source cross-check

[BMW SI B65 15 19, pp. 2–3](https://static.nhtsa.gov/odi/tsbs/2019/MC-10165266-9999.pdf#page=2)
lists HWEL 00002747 in the ID4 Entry Nav / Entry Media column. This corroborates
photo 5 at family level. The table omits the revision suffix and component BOM.

[Marelli EN2 RFQ, figures 47–48 and memory section](https://fccid.io/m/9f4f94e9196ea80229d33ede904fec45493c609d7cd897c88cb2ddf79da79a9d.pdf#page=55)
describes an NVIDIA ESoC3 option with two 1 GHz Cortex-A9 cores, 1 MB L2,
OpenGL ES 1.1/2.0, 1 GB DDR2 and at least 512 MB startup NAND. The block
diagram also shows 16 GB mNAND and MPC5668G. Table 5 includes an alternative
CPU design. These are reference design parameters only. No verified link to
004.001.007 or the installed board was found. Keep physical_soc unset.
