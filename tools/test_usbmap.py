"""用模拟的 IORegistry 数据检查 USB 端口表的生成。"""
import unittest

import usbmap_macos as u


def port(n, cls, name='', device=None):
    kids = [{'IOObjectClass': 'IOUSBHostDevice', 'idVendor': device[0], 'idProduct': device[1]}] if device else []
    return {'IOObjectClass': cls, 'IORegistryEntryName': name or cls, 'port': u.le32(n), 'IORegistryEntryChildren': kids}


H, S = 'AppleUSB20XHCIPort', 'AppleUSB30XHCIPort'


class UsbMap(unittest.TestCase):
    def controllers(self):
        # 端口号为模拟数据，设备 ID 来自 T14p 实机。另接一只普通 USB 设备，不能把它算成内置。
        devices = {3: (0xABCD, 1), 4: (0x30C9, 0x00EC), 9: (0x06CB, 0x00F9), 10: (0x8087, 0x0037)}
        nodes = [port(i, H, 'HS%02d' % i, devices.get(i)) for i in range(1, 13)]
        nodes += [port(13 + i, S, 'SS%02d' % (i + 1)) for i in range(2)]
        return [('777d', nodes), ('7ec0', [port(i, S) for i in range(1, 5)])]

    def test_types_and_internal_devices(self):
        table, _ = u.build(self.controllers(), complete=True)
        ports = table['T14p-777d']['IOProviderMergeProperties']['ports']
        self.assertEqual({k: v['UsbConnector'] for k, v in ports.items()},
                         {'HS01': 9, 'HS04': 255, 'HS05': 9, 'HS06': 3, 'HS07': 3, 'HS09': 255, 'HS10': 255, 'SS01': 3, 'SS02': 3})
        self.assertEqual(ports['SS02']['port'], u.le32(14))
        self.assertEqual(table['T14p-777d']['IOProviderMergeProperties']['port-count'], u.le32(14))
        self.assertLessEqual(len(ports), 15)      # macOS 每个控制器最多 15 个端口

    def test_external_device_cannot_replace_camera(self):
        controllers = self.controllers()
        controllers[0][1][3] = port(4, H, 'HS04', (0xABCD, 2))
        with self.assertRaisesRegex(ValueError, '摄像头'):
            u.build(controllers, complete=True)

    def test_incomplete_or_oversized_map(self):
        controllers = self.controllers()
        controllers[0][1].pop()
        with self.assertRaisesRegex(ValueError, 'SS02'):
            u.build(controllers, complete=True)
        table, _ = u.build(self.controllers(), complete=True)
        ports = table['T14p-777d']['IOProviderMergeProperties']['ports']
        for n in range(15, 22):
            ports['HS%d' % n] = {'port': u.le32(n), 'UsbConnector': 255}
        with self.assertRaisesRegex(ValueError, '15'):
            u.validate(table)

    def test_names_are_derived_when_missing(self):
        nodes = [port(1, H)] + [port(i, S) for i in range(2, 6)]
        table, _ = u.build([('7ec0', nodes)])
        ports = table['T14p-7ec0']['IOProviderMergeProperties']['ports']
        self.assertEqual({k: v['port'] for k, v in ports.items()}, {'SS01': u.le32(2), 'SS03': u.le32(4)})

    def test_unknown_controller_is_ignored(self):
        self.assertEqual(u.build([('9999', [port(1, H)])]), ({}, []))


if __name__ == '__main__':
    unittest.main()
