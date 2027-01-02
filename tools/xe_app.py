"""准备机端生成 Finder 可打开的离线助手，运行库在应用内，不安装系统 Python。"""
import hashlib
import io
import json
import plistlib
import tarfile
import zipfile

import xe_payload as xe
import xe_config

APP = 'T14p.app/Contents/'
RES = APP + 'Resources/'
METAL = 'Metal.tar.xz'


def runtime():
    # 启动器按 Resources 查找标准库，独立解释器按 bin 的父目录查找。两者共享同一份文件。
    # 仅取 Python 运行时，不展开链接、pip、开发头文件及不使用的 Tcl/Tk 等组件。
    with tarfile.open(fileobj=xe.source('python.tgz')) as z:
        for m in z:
            if not m.isfile():
                continue
            if m.name in ('python/bin/python3.13', 'python/lib/libpython3.13.dylib'):
                yield m.name[7:], z.extractfile(m).read()
            elif m.name.startswith('python/lib/python3.13/') and m.name.split('/')[3] not in (
                    'site-packages', 'ensurepip', 'idlelib', 'tkinter', 'config-3.13-darwin'):
                if '/_tkinter.' not in m.name:
                    yield m.name[7:], z.extractfile(m).read()
    for name in ('xe_config.py', 'xe_disk.py', 'graphics_macos.py', 'verify.py', 'collect_macos.sh'):
        yield 'tools/' + name, (xe.ROOT / 'tools' / name).read_bytes().replace(bytes([13, 10]), bytes([10]))


def write_app(z, efi, expected, oc):
    entries = {}

    def add(name, data, mode=0o644, method=zipfile.ZIP_DEFLATED):
        # Windows 上生成的普通 ZIP 会丢掉执行位，显式写 Unix 权限，Finder 解压后可直接使用。
        item = zipfile.ZipInfo(name)
        item.create_system = 3
        item.external_attr = (0o100000 | mode) << 16
        z.writestr(item, data, compress_type=method, compresslevel=9 if method else None)
        entries[name] = hashlib.sha256(data).hexdigest()

    with zipfile.ZipFile(xe.source('py2app.whl')) as app:
        add(APP + 'MacOS/T14p', app.read('py2app/apptemplate/prebuilt/main-x86_64'), 0o755)
        add(RES + 'py2app-LICENSE.txt', app.read('py2app-0.28.10.dist-info/licenses/LICENSE.txt'))
    notices = xe.ROOT / 'third_party/WTLIntelGfx'
    for doc in ('LICENSE', 'NOTICE', 'licenses/Mesa-license.rst', 'licenses/NVIDIA-open-gpu-kernel-modules-COPYING.txt',
                'licenses/PolyForm-Noncommercial-1.0.0.md'):
        add(RES + 'WTLIntelGfx/' + doc, (notices / doc).read_bytes())
    # 指定已有的 T14p 可执行文件作为启动器的程序名，仅用于定位 PYTHONHOME。
    add(APP + 'Info.plist', plistlib.dumps(dict(
        CFBundleName='T14p', CFBundleExecutable='T14p', CFBundleIdentifier='io.github.t14p.offline',
        CFBundlePackageType='APPL', CFBundleVersion='1', LSMinimumSystemVersion='26.0',
        PyMainFileNames=['__boot__'], PyExecutableName='T14p', PyResourcePackages=[],
        PyRuntimeLocations=['@executable_path/../Resources/lib/libpython3.13.dylib'])))
    add(RES + '__boot__.py', (xe.ROOT / 'macos/first_login.py').read_bytes().replace(bytes([13, 10]), bytes([10])))
    for name, data in runtime():
        add(RES + name, data, 0o755 if name.startswith('bin/') or name.endswith(('.so', '.dylib')) else 0o644)
    with zipfile.ZipFile(io.BytesIO(oc)) as archive:
        add(RES + 'ocvalidate', archive.read('Utilities/ocvalidate/ocvalidate'), 0o755)
    # 编译缓存可复用，但每次仍将解压后的所有成员与已固定的上游文件逐字节摘要对比。
    path = xe.CACHE / METAL
    if path.exists():
        hashes = {name: hashlib.sha256(data).hexdigest() for name, data in xe.user_files()}
        with tarfile.open(path, 'r|xz') as cached:
            seen = set()
            for m in cached:
                if (not m.isfile() or m.name in seen or m.name not in hashes
                        or hashlib.sha256(cached.extractfile(m).read()).hexdigest() != hashes[m.name]):
                    raise ValueError('缓存损坏 ' + str(path))
                seen.add(m.name)
            if seen != hashes.keys():
                raise ValueError('用户态缓存缺少成员')
    else:
        hashes = xe.pack(path)
    add(RES + METAL, path.read_bytes(), method=zipfile.ZIP_STORED)
    safe = plistlib.loads((efi / 'OC/config.plist').read_bytes())
    active = plistlib.dumps(xe_config.accelerated(safe), sort_keys=False)
    # 清单中只记摘要。实验配置由助手从现场已核验的 plist 派生，不分发另一份 EFI。
    manifest = dict(schema=1, efi=expected, active=hashlib.sha256(active).hexdigest(),
                    uuid=safe['PlatformInfo']['Generic']['SystemUUID'], serial=safe['PlatformInfo']['Generic']['SystemSerialNumber'],
                    files={k[len(RES):]: v for k, v in entries.items() if k.startswith(RES)},
                    metal_files=len(hashes))
    add(RES + 'manifest.json', json.dumps(manifest, sort_keys=True).encode())
    return entries
