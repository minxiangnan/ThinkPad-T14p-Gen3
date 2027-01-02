"""首装联网保护：用仓库固定的驱动包做正向测试，不能只检查文件名。"""
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path

import build_efi as build


class WiredRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kexts = Path(tmp.name)
        self.bundle = self.kexts / 'IntelMausiEthernet.kext'
        build.extract(build.fetch('IntelMausiEthernet'), self.bundle.name, self.bundle)
        self.item = build.kext_entry(self.kexts, self.bundle.name, True, '', '')

    def test_real_driver_and_enabled_entry(self):
        build.verify_ethernet(self.kexts, [self.item])
        for changes in ({'Enabled': False}, {'MinKernel': '26.0.0'}, {'BundlePath': 'IntelMausi.kext'},
                        {'ExecutablePath': ''}, {'Arch': 'i386'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                build.verify_ethernet(self.kexts, [dict(self.item, **changes)])
        with self.assertRaises(ValueError):
            build.verify_ethernet(self.kexts, [self.item, dict(self.item, BundlePath='IntelMausi.kext')])

    def test_wrong_pci_match_or_modified_executable(self):
        path = self.bundle / 'Contents/Info.plist'
        saved = path.read_bytes()
        info = plistlib.loads(saved)
        info['IOKitPersonalities']['IntelMausi']['IOPCIMatch'] = '0x550B8086'
        path.write_bytes(plistlib.dumps(info))
        with self.assertRaises(ValueError):
            build.verify_ethernet(self.kexts, [self.item])
        path.write_bytes(saved)
        (self.bundle / self.item['ExecutablePath']).write_bytes(b'not a driver')
        with self.assertRaises(ValueError):
            build.verify_ethernet(self.kexts, [self.item])

    def test_ioreg_only_accepts_the_wired_controller_child(self):
        tree = '''+-o GLAN@1F,6  <class IOPCIDevice, id 1>
  |   "vendor-id" = <86800000>
  |   "device-id" = <a1570000>
  +-o IntelMausi  <class IntelMausi, id 2>
    +-o en3  <class IOEthernetInterface, id 3>
        "BSD Name" = "en3"
+-o WiFi@14,3  <class IOPCIDevice, id 4>
  +-o en0  <class IOEthernetInterface, id 5>
      "BSD Name" = "en0"
'''
        for text, expected in [(tree, 'en3'), (tree.replace('a157', '0b55'), ''),
                               (tree.replace('IntelMausi', 'Other'), ''), (tree.replace('en3', 'bad'), '')]:
            p = subprocess.run(['bash', 'tools/recovery_network.sh', '--parse-ioreg'],
                               cwd=build.ROOT, input=text, text=True, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.strip(), expected)
