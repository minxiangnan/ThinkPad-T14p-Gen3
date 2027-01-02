"""只更新实测引导 U 盘的 EFI。已有 Windows 盘符，不挂载、不重分区、不改恢复环境。"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import efi_history
import preflight
import xe_disk as disk


def query(device, code):
    # 只打开零访问权限句柄获取设备描述、卷扩展和 GPT。文件操作仅通过现有挂载点完成。
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(k.CreateFileW(chr(92)*2 + '.' + chr(92) + device, 0, 7, None, 3, 0, None))
    if handle.value == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buf = ctypes.create_string_buffer(65536)
        size = ctypes.c_ulong()
        arg = bytes(12) if code == 0x2D1400 else None
        if not k.DeviceIoControl(handle, code, arg, len(arg or b''), buf, len(buf), ctypes.byref(size), None):
            raise ctypes.WinError(ctypes.get_last_error())
        return buf.raw[:size.value]
    finally:
        k.CloseHandle(handle)


def physical(drive):
    count, number, offset, length = struct.unpack_from('<I4xI4xQQ', query(drive, 0x560000))
    if count != 1:
        raise ValueError('拒绝跨磁盘卷')
    name = 'PhysicalDrive' + str(number)
    layout = query(name, 0x70050)
    style, count = struct.unpack_from('<II', layout)
    disk_id = disk.guid(uuid.UUID(bytes_le=layout[8:24]))
    part = query(drive, 0x70048)
    if (style != 1 or len(layout) != 48 + count * 144 or struct.unpack_from('<QQ', part, 8) != (offset, length)
            or sum(layout[i:i+64] == part[:64] for i in range(48, len(layout), 144)) != 1):
        raise ValueError('卷与 GPT 物理分区不一致')
    return number, disk_id, part, layout, struct.unpack_from('<Q', query(name, 0x700A0), 24)[0]


def confirm():
    # 同时核对备份盘与 Windows 所在盘。此适配器仅服务已实采的 F379Pro，其他 USB 盘一律拒绝。
    n, guid, part, layout, total = physical('E:')
    other, other_guid, *_ = physical('D:')
    desc = query('E:', 0x2D1400)
    serial = ctypes.c_ulong()
    fs = ctypes.create_unicode_buffer(260)
    if not ctypes.windll.kernel32.GetVolumeInformationW('E:' + chr(92), None, 0, ctypes.byref(serial), None, None, fs, len(fs)):
        raise ValueError('无法确认 FAT 卷编号')
    offset, length, index = struct.unpack_from('<QQI', part, 8)
    identity = dict(disk=guid, esp=disk.guid(uuid.UUID(bytes_le=part[48:64])), size=total,
                    offset=offset, length=length, volume=struct.pack('<I', serial.value).hex())
    serial_offset = struct.unpack_from('<I', desc, 24)[0]
    if (identity != disk.USB or fs.value != 'FAT32' or n in (0, other, physical(os.environ['SystemDrive'])[0])
            or other_guid == guid or index != 2 or struct.unpack_from('<I', desc, 28)[0] != 7
            or desc[serial_offset:].split(bytes(1))[0] != b'1234000000000F8A'
            or disk.guid(uuid.UUID(bytes_le=part[32:48])) != disk.BASIC or len(layout) != 336
            or disk.guid(uuid.UUID(bytes_le=layout[80:96])) != 'E3C9E316-0B5C-4DB8-817D-F92DF00215AE'):
        raise ValueError('磁盘、分区、总线、卷或序列号不符合本机 USB 引导盘记录')
    return identity


def deploy(execute, restore=None):
    drive = Path('E:/')
    current = drive / 'EFI'
    independent = Path('D:/EFI_Backups')
    local = drive / 'EFI_Backups'
    identity = confirm()
    original = preflight.files(current)
    if restore:
        # 只恢复经过本工具备份的本机快照，拒绝快照目录之外的替换源。
        if restore.resolve().parent != (independent / '21RU').resolve() or restore.resolve() != restore.absolute():
            raise ValueError('恢复目录不是本机独立快照')
        record = json.loads((restore / 'receipt.json').read_bytes())
        source = restore / 'EFI'
        target = preflight.files(source)
        if (record.get('identity') != identity or target != {k[4:]: v for k,v in record['files'].items() if k.startswith('EFI/')}):
            raise ValueError('快照摘要或磁盘身份不符')
    else:
        source = ROOT / 'dist/EFI'
        target = preflight.check(ROOT, source)
        if original.get(disk.CONFIG) != '851499b292405e9f73e9ec72bcc23464420f11aa71a1a136caf944cbf6d8b931' and original != target:
            raise ValueError('仅支持从机主确认的原版启动配置更新')
        if any(target.get(k) != v for k, v in original.items() if k != disk.CONFIG):
            raise ValueError('原有引导驱动发生变化，拒绝覆盖')
        if any(not k.startswith('OC/Kexts/XeGfx') for k in target.keys() - original.keys()):
            raise ValueError('含图形以外的新增文件')
    print('本机 F379Pro 已核对，EFI 文件数量', len(original), '→', len(target))
    confirm()
    if not execute or original == target:
        print('仅检查，未改动 EFI')
        return
    # 两份完整回读快照和一份预发布副本。Windows 仅改此已挂载的 FAT32 目录。
    backup = None
    for root in (local, independent):
        confirm()
        backup = efi_history.preserve(current, ROOT / 'deploy/21RU', root, 'before-usb', identity)
        if preflight.files(backup / 'EFI') != original:
            raise ValueError('回读快照与现场不一致')
    confirm()
    stage = Path(tempfile.mkdtemp(dir=drive, prefix='T14p-stage-'))
    shutil.copytree(source, stage / 'EFI', symlinks=True)
    if preflight.files(stage / 'EFI') != target or preflight.files(current) != original:
        raise ValueError('暂存校验失败')
    confirm()
    old = stage / 'previous'
    current.rename(old)
    try:
        confirm()
        (stage / 'EFI').rename(current)
        confirm()
        if preflight.files(current) != target:
            raise ValueError('发布后回读失败')
    except BaseException:
        confirm()
        if current.exists():
            current.rename(stage / 'failed')
        if preflight.files(old) != original:
            raise ValueError('现场变化，请用独立快照恢复 ' + str(backup))
        confirm()
        old.rename(current)
        if preflight.files(current) != original:
            raise ValueError('自动恢复失败 ' + str(backup))
        raise
    confirm()
    old.rename(local / '21RU' / (backup.name + '-original-tree'))
    stage.rmdir()
    print('已逐文件回读核对，独立快照', backup)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--execute', action='store_true')
    ap.add_argument('--restore', type=Path)
    args = ap.parse_args()
    if sys.platform != 'win32':
        sys.exit('仅适用于本机 Windows')
    with preflight.build_efi.build_lock():
        deploy(args.execute, args.restore)
