"""用模拟的 IORegistry 数据检查 USB 端口表的生成。"""
import unittest

import usbmap_macos as u


def port(n, cls, name='', device=None):
    kids = [{'IOObjectClass': 'IOUSBHostDevice', 'USB Product Name': device}] if device else []
    return {'IOObjectClass': cls, 'IORegistryEntryName': name or cls, 'port': u.le32(n), 'IORegistryEntryChildren': kids}


H, S = 'AppleUSB20XHCIPort', 'AppleUSB30XHCIPort'


class UsbMap(unittest.TestCase):
    def test_types_and_internal_devices(self):
        nodes = [port(i, H, 'HS%02d' % i, {4: 'Integrated Camera', 9: 'Fingerprint', 10: 'Bluetooth'}.get(i)) for i in range(1, 13)]
        nodes += [port(13 + i, S, 'SS%02d' % (i + 1)) for i in range(2)]
        table, _ = u.build([('777d', nodes)])
        ports = table['T14p-777d']['IOProviderMergeProperties']['ports']
        self.assertEqual({k: v['UsbConnector'] for k, v in ports.items()},
                         {'HS01': 9, 'HS04': 255, 'HS05': 9, 'HS06': 3, 'HS07': 3, 'HS09': 255, 'HS10': 255, 'SS01': 3, 'SS02': 3})
        self.assertEqual(ports['SS02']['port'], u.le32(14))
        self.assertEqual(table['T14p-777d']['IOProviderMergeProperties']['port-count'], u.le32(14))
        self.assertLessEqual(len(ports), 15)      # macOS 每个控制器最多 15 个端口

    def test_names_are_derived_when_missing(self):
        nodes = [port(1, H)] + [port(i, S) for i in range(2, 6)]
        table, _ = u.build([('7ec0', nodes)])
        ports = table['T14p-7ec0']['IOProviderMergeProperties']['ports']
        self.assertEqual({k: v['port'] for k, v in ports.items()}, {'SS01': u.le32(2), 'SS03': u.le32(4)})

    def test_unknown_controller_is_ignored(self):
        self.assertEqual(u.build([('9999', [port(1, H)])]), ({}, []))


if __name__ == '__main__':
    unittest.main()
