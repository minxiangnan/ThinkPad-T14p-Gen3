"""只在准备机联网。按固定摘要读取发布包，分开提取 EFI 驱动和 Tahoe 用户态文件。"""
import hashlib
import io
import json
from pathlib import Path
import plistlib
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile

from xe_config import KEXTS

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / '.cache/graphics'
SOURCES = json.loads((ROOT / 'tools/sources.json').read_bytes())
BUNDLE = 'XeMTLDriver.bundle/Contents/'
LIBS = ('air-opt', 'libvulkan_intel.dylib', 'libxemtl_translate.dylib', 'libdrm.2.dylib')
BASE = 'v1.0.0/'


def source(name):
    # 不信任下载失败留下的半包。断网时只有已经完整校验的缓存可以用于构建。
    path = CACHE / name
    spec = SOURCES[name]
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            part = Path(tmp) / name
            with urllib.request.urlopen(spec['url'], timeout=120) as response, part.open('xb') as out:
                shutil.copyfileobj(response, out)
            if hashlib.sha256(part.read_bytes()).hexdigest() != spec['sha256']:
                raise ValueError('下载摘要不符 ' + name)
            part.replace(path)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != spec['sha256']:
        raise ValueError('缓存摘要不符 ' + str(path))
    return io.BytesIO(data)


def drivers(dest):
    # 上游基线还带有 XeNative 和不同版本的同名驱动。只取 5 个明确目录，拒绝链接、重复名及越界路径。
    with zipfile.ZipFile(source('thinkbook.zip')) as tb, tarfile.open(fileobj=source('honor.tgz')) as hn:
        data = hn.extractfile(BASE + 'kexts-baseline/XeGfx-kexts-baseline-0.0.44.tar.gz').read()
        with tarfile.open(fileobj=io.BytesIO(data)) as base:
            for k in KEXTS:
                prefix = k + '.kext/'
                archive = base if k in ('XeGfxAGDC', 'XeGfxIntelFB') else tb
                for n in (base.getnames() if archive is base else tb.namelist()):
                    if not n.startswith(prefix) or n.endswith('/') or (archive is base and base.getmember(n).isdir()):
                        continue
                    path = dest / n
                    if not (dest / prefix).resolve() in path.resolve().parents:
                        raise ValueError('非法扩展路径 ' + n)
                    if archive is base and not base.getmember(n).isfile():
                        raise ValueError('扩展内不允许链接 ' + n)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open('xb') as out:
                        out.write(tb.read(n) if archive is tb else base.extractfile(n).read())
                info = plistlib.loads((dest / prefix / 'Contents/Info.plist').read_bytes())
                binary = dest / prefix / 'Contents/MacOS' / k
                if (info['CFBundleIdentifier'] != 'org.watchthelight.' + k or info['CFBundleExecutable'] != k
                        or binary.read_bytes()[:8] != bytes.fromhex('cffaedfe07000001')):
                    raise ValueError('驱动标识或 x86_64 架构不符 ' + k)
                if k == 'XeGfxAccel':
                    plugin = info['IOKitPersonalities'][k]
                    if (plugin['MetalPluginName'] != '../../../Library/GPUBundles/XeMTLDriver'
                            or plugin['MetalPluginClassName'] != 'XeMTLDevice'):
                        raise ValueError('Metal 插件名称或加载路径变更')


def user_files():
    # 固定版本的两个上游包都是增量更新，裸机没有既有的 bundle 元数据。基于驱动声明生成，
    # 在 Tahoe 上对最终组合重新签名，不复制已经失效的上游 CodeResources。
    yield BUNDLE + 'Info.plist', plistlib.dumps(dict(
        CFBundleExecutable='XeMTLDriver', CFBundleIdentifier='io.github.t14p.XeMTLDriver',
        CFBundleVersion='1', CFBundleName='XeMTLDriver', CFBundlePackageType='BNDL',
        CFBundleInfoDictionaryVersion='6.0', NSPrincipalClass='XeMTLDevice'))
    with zipfile.ZipFile(source('thinkbook.zip')) as tb:
        yield BUNDLE + 'MacOS/XeMTLDriver', tb.read('XeMTLDriver')
        yield 'xemtl-allow.txt', tb.read('xemtl-allow.txt')
    yield '.xemtl-no-pageoff', b''
    with tarfile.open(fileobj=source('honor.tgz')) as hn:
        for rel in [BUNDLE + 'MacOS/air-runtime/libLLVM.dylib', *('xemtl/' + f for f in LIBS)]:
            yield rel, hn.extractfile(BASE + 'userland/' + rel).read()
        # 完整保留预热缓存，避免首次启动 WindowServer 大批编译着色器。
        blob = hn.extractfile(BASE + 'optional-cache/spvcache-02103d12.tar.gz').read()
        with tarfile.open(fileobj=io.BytesIO(blob)) as cache:
            for m in cache:
                if m.isdir():
                    continue
                if not m.isfile() or m.name != 'spvcache/' + Path(m.name).name or not m.name.endswith('.spv'):
                    raise ValueError('缓存成员异常 ' + m.name)
                yield 'xemtl/' + m.name, cache.extractfile(m).read()


def pack(path):
    # 使用无时间戳的 tar 和 XZ。打包后逐成员比较原始摘要，不能只验证容器可打开。
    hashes = {}
    with tarfile.open(path, 'w:xz', preset=6, format=tarfile.GNU_FORMAT) as out:
        for name, data in user_files():
            if name in hashes:
                raise ValueError('重复文件 ' + name)
            hashes[name] = hashlib.sha256(data).hexdigest()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            out.addfile(info, io.BytesIO(data))
    with tarfile.open(path, 'r|xz') as check:
        if {m.name: hashlib.sha256(check.extractfile(m).read()).hexdigest() for m in check} != hashes:
            raise ValueError('用户态组件回读失败')
    return hashes
