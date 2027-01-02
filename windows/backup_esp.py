#!/usr/bin/env python3
"""只读备份内置 Windows ESP 的入口。

当前跨平台核心只负责目录快照；Windows 原生 ESP 定位尚未提供安全、可测试的标准库后端，
因此默认明确失败，不再像旧脚本一样猜测 Disk 0 的第一个 ESP。使用 --directory-backend
可在隔离测试中验证清单逻辑，真实写入 Windows ESP 永远不由本工具执行。
"""
from __future__ import annotations
import argparse, json, shutil
from pathlib import Path
from windows.efi import safe_tree, write_json

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--directory-backend',type=Path); ap.add_argument('--output',type=Path,default=Path('backups/windows-esp')); a=ap.parse_args(argv)
    if not a.directory_backend:
        raise RuntimeError('未实现安全的 Windows ESP 原生发现；请使用 windows/efi.py 管理外置 EFI，拒绝猜测 Disk 0')
    src=a.directory_backend.resolve(); files=safe_tree(src); a.output.mkdir(parents=True,exist_ok=True); shutil.copytree(src,a.output/'ESP'); write_json(a.output/'manifest.json',files); print(f'已生成隔离 ESP 快照：{a.output}')

if __name__=='__main__':
    try: raise SystemExit(main())
    except (OSError,RuntimeError,ValueError) as exc: print(f'ESP 备份失败：{exc}'); raise SystemExit(2)
