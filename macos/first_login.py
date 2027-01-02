"""Finder 启动入口。普通用户检查通过后才显示实验按钮，恢复不依赖可用的加速驱动。"""
import os
from pathlib import Path
import subprocess
import sys

RES = Path(os.environ['RESOURCEPATH']).resolve()
sys.dont_write_bytecode = True
os.environ['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'


def dialog(message, action=None):
    # 系统对话框通过 argv 接收文字，避免把路径、设备名和错误输出解释成脚本。
    code = '''on run argv
        set choices to {"关闭"}
        if (count of argv) is 2 then set choices to {"关闭", item 2 of argv}
        return button returned of (display dialog (item 1 of argv) with title "T14p · macOS Tahoe" buttons choices default button "关闭")
    end run'''
    args = ['/usr/bin/osascript', '-e', code, '--', message]
    if action:
        args.append(action)
    # Finder 启动的环境可能没有 UTF-8 locale，osascript 返回的中文按钮曾按 ASCII 解码失败。
    return subprocess.check_output(args, text=True, encoding='utf-8', errors='strict').strip() == action


def authorize(action):
    # 仅调用系统授权界面。参数是固定操作及绝对路径，逐项引用。密码始终由系统处理。
    code = '''on run argv
        set cmd to "/usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin HOME=/var/root LANG=en_US.UTF-8"
        repeat with arg in argv
            set cmd to cmd & " " & quoted form of (contents of arg)
        end repeat
        with timeout of 3600 seconds
            return do shell script cmd with administrator privileges
        end timeout
    end run'''
    args = [str(RES / 'bin/python3.13'), '-I', '-B', str(RES / 'tools/graphics_macos.py'), action, '--execute']
    if action == 'install':
        args.append('--experimental-25G450')
    # 解压缓存、重签大体积 LLVM 并逐文件回读，软件合成下会超过 do shell script 的默认超时。
    result = subprocess.run(['/usr/bin/osascript', '-e', code, '--', *args], text=True,
                            encoding='utf-8', errors='strict', capture_output=True, timeout=3700)
    dialog((result.stderr or result.stdout).strip()[-900:] or '请查看本机图形日志。')


def start():
    if os.getuid() == 0:
        raise ValueError('请从 Finder 打开助手，操作系统会在需要时请求授权。')
    # 来自仅读可移动介质时也不需要安装 CLT。把回执留在当前用户目录，绝不自动晋升 G1。
    sys.path.insert(0, str(RES / 'tools'))
    import graphics_macos as g
    import json
    import time
    manifest = g.validate(RES)
    status = Path('/Library/LaunchDaemons') / g.JOB.name
    if status.exists() or (g.STATE / 'current.json').exists():
        if dialog('已有图形实验记录。保留当前设置无需操作。恢复会先备份当前 EFI，再还原基础显示和系统保护配置。请保持原引导 U 盘连接。', '恢复基础显示'):
            authorize('restore')
        return
    g.machine(manifest)
    report = g.desktop()
    logs = Path.home() / 'Library/Logs/T14p'
    logs.mkdir(parents=True, exist_ok=True)
    (logs / ('G1-' + str(time.time_ns()) + '.json')).write_text(json.dumps(report, indent=2, ensure_ascii=False), 'utf8')
    if dialog('基础桌面和离线包检查通过。关闭即可继续使用基础显示。' + chr(10) * 2 +
              '仅在多次正常启动并备好救援盘后试用。25G450 加速未经本机验证，会放宽 SIP 和 AMFI，可能黑屏或卡死。' +
              '请保持独立引导 U 盘连接。助手会在 Tahoe 数据卷备份 EFI，安装 Metal 组件并更新该 U 盘。', '启用实验加速'):
        authorize('install')


def main():
    # 导入文件用于测试时不能启动 macOS 检查；py2app 仍以 __main__ 执行同一入口。
    try:
        start()
    except Exception as error:
        try:
            dialog('检查未通过。' + str(error)[:800])
        except Exception as dialog_error:
            # 图形环境完全不可用时至少留下能复制出来的原因，不把二次异常发到未知界面。
            log = Path.home() / 'Library/Logs/T14p'
            log.mkdir(parents=True, exist_ok=True)
            (log / 'app-error.log').write_text(
                '主检查错误：' + repr(error) + chr(10) + '提示框错误：' + repr(dialog_error) + chr(10),
                encoding='utf-8')
            raise


if __name__ == '__main__':
    main()
