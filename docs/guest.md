# ARM Linux simulator

This is a local headunit prototype. It runs a Debian ARM kernel, BusyBox
and lab services. No original headunit process, firmware or vehicle is needed.

## Build and launch

From the repository root on the Fedora host, run the usual bootstrap first.
The window uses the system Python with Tk. The build uses curl, ar, tar,
xz, gzip, cpio, sha256sum and the bootstrapped Clang, LLD and QEMU.

```sh
scripts/guest-build.sh
python3 emulator/panel.py --check
python3 emulator/panel.py
```

The first build fetches the four Debian Bookworm armhf packages in
[scripts/guest.lock](../scripts/guest.lock) from deb.debian.org. The SHA-256
values come from the HTTPS Bookworm Packages.xz index. Package maintainer
scripts are never run. Cached packages are checked again on every build.
For offline rebuilds keep the four .deb files in .lab/guest. A digest
failure stops the build. Retain the reviewed package versions when refreshing
a cache. Rebuild after editing the guest scripts or runtime probe.

## Controller

| Input | Effect |
|---|---|
| Left / right | Rotate through the menu or change volume in Multimedia |
| Return | Open a page or activate the selected function |
| Escape | Return to the menu |
| P | Toggle ignition |
| On-screen buttons | Same operations using the mouse |

Start in Multimedia. Turn right twice, press twice to open Telefon and connect the
test phone. Go back, turn left twice and press twice to play. The silent three-minute
test timeline advances while playing. Disconnecting resets the stream.
The Fahrzeuginfo page toggles idle and driving. Switching off resets the phone,
playback and vehicle readings. Closing the window stops QEMU.

## Boundaries and checks

* QEMU uses TCG, Versatile Express A9, two cores and 1024 MiB RAM. The board
  is a lab substitute. No Tegra GPU, BMW bootloader or physical board is emulated.
* The initramfs exposes a serial text protocol over child-process pipes.
  No virtual NIC, host drive or physical devices are passed through. Only
  run these lab fixtures. The setup has no independently validated sandbox.
* Debian's armhf loader is also exposed via a local /lib/ld-linux.so.3 link
  for the lab C probe. This tests a versioned glibc call. The link leaves
  the loader SONAME unchanged. No BMW runtime compatibility is implied.
* The shell services simulate the controller, vehicle, media and Bluetooth
  states in the guest. The Tk window draws the serial state on the host.
  There is no real pairing, audio output, bus traffic or vendor middleware.
* Run scripts/run-tests.sh for the base suite. The separate --check command
  boots the full guest and checks serial responses. Use --smoke instead
  on a graphical desktop to exercise the window through generated clicks.
* With the reviewed update inventory present, run
  `.lab/venv/bin/python tools/guest_libs.py` for a private comparison of
  SONAMEs and version labels. This does not verify individual symbol exports,
  transitive dependencies or binary compatibility.

The ID4-style panel requires system Python with Pillow, Tk, Liberation Sans
Bold and Symbola at the Fedora paths in emulator/id4.py. Use the mouse
wheel or arrows to turn. Einstellungen opens a read-only Software Update
page with the photographed versions. Radio, Kontakte and ConnectedDrive
are offline placeholders. Rebuild the guest when upgrading from three items.

See [ID4 layout and preview commands](id4-layout.md) for the 800×480 working profile.
