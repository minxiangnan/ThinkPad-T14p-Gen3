"""Tahoe 外置引导盘适配。只允许修改独立 USB 安装盘上的同一份 OpenCore 配置。"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import time
import uuid

ESP = 'C12A7328-F81F-11D2-BA4B-00A0C93EC93B'
BASIC = 'EBD0A0A2-B9E5-4433-87C0-68B6B72699C7'
# 机主已启动的 F379Pro 没有 ESP。只允许这一个实采过的 FAT32 引导分区，不按卷标放行其他数据盘。
USB = dict(disk='CC079E0A-59BA-4E89-9A1A-BD414FB5910F', esp='10E59E8F-7B30-400C-99F7-3B745C89CF6F',
           size=124623257600, offset=16777216, length=34359738368)
CONFIG = 'OC/config.plist'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tree(root):
    # FAT 上 Finder 可能额外创建 ._ 文件。只忽略系统元数据，不忽略未知驱动或启动文件。
    result = {}
    if root.is_symlink() or not root.is_dir():
        raise ValueError('找不到 EFI 目录')
    for path in root.rglob('*'):
        if path.is_symlink():
            raise ValueError('EFI 内含链接')
        if path.is_file() and not (path.name.startswith('._') or path.name == '.DS_Store'):
            result[path.relative_to(root).as_posix()] = sha(path)
    return result


def disk(*args):
    return plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', *args], timeout=30))


def info(name):
    return disk('info', '-plist', name)


def guid(value):
    parsed = uuid.UUID(str(value))
    if not parsed.int:
        raise ValueError('空磁盘标识')
    return str(parsed).upper()


def media(name):
    # Tahoe 的隐私保护会拒绝管理员读取 /dev/diskN。IORegistry 的 IOMedia 属性已包含
    # GPT 分区 GUID、类型、偏移和容量，只读查询即可标识同一分区，不依赖 sudo 绕过隐私保护。
    data = plistlib.loads(subprocess.check_output([
        '/usr/sbin/ioreg', '-a', '-r', '-d', '1', '-c', 'IOMedia'], timeout=30))
    records = [item for item in data if isinstance(item, dict) and item.get('BSD Name') == name]
    if len(records) != 1:
        raise ValueError('无法唯一核对 IOMedia 分区 ' + name)
    return records[0]


def registry_identity(part, reported, parent_info):
    # 将 diskutil 的物理盘属性与 IORegistry 的 GPT/FAT 事实交叉核对，不按盘号或卷名放行。
    parent = reported['ParentWholeDisk'] if 'ParentWholeDisk' in reported else reported['PartOfWholeDisk']
    leaf, whole = media(part), media(parent)
    disk_id = guid(parent_info['DiskUUID']) if parent_info.get('DiskUUID') else None
    identity = dict(disk=disk_id, esp=guid(leaf['UUID']), size=parent_info['TotalSize'],
                    offset=leaf['Base'], length=leaf['Size'])
    if (whole.get('Whole') is not True or leaf.get('Whole') is not False
            or not leaf.get('Leaf') is True or not leaf.get('Writable') is True
            or whole.get('Size') != parent_info['TotalSize'] or leaf.get('Size') != reported['TotalSize']
            or leaf.get('BSD Name') != part
            or (reported.get('DiskUUID') and guid(reported['DiskUUID']) != identity['esp'])):
        raise ValueError('IOMedia 与 diskutil 的分区身份不一致')
    kind = leaf.get('Content', '').upper()
    if kind == BASIC:
        # 实采的 F379Pro 没有标准 ESP。分区 GUID 已由 IORegistry 独立读出；即使 diskutil
        # 没有返回整盘 DiskUUID，分区 GUID、类型、偏移、容量和可写状态仍须逐项等于白名单位。
        if (leaf.get('Partition ID') != 2 or identity['esp'] != USB['esp']
                or identity['size'] != USB['size'] or identity['offset'] != USB['offset']
                or identity['length'] != USB['length']
                or (disk_id is not None and disk_id != USB['disk'])):
            raise ValueError('普通分区与实采引导介质不匹配')
        identity['disk'] = USB['disk']
    elif kind == ESP and not disk_id:
        raise ValueError('标准 ESP 缺少可核对的整盘 GPT UUID')
    if kind not in (ESP, BASIC):
        raise ValueError('仅接受 GPT 引导分区')
    if reported.get('FilesystemType') and reported['FilesystemType'] != 'msdos':
        raise ValueError('引导分区不是已核对的 FAT32 文件系统')
    return identity


def identify(part):
    if not re.fullmatch('disk[0-9]+s[0-9]+', part):
        raise ValueError('外置分区标识异常')
    p = info(part)
    parent = p['ParentWholeDisk'] if 'ParentWholeDisk' in p else p['PartOfWholeDisk']
    if not re.fullmatch('disk[1-9][0-9]*', parent) or not part.startswith(parent + 's'):
        raise ValueError('分区与物理盘不匹配')
    d = info(parent)
    if (d['DeviceIdentifier'] != parent or not d['WholeDisk'] or d['Internal'] is not False
            or d['BusProtocol'] != 'USB' or d['Content'] != 'GUID_partition_scheme'
            or d.get('VirtualOrPhysical', 'Physical') != 'Physical' or p['DeviceIdentifier'] != part
            or not d.get('WritableMedia', d.get('Writable'))):
        raise ValueError('仅接受已核对的物理 USB GPT 引导分区')
    identity = registry_identity(part, p, d)
    # 状态和备份保存在当前系统的 Data 卷。排除其所有 APFS 物理存储，拒绝未知或多义映射。
    data = info('/System/Volumes/Data')
    containers = [c for c in disk('apfs', 'list', '-plist')['Containers']
                  if any(v['DeviceIdentifier'] == data['DeviceIdentifier'] for v in c['Volumes'])]
    if len(containers) != 1 or not containers[0]['PhysicalStores']:
        raise ValueError('不能确认快照的物理位置')
    stores = [s['DeviceIdentifier'] for s in containers[0]['PhysicalStores']]
    if any(not re.fullmatch('disk[0-9]+s[0-9]+', s) or s.startswith(parent + 's') for s in stores):
        raise ValueError('必须从独立的 USB 引导盘启动，不能改写 Tahoe 所在盘')
    return identity


def locate(expected=None):
    # 首次只接受唯一候选；回退时按已记录的 GUID 重新定位，不能凭盘号、卷名或挂载路径选择。
    entries = disk('list', '-plist', 'physical')['AllDisksAndPartitions']
    matches = []
    failures = []
    for d in entries:
        if info(d['DeviceIdentifier']).get('Internal') is not False:
            continue
        for p in d.get('Partitions', []):
            if not re.fullmatch('disk[0-9]+s[0-9]+', p['DeviceIdentifier']):
                continue
            name = p['DeviceIdentifier']
            try:
                identity = identify(name)
            except (KeyError, ValueError) as error:
                failures.append(name + '：' + str(error))
                continue
            if expected is None or identity == comparable(expected):
                matches.append((name, identity))
    if len(matches) != 1:
        detail = '；'.join(failures[:4])
        raise ValueError('无法唯一确定独立引导 U 盘，请保留安装 U 盘和 Tahoe SSD，移除其他外置盘'
                         + ('。核对结果：' + detail if detail else ''))
    return matches[0]


def comparable(identity):
    # 旧版回执/WSL 快照可能另存 FAT 卷序列号。它随平台表示方式变化；物理盘、分区和几何字段必须全等。
    return {key: identity[key] for key in USB if key in identity}


@contextmanager
def mounted(expected=None):
    part, identity = locate(expected)
    old = info(part).get('MountPoint')
    if not old:
        subprocess.run(['/usr/sbin/diskutil', 'mount', 'nobrowse', part], check=True, timeout=30)
    point = info(part).get('MountPoint')

    def confirm():
        # 每个写入边界重新枚举。拔插、挂载点被替换或重复 GUID 都中止操作，不能卸载陌生盘。
        if not point or locate(identity) != (part, identity) or info(part).get('MountPoint') != point:
            raise ValueError('外置盘身份或挂载点变化')
        mount = Path(point)
        if (not mount.is_absolute() or not mount.is_mount() or mount.resolve() != mount
                or info(point)['DeviceIdentifier'] != part):
            raise ValueError('挂载点与目标分区不符')

    confirm()
    try:
        yield Path(point) / 'EFI', identity, confirm
    finally:
        confirm()
        if not old:
            subprocess.run(['/usr/sbin/diskutil', 'unmount', part], check=True, timeout=30)


def snapshot(efi, folder, identity, manifest, confirm):
    # 快照包含完整引导树，即使只改一份 plist 也保留可重新部署的上一版。
    confirm()
    if tree(efi) != manifest:
        raise ValueError('引导盘与已校验版本不一致，停止写入')
    folder.mkdir()
    shutil.copytree(efi, folder / 'EFI', symlinks=True)
    if tree(folder / 'EFI') != manifest or tree(efi) != manifest:
        raise ValueError('快照逐文件回读失败')
    (folder / 'receipt.json').write_text(json.dumps(dict(identity=identity, files=manifest, source=str(efi),
                                                        time_ns=time.time_ns())), 'utf8')
    confirm()


def publish(efi, before, after, config, confirm):
    # 唯一差异只能是 OC/config.plist。先回读暂存字节再替换，避免大目录重命名期间无 BOOT 入口。
    if dict(before, **{CONFIG: hashlib.sha256(config).hexdigest()}) != after:
        raise ValueError('发布超出图形配置范围')
    confirm()
    if tree(efi) != before:
        raise ValueError('发布前引导文件发生变化')
    # 拔盘后不能自动清理未知挂载点。异常时保留唯一的暂存文件供诊断。
    path = efi.parent / ('T14p-' + uuid.uuid4().hex + '.tmp')
    try:
        with path.open('xb') as f:
            f.write(config)
            f.flush()
            os.fsync(f.fileno())
        if sha(path) != after[CONFIG] or tree(efi) != before:
            raise ValueError('暂存回读失败')
        confirm()
        os.replace(path, efi / CONFIG)
        confirm()
        if tree(efi) != after:
            raise ValueError('发布后文件不符')
    except BaseException:
        confirm()
        raise
