import struct, unittest
from pathlib import Path
import madt


def firmware(ids, type0=()):
    body = struct.pack('<II', 0xFEE00000, 1)
    body += b''.join(madt.lapic(n, i) for n, i in enumerate(type0))
    body += b''.join(struct.pack('<BBHIII', 9, 16, 0, i, 1, n) for n, i in enumerate(ids))
    body += struct.pack('<BBBBII', 1, 12, 2, 0, 0xFEC00000, 0)
    return madt.build_table(body)


class Madt(unittest.TestCase):
    def test_fallback_is_valid(self):
        e = madt.parse(madt.fallback())
        self.assertEqual([x[3] for x in e if x[0] == 0], madt.FALLBACK_225H)
        self.assertEqual([x[2] for x in e if x[0] == 0], madt.FALLBACK_UIDS)

    def test_t14p_processor_identity(self):
        # BIOS 1.26 的第 3、4 个 P 核是 PR10、PR11，重新从零编号会错误关联到 PR02、PR03。
        raw = (Path(__file__).resolve().parents[1] / 't14p-dump/acpi/apic.dat').read_bytes()
        pairs = {struct.unpack_from('<I', e, 4)[0]: struct.unpack_from('<I', e, 12)[0]
                 for e in madt.parse(raw) if e[0] == 9 and e[8] & 1}
        self.assertEqual(len(pairs), 14)
        table, _ = madt.convert(raw)
        self.assertEqual({e[3]: e[2] for e in madt.parse(table) if e[0] == 0}, pairs)
        self.assertEqual(table, madt.fallback())

    def test_unrepresentable_uid(self):
        # 无法装入一字节或无法唯一对应处理器的 UID 必须在构建时发现。
        for uid in (0, 0xFF, 0x100):
            body = bytearray(firmware([0, 8])[36:])
            struct.pack_into('<I', body, 8 + 16 + 12, uid)
            with self.assertRaises(ValueError):
                madt.convert(madt.build_table(body))

    def test_x2apic_converted_p_cores_first(self):
        out, _ = madt.convert(firmware(sorted(madt.FALLBACK_225H)))
        e = madt.parse(out)
        self.assertEqual([x[3] for x in e if x[0] == 0], madt.FALLBACK_225H)
        self.assertFalse([x for x in e if x[0] == 9])
        self.assertEqual(len([x for x in e if x[0] == 1]), 1)

    def test_legacy_table_untouched(self):
        self.assertIsNone(madt.convert(firmware([], [0, 2]))[0])

    def test_bad_input(self):
        bad = bytearray(madt.fallback()); bad[50] ^= 1
        with self.assertRaises(ValueError): madt.convert(bytes(bad))
        with self.assertRaises(ValueError): madt.convert(firmware([0, 0x1FF]))


if __name__ == '__main__':
    unittest.main()
