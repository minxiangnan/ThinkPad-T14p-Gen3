#!/usr/bin/env python3
"""Summarise a T14p ACPI dump (folder of *.dat): MADT type, and the names the EFI's SSDTs rely on."""
import sys
from pathlib import Path

import madt

CHECKS = [
    (b'PC00', 'root bridge PC00: SSDT-PNLF and SSDT-EC-USBX depend on it'),
    (b'PC02', 'second root bridge: may have to be hidden from macOS'),
    (b'STAS', 'AWAC/RTC switch: SSDT-RTCAWAC needs it'),
    (b'GFX0', 'iGPU name: SSDT-PNLF needs it'),
    (b'LPCB', 'LPC bus'),
    (b'H_EC', 'embedded controller named H_EC'),
    (b'GPRW', 'wake method'),
    (b'PCHS', 'module-level PCH guards: XHCI/I2C may be invisible to macOS'),
    (b'LEN0268', 'ThinkPad hotkey device: YogaSMC ThinkVPC can attach'),
    (b'PNP0C50', 'HID over I2C device'),
    (b'LTCN0001', 'the Sunia SPB device that reports Code 19 in Windows'),
]


def eisa(name):
    """AML form of EisaId("LEN0268"): three packed letters and four hex digits, big-endian."""
    letters = 0
    for ch in name[:3]:
        letters = letters << 5 | (ch - 0x40)
    return letters.to_bytes(2, 'big') + bytes.fromhex(name[3:7].decode())


def present(needle, table):
    return needle in table or (needle in (b'LEN0268', b'PNP0C50') and eisa(needle) in table)


def main():
    if len(sys.argv) != 2:
        sys.exit('usage: acpi_report.py <acpi folder>')
    files = {p.name: p.read_bytes() for p in sorted(Path(sys.argv[1]).glob('*.dat'))}
    if not files:
        sys.exit('no .dat files found')
    apic = files.get('apic.dat')
    if apic:
        kinds = [e[0] for e in madt.parse(apic)]
        print('MADT entry types:', {k: kinds.count(k) for k in sorted(set(kinds))})
        print('MADT:', madt.convert(apic)[1])
    else:
        print('MADT: apic.dat is missing')
    for needle, why in CHECKS:
        hits = [n for n, b in files.items() if n.startswith(('dsdt', 'ssdt')) and present(needle, b)]
        print('%-9s %-4s %s %s' % (needle.decode(), 'yes' if hits else 'NO', why, ('[' + ', '.join(hits[:6]) + ']') if hits else ''))


if __name__ == '__main__':
    main()
