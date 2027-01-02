"""Windows 负责物理采集和核验，Ubuntu WSL 只对仓库中的原始固件做离线构建。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import verify


def prepare(source=None):
    # 不把旧版 acpi-out、身份、采集脚本或分析报告导入正式状态库；只拷贝明确的原始输入。
    state = ROOT / 'state'
    state.mkdir(exist_ok=True)
    dest = state / 'g0'
    if dest.exists():
        raise ValueError('已有 state/g0，禁止覆盖。复用现有采集时省略 --capture 或 --snapshot。')
    with tempfile.TemporaryDirectory(dir=state) as temp:
        work = Path(temp) / 'g0'
        work.mkdir()
        if source:
            for name in verify.windows_evidence(source):
                path = work / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes((source / name).read_bytes())
        else:
            sys.path.insert(0, str(ROOT / 'windows'))
            from capture_host import capture
            capture(work)
        (work / 'windows-evidence.json').write_text(json.dumps(verify.windows_evidence(work), indent=2), encoding='utf-8')
        check(work)
        work.rename(dest)


def check(dump):
    report = verify.run_gate(root=ROOT, gate='G0', dump_dir=dump)
    if report['verdict'] != 'PASS' or any(c['manual'] for c in report['checks'] if c['required']):
        raise ValueError('G0 未通过：' + ', '.join(report['blocking_failures']))
    verify.host_table(dump)
    print('G0 实采输入与原仓库固件匹配；尚不代表 Tahoe 已启动。', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--capture', action='store_true', help='首次从 Windows 物理机采集')
    group.add_argument('--snapshot', type=Path, help='首次导入本机已有的 host-* 快照')
    parser.add_argument('--check-only', action='store_true', help='仅核验实采，不构建 EFI')
    args = parser.parse_args()
    if args.capture or args.snapshot:
        prepare(args.snapshot)
    else:
        check(ROOT / 'state/g0')
    if args.check_only:
        return
    # 不把 Windows 路径拼接进 shell。WSL 继承仓库工作目录，只执行本仓库固定入口。
    identity = ROOT / 'state/smbios.json'
    if not identity.is_file():
        raise ValueError('缺少本机私人身份，拒绝自动换号')
    command = ['wsl.exe', '-d', 'Ubuntu', '--exec', '/usr/bin/python3', '-I', '-B', '-c',
               'import sys,runpy;sys.path.insert(0,"tools");runpy.run_path("tools/build_efi.py",run_name="__main__")',
               '--acpi', 't14p-dump/acpi', '--local-identity']
    subprocess.run(command, check=True, cwd=ROOT, env=dict(os.environ, MSYS2_ARG_CONV_EXCL='*'))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit('离线准备失败：' + str(exc))
