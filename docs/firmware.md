# UPD07041 evidence, 2026-12-24

[BMW release notes](https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/pdf/Readme_UPD07041_en.pdf)
limit applicability to selected vehicles. [BMW binary](https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07041.bin)
was fetched over HTTPS without authentication. 2,775,040 bytes, SHA-256
`6669a51c8b75cb50d42256cf23735f11f8bafbd115a991d7116cf19b95a2a693`.
The digest identifies this sample. Its XML signature was not independently verified.

Run `.lab/venv/bin/python tools/update.py` with that exact file in
firmware/local. Read reports/private/<digest>/inventory.json and inventory.md.
The tool checks the digest before parsing, reads nested archives in memory
and passes ephemeral file descriptors to readelf -A. No guest code runs.

GNU tar contains SWIP_00001E40_130_017_033.xml dated 2018-10-11 and five
SWUP tar members with gzip payloads. All five EntryNav dependencies give
SWFL 00002466 with min=max 110.002.002. This is a prerequisite in the XML,
not an included full flash image or proof of applicability to HWEL 00002747.

22 ELF32 little-endian EM_ARM objects, flags 0x05000002 (EABI5), all v7
Application profile with VFP register arguments. Four PT_INTERP entries
reference /lib/ld-linux.so.3. Preserve that literal path when assessing ABI.
59 distinct DT_NEEDED names. vmostMMP needs libvmost and libcodingdata,
ceconn uses D-Bus and libudev, earlystarter requires libbootwart.so.
systemd service files support a Linux interpretation. Kernel version,
running init, root filesystem and partition layout remain unknown.
The HMI payload contains license data. No original renderer was identified.

[Another SVK](https://github.com/JayJay3071/nbt-android-auto/issues/68#issuecomment-7656380814)
reports HWEL 000019FA, CAFD 00000DED-003.015.007, BTLD 00001ABA,
SWFL family 00002250 and F020-15-07-501. Exclude it as evidence of a match.
[BMW AOS](https://aos.bmwgroup.com/technical-requirements) documents service
tools. No freely licensed full PSdZData mapping, matching BTLD or integration
level was verified. Seek a permitted offline software catalog with exact HWEL
and version relationships. Do not select binaries by CAFD prefix alone.
