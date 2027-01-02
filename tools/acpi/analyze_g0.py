#!/usr/bin/env python3
"""核对 Windows 实机快照；也可只读分析已有的 Linux Live 采集。

Writes <dump>/analysis.json and prints a compact summary.  This is evidence gathering, not a gate
verdict: gate G0 is judged by `python hackctl.py verify --gate G0`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

PATTERNS = [b"PC00", b"PCHS", b"PCHA", b"XHCI", b"I2C0", b"GPRW", b"KBD_", b"_OSI", b"BAT1", b"PNP0C50"]
KEY_PCI = {
    "8086:7d51": "Arc 130T iGPU",
    "8086:7728": "HDA audio (ALC257)",
    "8086:7778": "I2C controller 0",
    "8086:7779": "I2C controller 1",
    "8086:777d": "xHCI (PCH)",
    "8086:7740": "Intel BE201 Wi-Fi",
    "8086:7ec0": "TCSS xHCI",
    "8086:57a1": "I219-V Ethernet",
}


def read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def table_info(b: bytes) -> dict:
    return {
        "bytes": len(b),
        "oem_id": b[10:16].decode(errors="replace").strip(),
        "oem_table_id": b[16:24].decode(errors="replace").strip(),
        "length_field": struct.unpack_from("<I", b, 4)[0] if len(b) >= 8 else None,
        "checksum_ok": (sum(b) & 0xFF) == 0 if b else False,
    }


def find_table(dump: Path, sig: bytes):
    for p in sorted((dump / 'acpi').glob('*')):
        if not p.is_file() or p.suffix.lower() not in (".aml", ".dat", ".bin"):
            continue
        b = p.read_bytes()
        if b[:4] == sig:
            return p, b
    return None, None


def apic_entries(b: bytes) -> dict:
    counts: dict[int, int] = {}
    enabled: list[int] = []
    o = 44
    while o + 2 <= len(b):
        t, ln = b[o], b[o + 1]
        if ln < {0: 8, 9: 16}.get(t, 2) or o + ln > len(b):
            raise ValueError(f'MADT 记录长度非法：{o}')
        counts[t] = counts.get(t, 0) + 1
        # 仅 Flags 的 bit 0 表示已启用。热插拔占位槽（包括仅 bit 1）不算在线 CPU。
        if t == 0 and b[o + 4] & 1:
            enabled.append(b[o + 3])
        elif t == 9 and b[o + 8] & 1:
            enabled.append(struct.unpack_from('<I', b, o + 4)[0])
        o += ln
    if o != len(b):
        raise ValueError('MADT 被截断')
    return {'counts': {str(k): v for k, v in counts.items()}, 'enabled_cpus': len(enabled),
            'enabled_ids': enabled, 'types': {str(k): v for k, v in sorted(counts.items())}}


def windows_pci(host):
    """直接解析 Windows PnP ID，不制造 lspci 文本或引入虚拟机设备。"""
    found = {}
    for dev in host['devices']:
        if dev['bus'] != 'PCI':
            continue
        match = re.match(r'VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})(?:&|$)', dev['id'], re.I)
        if match:
            found[':'.join(match.groups()).lower()] = dev['name']
    return found


def windows_inputs(dump):
    """只接受与本次原表相符的物理 21RU 拓扑；所有字段都来自宿主采集。"""
    host = json.loads((dump / 'windows-host.json').read_text(encoding='utf-8'))
    if (host['source'] != 'windows-21ru-v1' or host['model'] != '21RUA001CD'
            or '225H' not in host['cpu'] or host['bios'].split()[0] != 'R2WET44W'):
        raise ValueError('机型、处理器或 BIOS 与 21RU 不匹配')
    tables = {}
    for sig in ('DSDT', 'APIC', 'MCFG', 'ECDT'):
        b = (dump / 'acpi' / (sig + '.aml')).read_bytes()
        if len(b) < 36 or b[:4] != sig.encode() or int.from_bytes(b[4:8], 'little') != len(b) or sum(b) % 256:
            raise ValueError(f'{sig} 原表校验失败')
        tables[sig] = b
    madt = apic_entries(tables['APIC'])
    rows = host['cpuid']
    if (madt['counts'].get('9') != 48 or '0' in madt['counts'] or len(rows) != 14
            or [r[0] for r in rows] != list(range(14))
            or len(set(madt['enabled_ids'])) != 14 or sorted(r[1] for r in rows) != sorted(madt['enabled_ids'])
            or sorted(r[2] for r in rows) != [32] * 10 + [64] * 4):
        raise ValueError('CPUID 与固件 MADT 不匹配；禁止使用 WSL 虚拟 CPU 或猜测核心类型')
    # 同一机型也可能有不同主板配置。子系统号、面板摘要及固件原表都必须与本机记录相符。
    devices = host['devices']
    pci = {d['id'] for d in devices if d['bus'] == 'PCI'}
    if not {'VEN_8086&DEV_7D51&SUBSYS_512D17AA&REV_03',
            'VEN_8086&DEV_57A1&SUBSYS_512B17AA&REV_00'} <= pci:
        raise ValueError('Arc 130T 或机载 I219-V 与 21RUA001CD 实采不符')
    def device(ident, path):
        matches = [d for d in devices if d['id'] == ident and d['status'] == 'OK'
                   and 'ACPI(_SB_)#ACPI(PC00)#' + path in d.get('paths', [])]
        if len(matches) != 1:
            raise ValueError(f'{ident} 不在目标路径 {path}')
        return matches[0]
    device('ELAN0676', 'ACPI(I2C0)#ACPI(TPD0)')
    device('LEN0071', 'ACPI(LPCB)#ACPI(KBD_)')
    device('LEN41E2', 'ACPI(GFX0)#ACPI(DD1F)')
    hubs = {}
    for name, addr in [('XHCI', '1400'), ('TXHC', '0D00')]:
        hub = device('ROOT_HUB30', f'ACPI({name})#ACPI(RHUB)')
        ports = hub['protocols']
        if (f'PCIROOT(0)#PCI({addr})#USBROOT(0)' not in hub['paths'] or not ports
                or not set(ports) <= {3, 4} or 3 not in ports or 4 not in ports):
            raise ValueError(f'{name} USB 根集线器归属或端口协议不明确')
        hubs[name] = [ports.count(3), ports.count(4)]
    if hubs != {'XHCI': [12, 2], 'TXHC': [1, 4]}:
        raise ValueError('USB 控制器协议端口数量变化，请重新核对固件')
    # 只适用于本机单段 ECAM。固件 PC00._CRS 的 PBMX 取总线数减二，而非直接取末总线号。
    mcfg = tables['MCFG']
    if len(mcfg) != 60 or struct.unpack_from('<HBB', mcfg, 52) != (0, 0, 255):
        raise ValueError('MCFG 不符合 21RU 单段 ECAM 布局')
    panel = (dump / 'edid/LEN41E2.bin').read_bytes()
    if (hashlib.sha256(panel).hexdigest() != '286582e79d3d04ec6957cf75aa2effbdbdcbc0c62795d1a07ab5dd7898091173'
            or len(panel) != 256 or panel[8:12] != bytes.fromhex('30aee241')
            or panel[126] != 1 or panel[128] != 0x70):
        raise ValueError('LEN41E2 内屏 EDID 或 DisplayID 扩展块不匹配')
    if tables['ECDT'][65:].rstrip(b'\0') != b'\\_SB.PC00.LPCB.EC':
        raise ValueError('本机原生 EC 路径不匹配')
    return {'cpuid': rows, 'hubs': hubs, 'touchpad': '0', 'max_bus': mcfg[55] - 1,
            'pci': windows_pci(host), 'model': host['model'], 'bios': host['bios'], 'cpu': host['cpu']}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dump", default="state/g0", help="G0 dump directory (default: state/g0)")
    ap.add_argument("--json-out", default=None, help="analysis JSON path (default: <dump>/analysis.json)")
    args = ap.parse_args(argv)
    dump = Path(args.dump).resolve()
    out_path = Path(args.json_out) if args.json_out else dump / "analysis.json"
    result: dict = {"schema": 1, "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "dump": str(dump)}
    warnings: list[str] = []

    meta = {}
    windows = (dump / 'windows-host.json').exists()
    if windows:
        data = windows_inputs(dump)
        meta = {'product_name': data['model'], 'bios_version': data['bios'], 'kernel': 'Windows host / WSL offline'}
        result['windows'] = data
    elif (dump / "meta.json").exists():
        try:
            meta = json.loads((dump / "meta.json").read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            warnings.append("meta.json is not valid JSON")
    else:
        warnings.append("meta.json missing (collector did not finish?)")
    result["meta"] = meta

    # PCI
    lspci = ('\n'.join(f'{k} {v}' for k, v in data['pci'].items()) if windows else read_text(dump / 'lspci.txt'))
    low = lspci.lower()
    pci = {
        "devices_found": {k: (k in low) for k, _ in KEY_PCI.items()},
        "display_lines": [ln for ln in lspci.splitlines() if re.search(r"vga|display|3d", ln, re.I)],
        "ethernet_lines": [ln for ln in lspci.splitlines() if "ethernet" in ln.lower()],
        "network_lines": [ln for ln in lspci.splitlines() if re.search(r"network|wireless", ln, re.I)],
        "usb_lines": [ln for ln in lspci.splitlines() if "usb controller" in ln.lower()],
    }
    if not lspci.strip():
        warnings.append("lspci.txt missing/empty")
    for k in ("8086:7d51", "8086:7728", "8086:7778", "8086:7779", "8086:777d"):
        if k not in low:
            warnings.append(f"expected PCI device {k} not found in lspci.txt")
    result["pci"] = pci

    # ACPI
    dsdt_path, dsdt = find_table(dump, b"DSDT")
    apic_path, apic = find_table(dump, b"APIC")
    acpi = {"dsdt": None, "apic": None, "generator_patterns": {}}
    if dsdt:
        matched = [p.decode() for p in PATTERNS if p in dsdt]
        missing = [p.decode() for p in PATTERNS if p not in dsdt]
        acpi["dsdt"] = {"file": str(dsdt_path.relative_to(dump)), **table_info(dsdt)}
        acpi["generator_patterns"] = {"matched": matched, "missing": missing}
        if len(matched) < 6:
            warnings.append("fewer than 6/10 ACPI generator patterns matched; review tools/dsdt_patches.py and the firmware")
    else:
        warnings.append("no DSDT table found (acpidump -b failed? booted through OpenCore?)")
    if apic:
        acpi["apic"] = {"file": str(apic_path.relative_to(dump)), **table_info(apic), **apic_entries(apic)}
        counts = acpi["apic"]["counts"]
        if counts.get("9", 0) and not counts.get("0", 0):
            warnings.append("MADT is x2APIC-only (type 9); macOS needs the type-0 rewrite generated by tools/madt.py")
    else:
        warnings.append("no APIC/MADT table found")
    result["acpi"] = acpi

    # EDID
    edids = []
    edid_dir = dump / "edid"
    if edid_dir.is_dir():
        for p in sorted(edid_dir.glob("*.bin")):
            b = p.read_bytes()
            ok = len(b) >= 128 and b[:8] == b"\x00\xff\xff\xff\xff\xff\xff\x00"
            name = ""
            if ok:
                # 4 x 18-byte descriptors in the first 128 bytes; look for a monitor name descriptor (tag 0xFC)
                for i in range(4):
                    d = b[54 + i * 18: 54 + (i + 1) * 18]
                    if d[0] == 0 and d[1] == 0 and d[3] == 0xFC:
                        name = d[5:18].split(b"\n")[0].decode(errors="ignore").strip()
            edids.append({"file": p.name, "bytes": len(b), "valid_header": ok, "monitor_name": name})
    if not edids:
        warnings.append("no edid/*.bin found")
    result["edid"] = edids

    # other dumps
    result["files"] = {
        "lsusb": (dump / "lsusb.txt").exists() or (dump / "lsusb-tree.txt").exists(),
        "dmidecode": (dump / "dmidecode.txt").exists(),
        "lscpu": (dump / "lscpu.txt").exists(),
        "i2c_devices": (dump / "i2c" / "devices.txt").exists(),
        "audio_cards": (dump / "audio" / "cards.txt").exists(),
    }
    result["warnings"] = warnings

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"meta: product={meta.get('product_name', '?')!r} bios={meta.get('bios_version', '?')!r} kernel={meta.get('kernel', '?')!r}")
    print(f"pci: " + ", ".join(f"{k}={'yes' if v else 'NO'}" for k, v in pci["devices_found"].items() if v or k.startswith("8086:7d") or k in ("8086:7740", "8086:272b")))
    if acpi["dsdt"]:
        d = acpi["dsdt"]
        print(f"dsdt: {d['oem_id']}/{d['oem_table_id']} {d['bytes']} bytes, checksum_ok={d['checksum_ok']}")
        print(f"patterns: {len(acpi['generator_patterns']['matched'])}/10 matched; missing={acpi['generator_patterns']['missing']}")
    else:
        print("dsdt: MISSING")
    if acpi["apic"]:
        a = acpi["apic"]
        print(f"apic: {a['bytes']} bytes, entries={a['counts']}, enabled_cpus={a['enabled_cpus']}")
    else:
        print("apic: MISSING")
    print(f"edid: {[(e['file'], e['monitor_name']) for e in edids] or 'MISSING'}")
    for w in warnings:
        print(f"WARNING: {w}")
    print(f"analysis written: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
