import hashlib
import json
from pathlib import Path
import subprocess
import unittest
import xml.etree.ElementTree as ET

from tools.manifest_check import check
from tools.research_overview import render
from tools.static_tables import inspect_tables
from tools.verify_corpus import audit, matches


class Validation(unittest.TestCase):
    def test_numeric_groups(self):
        item = '<dependedSWE><processClass>SWFL</processClass><id>00002466</id>'
        for tag, sub in [('minVersion',9),('maxVersion',11)]:
            item += f'<{tag}><mainVersion>100</mainVersion><subVersion>{sub}</subVersion><patchVersion>1</patchVersion></{tag}>'
        item += '</dependedSWE>'
        bad = item.replace('2466','2465')
        def root(groups):
            return ET.fromstring('<x><compatibilitytable>'+groups+'</compatibilitytable></x>')
        good = '<depends><Or>'+bad+item+'</Or></depends>'
        self.assertTrue(matches(root(good)))
        self.assertFalse(matches(root(good),(100,11,2)))
        self.assertFalse(matches(root(good+'<depends>'+bad+'</depends>')))
        self.assertFalse(matches(root('')))

    def test_synthetic_glib(self):
        self.assertEqual(inspect_tables(b'Test\0Read\0S\0port\0I\0u\0flag\0O\0F\0N\0b\0\0',
                                        {'interface':'Test'}),{'Read':[[['port','u']],[['flag','b']]]})

    def test_guest(self):
        result = subprocess.check_output(['sh','-c','. emulator/guest/ceconn.sh; for x; do ceconn "$x"; done',
             'test','usb:KDZ:MSD','usb:SIA:PTP','usb:KDZ:MTP','usb:KDZ:write','usb:SIA:detach',
             'usb:Info_GetConnectedDevices','usb:SIA:Info_GetDeviceInfo','usb:KDZ:Info_GetDeviceInfo',
             'usb:KDZ:Diag_USBHubTestStatus','usb:other:MSD'],text=True).splitlines()
        self.assertEqual(result[2:4],['LAB ERROR occupied','LAB ERROR unsupported'])
        self.assertEqual(result[5:8],['LAB KDZ=MSD SIA=empty','LAB ERROR absent','LAB KDZ class=MSD mount=/media/mass-storage-KDZ,ro'])
        self.assertIn('test=unavailable',result[8])
        self.assertEqual(result[9],'LAB ERROR unsupported')

    def test_inventory(self):
        record = dict(swfl='0000245B',version='100.011.001',sha256='a'*64,
                      files=[dict(name='Demo',soname=None,needed=['libDemo.so'])])
        self.assertEqual(check([record])['missing_sonames'],['libDemo.so'])
        self.assertFalse(check([])['execution_allowed'])
        for items in [[record,record],[dict(record,version='130.026.001')],[dict(record,files=[])]]:
            with self.assertRaises(ValueError):
                check(items)

    def test_overview(self):
        self.assertEqual(render(), Path('dashboard/index.md').read_text())
        self.assertIn('00002465-100.011.001',render('00002747'))
        self.assertNotIn('### CONFIRMED',render(evidence='REPORTED'))

    def test_matrix(self):
        d = json.loads(Path('reports/research-validation.json').read_text())
        self.assertEqual([x['id'] for x in d['findings']],[f'FW-{i:03}' for i in range(1,28)])
        for p,h in d['local_sha256'].items():
            self.assertEqual(hashlib.sha256(Path(p).read_bytes()).hexdigest(),h,p)
        self.assertTrue(all(x['status'] in d['allowed_status'] for x in d['findings']))

    @unittest.skipUnless(len(list(Path('firmware/local').glob('UPD*.bin'))) == 4, 'pinned corpus absent')
    def test_corpus(self):
        a = audit()
        d = json.loads(Path('reports/research-validation.json').read_text())
        self.assertEqual(a['summary'], d['summary'])
        self.assertEqual(a['packages'], d['packages'])
        rows = [(k,p,h) for k,p,h in a['rows'] if a['packages'][k]['target']]
        self.assertEqual((len(rows),sum(h in a['objects'] for _,_,h in rows)),(45,29))
        self.assertEqual({p:dict(package=k,sha256=h) for k,p,h in rows},d['target_files'])
        self.assertEqual({k[:8] for k,p,h in rows},{'UPD07032'})
        self.assertEqual({k[:8] for k,p,h in a['rows'] if p=='ceconn/bin/ceconn'},{'UPD07032','UPD07041','UPD07044'})
        self.assertEqual(sum(o['abi']==['3.1.10'] for o in a['objects'].values()),26)
        self.assertEqual(sum(o['cpu']==['Cortex-A9'] for o in a['objects'].values()),66)
        self.assertTrue(all(o['fp']==['VFPv3-D16'] and o['arch']==['v7'] and o['args']==['VFP registers'] for o in a['objects'].values()))
        self.assertEqual(a['probes']['calls']['0x873dcc'],'0x844124')
        services = json.loads(Path('knowledge/interface-specifications.json').read_text())['services']
        for path,svc in zip(['ceconn/bin/ceconn','ceconn/lib/ceconn/add-ons/libglueaddoninterface.so.0.0.0'],services):
            expected = {m['name']:[[[x['name'],x['type']] for x in m[z]] for z in ('in','out')] for m in svc['methods']}
            self.assertEqual(a['probes'][path],expected)
