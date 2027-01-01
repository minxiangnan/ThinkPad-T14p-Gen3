"""T14p Gen 3（BIOS R2WET44W 1.26）专用的 DSDT 二进制补丁，由 OpenCore 在启动时应用。

背景：固件把 USB（XHCI）、I2C 触控板、声卡、网卡等设备都放在 If (PCHS != 4) 条件块里，
而后面又有不带条件的 Scope 直接引用这些设备。macOS 加载 DSDT 时会推迟执行模块级 If，
此时设备还不存在，引用就会失败，轻则缺设备，重则整张 DSDT 加载中止。
这台机器的 PCHS 必然不等于 4（Windows 中这些设备都在 PC00 下工作），所以去掉条件不改变含义。

做法：把 If 操作码改成 Scope，长度字段（PkgLength）和表的总长度都保持不变：
    A0 <长度> 92 93 "PCHS" 0A 04   ->   10 <长度> <8 字节的作用域名，用空操作 A3 补齐>

注意：长度字段写进了特征码。BIOS 升级后特征可能变化，必须重新采集并用 --acpi 构建；
check() 会核对每条补丁的命中次数，对不上就停止构建，而不是生成一份悄悄失效的 EFI。
"""
GUARD = bytes.fromhex('9293') + b'PCHS' + bytes.fromhex('0a04')  # LNotEqual (PCHS, 0x04)
ROOT_SCOPE = bytes.fromhex('5c00') + b'\xa3' * 6                 # Scope (\)
PC00_SCOPE = b'^PC00' + b'\xa3' * 3                              # Scope (^PC00)，原位置已经在 _SB.PC00 内


def _unwrap(pkglen, scope, tail):
    """生成一对查找 / 替换字节；tail 是条件后面的操作码，只用来保证特征唯一。"""
    return b'\xa0' + pkglen + GUARD + tail, b'\x10' + pkglen + scope + tail


# 每项：（说明，查找，替换，应命中次数）
PATCHES = [
    ('PCHS guard: SBUS', *_unwrap(bytes.fromhex('36'), PC00_SCOPE, bytes.fromhex('5b82')), 1),
    ('PCHS guard: XHCI/HDAS/GLAN', *_unwrap(bytes.fromhex('86e601'), ROOT_SCOPE, b'\x10'), 1),
    ('PCHS guard: I2C/SAT0/CNVW', *_unwrap(bytes.fromhex('8b3d02'), ROOT_SCOPE, b'\x10'), 1),
    # macOS 不认任何 Windows 的 _OSI 名称，OSYS 会停在 0x03E8，触控板因此拿到旧式中断描述。
    # 把缺省值改为 0x07DF（Windows 10）；Windows 自身随后会重新赋值，不受影响。
    ('OSYS default -> Windows 2015', bytes.fromhex('700be803') + b'OSYS', bytes.fromhex('700bdf07') + b'OSYS', 3),
]


def apply(dsdt):
    """在内存中应用全部补丁并修正校验和，用于检查；实际启动时由 OpenCore 完成。"""
    for note, find, replace, count in PATCHES:
        if len(find) != len(replace):
            raise ValueError('%s: 替换前后长度不同' % note)
        if dsdt.count(find) != count:
            raise ValueError('%s: 应命中 %d 次，实际 %d 次；BIOS 版本可能已变化' % (note, count, dsdt.count(find)))
        dsdt = dsdt.replace(find, replace)
    out = bytearray(dsdt)
    out[9] = 0
    out[9] = -sum(out) & 0xFF
    return bytes(out)


def opencore():
    """转换成 OpenCore ACPI -> Patch 的条目。"""
    return [{'Base': '', 'BaseSkip': 0, 'Comment': note, 'Count': count, 'Enabled': True, 'Find': find, 'Limit': 0,
             'Mask': b'', 'OemTableId': b'\0' * 8, 'Replace': replace, 'ReplaceMask': b'', 'Skip': 0,
             'TableLength': 0, 'TableSignature': b'DSDT'} for note, find, replace, count in PATCHES]
