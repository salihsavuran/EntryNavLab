# Phase 4 · EntryNav resource research

The pinned UPD07041 comparison sample fails the photographed SWFL prerequisite.
Its SWUP 00002452 contains bin/earlystarter. tools/update.py records literal
references to /optmmc/hmi/bin/HmiMain3D, HMI.service, HMIShadersCache.service,
libAppFramework.A.so, libCoreFramework.A.so and libDevIL.so under hmi_evidence.
These identify search terms only. No HmiMain3D file is present. The CE connection
logo.bmp is empty. The HMI license package supplies no artwork.

The [16 observed SWFL IDs](hardware.md#diagnostic-baseline-for-local-catalog-comparison)
are indexed in emulator/resources.py. None has a verified HMI role. SWFL
00002466 is a prerequisite reference. SWUP identifiers do not map one-to-one
to SWFLs. [BMW AOS](https://aos.bmwgroup.com/technical-requirements) describes
service tools but does not establish access to a matching historic export.
[NBTFoundry](https://github.com/NBTFoundry/simulator) targets other units.
Neither source identifies the target resource package.

## Offline import

Only use reviewed, authorized, unpacked files. For unfamiliar material follow
SECURITY.md first. Never execute a payload. Preserve the source package
identity in a directory such as firmware/local/resources/SWFL_00002466_100_011_001/.
This example illustrates naming only. A matching folder label does not
authenticate its contents. Keep files from different units separate.

Run python3 emulator/resources.py with system Pillow. Inspect the ignored
reports/private/resources/catalog.json for paths, version comparisons and
SHA-256 values. The importer skips links and recognizes single-frame PNG,
BMP and JPEG up to 16 MiB, 4096 pixels per side and four megapixels.
Other files are catalogued only. No archive or proprietary texture support.

Run python3 emulator/preview.py --slot 5 --icon HASH or use --background HASH
for a reviewed 800×480 asset. Replace HASH with the image digest. The private
preview is reports/private/resources/preview.png. Check with
python3 emulator/check_resources.py. Synthetic tests prove the import and
preview pipeline only. Original resource rendering awaits a matching source.

## File lists without firmware

The five FIS databases in UPD07041 list /bin/earlystarter and only one
path containing /hmi/, namely /opt/hmi/data/ro/license.txt. This differs
from the /optmmc/hmi application path referenced in the executable.
The FIS records are scoped to this update and cannot describe the entire
installed system.

Place an authorized UTF-8 files.txt under each known SWFL directory, with
one absolute POSIX path per line. Run python3 emulator/manifest.py.
The private manifest.json keeps matching and mismatched versions separate.
The scanner never opens listed paths. A listed application is a candidate
pending provenance review. A license or service name alone is insufficient.
No matching path list was found in the local sources or public search.

## Graphics notices and remaining evidence gap

The pinned license payload lists DevIL, FontConfig, FreeType, HarfBuzz,
liberation-fonts, libjpeg, libpng, LibTIFF and OpenGL ES. The inventory
records exact list matches in graphics_notices. These notices cover software
across products. They do not prove which font or texture format the installed
menu uses. The current preview uses Fedora Liberation Sans Bold.

[BimmerGestalt RHMI resources](https://bimmergestalt.github.io/BMWConnectedAnalysis/rhmi-resources/)
describe app-specific XML and icon databases. They provide no ownership map
for the native main menu. Resolving the outstanding mapping requires an
independent package manifest linking the exact SWFL version to the application.
Original rendering additionally requires reviewed, authorized assets.

[Emulator source comparison](firmware-sources.md) distinguishes programming packages, filesystem copies and prepared images.
