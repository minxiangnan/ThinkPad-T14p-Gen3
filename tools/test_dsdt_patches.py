"""用仓库里的真实 DSDT 检查补丁：命中次数、表长度、校验和，以及 BIOS 变化时会报错。"""
import unittest
from pathlib import Path

import dsdt_patches

DSDT = (Path(__file__).resolve().parent.parent / 't14p-dump/acpi/dsdt.dat').read_bytes()


class DsdtPatches(unittest.TestCase):
    def test_real_dsdt(self):
        out = dsdt_patches.apply(DSDT)
        self.assertEqual(len(out), len(DSDT))
        self.assertEqual(sum(out) & 0xFF, 0)
        for _, find, _, _ in dsdt_patches.PATCHES:
            self.assertNotIn(find, out)

    def test_sleep_rename(self):
        # 只改方法定义，29 处以上的调用保持原名，由 SSDT-SLEEP-T14P 的 GPRW 接管。
        out = dsdt_patches.apply(DSDT, sleep=True)
        self.assertEqual(out.count(b'T4RW'), 1)
        self.assertEqual(out.count(b'GPRW'), DSDT.count(b'GPRW') - 1)
        enabled = {p['Comment']: p['Enabled'] for p in dsdt_patches.opencore()}
        self.assertFalse(enabled.pop(dsdt_patches.SLEEP_PATCH[0]))
        self.assertTrue(all(enabled.values()))

    def test_changed_firmware_is_rejected(self):
        # 模拟 BIOS 升级后条件块长度变化：必须报错，不能静默跳过。
        changed = bytearray(DSDT.replace(bytes.fromhex('a086e601'), bytes.fromhex('a086e701')))
        changed[9] = (changed[9] - sum(changed)) & 0xFF
        with self.assertRaisesRegex(ValueError, '应命中'):
            dsdt_patches.apply(changed)

    def test_damaged_dump_is_rejected(self):
        # 即使全部补丁特征还在，也不能接收损坏的原表。
        for data in (DSDT[:-1], DSDT[:10] + bytes([DSDT[10] ^ 1]) + DSDT[11:]):
            with self.assertRaisesRegex(ValueError, '校验和'):
                dsdt_patches.apply(data)


if __name__ == '__main__':
    unittest.main()
