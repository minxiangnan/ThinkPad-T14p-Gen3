#!/usr/bin/env python3
"""校验本机采集目录并提交推送到 origin/main；不依赖 PowerShell。"""
from __future__ import annotations
import argparse, re, subprocess
from pathlib import Path

def run(root, *args):
    p=subprocess.run(['git','-C',str(root),*args], text=True, capture_output=True)
    if p.returncode: raise RuntimeError(p.stderr.strip() or 'git 命令失败')
    return p.stdout

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]); a=ap.parse_args(argv); root=a.root.resolve(); dump=root/'t14p-dump'
    if not (root/'.git').is_dir() or not (dump/'report.txt').is_file(): raise RuntimeError('缺少 Git 工作区或采集报告')
    if run(root,'branch','--show-current').strip()!='main': raise RuntimeError('只能在 main 推送')
    run(root,'pull','--ff-only','--no-tags','origin','main'); run(root,'add','--','t14p-dump')
    diff=subprocess.run(['git','-C',str(root),'diff','--cached','--quiet','--','t14p-dump'])
    if diff.returncode: run(root,'commit','-m','更新本机 T14p 硬件采集与固件记录')
    run(root,'push','origin','HEAD:main'); remote=run(root,'ls-remote','origin','refs/heads/main').split()[0]; local=run(root,'rev-parse','HEAD').strip()
    if remote!=local: raise RuntimeError('远端 main 哈希核对失败')
    print(f'已推送：{local}')

if __name__=='__main__':
    try: main()
    except (OSError,RuntimeError) as exc: print(f'推送失败：{exc}'); raise SystemExit(2)
