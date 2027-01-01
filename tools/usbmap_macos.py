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
# 根据本机 Windows 采集确认内置 USB 设备。摄像头的 RGB 和 IR 为同一复合设备的两个接口。
INTERNAL_IDS = {(0x30C9, 0x00EC): '摄像头', (0x06CB, 0x00F9): '指纹', (0x8087, 0x0037): '蓝牙'}
# 控制器设备号 -> {端口名: 类型}。未列出的端口只为上面的内置设备保留。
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


def build(controllers, *, complete=False):
    """controllers：[(设备号, 端口节点列表)]。返回 (端口表, 说明文字)。"""
    result, notes, seen = {}, [], set()
    for device, nodes in controllers:
        known = PORTS.get(device)
        if known is None:
            continue
        nodes = [(int.from_bytes(n['port'], 'little'), n) for n in nodes if isinstance(n.get('port'), bytes)]
        numbers = {i for i, _ in nodes}
        if len(numbers) != len(nodes) or any(i < 1 or i > 255 for i in numbers):
            raise ValueError('%s 存在重复或异常端口编号' % device)
        nodes.sort(key=lambda pair: pair[0])
        first_ss = min((i for i, n in nodes if 'USB20' not in n.get('IOObjectClass', '')), default=0)
        ports = {}
        for number, node in nodes:
            name = port_name(node, number, first_ss)
            children = [c for c in node.get('IORegistryEntryChildren', [])
                        if c.get('IOObjectClass') == 'IOUSBHostDevice']
            used = [c.get('USB Product Name') or c.get('IORegistryEntryName', '?') for c in children]
            ids = {(c.get('idVendor'), c.get('idProduct')) for c in children} & INTERNAL_IDS.keys()
            kind = known.get(name)
            if ids:
                if kind is not None or seen & ids:
                    raise ValueError('%s %s 内置设备与端口定义冲突，请核对 IORegistry' % (device, name))
                seen.update(ids)
                kind = INTERNAL
            notes.append('%s 端口 %2d %s %-4s %s' % (device, number, name, '不用' if kind is None else kind, '、'.join(u.strip() for u in used)))
            if kind is not None:
                if name in ports:
                    raise ValueError('%s 端口名 %s 重复' % (device, name))
                ports[name] = {'port': le32(number), 'UsbConnector': kind}
        if ports:
            top = max(int.from_bytes(p['port'], 'little') for p in ports.values())
            result['T14p-' + device] = {
                'CFBundleIdentifier': 'com.dhinakg.USBToolBox.kext', 'IOClass': 'USBToolBox', 'IOMatchCategory': 'USBToolBox',
                'IOProviderClass': 'IOPCIDevice', 'IOPCIPrimaryMatch': '0x%s8086' % device,
                'IOProviderMergeProperties': {'ports': ports, 'port-count': le32(top)}}
    if complete:
        missing = [label for key, label in INTERNAL_IDS.items() if key not in seen]
        if missing:
            raise ValueError('缺少内置设备：' + '、'.join(missing))
        validate(result)
    return result, notes


def validate(table):
    """生成和打包时都要校验，兼顾之前生成的 plist，防止禁用通用映射后丢失控制器。"""
    if set(table) != {'T14p-' + device for device in PORTS}:
        raise ValueError('需要 777D 和 7EC0 两个控制器的完整映射')
    internal_count = 0
    for device, external in PORTS.items():
        entry = table.get('T14p-' + device, {})
        if entry.get('IOPCIPrimaryMatch') != '0x%s8086' % device:
            raise ValueError('缺少控制器或匹配 ID 错误：' + device)
        props = entry['IOProviderMergeProperties']
        ports = props['ports']
        if not 1 <= len(ports) <= 15:
            raise ValueError('%s 端口数量必须在 1 至 15 之间' % device)
        # 任何一个外部端口丢失，都可能导致下次从外置系统盘启动时找不到根设备。
        for name, kind in external.items():
            if ports.get(name, {}).get('UsbConnector') != kind:
                raise ValueError('%s 缺少外部端口或类型不符：%s' % (device, name))
        internal_count += sum(p['UsbConnector'] == INTERNAL for p in ports.values())
        numbers = {int.from_bytes(port['port'], 'little') for port in ports.values()}
        if (len(numbers) != len(ports) or min(numbers) < 1 or max(numbers) > 255
                or props['port-count'] != le32(max(numbers))):
            raise ValueError('%s 端口编号重复或与 port-count 不符' % device)
    if internal_count != len(INTERNAL_IDS):
        raise ValueError('内置端口数量与硬件清单不符，请重新采集')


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
    show = '--show' in sys.argv[1:]
    try:
        table, notes = build(controllers, complete=not show)
    except ValueError as error:
        sys.exit('无法生成端口表：%s。请用 --show 查看实测端口' % error)
    print('\n'.join(notes))
    missing = sorted(set(PORTS) - {d for d, n in controllers if n})
    if missing:
        sys.exit('没有读到控制器 %s 的端口，不生成端口表。请确认在 T14p 上运行' % '、'.join(missing))
    if not show:
        OUT.write_bytes(plistlib.dumps(table))
        print('已写入 %s。接着运行 build_efi.py --features usbmap' % OUT)


if __name__ == '__main__':
    main()
