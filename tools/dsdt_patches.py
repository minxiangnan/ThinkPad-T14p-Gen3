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


# XHCI 里先建三个值为 0 的变量，再用模块级 Store 从固件变量复制端口数量。macOS 推迟执行 Store，
# 期间读到的是 0。改成同名方法，每次调用都直接读取固件变量，长度不变，多余字节用空操作补齐。
# 中间的 AHWA 和 PPID（0x3A）保持原样，同时保证只命中 PC00 下的 XHCI。
NOOP = b'\xa3'
_MIDDLE = b'\x08AHWA\x01\x08PPID' + bytes.fromhex('0a3a')


def _getter(name):
    """Method (name) { Return (\\name) }，共 13 字节。"""
    return b'\x14\x0c' + name + b'\x00\xa4\\' + name


XHCI_FIND = (b'\x08DUWS\x00\x08PU2C\x00\x08PU3C\x00' + _MIDDLE
             + b''.join(b'\x70\\' + n + n for n in (b'DUWS', b'PU2C', b'PU3C')))
XHCI_REPLACE = (_getter(b'DUWS') + NOOP * 5 + _MIDDLE
                + _getter(b'PU2C') + _getter(b'PU3C') + NOOP * 4)

# PC00.SBSC 的 SBRG（芯片寄存器基址）是同样的写法：复制前为 0，寄存器访问会落到错误地址。
SBRG_FIND = b'\x08SBRG\x00\x70\\SBRGSBRG'
SBRG_REPLACE = b'\x14\x0fSBRG\x00\xa4\\SBRG' + NOOP * 3

# 触控板描述方法（HIDG/HIDD/I2CM）所在的 If (PCHA == 0) 后面带有 Else，不能直接改成 Scope，
# 否则 Else 失去配对。改为恒真条件（对 0 连续取反五次），不再依赖当时能否读到固件变量。
# 依据：Windows 中触控板由 PC00.I2C0 驱动，它用到的方法只存在于这个分支，说明本机 PCHA 必为 0。
PCHA_IS_ZERO = b'\x93PCHA\x00'
ALWAYS_TRUE = b'\x92' * 5 + b'\x00'
HIDG_TAIL = bytes.fromhex('104e3a2e') + b'_SB_PC00\x08HIDG'


# 每项：（说明，查找，替换，应命中次数）
PATCHES = [
    ('PCHS guard: SBUS', *_unwrap(bytes.fromhex('36'), PC00_SCOPE, bytes.fromhex('5b82')), 1),
    ('PCHS guard: XHCI/HDAS/GLAN', *_unwrap(bytes.fromhex('86e601'), ROOT_SCOPE, b'\x10'), 1),
    ('PCHS guard: I2C/SAT0/CNVW', *_unwrap(bytes.fromhex('8b3d02'), ROOT_SCOPE, b'\x10'), 1),
    ('XHCI port counts -> methods', XHCI_FIND, XHCI_REPLACE, 1),
    ('SBSC SBRG -> method', SBRG_FIND, SBRG_REPLACE, 1),
    ('PCHA guard: touchpad methods', b'\xa0\x4f\x50' + PCHA_IS_ZERO + HIDG_TAIL, b'\xa0\x4f\x50' + ALWAYS_TRUE + HIDG_TAIL, 1),
    # macOS 不认任何 Windows 的 _OSI 名称，OSYS 会停在 0x03E8，触控板因此拿到旧式中断描述。
    # 把缺省值改为 0x07DF（Windows 10）；Windows 自身随后会重新赋值，不受影响。
    ('OSYS default -> Windows 2015', bytes.fromhex('700be803') + b'OSYS', bytes.fromhex('700bdf07') + b'OSYS', 3),
]

# 只在启用睡眠时使用：把固件的 GPRW 方法改名，由 SSDT-SLEEP-T14P 里的同名方法接管。
# 不用常见的 XPRW：本机固件里已经有同名对象，会冲突。
# 结尾的 02 是方法标志（两个参数），只命中定义，不会命中各处的调用。
SLEEP_PATCH = ('GPRW -> T4RW (sleep)', b'GPRW\x02', b'T4RW\x02', 1)


def apply(dsdt, sleep=False):
    """在内存中应用全部补丁并修正校验和，用于检查；实际启动时由 OpenCore 完成。"""
    # 先检查原始采集数据。直接重算校验和会掩盖补丁范围之外的损坏或文件截断。
    if (len(dsdt) < 36 or dsdt[:4] != b'DSDT' or
            int.from_bytes(dsdt[4:8], 'little') != len(dsdt) or sum(dsdt) % 256):
        raise ValueError('DSDT 签名、长度或校验和错误，请核对固件采集文件')
    for note, find, replace, count in PATCHES + ([SLEEP_PATCH] if sleep else []):
        if len(find) != len(replace):
            raise ValueError('%s: 替换前后长度不同' % note)
        if dsdt.count(find) != count:
            raise ValueError('%s: 应命中 %d 次，实际 %d 次；BIOS 版本可能已变化' % (note, count, dsdt.count(find)))
        dsdt = dsdt.replace(find, replace)
    out = bytearray(dsdt)
    out[9] = 0
    out[9] = -sum(out) & 0xFF
    return bytes(out)


def opencore(sleep=False):
    """转换成 OpenCore ACPI -> Patch 的条目。睡眠补丁总是列出，但只在 sleep 为真时启用。"""
    return [{'Base': '', 'BaseSkip': 0, 'Comment': note, 'Count': count, 'Enabled': sleep or note != SLEEP_PATCH[0], 'Find': find, 'Limit': 0,
             'Mask': b'', 'OemTableId': b'\0' * 8, 'Replace': replace, 'ReplaceMask': b'', 'Skip': 0,
             'TableLength': 0, 'TableSignature': b'DSDT'} for note, find, replace, count in PATCHES + [SLEEP_PATCH]]
