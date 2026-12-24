# ID4 layout and mod previews

Use system Python with the [panel dependencies](guest.md). From the repository root:

```sh
python3 emulator/preview.py --slot 5 --label Fahrdaten --guides --out .lab/mod.png
python3 emulator/preview.py --slot 7 --page --out .lab/version.png
python3 emulator/check_layout.py
```

Slots 1–7 follow the photographed menu order. The preview uses a fixed clock,
simulated values and optional geometry guides. Label overrides affect the
preview only. Text shrinks from 31 to 22 px before rejecting overflow.
These are lab rules. The production renderer's truncation policy is unknown.

## Geometry and confidence

Owner photos 3 and 4 are the primary visual references. Screen corners were
estimated manually and mapped by a planar perspective transform to 800×480.
The photos do not determine the pixel count. The host buttons are separate.
Coordinates use the top left as origin and pixel units.

| Landmark | Photo estimate | Implemented |
|---|---|---|
| Menu label left | 253–258 | 256 |
| Row centers | 95, 145, 195, 242, 289, 337, 385 | 96 + 48 × index, zero based |
| Disc center | 86, 259 | 86, 259 |
| Version columns | 200–204 and 409 | 202 and 410 |
| Version row centers | 150, 206, 258 | 150, 203, 256 |

[Nickl's F20/21 CID list](https://www.nickl.com/en/Products/CarImaging/VehicleList/)
includes 800×480 at 6.5 inches and wider variants. It labels the row NBT.
An [EntryNav owner report](https://bmwfaq.org/threads/codificar-entrynav-de-pantalla-de-6-5-a-pantalla-10-25.1078229/)
also describes this resolution. Neither identifies the installed panel.
The [1 Series controller manual](https://www.kfz-handbuch.de/bmw/1er-reihe/f20-f21-facelift/6514272a9a884025031692?p=21)
supports rotation, selection and panel navigation. It covers multiple variants.

The artwork, fonts, status placement, unphotographed pages and interaction
timing are approximations. The version page omits the actual vehicle ID.
A native lossless reference frame and matching font metrics would be needed
for pixel comparison. This tool cannot validate a mod on BMW firmware.

## Emulator comparison

The upstream descriptions below are research references. No third-party
code or assets were imported or executed.

- [BMW-NBT-Emulator](https://github.com/DAviS0d/BMW-NBT-Emulator) forwards
  original NBT HmiMain3D graphics at 1280×480. Its PolyForm Strict terms
  exclude modification and distribution of project code.
- [IDEmu](https://github.com/herrbimmer/IDEmu) uses original guest HMIs.
  The web controller is distinct from the guest menu.
- [NBTFoundry](https://github.com/NBTFoundry/simulator) separates the
  window and guest, with saved screenshots in its test workflow. The
  listed targets are NBT, NBT EVO and EntryNav2.
- [BimmerGestalt RHMI](https://bimmergestalt.github.io/BMWConnectedAnalysis/rhmi-resources/)
  describes app states, components, models and events. This is a useful
  design reference for local previews, not proof of target support.

Use same-size 800×480 captures for layout comparisons. Avoid stretching
1280×480 screenshots to derive coordinates. Keep app state separate from
the drawing code and test focus, back navigation and long labels.
