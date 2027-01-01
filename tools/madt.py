"""MADT helpers: turn x2APIC-only (type 9) CPU entries into the Local APIC (type 0) entries macOS reads."""
import struct

# Core Ultra 5 225H APIC IDs in P, E, LP-E order, as used on another 225H laptop (ThinkBook 21TK).
# Only used until a dump of the T14p's own MADT is supplied.
FALLBACK_225H = [0x00, 0x08, 0x20, 0x28, 0x10, 0x12, 0x14, 0x16, 0x18, 0x1A, 0x1C, 0x1E, 0x40, 0x42]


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
    body += b''.join(lapic(n, i) for n, i in enumerate(FALLBACK_225H))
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
    usable = [e for e in entries if e[0] == 0 and e[4] & 1]
    x2 = [struct.unpack_from('<I', e, 4)[0] for e in entries if e[0] == 9 and e[8] & 1]
    if not x2:
        return None, 'firmware MADT already has %d usable Local APIC entries' % len(usable)
    if max(x2) > 0xFE:
        raise ValueError('APIC ID above 0xFE cannot be expressed as a Local APIC entry')
    ids = [e[3] for e in usable] + x2
    if len(set(ids)) != len(ids):
        raise ValueError('duplicate APIC IDs in firmware MADT')
    ids = order_cores(ids)
    # Types 0/9 are rebuilt; 4/10 (NMI) become one all-CPU LINT1 NMI.
    keep = [e for e in entries if e[0] in (1, 2)]
    body = table[36:44] + b''.join(lapic(n, i) for n, i in enumerate(ids)) + b''.join(keep)
    body += struct.pack('<BBBHB', 4, 6, 0xFF, 0xD, 1)
    return build_table(body), 'converted %d CPUs: %s' % (len(ids), ' '.join('%02X' % i for i in ids))
