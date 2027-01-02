"""改动前保留上一份完整工作区 EFI 和部署件。实体引导卷仍须另做跨物理盘快照。"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FILES = ('config.plist', 'smbios.json', 'T14p-21RU-Tahoe-EFI.zip', 'T14p-21RU-Tahoe-EFI.zip.sha256')


def default_root():
    # WSL 下不能把未挂载的 /mnt/e 当作外置盘。Windows 和 WSL 都要求备份根目录已存在。
    if platform.system() == 'Windows':
        return Path('E:/EFI_Backups')
    if 'microsoft' in platform.release().lower():
        if not Path('/mnt/e').is_mount():
            raise ValueError('E 盘未挂载，拒绝覆盖已有 EFI')
        return Path('/mnt/e/EFI_Backups')
    return Path.home() / 'EFI_Backups'


def hashes(folder):
    items = {}
    for p in sorted(folder.rglob('*')):
        if p.is_symlink() or getattr(p, 'is_junction', lambda: False)():
            raise ValueError('备份来源包含链接 ' + str(p))
        if p.is_file():
            with p.open('rb') as f:
                items[p.relative_to(folder).as_posix()] = hashlib.sha256(f.read()).hexdigest()
    return items


def preserve(efi, deploy, root=None, reason='before-build', identity=None):
    root = root or default_root()
    if (root.name != 'EFI_Backups' or not root.is_dir() or root.resolve() != root.absolute()
            or root.resolve().is_relative_to(efi.resolve()) or efi.is_symlink()):
        raise ValueError('无法确认 EFI_Backups 备份位置')
    manifest = hashes(efi)
    if not {'BOOT/BOOTx64.efi', 'OC/config.plist', 'OC/OpenCore.efi'} <= manifest.keys():
        raise ValueError('原 EFI 不完整，停止覆盖')
    sources = {name: deploy / name for name in FILES} if deploy.exists() else {}
    if any(not f.is_file() or f.is_symlink() for f in sources.values()):
        raise ValueError('部署件不完整')
    when = datetime.now(timezone.utc)
    folder = root / '21RU'
    folder.mkdir(exist_ok=True)
    if folder.resolve() != folder.absolute():
        raise ValueError('备份路径被替换')
    tmp = Path(tempfile.mkdtemp(dir=folder, prefix='.pending-'))
    shutil.copytree(efi, tmp / 'EFI', symlinks=True)
    for name, f in sources.items():
        shutil.copyfile(f, tmp / name)
    # 清单涵盖工作区 EFI 和当时的部署文件，允许二者处于不同迭代，但均需逐文件相同。
    expected = {'EFI/' + k: v for k, v in manifest.items()}
    for name, f in sources.items():
        with f.open('rb') as stream:
            expected[name] = hashlib.sha256(stream.read()).hexdigest()
    if hashes(tmp) != expected or hashes(efi) != manifest:
        raise ValueError('备份逐文件核对失败，保留现场')
    receipt = dict(time=when.isoformat(), source=str(efi.resolve()), reason=reason, files=expected, identity=identity)
    (tmp / 'receipt.json').write_text(json.dumps(receipt, indent=2, ensure_ascii=False), 'utf8')
    if json.loads((tmp / 'receipt.json').read_bytes()) != receipt:
        raise ValueError('备份回执写入失败')
    dest = folder / (when.strftime('%Y%m%d-%H%M%S-%fZ-') + reason)
    tmp.rename(dest)
    print('已验证 EFI 备份', dest, len(expected))
    return dest
