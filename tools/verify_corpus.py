"""Independent, offline audit. Run from repository root with GNU readelf."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import xml.etree.ElementTree as ET


def digest(b):
    return hashlib.sha256(b).hexdigest()


def files(data):
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for entry in archive:
            if entry.isfile():
                yield entry.name, archive.extractfile(entry).read()


def matches(sw, target=(100, 11, 1)):
    groups = sw.findall('./compatibilitytable/depends')

    def accept(item):
        def version(tag):
            return tuple(int(item.findtext(tag+'/'+k+'Version')) for k in ('main','sub','patch'))
        return (item.findtext('processClass') == 'SWFL' and item.findtext('id') == '00002466'
                and version('minVersion') <= target <= version('maxVersion'))
    return bool(groups) and all(any(accept(i) for i in g.iter('dependedSWE')) for g in groups)


def inspect(blob):
    with os.fdopen(os.memfd_create('audit'), 'wb') as f:
        f.write(blob)
        f.flush()
        fd = f.fileno()
        info = subprocess.check_output(['readelf','-WAhldn',f'/proc/self/fd/{fd}'],
                                       pass_fds=(fd,), env={'LC_ALL':'C'}, text=True, errors='replace')
    return {k: re.findall(pattern, info) for k, pattern in {
        'needed':r'\(NEEDED\).*?\[(.*?)\]', 'soname':r'\(SONAME\).*?\[(.*?)\]',
        'abi':r'OS: Linux, ABI: ([\d.]+)', 'cpu':r'Tag_CPU_name: "(.*?)"',
        'arch':r'Tag_CPU_arch: (\S+)', 'fp':r'Tag_FP_arch: (\S+)',
        'args':r'Tag_ABI_VFP_args: (.*)', 'interp':r'interpreter: (.*?)\]'}.items()}


def audit():
    from tools.static_tables import branches, inspect_tables
    probes = {}
    root = Path('firmware/local')
    pins = json.loads(Path('knowledge/firmware-matrix.json').read_text())['updates']
    services = json.loads(Path('knowledge/interface-specifications.json').read_text())['services']
    tokens = ('3.1.10-WR3.0.2ax_standard /aufs/kisu /optmmc HmiMain3D libTegra2Renderer.so '
              'tegra-ehci.0/usb1 tegra-ehci.2/usb2 MOUNT_READONLY=YES KDZ_PORT_ID=1 SIA_PORT_ID=2 '
              'IsUSBToSerialDevice MountPartition device_history_switched iAP Android '
              'Startusbrecovery iAP2 CarPlay iPod DRM AOA fENT_MC_AUTO_BACKUPRESTORE fPIM_NOTES_USB_EXPORT '
              'enable_dlt_logging SaveFileHistory UpdateFileHistory requestExport BEGIN:VCARD END:VCARD contact_card_phone vCard CPAgPIAProfileExport CPAgNaviMyPOIDownload '
              'CPAgNaviTripExportHMI CPUSBExportJob _TOL_Export_ USBWorker TOLExport.bin '
              'libAppFramework.A.so libCoreFramework.A.so HMI.service HMIShadersCache.service libDevIL.so').split()
    tokens += [m['name'] for s in services for m in s['methods']]
    objects, packages, rows, hits = {}, {}, [], {}
    for pin in pins:
        name = pin['artifact_id']
        data = (root/(name+'.bin')).read_bytes()
        pdf = pin['readme']
        if digest(data) != pin['sha256'] or digest((root/pdf['file']).read_bytes()) != pdf['sha256']:
            raise ValueError(name)
        outer = list(files(data))
        xml, = [b for p,b in outer if p.endswith('.xml')]
        tree = ET.fromstring(xml)
        for node in tree.iter():
            node.tag = node.tag.split('}')[-1]
        declared = {s.attrib['HashValue']:s for s in tree.iter('SWUP')}
        for pkg, raw in outer:
            if pkg.endswith('.xml'):
                continue
            sw = declared.pop(base64.b64encode(hashlib.sha256(raw).digest()).decode())
            if pkg != 'SWUP_'+'_'.join(sw.findtext(k) for k in ('id','mainVersion','subVersion','patchVersion'))+'.bin':
                raise ValueError(pkg)
            key = name+'/'+pkg
            packages[key] = dict(sha256=digest(raw), target=matches(sw))
            for sub, buf in files(raw):
                if not sub.endswith('.tar.gz'):
                    continue
                for path, blob in files(buf):
                    h = digest(blob)
                    rows.append([key,path,h])
                    if blob.startswith(b'\x7fELF') and h not in objects:
                        objects[h] = inspect(blob)
                    if packages[key]['target']:
                        if path == 'conn/Connectivity/Connectivity':
                            probes['calls'] = branches(blob)
                        if path.endswith(('/ceconn','/libglueaddoninterface.so.0.0.0')):
                            probes[path] = inspect_tables(blob, services[0 if path.endswith('/ceconn') else 1])
                    if h not in hits:
                        hits[h] = [t for t in tokens if t.encode() in blob]
        if declared:
            raise ValueError('missing SWUP')
    def values(k):
        return {v for o in objects.values() for v in o[k]}
    missing = sorted(values('needed') - values('soname'))
    summary = dict(packages=len(packages), distinct_packages=len({p['sha256'] for p in packages.values()}),
                   files=len(rows), distinct_files=len({r[2] for r in rows}),
                   elf=sum(h in objects for _,_,h in rows), unique_elf=len(objects),
                   needed=len(values('needed')), missing=len(missing))
    return dict(probes=probes, summary=summary, packages=packages, rows=rows, objects=objects, hits=hits, missing=missing)


if __name__ == '__main__':
    print(json.dumps(audit(), indent=2))
