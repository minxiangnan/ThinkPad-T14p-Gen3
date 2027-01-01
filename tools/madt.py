"""MADT helpers: turn x2APIC-only (type 9) CPU entries into the Local APIC (type 0) entries macOS reads."""
import struct

# 应急表也使用 T14p BIOS 1.26 的编号。顺序为 P、E、LP-E，编号对应固件的 PRxx._UID。
FALLBACK_225H = [0x00, 0x08, 0x20, 0x28, 0x10, 0x12, 0x14, 0x16, 0x18, 0x1A, 0x1C, 0x1E, 0x40, 0x42]
FALLBACK_UIDS = [0, 1, 10, 11, 2, 3, 4, 5, 6, 7, 8, 9, 12, 13]


def build_table(body, oem=b'T14PG3', table_id=b'ApicLgcy'):
    head = b'APIC' + struct.pack('<IBB', 36 + len(body), 4, 0) + oem + table_id + struct.pack('<I4sI', 1, b'T14P', 1)
    table = bytearray(head + body)
    table[9] = -sum(table) & 0xFF
    return bytes(table)


def lapic(uid, apic_id):
    return struct.pack('<BBBBI', 0, 8, uid, apic_id, 1)


def order_cores(ids):
    """Boot CPU first, then P-cores (IDs 8 apart with no neighbour at +2), then E and LP-E cores."""
    present = set(ids)
    perf = [i for i in ids if i % 8 == 0 and i + 2 not in present]
    ranked = sorted(perf) + sorted(present - set(perf))
    return [ids[0]] + [i for i in ranked if i != ids[0]]


def fallback():
    body = struct.pack('<II', 0xFEE00000, 1)
    body += b''.join(lapic(uid, i) for uid, i in zip(FALLBACK_UIDS, FALLBACK_225H))
    body += struct.pack('<BBBBII', 1, 12, 2, 0, 0xFEC00000, 0)
    body += struct.pack('<BBBBIH', 2, 10, 0, 0, 2, 0) + struct.pack('<BBBBIH', 2, 10, 0, 9, 9, 0xD)
    body += struct.pack('<BBBHB', 4, 6, 0xFF, 0xD, 1)
    return build_table(body)


def parse(table):
    if len(table) < 44 or table[:4] != b'APIC' or struct.unpack_from('<I', table, 4)[0] != len(table) or sum(table) & 0xFF:
        raise ValueError('not a valid MADT (signature, length or checksum)')
    entries, pos = [], 44
    while pos < len(table):
        if pos + 2 > len(table) or table[pos + 1] < 2 or pos + table[pos + 1] > len(table):
            raise ValueError('corrupt MADT entry at offset %d' % pos)
        entries.append(table[pos:pos + table[pos + 1]])
        pos += table[pos + 1]
    return entries


def convert(table):
    """Return (new_table or None, note). None means the firmware table can be used unchanged."""
    entries = parse(table)
    # Local APIC 的处理器 UID 在偏移 2，x2APIC 的 32 位 UID 在偏移 12。
    # 同一个 APIC ID 必须始终关联同一个 ACPI 处理器，不能拿排序后的序号代替 UID。
    if any(len(e) != {0: 8, 9: 16}[e[0]] for e in entries if e[0] in (0, 9)):
        raise ValueError('MADT 处理器条目长度错误')
    usable = [(e[3], e[2]) for e in entries if e[0] == 0 and e[4] & 1]
    x2 = [struct.unpack_from('<I4xI', e, 4) for e in entries if e[0] == 9 and e[8] & 1]
    if not x2:
        return None, 'firmware MADT already has %d usable Local APIC entries' % len(usable)
    processors = usable + x2
    uids = dict(processors)
    if max(uids) > 0xFE:
        raise ValueError('APIC ID above 0xFE cannot be expressed as a Local APIC entry')
    if len(uids) != len(processors):
        raise ValueError('duplicate APIC IDs in firmware MADT')
    # 旧式条目只有一字节，0xFF 在 Local APIC NMI 中表示所有处理器。
    if max(uids.values()) > 0xFE or len(set(uids.values())) != len(uids):
        raise ValueError('MADT 处理器 UID 超出范围或重复，无法安全转换')
    ids = order_cores(list(uids))
    # Types 0/9 are rebuilt; 4/10 (NMI) become one all-CPU LINT1 NMI.
    keep = [e for e in entries if e[0] in (1, 2)]
    body = table[36:44] + b''.join(lapic(uids[i], i) for i in ids) + b''.join(keep)
    body += struct.pack('<BBBHB', 4, 6, 0xFF, 0xD, 1)
    return build_table(body), 'converted %d CPUs: %s' % (len(ids), ' '.join('%02X' % i for i in ids))
