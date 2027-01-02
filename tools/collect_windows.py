#!/usr/bin/env python3
"""Windows 原始硬件采集入口；只调用 Python 原生 API，不调用 PowerShell。"""
from __future__ import annotations
import argparse, json, platform, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from windows.capture_host import firmware

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument('--out', type=Path, default=Path(__file__).resolve().parents[1]/'t14p-dump'); a=ap.parse_args(argv)
    out=a.out; acpi=out/'acpi'; acpi.mkdir(parents=True, exist_ok=True)
    report=['','## System',f'Platform {platform.platform()}',f'CPU {platform.processor()}']
    for sig in ('DSDT','APIC','MCFG','ECDT','DMAR','FACP','HPET','LPIT','NHLT'):
        try:
            data=firmware(sig); (acpi/(sig.lower()+'.dat')).write_bytes(data); report.append(f'{sig} {len(data)} bytes')
        except Exception as exc: report.append(f'{sig} unavailable: {exc}')
    (out/'report.txt').write_text('\n'.join(report)+'\n', encoding='utf-8'); print(f'完成：{out}')

if __name__=='__main__': main()
