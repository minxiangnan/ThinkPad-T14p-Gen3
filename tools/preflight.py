"""本机首装部署预检：重建安全版并逐文件验证；只在显式要求时生成本地私人包。"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import build_efi
import verify
import xe_app


def digest(stream):
    # FAT32 回读和 ZIP 验证都按块计算，文件大小不决定峰值内存。
    checksum = hashlib.sha256()
    with stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def files(folder):
    result = {}
    # 不沿符号链接或 Windows 目录联接读取其他目录；放进 ZIP 的文件必须全部在校验清单中。
    def walk(path):
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise ValueError('EFI 内不能有链接')
        if path.is_dir():
            for child in sorted(path.iterdir()):
                walk(child)
        elif path.is_file():
            result[path.relative_to(folder).as_posix()] = digest(path.open('rb'))
        else:
            raise ValueError('缺失或非法的 EFI 文件')
    walk(folder)
    return result


def checked_table(root):
    state = root / 'state'
    metadata = json.loads((state / 'state.json').read_bytes())
    g0 = metadata.get('lkg', {}).get('G0')
    if not g0 or metadata['gates']['G0'] != 'passed':
        raise ValueError('请先通过 hackctl 验收并晋升 G0')
    dump = state / 'g0'
    hashes = verify.windows_evidence(dump)
    if hashes != json.loads((dump / 'windows-evidence.json').read_bytes()):
        raise ValueError('原始实采摘要已变化')
    # 用晋升时的不可变副本交叉核对，防止改写实采后仅重算一份新摘要就通过。
    saved = {item['path']: item['sha256'] for item in g0['files']}
    entry = state / 'lkg/G0' / g0['attempt'] / 'files'
    for name, sha in hashes.items():
        rel = 'state/g0/' + name
        if saved.get(rel) != sha or digest((entry / rel).open('rb')) != sha:
            raise ValueError('实采数据与 G0 晋升副本不符：' + name)
    return verify.host_table(dump)[1]


def check(root, candidate, staged=None):
    efi = root / 'dist/EFI'
    if candidate.absolute() != efi or efi.resolve() != efi:
        raise ValueError('仅接受本仓库唯一的 dist/EFI，不接受旧候选、预览、实验版或链接')
    table = checked_table(root)
    identity = build_efi.checked_identity(root / 'state/smbios.json', local_json=True)
    if build_efi.saved_identity(efi / 'OC/config.plist') != identity:
        raise ValueError('预览或身份不匹配，拒绝部署')
    # 唯一 dist/EFI 按本机基础桌面和关闭的 XeGfx 驱动重建，不接受阶段目录。
    options = SimpleNamespace(smbios=True, graphics=False)
    with tempfile.TemporaryDirectory(dir=root / 'dist') as tmp:
        build_efi.build(Path(tmp), options, table, identity, [])
        expected = files(Path(tmp) / 'EFI')
    if files(efi) != expected:
        raise ValueError('唯一 dist/EFI 与本机重建结果不一致')
    if staged is not None and files(staged) != expected:
        raise ValueError('外置盘暂存副本逐文件回读失败，不能切换')
    return expected


def package(efi, expected):
    # 独立目录避免覆盖既有安装包。诊断脚本放卷根，不放进 EFI 或 Apple 恢复目录。
    out = Path(tempfile.mkdtemp(prefix='T14p-21RU-safe-', dir=efi.parent))
    path = out / 'T14p-21RU-Tahoe-EFI-private.zip'
    script = ROOT / 'tools/recovery_network.sh'
    manifest = {'EFI/' + name: sha for name, sha in expected.items()}
    manifest[script.name] = digest(script.open('rb'))
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        archive = Path(tmp) / path.name
        with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as z:
            for f in sorted(efi.rglob('*')):
                z.write(f, f.relative_to(efi.parent).as_posix())
            z.write(script, script.name)
            manifest.update(xe_app.write_app(z, efi, expected, build_efi.fetch('OpenCore')))
        with zipfile.ZipFile(archive) as z:
            if (len(z.namelist()) != len(set(z.namelist())) or
                    {n: digest(z.open(n)) for n in z.namelist() if not n.endswith('/')} != manifest):
                raise ValueError('私人包回读与校验清单不符')
            for name in ('T14p.app/Contents/MacOS/T14p', xe_app.RES + 'bin/python3.13', xe_app.RES + 'ocvalidate'):
                if not (z.getinfo(name).external_attr >> 16) & 0o111:
                    raise ValueError('应用缺少执行权限 ' + name)
            if archive.stat().st_size >= 100 * 1024**2:
                raise ValueError('部署包超过 GitHub 单文件上限')
        archive.rename(path)
    sha = digest(path.open('rb'))
    path.with_suffix('.zip.sha256').write_text(f'{sha}  {path.name}\n', encoding='ascii')
    print('本机部署包已核验，按 AGENTS.md 同步到 deploy/21RU/：', path, sha)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, default=ROOT / 'dist/EFI')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--staged', type=Path, help='外置盘上的 EFI 暂存目录，只读回查')
    mode.add_argument('--package', action='store_true', help='生成已校验的私人部署 ZIP，不含 Apple 恢复镜像')
    args = parser.parse_args()
    with build_efi.build_lock():
        expected = check(ROOT, args.candidate, args.staged)
        print('安全版逐文件校验通过：', len(expected))
        if args.package:
            package(args.candidate, expected)


if __name__ == '__main__':
    try:
        main()
    except (OSError, KeyError, ValueError, TypeError) as exc:
        print('预检未通过：', exc, file=sys.stderr)
        sys.exit(2)
