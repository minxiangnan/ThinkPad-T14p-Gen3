"""从 Apple 正式安装包提取已签名的 Intel Recovery，在 WSL 构造本地 USB 镜像。只处理普通文件。"""
import concurrent.futures
import copy
import hashlib
import io
import json
import lzma
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import preflight
import build_efi

CACHE = ROOT / '.cache/25G450-verified'
PKG = 'https://swcdn.apple.com/content/downloads/56/25/142-76409-A_12GDBACTIY/h1z8je5npxmtjlll9qr3pnc4gsm5b6dnmf/InstallAssistant.pkg'
# 只适用 Apple 产品 142-76409。偏移来自 XAR → SharedSupport.dmg → HFS+ → MobileAsset ZIP。
# 不凭目录名认定版本，最终映像和 140 块 Apple 签名表都必须与本机核实的 25G450 一致。
HASHES = {'BaseSystem.dmg': 'f9bc50fbfc50aeaba6b511a34304ca0d6001e42982f61020182fb69b75f0ef26',
          'BaseSystem.chunklist': '2c795740b09064a74cbd526aba4ed95c0f48cd7bf56b5cc271aec444e1152ee9'}
START, LENGTH, STEP = 6899103120, 892303736, 8388608
CHUNK_OFFSET = 18385895560


def fetch(offset, length):
    span = f'{offset}-{offset + length - 1}'
    request = urllib.request.Request(PKG, headers={'Range': 'bytes=' + span})
    with urllib.request.urlopen(request, timeout=90) as response:
        if response.status != 206 or response.headers['Content-Range'] != 'bytes ' + span + '/18389700804':
            raise ValueError('安装包范围或总长度不符')
        data = response.read(length + 1)
        if len(data) != length:
            raise ValueError('下载不完整 ' + span)
        return data


def blocks():
    # BXDIFF50 全量映像只有一个 pbzx 流。压缩帧可能跨 HTTP 分段，不允许猜测丢失的帧。
    carry = b''
    for i in range(0, LENGTH, STEP):
        part = CACHE / f'{i:04}.part'
        size = min(STEP, LENGTH - i)
        if not part.is_file() or part.stat().st_size != size:
            part.write_bytes(fetch(START + i, size))
        data = carry + part.read_bytes()
        pos = 0
        if i == 0:
            if data[:8] != b'BXDIFF50' or data[60:64] != b'pbzx':
                raise ValueError('Apple 恢复数据格式变化')
            pos = 72
        while pos + 16 <= len(data):
            raw, stored = struct.unpack_from('>QQ', data, pos)
            if not 0 < stored <= 2**21 or not 0 < raw <= 2**20:
                raise ValueError('非法恢复帧')
            if pos + 16 + stored > len(data):
                break
            yield raw, data[pos + 16:pos + 16 + stored]
            pos += 16 + stored
        carry = data[pos:]
    if carry:
        raise ValueError('恢复数据尾部不完整')


def decode(item):
    n, data = item
    if data.startswith(bytes.fromhex('fd377a585a00')):
        data = lzma.decompress(data, memlimit=128 * 1024**2)
    if len(data) != n:
        raise ValueError('恢复帧长度错误')
    return data


def recovery():
    import itertools
    import zlib
    CACHE.mkdir(parents=True, exist_ok=True)
    dmg, cnk = (CACHE / n for n in HASHES)
    if not cnk.exists():
        content = zlib.decompress(fetch(CHUNK_OFFSET, 5033), -15)
        if hashlib.sha256(content).hexdigest() != HASHES[cnk.name]:
            raise ValueError('签名清单版本不符')
        cnk.write_bytes(content)
    if not dmg.exists():
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            path = Path(tmp) / dmg.name
            with concurrent.futures.ThreadPoolExecutor(4) as pool, path.open('xb') as out:
                for group in itertools.batched(blocks(), 16):
                    for data in pool.map(decode, group):
                        out.write(data)
            if preflight.digest(path.open('rb')) != HASHES[dmg.name]:
                raise ValueError('恢复映像摘要不符，核查分段缓存')
            path.rename(dmg)
    for name, digest in HASHES.items():
        if preflight.digest((CACHE / name).open('rb')) != digest:
            raise ValueError('本地恢复文件不是 25G450 ' + name)
    # 用固定版本的官方工具验签，不允许优化模式省略其内部断言。
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(io.BytesIO(build_efi.fetch('OpenCore'))) as z:
        path = Path(tmp) / 'macrecovery.py'
        path.write_bytes(z.read('Utilities/macrecovery/macrecovery.py'))
        subprocess.run([sys.executable, '-I', '-B', '-c',
                        'import runpy,sys;runpy.run_path(sys.argv[1])["verify_image"](*sys.argv[2:])', path, dmg, cnk],
                       check=True, stdout=subprocess.DEVNULL)
    version = plistlib.loads(subprocess.check_output(['7z', 'e', '-so', dmg,
                                                     'Volume1/System/Library/CoreServices/SystemVersion.plist']))
    if (version['ProductVersion'], version['ProductBuildVersion']) != ('26.7.5', '25G450'):
        raise ValueError('Recovery 内部版本不匹配')
    print('已验证 Tahoe 26.7.5 (25G450) 签名、分块和系统内部版本', flush=True)


