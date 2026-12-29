# EntryNavLab

An independent, offline engineering lab for first-generation BMW HU_ENTRYNAV.
The current prototype inventories a BMW multimedia update, runs original lab
programs in QEMU and replays synthetic telemetry. Original iDrive has not booted.

## Findings and scope

- [Static analysis of the public update](docs/update-runtime.md)
- [Hardware evidence and limits](docs/hardware.md)
- [HMI resource research](docs/resources.md)
- [ID4-style layout previews](docs/id4-layout.md)

No BMW firmware, personal identifiers, third-party screenshots or vehicle
connections are required for the simulator. Four optional private-sample
tests skip when the update is absent. This is an independent research project
with no BMW endorsement.

## Quickstart on Fedora 44 x86-64

Use Bash with Git, DNF5 download, rpmkeys, rpm2cpio, cpio, GCC, binutils,
Python 3 and uv available. Run as an ordinary user from the checkout.

```sh
scripts/bootstrap.sh
scripts/doctor.sh
bash scripts/guest-build.sh
bash scripts/prepare-mesa.sh
bash scripts/run-tests.sh
.lab/venv/bin/python -m mods.hello-world.main
.lab/venv/bin/python tools/inspect_image.py .lab/arm
```

Bootstrap downloads Fedora RPMs, checks signatures and unpacks into ignored
.lab storage. It uses host libraries. Compare .lab/versions to
[the tested package snapshot](containers/fedora44.lock) after updates.
Python packages are hash-pinned. No BMW files are needed for tests.

The full suite also needs rootless Podman, curl, tar, xz, FFmpeg with FFV1,
ffprobe and GNU Make. Guest and [Mesa setup](docs/mesa.md) download pinned
Debian dependencies. The offline CI container runs a smaller smoke suite
covering QEMU, the simulator and event replay without those guest downloads.

## Graphics and replay

The lab renders synthetic scenes and uploads decoded test frames to ARM
Mesa under QEMU. The host composites the overlay. These checks do not
establish original BMW HMI or hardware compatibility.

- [Scenario playback](docs/scenario-replay.md) and [runtime checks](docs/runtime-preflight.md)
- [Linker experiments](docs/linkage.md) and [graphics probes](docs/gfx.md)
- [Headless video checks](docs/display.md) — run `bash scripts/check-display.sh`
- [Optional external surface adapter](docs/surface-adapter.md) — separate checkout and license
- [Research dashboard](dashboard/index.md) and [HMI evidence gaps](docs/hmi-acquisition-matrix.md)

## ARM Linux simulator

See [build and controls](docs/guest.md). After bootstrap, run
`scripts/guest-build.sh` and then `python3 emulator/panel.py`.

## Can I run my head unit?

No. [Feasibility and compatibility](docs/emulation.md) explain the missing
runtime. [Hardware](docs/hardware.md) and [update evidence](docs/firmware.md)
distinguish the sampled software from a confirmed hardware match.

## Does this connect to my car?

No. The [host demo](docs/architecture.md) only consumes in-memory events.
Review [security](SECURITY.md), [licenses](docs/licenses.md),
[status](reports/latest-status.md) and [roadmap](ROADMAP.md) before contributing.

## License

Original lab software uses the [MIT License](LICENSE). Review [third-party exclusions](docs/licenses.md) before redistribution.
