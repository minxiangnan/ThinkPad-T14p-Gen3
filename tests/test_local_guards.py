"""跨平台脚本安全回归；只使用临时目录，不挂载或写入真实磁盘。"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'windows'))
import efi


class LocalGuards(unittest.TestCase):
    def make_efi(self, root):
        for rel, data in {
            'BOOT/BOOTx64.efi': b'MZ boot',
            'BOOT/.contentVisibility': b'Disabled',
            'OC/OpenCore.efi': b'MZ oc',
            'OC/config.plist': b'plist',
        }.items():
            p = root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)

    def test_directory_backend_rejects_disk_zero_and_non_usb(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); self.make_efi(root)
            with self.assertRaisesRegex(ValueError, 'Disk 0'):
                efi.DirectoryBackend(root, disk='0').discover('0')
            with self.assertRaisesRegex(ValueError, '非 USB'):
                efi.DirectoryBackend(root, disk='1', bus='NVMe').discover('1')

    def test_backup_dry_run_does_not_create_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); self.make_efi(root)
            target = efi.DirectoryBackend(root).discover('test')
            destination = root / 'backups'
            result = efi.backup(target, destination, execute=False)
            self.assertFalse(destination.exists())
            self.assertIn(target.fingerprint, str(result))

    def test_manifest_rejects_path_traversal_and_corruption(self):
        with self.assertRaises(ValueError):
            efi.validate_relative('../EFI/BOOTx64.efi')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); self.make_efi(root)
            manifest = efi.safe_tree(root)
            manifest[0]['sha256'] = '0' * 64
            self.assertFalse(efi.compare_manifests(manifest, efi.safe_tree(root)))

    def test_cli_inspect_directory_backend_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); self.make_efi(root)
            p = subprocess.run([sys.executable, str(ROOT/'windows/efi.py'), 'inspect', '--disk', 'test', '--directory-backend', str(root)], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn('fingerprint', p.stdout)

    def test_active_tree_has_no_power_shell_entries(self):
        blocked = ('.ps1', '.psm1', 'powershell.exe', 'pwsh')
        for path in list(ROOT.glob('*.ps1')) + list((ROOT/'windows').glob('*.ps1')) + list((ROOT/'tools').glob('*.ps1')):
            self.fail(f'活动目录仍有 PowerShell 文件：{path}')
        for path in [ROOT/'tools', ROOT/'windows']:
            for source in path.rglob('*.py'):
                text = source.read_text(encoding='utf-8')
                self.assertFalse(any(token in text.lower() for token in blocked), source)


if __name__ == '__main__':
    unittest.main()