def image():
    # 不接受设备或自定义输出路径。sgdisk 和 mtools 只接触新建的本地临时文件。
    if not sys.platform.startswith('linux') or not all(shutil.which(t) for t in ('sgdisk', 'mformat', 'mcopy', '7z')):
        raise ValueError('请在 Ubuntu WSL 中安装 gdisk、mtools 和 7zip 后运行')
    package = ROOT / 'deploy/21RU/T14p-21RU-Tahoe-EFI.zip'
    if preflight.digest(package.open('rb')) != package.with_suffix('.zip.sha256').read_text().split()[0]:
        raise ValueError('部署包摘要错误')
    recovery()
    result = ROOT / 'dist/T14p-21RU-Tahoe-25G450-Recovery.img'
    if result.exists():
        raise ValueError('已有恢复盘镜像，先保留上一版再构建')
    with build_efi.build_lock(), tempfile.TemporaryDirectory(dir=result.parent) as tmp:
        expected = preflight.check(ROOT, ROOT / 'dist/EFI')
        base = Path(tmp)
        raw = base / result.name
        with raw.open('xb') as f:
            f.truncate(2 * 1024**3)
        subprocess.run(['sgdisk', '-o', '-n', '1:2048:+200M', '-t', '1:ef00', '-n', '2:0:0', '-t', '2:0700', raw], check=True)
        # 第二个分区起点为 2048 + 200 MiB，保留末尾 GPT 备份表的 33 个扇区。
        esp = str(raw) + '@@1048576'
        data = str(raw) + '@@210763776'
        for target, length, name in ((esp, 409600, 'EFI'), (data, 4194304-411648-33, 'T14P')):
            subprocess.run(['mformat', '-i', target, '-F', '-T', str(length), '-v', name, '::'], check=True)
        with zipfile.ZipFile(package) as z:
            if z.read('EFI/OC/config.plist') != (ROOT / 'dist/EFI/OC/config.plist').read_bytes():
                raise ValueError('部署配置与构建输出不一致')
            app = base / 'T14p.zip'
            with zipfile.ZipFile(app, 'x') as dest:
                for item in z.infolist():
                    if item.filename.startswith('T14p.app/'):
                        # writestr 会改写 ZipInfo 的头部偏移；源归档还需继续核对清单。
                        dest.writestr(copy.copy(item), z.read(item))
            with zipfile.ZipFile(app) as app_zip:
                if app_zip.testzip() or any(app_zip.read(n) != z.read(n) for n in app_zip.namelist()):
                    raise ValueError('恢复盘上的离线助手与交付包不一致')
            if json.loads(z.read('T14p.app/Contents/Resources/manifest.json'))['efi'] != expected:
                raise ValueError('助手与 EFI 版本不符')
        rec = base / 'com.apple.recovery.boot'
        rec.mkdir()
        for name in HASHES:
            shutil.copyfile(CACHE / name, rec / name)
        network = ROOT / 'tools/recovery_network.sh'
        for drive, sources, manifest in ((esp, [ROOT / 'dist/EFI'], {'EFI/' + k: v for k, v in expected.items()}),
                                         (data, [app, network, rec], {**{'com.apple.recovery.boot/' + k: v for k, v in HASHES.items()},
                                          **{p.name: preflight.digest(p.open('rb')) for p in (app, network)}})):
            subprocess.run(['mcopy', '-s', '-i', drive, *sources, '::/'], check=True)
            with tempfile.TemporaryDirectory() as tmpdir:
                subprocess.run(['mcopy', '-s', '-i', drive, '::/*', tmpdir], check=True)
                if preflight.files(Path(tmpdir)) != manifest:
                    raise ValueError('FAT32 逐文件回读不一致')
        subprocess.run(['sgdisk', '-v', raw], check=True)
        digest = preflight.digest(raw.open('rb'))
        raw.rename(result)
        result.with_suffix('.img.sha256').write_text(digest + '  ' + result.name + chr(10), 'ascii')
        print(result, digest)


if __name__ == '__main__':
    image()
