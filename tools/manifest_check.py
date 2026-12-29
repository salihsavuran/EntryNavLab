"""Offline screening of sanitized, authorized metadata. No binaries or filesystem paths opened."""
import json
from pathlib import Path
import re
import sys

CANDIDATES = {'0000245B','0000225F','00002465','00002466','0000246D','0000225D'}
HMI = {'HmiMain3D','libAppFramework.A.so','libCoreFramework.A.so','LayerManagerService',
       'libTegra2Renderer.so','libilmClient.so','libwal2d.so','libEGL.so','libGLESv2.so'}


def check(records):
    if not isinstance(records, list):
        raise ValueError('expected list')
    available, needed, packages, files = set(), set(), set(), set()
    for rec in records:
        if set(rec) != {'swfl','version','sha256','files'} or rec['swfl'] not in CANDIDATES:
            raise ValueError('unexpected package or fields')
        if rec['version'] != '100.011.001' or rec['swfl'] in packages:
            raise ValueError('wrong version or duplicate package')
        if not re.fullmatch('[a-f0-9]{64}',rec['sha256']) or not isinstance(rec['files'],list) or not rec['files']:
            raise ValueError('digest or inventory missing')
        packages.add(rec['swfl'])
        for item in rec['files']:
            if set(item) != {'name','soname','needed'} or not isinstance(item['needed'],list):
                raise ValueError('invalid component')
            names = [item['name'], *item['needed']]
            if item['soname'] is not None:
                names.append(item['soname'])
                available.add(item['soname'])
            if not all(re.fullmatch(r'[A-Za-z0-9_+.-]{1,160}',n) for n in names):
                raise ValueError('expected basename')
            files.add(item['name'])
            needed.update(item['needed'])
    return {'unreviewed_candidates':sorted(CANDIDATES-packages),'missing_components':sorted(HMI-files),
            'missing_sonames':sorted(needed-available),'execution_allowed':False}


if __name__ == '__main__':
    with Path(sys.argv[1]).open('rb') as stream:
        raw = stream.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError('manifest too large')
    print(json.dumps(check(json.loads(raw)),indent=2))
