"""模拟提交前和替换目录时的故障，验证上次可用的 EFI 能完整退回。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_efi as b


class EfiBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name)
        self.stage = self.output / '.build'
        # 只用文本标记区分新旧目录，测试不会读取本机的 SMBIOS。
        for folder in ('EFI',):
            for root, version in ((self.output, 'old'), (self.stage, 'new')):
                path = root / folder / 'OC'
                path.mkdir(parents=True)
                (path / 'config.plist').write_text(version)

    def test_publish_and_backup(self):
        b.publish(self.stage, self.output)
        backup, = self.output.glob('previous-*')
        self.assertEqual((backup / 'EFI' / 'OC/config.plist').read_text(), 'old')
        self.assertEqual((self.output / 'EFI' / 'OC/config.plist').read_text(), 'new')

    def test_partial_publish_failure(self):
        # 模拟唯一 EFI 移动失败，正式输出必须回到原版本。
        rename = Path.rename

        def fail_safe(src, dest):
            if src == self.stage / 'EFI':
                raise OSError('模拟磁盘写入失败')
            return rename(src, dest)

        with patch.object(Path, 'rename', fail_safe), self.assertRaises(OSError):
            b.publish(self.stage, self.output)
        self.assertEqual((self.output / 'EFI' / 'OC/config.plist').read_text(), 'old')

    def test_unreadable_identity(self):
        with self.assertRaises(SystemExit):
            b.saved_identity(self.output / 'EFI/OC/config.plist')

    def test_build_failure(self):
        # 从命令行入口验证：下载、解压、校验任何一步退出，都不能提前移走旧 EFI。
        with patch.object(b, 'DIST', self.output), patch.object(b, 'saved_identity', return_value=None), \
                patch.object(b, 'fetch', side_effect=SystemExit('校验失败')), patch('sys.argv', ['build_efi.py', '--smbios']):
            with self.assertRaisesRegex(SystemExit, '校验失败'):
                b.main()
        self.assertEqual((self.output / 'EFI/OC/config.plist').read_text(), 'old')
        self.assertFalse(list(self.output.glob('previous-*')))
