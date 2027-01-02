"""可选的 Tahoe 登录采证任务：仅安装到当前用户，下次登录生效，不安装系统级看门狗。"""
import argparse
import os
from pathlib import Path
import platform
import plistlib
import sys

ROOT = Path(__file__).resolve().parents[1]


def render(template):
    # 用 plistlib 处理空格、中文及 XML 特殊字符；脚本始终使用本机工作副本，不能从共享盘运行。
    job = plistlib.loads(template.read_bytes())
    script = job['ProgramArguments'][1].replace('@REPO@', str(ROOT))
    if not Path(script).is_file():
        raise ValueError('缺少登录脚本：' + script)
    job['ProgramArguments'][1] = script
    for key in ('StandardOutPath', 'StandardErrorPath'):
        job[key] = job[key].replace('@REPO@', str(ROOT))
    job['EnvironmentVariables'] = {'T14P_PYTHON': sys.executable}
    return plistlib.dumps(job)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true', help='确认安装到当前用户的 LaunchAgents，默认只校验模板')
    args = parser.parse_args()
    folder = Path.home() / 'Library/LaunchAgents'
    jobs = {folder / t.name: render(t) for t in (ROOT / 'macos/launchd').glob('com.t14p.loop.*.plist')}
    if len(jobs) != 3:
        sys.exit('登录任务数量不符')
    if not args.install:
        print('三个登录任务模板校验通过，未安装。')
        return
    if platform.system() != 'Darwin' or not platform.release().startswith('25.') or os.getuid() == 0:
        sys.exit('仅允许在 Tahoe 下用当前普通用户安装。')
    if ROOT.is_relative_to('/Volumes/T14P-SHARED') or any(p.exists() for p in jobs):
        sys.exit('请使用本机工作副本；已有同名任务时请先手动检查和备份。')
    os.umask(0o077)
    folder.mkdir(parents=True, exist_ok=True)
    (ROOT / 'state/local/logs').mkdir(parents=True, exist_ok=True)
    for path, data in jobs.items():
        with path.open('xb') as f:
            f.write(data)
        print(path)


if __name__ == '__main__':
    main()
