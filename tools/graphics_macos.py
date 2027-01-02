"""21RU 专用，离线安装与回退。仅命令行显式 --execute 或助手授权后写入。"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify
import xe_config
import xe_disk as disk

RES = Path(__file__).resolve().parents[1]
DATA = Path('/System/Volumes/Data')
STATE = Path('/Library/Application Support/T14pGraphics')
GPU = Path('/Library/GPUBundles')
LABEL = 'io.github.t14p.graphics-watchdog'
JOB = Path('/Library/LaunchDaemons') / (LABEL + '.plist')
ITEMS = ('XeMTLDriver.bundle', 'xemtl', 'xemtl-allow.txt', '.xemtl-no-pageoff')
METAL = 'Metal.tar.xz'
PYTHON = 'bin/python3.13'
SCRIPT = 'tools/graphics_macos.py'


def run(*args, timeout=60):
    # 系统命令的输出始终按 UTF-8 解释，不受从 Finder 继承的 shell locale 影响。
    return subprocess.check_output(args, timeout=timeout, stderr=subprocess.STDOUT).decode('utf-8', 'replace').strip()


def checked(path, digest):
    if path.is_symlink() or not path.is_file() or disk.sha(path) != digest:
        raise ValueError('离线文件损坏或缺失 ' + str(path))


def relative(name):
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or not p.parts or str(p) != name or chr(92) in name:
        raise ValueError('非法包路径 ' + name)
    return p


def validate(res):
    data = json.loads((res / 'manifest.json').read_bytes())
    if data['schema'] != 1 or not {METAL, PYTHON, SCRIPT, 'ocvalidate'} <= data['files'].keys():
        raise ValueError('缺少离线组件清单')
    for name, digest in data['files'].items():
        path = res / relative(name)
        if path.resolve() != path:
            raise ValueError('离线包内不允许链接')
        checked(path, digest)
    return data


def machine(manifest):
    # 核对同一 PCI 节点的一对 ID，并绑定本机 OpenCore UUID，不依赖可变的显示名称或磁盘号。
    if (platform.system() != 'Darwin' or not platform.release().startswith('25.')
            or platform.machine() != 'x86_64' or run('/usr/bin/sw_vers', '-buildVersion') != '25G450'
            or run('/usr/bin/sw_vers', '-productVersion') != '26.7.5'):
        raise ValueError('本次离线实验仅适用于 Intel Tahoe 26.7.5 (25G450)')
    def registry(kind):
        return plistlib.loads(subprocess.check_output(['/usr/sbin/ioreg', '-a', '-r', '-d', '1', '-c', kind], timeout=20))
    # 25G450 实测 IOPlatformUUID 与 OpenCore 的 SystemUUID 不同，保留精确白名单并同时核对序列号。
    machine_info = registry('IOPlatformExpertDevice')[0]
    if (machine_info['IOPlatformUUID'].upper() not in (manifest['uuid'].upper(), '843B3E34-5A14-5134-B5C3-610CE88EF9A2')
            or machine_info['IOPlatformSerialNumber'] != manifest['serial']):
        raise ValueError('启动身份不是本机 21RU')
    if not any(d.get('vendor-id') == bytes.fromhex('86800000') and d.get('device-id') == bytes.fromhex('517d0000')
               for d in registry('IOPCIDevice')):
        raise ValueError('找不到本机 Intel Arc 130T')


def desktop():
    # 用空目录运行，拒绝读取用户工作区的人工豁免。WindowServer 在登录窗口也可能存在。
    with tempfile.TemporaryDirectory() as tmp:
        report = verify.run_gate(root=tmp, gate='G1')
    if (report['verdict'] != 'PASS' or any(c['manual'] for c in report['checks'] if c['required'])
            or os.stat('/dev/console').st_uid < 501):
        raise ValueError('需要在已登录的基础桌面通过 G1 检查 ' + ', '.join(report['blocking_failures']))
    return report


def unpack(archive, stage, count):
    # 只落普通文件，不使用 tar 的属主、权限或链接。缓存目录和二进制分开设置权限。
    seen = set()
    with tarfile.open(archive, 'r|xz') as tar:
        for m in tar:
            name = relative(m.name)
            if not m.isfile() or name.parts[0] not in ITEMS or name in seen:
                raise ValueError('未知或重复组件 ' + m.name)
            seen.add(name)
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as out:
                shutil.copyfileobj(tar.extractfile(m), out)
            dest.chmod(0o755 if name.suffix == '.dylib' or name.name in ('air-opt', 'XeMTLDriver') else 0o644)
    if len(seen) != count or set(p.name for p in stage.iterdir()) != set(ITEMS):
        raise ValueError('图形组件不完整')
    bundle = stage / ITEMS[0] / 'Contents'
    info = plistlib.loads((bundle / 'Info.plist').read_bytes())
    if info['CFBundleExecutable'] != 'XeMTLDriver' or not (bundle / 'MacOS/XeMTLDriver').is_file():
        raise ValueError('Metal 驱动元数据错误')
    cache = stage / 'xemtl/aircache'
    cache.mkdir()
    cache.chmod(0o1777)


def sign(stage):
    bundle = stage / ITEMS[0]
    run('/usr/bin/codesign', '--force', '--deep', '--sign', '-', bundle)
    for file in (bundle, *sorted((stage / 'xemtl').glob('*.dylib')), stage / 'xemtl/air-opt'):
        run('/usr/bin/codesign', '--verify', '--strict', file)


def save(path, data):
    # 状态先落盘，再移动用户态文件或发布引导配置。掉电后重试只处理有记录的对象。
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(json.dumps(data, sort_keys=True).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def check_state():
    if STATE.parent.resolve() != STATE.parent or STATE.parent.stat().st_uid != 0:
        raise ValueError('系统应用支持目录异常')
    for path in (STATE, GPU, JOB.parent):
        if path.resolve() != path or (path.exists() and (path.stat().st_uid or path.stat().st_mode & 0o022)):
            raise ValueError('系统目录权限异常 ' + str(path))
    if (STATE / 'installed').exists():
        raise ValueError('存在旧版 AuxKC 安装记录，不能与 EFI 注入混装')


def active_manifest(safe, digest):
    return {**safe, disk.CONFIG: digest}


def stage_runtime(work, manifest):
    # 看门狗必须独立于可移除介质。只复制清单明确列出的运行库，不从用户路径执行开机任务。
    dest = work / 'runtime'
    for name, digest in manifest['files'].items():
        if not name.startswith(('lib/', 'tools/', 'bin/')):
            continue
        path = dest / relative(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(RES / name, path)
        path.chmod(0o755 if name == PYTHON else 0o644)
        checked(path, digest)
    # 临时目录默认 0700，用户态组件发布后必须能被 WindowServer 和普通应用读取。
    job = dict(Label=LABEL, RunAtLoad=True, ProcessType='Background',
               ProgramArguments=[str(dest / PYTHON), '-I', '-B', str(dest / SCRIPT), 'watch', '--execute'],
               StandardOutPath=str(work / 'watch.log'), StandardErrorPath=str(work / 'watch.log'))
    path = work / JOB.name
    path.write_bytes(plistlib.dumps(job))
    path.chmod(0o644)
    return path


def owned(path):
    # 只收回本事务创建的对象，避免把后来替换的同名文件当成可移除的驱动。
    if path.is_symlink():
        raise ValueError('同名路径已替换为链接 ' + str(path))
    return path.stat().st_ino


def rollback(work, receipt, efi, confirm):
    safe = receipt['safe']
    prior = work / 'before/EFI'
    meta = json.loads((work / 'before/receipt.json').read_bytes())
    if (meta['identity'] != receipt['identity'] or meta['files'] != safe or disk.tree(prior) != safe):
        raise ValueError('快照身份或摘要不符，停止回退')
    active = active_manifest(safe, receipt['active'])
    current = disk.tree(efi)
    if current == active:
        # 回退也是一次实体写入。另存实验现场，避免将已变化的配置静默覆盖。
        folder = work / ('attempt-' + str(time.time_ns()))
        disk.snapshot(efi, folder, receipt['identity'], active, confirm)
        disk.publish(efi, active, safe, (prior / disk.CONFIG).read_bytes(), confirm)
    elif current != safe:
        raise ValueError('引导盘已被其他操作修改，保留快照并停止')
    confirm()
    removed = work / 'removed'
    removed.mkdir(exist_ok=True)
    # 先核实全部对象，再移动。保留看门狗到最后，回退中途断电后仍有重试入口。
    pending = []
    for name, inode in receipt['owned'].items():
        if name not in (*ITEMS, JOB.name):
            raise ValueError('回执包含未知对象')
        path = JOB if name == JOB.name else GPU / name
        if os.path.lexists(path):
            if owned(path) != inode or (removed / name).exists():
                raise ValueError('同名文件所有者变化，停止移动 ' + name)
            pending.append(path)
    for path in sorted(pending, key=lambda p: p == JOB):
        path.rename(removed / path.name)
    (STATE / 'current.json').unlink()
    print('已恢复基础显示，保留日志和快照。请从同一 U 盘重启。')


def install(manifest, efi, identity, confirm):
    pointer = STATE / 'current.json'
    if pointer.exists():
        raise ValueError('已有实验记录，请检查状态或回退')
    for path in (JOB, *(GPU / n for n in ITEMS), *(Path('/Library/Extensions') / (k + '.kext') for k in xe_config.KEXTS)):
        if os.path.lexists(path):
            raise ValueError('拒绝覆盖同名组件 ' + str(path))
    if shutil.disk_usage(STATE).free < 2 * 1024**3:
        raise ValueError('Tahoe 数据卷可用空间不足 2 GiB')
    backups = STATE / 'EFI_Backups'
    backups.mkdir(mode=0o700, exist_ok=True)
    if backups.resolve() != backups or backups.stat().st_dev != DATA.stat().st_dev:
        raise ValueError('EFI_Backups 必须在独立的系统数据卷上')
    work = Path(tempfile.mkdtemp(prefix='trial-' + str(time.time_ns()) + '-', dir=backups))
    if work.stat().st_dev != DATA.stat().st_dev:
        raise ValueError('快照目录不在独立的 Tahoe 数据卷')
    safe = manifest['efi']
    disk.snapshot(efi, work / 'before', identity, safe, confirm)
    cfg = xe_config.accelerated(plistlib.loads((work / 'before/EFI' / disk.CONFIG).read_bytes()))
    config = plistlib.dumps(cfg, sort_keys=False)
    if hashlib.sha256(config).hexdigest() != manifest['active']:
        raise ValueError('图形配置无法复现')
    candidate = work / 'config.plist'
    candidate.write_bytes(config)
    run(RES / 'ocvalidate', candidate)
    stage = work / 'stage'
    stage.mkdir()
    payload = work / METAL
    shutil.copyfile(RES / METAL, payload)
    checked(payload, manifest['files'][METAL])
    unpack(payload, stage, manifest['metal_files'])
    sign(stage)
    job = stage_runtime(work, manifest)
    # 在改动系统之前实际运行看门狗所用的隔离解释器，确认复制后的标准库及依赖均能加载。
    run(work / 'runtime' / PYTHON, '-I', '-B', work / 'runtime' / SCRIPT, '--help')
    receipt = dict(trial=work.name, safe=safe, active=manifest['active'], identity=identity,
                   metal=manifest['files'][METAL], owned={}, phase='installing')
    GPU.mkdir(exist_ok=True)
    save(pointer, receipt)
    try:
        for name in (JOB.name, *ITEMS):
            src = job if name == JOB.name else stage / name
            dest = JOB if name == JOB.name else GPU / name
            if os.path.lexists(dest):
                raise ValueError('目标已被其他进程占用 ' + str(dest))
            receipt['owned'][name] = owned(src)
            save(pointer, receipt)
            src.rename(dest)
        run('/usr/bin/codesign', '--verify', '--strict', GPU / ITEMS[0])
        receipt['phase'] = 'armed'
        save(pointer, receipt)
        disk.publish(efi, safe, active_manifest(safe, manifest['active']), config, confirm)
    except BaseException:
        rollback(work, receipt, efi, confirm)
        raise
    print('离线部署完毕。保存工作后从同一 U 盘重启，保留 U 盘连接以便自动回退。')


def progress(last, pid, flips, ready):
    # 同一 WindowServer 连续两次递增才算有进展，静止的正数和重启后的旧计数均不算。
    if not ready or not pid.isdigit() or flips <= 0:
        return ('', 0, 0)
    return (pid, flips, last[2] + 1 if last[0] == pid and flips > last[1] else 1)


def watch(work, receipt):
    if receipt['phase'] == 'installing':
        return True
    if receipt['phase'] != 'armed':
        return False
    last = ('', 0, 0)
    end = time.monotonic() + 180
    while time.monotonic() < end:
        try:
            ready = run('/usr/sbin/sysctl', '-n', 'debug.xegfxaccel_boot', timeout=4) == '2'
            pid = run('/usr/bin/pgrep', '-x', 'WindowServer', timeout=4)
            flips = int(run('/usr/sbin/sysctl', '-n', 'debug.xegfxaccel_iop_xe_flips', timeout=4))
            last = progress(last, pid, flips, ready)
            if last[2] >= 3:
                receipt['phase'] = 'flipping'
                save(STATE / 'current.json', receipt)
                print('检测到持续翻转，仍需实测 Metal 和刷新率')
                return False
        except (ValueError, OSError, subprocess.SubprocessError):
            last = ('', 0, 0)
        time.sleep(3)
    # 自动撤销前先采证。失败也保留原因，不强制重启，以免丢失工作。
    try:
        run('/bin/bash', work / 'runtime/tools/collect_macos.sh', timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        print('日志采集失败', exc)
    return True


def current():
    receipt = json.loads((STATE / 'current.json').read_bytes())
    name = relative(receipt['trial'])
    if len(name.parts) != 1 or not name.name.startswith('trial-'):
        raise ValueError('实验回执路径错误')
    return STATE / 'EFI_Backups' / name, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('install', 'restore', 'watch', 'check'))
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--experimental-25G450', action='store_true')
    a = parser.parse_args()
    if platform.system() != 'Darwin' or not platform.release().startswith('25.'):
        raise ValueError('只能在 Tahoe 内运行')
    os.environ['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'
    os.umask(0o022)
    if a.action == 'install' and a.execute and not a.experimental_25G450:
        raise ValueError('未确认 25G450 图形实验')
    if a.action in ('check', 'install'):
        manifest = validate(RES)
        machine(manifest)
        desktop()
        if a.action == 'check':
            print('离线组件、本机身份和基础桌面检查通过。')
            return
    if not a.execute:
        print('仅预演，未挂载或修改磁盘')
        return
    if os.geteuid() != 0:
        raise ValueError('需要管理员授权')
    import fcntl
    check_state()
    # 允许普通账户判断是否有待恢复回执；子目录和回执仍为 0700 / 0600，仅 root 能读取。
    STATE.mkdir(mode=0o711, exist_ok=True)
    with (STATE / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if a.action == 'install':
            if (STATE / 'current.json').exists():
                work, receipt = current()
                if receipt['phase'] == 'installing':
                    raise ValueError('上次安装中断，请先回退')
                if manifest['files'][METAL] != receipt['metal'] or manifest['active'] != receipt['active']:
                    raise ValueError('组件版本已变化，请先恢复基础显示')
                with disk.mounted(receipt['identity']) as (efi, _, confirm):
                    if disk.tree(efi) != active_manifest(receipt['safe'], receipt['active']):
                        raise ValueError('引导配置已变化，请先回退')
                    for n, ino in receipt['owned'].items():
                        if owned(JOB if n == JOB.name else GPU / n) != ino:
                            raise ValueError('组件已变化 ' + n)
                    run('/usr/bin/codesign', '--verify', '--strict', GPU / ITEMS[0])
                print('当前版本已安装，跳过重复写入')
                return
            with disk.mounted() as args:
                install(manifest, *args)
        else:
            work, receipt = current()
            if a.action == 'watch' and not watch(work, receipt):
                return
            with disk.mounted(receipt['identity']) as (efi, _, confirm):
                rollback(work, receipt, efi, confirm)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        sys.exit('操作停止，请核实日志及当前引导配置。' + str(error))
