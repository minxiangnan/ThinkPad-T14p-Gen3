import struct, unittest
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
        self.assertEqual([x[2] for x in e if x[0] == 0], list(range(14)))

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
