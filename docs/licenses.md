# License review

No third-party implementation has been integrated from the six candidates.
At the recorded revisions IDEmu and IDEmuEx use PolyForm Noncommercial 1.0.0.
BMW-NBT-Emulator uses PolyForm Strict 1.0.0. Exclude these from permissive
redistribution. NBTFoundry uses MPL 2.0 with file-level obligations.
Review individual files and third-party notices before any port.
nbt-aacp has PolyForm Noncommercial and GPL material. nbt-android-auto
LICENSE.md maps PolyForm Noncommercial and GPL-3.0-only with additional
permissions via NOTICE.md. No blanket permission to relicense either tree.

QEMU, binutils and LLVM are external executables. pyelftools is installed
separately. Review distribution notices before shipping any toolchain.
BMW data remains local. Original EntryNavLab code is licensed under the [MIT License](../LICENSE).
This grant excludes third-party material, BMW firmware, extracted assets and
external tools. Preserve upstream notices and check each dependency separately.

## External surface adapter

alpgucuk/entrynav1-surface-adapter at 4e4f669ea2ff0c448b983d4540f7051546396278
declares GPL-3.0-only in LICENSE-COMPLIANCE.md. Local experiment only. We use
its header from a separate checkout at build time. No upstream source or
binaries are vendored. Review GPL obligations for the dynamically loaded
combination before any distribution. The plugin boundary alone does not
establish license compatibility.

Adapter 1b9b997 retains the same licensing boundary. MINI-EntryNav1-CarPlay bf2d173 declares GPL-3.0-only. Static review only, no code imported.
