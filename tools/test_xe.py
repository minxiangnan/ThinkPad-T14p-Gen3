"""使用临时目录模拟 Tahoe 数据卷和 USB ESP，无需管理员权限，绝不接触实体盘。"""
import hashlib
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch, Mock
import zipfile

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

    def test_identity_from_registry_never_reads_block_device(self):
        # 真实错误是在 open('/dev/disk3') 被 Tahoe 隐私保护拒绝。这里验证只读 IORegistry
        # 也能绑定磁盘、分区、类型、偏移、容量，并拒绝换成另一块普通数据盘。
        parent = {
            'DeviceIdentifier': 'disk3', 'WholeDisk': True, 'Internal': False,
            'BusProtocol': 'USB', 'Content': 'GUID_partition_scheme',
            'VirtualOrPhysical': 'Physical', 'WritableMedia': True,
            'TotalSize': disk.USB['size'], 'DiskUUID': disk.USB['disk'],
        }
        reported = {
            'DeviceIdentifier': 'disk3s2', 'ParentWholeDisk': 'disk3', 'DiskUUID': disk.USB['esp'],
            'TotalSize': disk.USB['length'], 'Writable': True, 'FilesystemType': 'msdos',
        }
        whole = {'BSD Name': 'disk3', 'Whole': True, 'Size': disk.USB['size']}
        leaf = {
            'BSD Name': 'disk3s2', 'Whole': False, 'Leaf': True, 'Writable': True,
            'UUID': disk.USB['esp'], 'Content': disk.BASIC, 'Partition ID': 2,
            'Base': disk.USB['offset'], 'Size': disk.USB['length'],
        }

        def records(name):
            return whole if name == 'disk3' else leaf

        with patch.object(disk, 'media', side_effect=records), patch('builtins.open', side_effect=AssertionError('禁止读取裸盘')):
            self.assertEqual(disk.registry_identity('disk3s2', reported, parent), disk.USB)
        # diskutil 在部分外部 FAT32 卷上不返回整盘 DiskUUID，但分区 GUID 和 GPT 字段仍完整。
        without_disk_uuid = dict(parent)
        without_disk_uuid.pop('DiskUUID')
        with patch.object(disk, 'media', side_effect=records):
            self.assertEqual(disk.registry_identity('disk3s2', reported, without_disk_uuid), disk.USB)
        wrong_parent = dict(parent, DiskUUID='00000000-0000-0000-0000-000000000000')
        with patch.object(disk, 'media', side_effect=records):
            with self.assertRaises(ValueError):
                disk.registry_identity('disk3s2', reported, wrong_parent)
        for key, value in [('UUID', '00000000-0000-0000-0000-000000000000'), ('Base', 0), ('Writable', False)]:
            changed = dict(leaf, **{key: value})
            with patch.object(disk, 'media', side_effect=lambda name: whole if name == 'disk3' else changed):
                with self.assertRaises(ValueError):
                    disk.registry_identity('disk3s2', reported, parent)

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
