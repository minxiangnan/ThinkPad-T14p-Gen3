#!/usr/bin/env python3
"""外置 Tahoe ESP 首装入口；只允许安装到没有 EFI 目录的目标。"""
from __future__ import annotations
import argparse
from pathlib import Path
from efi import CommandBackend, DirectoryBackend, replace_efi


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--disk', required=True)
    ap.add_argument('--source', type=Path, default=Path('dist/EFI'))
    ap.add_argument('--backup-root', type=Path)
    ap.add_argument('--execute', action='store_true')
    ap.add_argument('--directory-backend', type=Path, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    backend = DirectoryBackend(a.directory_backend, disk=a.disk) if a.directory_backend else CommandBackend()
    target = backend.discover(a.disk)
    if (target.esp / 'EFI').exists():
        raise ValueError('首装拒绝覆盖已有 EFI；更新请使用 windows/efi.py update')
    if not a.execute:
        print('DRY RUN：目标已检查，未挂载或写入。请确认目标后加 --execute。')
        return 0
    # 首装没有旧 EFI，不调用备份；仍通过同一事务入口做暂存和身份复核。
    target.esp.mkdir(parents=True, exist_ok=True)
    replace_efi(target, a.source, a.backup_root or Path('EFI_Backups'), True, allow_missing_current=True)
    return 0

if __name__ == '__main__':
    try: raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'首装失败：{exc}')
        raise SystemExit(2)
