#!/usr/bin/env python3
"""在 T14p 的 macOS 里生成 USB 端口表 t14p-dump/usbmap.plist，供 build_efi.py --features usbmap 使用。

    python3 tools/usbmap_macos.py            # 读取当前端口并生成端口表
    python3 tools/usbmap_macos.py --show     # 只显示，不写文件

背景：通用端口表把所有端口都当成外部接口。标明哪些是内置设备（摄像头、蓝牙、指纹），睡眠和热插拔才会正常。
端口类型来自本机固件（SSDT19 与 DSDT 的 _UPC），端口编号以 macOS 实际看到的为准。
运行前先用通用端口表启动，并确认摄像头、蓝牙、指纹都已出现；没有出现的内置端口不会写进表里。
"""
import plistlib, subprocess, sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / 't14p-dump/usbmap.plist'
TYPE_A3, TYPE_C, INTERNAL = 3, 9, 255       # USB 3 Type-A；USB-C（正反插由控制器切换）；内置
# 控制器设备号 -> {端口名: 类型}。未列出的端口在固件里标为“不可连接”，只有接着设备时才按内置端口保留。
PORTS = {
    '777d': {'HS01': TYPE_C, 'HS05': TYPE_C, 'HS06': TYPE_A3, 'HS07': TYPE_A3, 'SS01': TYPE_A3, 'SS02': TYPE_A3},
    '7ec0': {'SS01': TYPE_C, 'SS03': TYPE_C},
}


def le32(n):
    return n.to_bytes(4, 'little')


def port_name(node, number, first_ss):
    """优先用固件中的名字；没有名字时按 xHCI 惯例推算：USB 2 端口在前，USB 3 端口在后。"""
    name = node.get('IORegistryEntryName', '')
    if len(name) == 4 and name[:2] in ('HS', 'SS') and name[2:].isdigit():
        return name
    if 'USB30' in node.get('IOObjectClass', '') or 'USB31' in node.get('IOObjectClass', ''):
        return 'SS%02d' % (number - first_ss + 1)
    return 'HS%02d' % number


def build(controllers):
    """controllers：[(设备号, 端口节点列表)]。返回 (端口表, 说明文字)。"""
    result, notes = {}, []
    for device, nodes in controllers:
        known = PORTS.get(device)
        if known is None:
            continue
        nodes = sorted((int.from_bytes(n['port'], 'little'), n) for n in nodes if isinstance(n.get('port'), bytes))
        first_ss = min((i for i, n in nodes if 'USB20' not in n.get('IOObjectClass', '')), default=0)
        ports = {}
        for number, node in nodes:
            name = port_name(node, number, first_ss)
            used = [c.get('USB Product Name') or c.get('IORegistryEntryName', '?')
                    for c in node.get('IORegistryEntryChildren', []) if c.get('IOObjectClass') == 'IOUSBHostDevice']
            kind = known.get(name, INTERNAL if used else None)
            notes.append('%s 端口 %2d %s %-4s %s' % (device, number, name, '不用' if kind is None else kind, '、'.join(u.strip() for u in used)))
            if kind is not None:
                ports[name] = {'port': le32(number), 'UsbConnector': kind}
        if ports:
            top = max(int.from_bytes(p['port'], 'little') for p in ports.values())
            result['T14p-' + device] = {
                'CFBundleIdentifier': 'com.dhinakg.USBToolBox.kext', 'IOClass': 'USBToolBox', 'IOMatchCategory': 'USBToolBox',
                'IOProviderClass': 'IOPCIDevice', 'IOPCIPrimaryMatch': '0x%s8086' % device,
                'IOProviderMergeProperties': {'ports': ports, 'port-count': le32(top)}}
    return result, notes


def read_controllers():
    """按 PCI 设备找到 xHCI 控制器，再收集它下面的端口。"""
    data = subprocess.run(['ioreg', '-a', '-l', '-r', '-c', 'IOPCIDevice'], capture_output=True, check=True).stdout
    found = {}

    def ports_below(node, out):
        for child in node.get('IORegistryEntryChildren', []):
            cls = child.get('IOObjectClass', '')
            if cls.startswith('AppleUSB') and cls.endswith('XHCIPort'):
                out.append(child)            # 不再往下找，避免把外接集线器的端口算进来
            elif cls != 'IOPCIDevice':
                ports_below(child, out)

    def walk(node):
        if node.get('IOObjectClass') == 'IOPCIDevice' and node.get('vendor-id', b'')[:2] == b'\x86\x80':
            device = '%04x' % int.from_bytes(node.get('device-id', b'\0\0')[:2], 'little')
            if device in PORTS:
                out = []
                ports_below(node, out)
                found[device] = out
        for child in node.get('IORegistryEntryChildren', []):
            walk(child)

    for root in plistlib.loads(data) if data else []:
        walk(root)
    return sorted(found.items())


def main():
    controllers = read_controllers()
    table, notes = build(controllers)
    print('\n'.join(notes))
    missing = sorted(set(PORTS) - {d for d, n in controllers if n})
    if missing:
        sys.exit('没有读到控制器 %s 的端口，不生成端口表。请确认在 T14p 上运行' % '、'.join(missing))
    # 内置设备没有全部出现时，生成的表会让缺少的设备彻底消失，因此直接停止。
    internal = sum(p['UsbConnector'] == INTERNAL for c in table.values() for p in c['IOProviderMergeProperties']['ports'].values())
    if internal < 3:
        sys.exit('只看到 %d 个内置设备，应为 3 个（摄像头、蓝牙、指纹）。请先让它们都出现，再重新运行' % internal)
    if '--show' not in sys.argv[1:]:
        OUT.write_bytes(plistlib.dumps(table))
        print('已写入 %s。接着运行 build_efi.py --features usbmap' % OUT)


if __name__ == '__main__':
    main()
