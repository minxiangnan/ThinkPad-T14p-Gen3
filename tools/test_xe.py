"""使用临时目录模拟 Tahoe 数据卷和 USB ESP，无需管理员权限，绝不接触实体盘。"""
import hashlib
import io
from pathlib import Path
import plistlib
import struct
import tempfile
import unittest
from unittest.mock import patch, Mock
import uuid
import zipfile
import zlib

import graphics_macos as g
import xe_disk as disk
import xe_config as config

ROOT = Path(__file__).resolve().parents[1]
ZIP = ROOT / 'deploy/21RU/T14p-21RU-Tahoe-EFI.zip'


class Graphics(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.efi = self.root / 'esp/EFI'
        self.efi.mkdir(parents=True)
        self.state = self.root / 'state'
        self.state.mkdir()
        self.gpu = self.root / 'GPU'
        self.job = self.root / 'watch.plist'
        self.res = self.root / 'res'
        self.res.mkdir()
        for key, value in dict(STATE=self.state, DATA=self.root, RES=self.res, GPU=self.gpu, JOB=self.job).items():
            ctx = patch.object(g, key, value)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_config(self):
        safe = plistlib.loads((ROOT / 'deploy/21RU/config.plist').read_bytes())
        self.assertEqual(safe['Misc']['Debug']['Target'], 0)
        self.assertFalse(safe['Misc']['Debug']['SysReport'])
        self.assertFalse(safe['Misc']['Debug']['AppleDebug'])
        self.assertTrue(safe['Misc']['Debug']['ApplePanic'])
        self.assertNotIn('-v', safe['NVRAM']['Add'][config.APPLE]['boot-args'].split())
        trial = config.accelerated(safe)
        for c, active in [(safe, False), (trial, True)]:
            nv = c['NVRAM']['Add'][config.APPLE]
            self.assertEqual('amfi_' in nv['boot-args'], active)
            self.assertEqual(nv['csr-active-config'] != bytes(4), active)
            self.assertEqual(' -xedisp=1' in nv['boot-args'], active)
            self.assertEqual([k['Enabled'] for k in c['Kernel']['Add'] if k['BundlePath'] == config.FB], [not active])
            self.assertEqual([k['Enabled'] for k in c['Kernel']['Add'] if k['BundlePath'].startswith('XeGfx')], [active]*5)
        with self.assertRaises(ValueError):
            config.accelerated(trial)
        safe['Kernel']['Add'][-1]['MaxKernel'] = ''
        with self.assertRaises(ValueError):
            config.accelerated(safe)

    def test_reject_bad_paths_and_stalled_frames(self):
        for name in ('../bad', '/etc/test', 'xemtl/../a', 'xemtl//a', ''):
            with self.assertRaises(ValueError):
                g.relative(name)
        previous = ('', 0, 0)
        for pid, flips, consecutive in [('5', 1, 1), ('5', 2, 2), ('5', 2, 1), ('6', 3, 1), ('6', 4, 2), ('6', 7, 3)]:
            previous = g.progress(previous, pid, flips, True)
            self.assertEqual(previous[-1], consecutive)
        self.assertEqual(g.progress(previous, '6', 9, False)[-1], 0)

    def test_partition(self):
        # 用最小模拟 GPT 检查分区号、CRC、FAT 序列号和 UUID，覆盖相同盘符换盘。
        disk_id, esp_id = uuid.uuid4(), uuid.uuid4()
        raw = bytearray(128*512)
        raw[1024:1040] = uuid.UUID(disk.ESP).bytes_le
        raw[1040:1056] = esp_id.bytes_le
        struct.pack_into('<QQ', raw, 1056, 40, 79)
        raw[512:520] = b'EFI PART'
        struct.pack_into('<I', raw, 524, 92)
        raw[568:584] = disk_id.bytes_le
        struct.pack_into('<QIII', raw, 584, 2, 4, 128, zlib.crc32(raw[1024:1536]))
        struct.pack_into('<I', raw, 528, zlib.crc32(raw[512:604]))
        fat = 40 * 512
        struct.pack_into('<H', raw, fat+11, 512)
        raw[fat+67:fat+71] = b'1234'
        raw[fat+82:fat+90] = b'FAT32   '
        raw[fat+510:fat+512] = bytes.fromhex('55aa')
        def check(uid):
            return disk.partition(io.BytesIO(raw), 512, 1, dict(DiskUUID=str(uid), TotalSize=40*512), len(raw))
        self.assertEqual(check(esp_id)['disk'], str(disk_id).upper())
        with self.assertRaises(ValueError):
            check(uuid.uuid4())
        raw[1070] ^= 1
        with self.assertRaises(ValueError):
            check(esp_id)

    def test_publish_rechecks_target(self):
        path = self.efi / disk.CONFIG
        path.parent.mkdir()
        path.write_bytes(b'old')
        safe = disk.tree(self.efi)
        after = g.active_manifest(safe, hashlib.sha256(b'new').hexdigest())
        confirm = Mock(side_effect=[None, ValueError('模拟拔盘'), ValueError('保持拒绝')])
        with self.assertRaises(ValueError):
            disk.publish(self.efi, safe, after, b'new', confirm)
        self.assertEqual(path.read_bytes(), b'old')

    def test_watch_timeout_collects_before_restore(self):
        with patch.object(g.time, 'monotonic', side_effect=[0, 181]), patch.object(g, 'run') as run:
            self.assertTrue(g.watch(self.root, {'phase': 'armed'}))
            self.assertEqual(run.call_args.args[1].name, 'collect_macos.sh')
            self.assertFalse(g.watch(self.root, {'phase': 'flipping'}))

    def test_real_package_transaction(self):
        # 实际 ZIP、完整解压和文件发布；仅替换 macOS 独有命令，无法据此断言真机能加载。
        with zipfile.ZipFile(ZIP) as z:
            for n in z.namelist():
                if n.endswith('/'):
                    continue
                if n.startswith('EFI/'):
                    target = self.efi.parent / n
                elif n.startswith('T14p.app/Contents/Resources/'):
                    target = self.res / n.split('Resources/', 1)[1]
                else:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(n))
        m = g.validate(self.res)
        self.assertEqual(m['efi'], disk.tree(self.efi))
        self.assertEqual(m['metal_files'], 1228)
        self.assertEqual((self.res / g.SCRIPT).read_bytes(), Path(g.__file__).read_bytes().replace(bytes([13, 10]), bytes([10])))
        with patch.object(g, 'run', return_value=''), patch.object(g.shutil, 'disk_usage', return_value=Mock(free=10**10)):
            g.install(m, self.efi, {'esp': 'usb'}, lambda: None)
            work, receipt = g.current()
            self.assertEqual(receipt['phase'], 'armed')
            self.assertEqual(disk.tree(self.efi), g.active_manifest(m['efi'], m['active']))
            self.assertTrue((self.gpu / 'xemtl/air-opt').is_file())
            self.assertTrue(self.job.is_file())
            with self.assertRaises(ValueError):
                g.install(m, self.efi, {'esp': 'usb'}, lambda: None)
            g.rollback(work, receipt, self.efi, lambda: None)
            self.assertFalse(self.job.exists())
            self.assertEqual(list(self.gpu.iterdir()), [])
            self.assertEqual(disk.tree(self.efi), m['efi'])
            self.assertFalse((self.state / 'current.json').exists())
            self.assertTrue((work / 'before/EFI/BOOT/BOOTx64.efi').is_file())
            (self.res / g.METAL).write_bytes(b'bad')
            with self.assertRaises(ValueError):
                g.validate(self.res)

    def test_interrupted_install_never_moves_foreign_file(self):
        work = self.state / 'trial-interrupted'
        work.mkdir()
        (self.efi / 'marker').write_bytes(b'original')
        safe = disk.tree(self.efi)
        disk.snapshot(self.efi, work / 'before', {}, safe, lambda: None)
        self.job.write_bytes(b'foreign')
        self.gpu.mkdir()
        target = self.gpu / 'xemtl'
        target.mkdir()
        receipt = dict(identity={}, safe=safe, active='unused', owned={'xemtl': target.stat().st_ino, self.job.name: -1})
        g.save(self.state / 'current.json', receipt)
        with self.assertRaises(ValueError):
            g.rollback(work, receipt, self.efi, lambda: None)
        self.assertTrue(target.exists())
        self.assertEqual(self.job.read_bytes(), b'foreign')
        self.job.unlink()
        g.rollback(work, receipt, self.efi, lambda: None)
        self.assertFalse(target.exists())
