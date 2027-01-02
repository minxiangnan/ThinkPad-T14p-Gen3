"""Windows + WSL 路径回归：只使用临时目录、模拟硬件或既有只读快照。"""
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_verify import madt_table

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools/acpi'))
import analyze_g0
import verify
import preflight


class TopologyTest(unittest.TestCase):
    def test_count_enabled_flags_only(self):
        records = bytes([0, 8, 0, 1, 1, 0, 0, 0]) + bytes([0, 8, 1, 255, 0, 0, 0, 0])
        for ident, flags in [(64, 1), (66, 2), (68, 0)]:
            records += struct.pack('<BBHIII', 9, 16, 0, ident, flags, ident)
        result = analyze_g0.apic_entries(madt_table(records))
        self.assertEqual(result['enabled_cpus'], 2)
        self.assertEqual(result['enabled_ids'], [1, 64])
        self.assertEqual(result['counts'], {'0': 2, '9': 3})

    def test_reject_truncated_madt(self):
        with self.assertRaises(ValueError):
            analyze_g0.apic_entries(madt_table(bytes([9, 16, 0])))

    def test_offline_mode_rejects_overrides_before_compiling(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'absent'
            for option in [['--force'], ['--bsp-apic-id', '0'], ['--pu2c', '10'], ['--touchpad-i2c', '0']]:
                p = subprocess.run([sys.executable, '-I', '-B', ROOT / 'windows/build_offline.py', *option],
                                   capture_output=True)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn(b'unrecognized arguments', p.stderr)
                self.assertFalse(dest.exists())


class OfflineIntegrationTest(unittest.TestCase):
    def setUp(self):
        src = ROOT / 't14p-dump/windows-21ru'
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dump = self.root / 'state/g0'
        # 仅使用仓库已有的九张同机原表，不能拿 WSL 虚拟拓扑或其他机器的固件补齐。
        (self.dump / 'acpi').mkdir(parents=True)
        for sig in ('DSDT', 'APIC', 'MCFG', 'ECDT', 'DMAR', 'FACP', 'LPIT', 'HPET', 'NHLT'):
            shutil.copyfile(ROOT / 't14p-dump/acpi' / (sig.lower() + '.dat'), self.dump / 'acpi' / (sig + '.aml'))
        for name in ('windows-host.json', 'windows-evidence.json'):
            shutil.copyfile(src / name, self.dump / name)
        shutil.copytree(src / 'edid', self.dump / 'edid')
        shutil.copytree(ROOT / 'config', self.root / 'config')

    def invoke(self, name, *args, expected=0):
        p = subprocess.run([sys.executable, '-I', '-B', ROOT / name, '--root', self.root, *args], capture_output=True)
        self.assertEqual(p.returncode, expected, (p.stdout[-500:], p.stderr[-500:]))
        return p

    def test_real_snapshot_and_candidate_only_after_promotion(self):
        self.invoke('hackctl.py', 'init')
        self.invoke('hackctl.py', 'attempt', 'new', '--gate', 'G0', '--hypothesis', 'physical', '--change', 'offline')
        self.invoke('hackctl.py', 'verify', '--gate', 'G0', '--apply')
        with self.assertRaises(ValueError):
            preflight.checked_table(self.root)
        self.invoke('hackctl.py', 'promote')
        self.assertEqual(preflight.checked_table(self.root), verify.host_table(self.dump)[1])
        backup = self.root / 'state/lkg/G0/A-0001/files/state/g0/acpi/APIC.aml'
        backup.write_bytes(b'bad')
        with self.assertRaises(ValueError):
            preflight.checked_table(self.root)

    def test_only_original_safe_efi_and_identical_staging(self):
        if not (ROOT / 'state/smbios.json').is_file() or not (ROOT / 'dist/EFI').is_dir():
            self.skipTest('需本机私人安全版和原项目依赖缓存')
        with self.assertRaises(ValueError):
            preflight.check(ROOT, ROOT / 'dist/EFI-missing')
        efi = ROOT / 'dist/EFI'
        staged = self.root / 'staged'
        shutil.copytree(efi, staged)
        with preflight.build_efi.build_lock():
            try:
                preflight.check(ROOT, efi, staged)
            except ValueError as exc:
                self.assertIn('dist/EFI', str(exc))
            (staged / 'OC/ACPI/SSDT-USBX-T14P.aml').write_bytes(b'bad')
            with self.assertRaises(ValueError):
                preflight.check(ROOT, efi, staged)

    def test_guest_cpu_wrong_hub_or_i2c_rejected_even_with_new_hashes(self):
        p = self.dump / 'windows-host.json'
        original = p.read_bytes()
        for kind in ('virtual', 'usb', 'touchpad'):
            host = json.loads(original)
            if kind == 'virtual':
                for row in host['cpuid']:
                    row[1] = row[0]
            elif kind == 'usb':
                next(d for d in host['devices'] if 'protocols' in d)['protocols'] = []
            else:
                next(d for d in host['devices'] if d['id'] == 'ELAN0676')['paths'] = []
            p.write_text(json.dumps(host), encoding='utf-8')
            (self.dump / 'windows-evidence.json').write_text(json.dumps(verify.windows_evidence(self.dump)))
            self.assertIn('g0.meta', verify.run_gate(root=self.root)['blocking_failures'], kind)

    def test_rewritten_madt_wrong_order_rejected(self):
        path = self.dump / 'acpi/APIC.aml'
        b = bytearray(path.read_bytes())
        b[48], b[64] = b[64], b[48]
        path.write_bytes(b)
        (self.dump / 'windows-evidence.json').write_text(json.dumps(verify.windows_evidence(self.dump)))
        self.assertIn('g0.meta', verify.run_gate(root=self.root)['blocking_failures'])
