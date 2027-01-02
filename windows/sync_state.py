#!/usr/bin/env python3
"""在固定的 T14P-SHARED exFAT 外置卷同步实验状态。"""
from __future__ import annotations
import argparse, json, shutil
from pathlib import Path

EXCLUDED = {'smbios.json', 'local', 'evidence', 'bin', 'lkg', 'windows-preflight', 'g0'}

def copy_filtered(src, dst):
    for path in src.rglob('*'):
        rel = path.relative_to(src)
        if any(part in EXCLUDED for part in rel.parts): continue
        out = dst / rel
        if path.is_dir(): out.mkdir(parents=True, exist_ok=True)
        elif path.is_file(): out.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(path, out)

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('direction', choices=('push','pull'))
    ap.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument('--shared', type=Path, required=True, help='已挂载的 T14P-SHARED/t14p/state 目录')
    ap.add_argument('--execute', action='store_true')
    a = ap.parse_args(argv); local = a.root / 'state'; shared = a.shared
    source, target = (local, shared) if a.direction == 'push' else (shared, local)
    meta = json.loads((source/'state.json').read_text(encoding='utf-8'))
    config = json.loads((a.root/'config/loop.json').read_text(encoding='utf-8'))
    if meta.get('schema') != 1 or meta.get('device') != config.get('device') or meta.get('current_gate') not in config.get('gates', []): raise ValueError('状态不属于本机实验')
    if not a.execute: print(f'DRY RUN：{a.direction} {source} -> {target}'); return 0
    target.mkdir(parents=True, exist_ok=True)
    if a.direction == 'pull' and local.exists():
        backup = a.root/'backups'/f'state-before-pull-{meta.get("attempt_seq", "unknown")}'; backup.mkdir(parents=True, exist_ok=True); copy_filtered(local, backup)
    copy_filtered(source, target); print(f'{a.direction.upper()} 完成：{source} -> {target}'); return 0

if __name__ == '__main__':
    try: raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as exc: print(f'同步失败：{exc}'); raise SystemExit(2)
