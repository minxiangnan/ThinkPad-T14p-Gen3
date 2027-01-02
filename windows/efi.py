#!/usr/bin/env python3
"""跨平台外置 EFI 检查、备份、更新和恢复工具。

核心清单和事务逻辑只依赖 Python 标准库；Windows、macOS、Linux 的磁盘发现与挂载
分别由平台后端提供。所有改变实体磁盘的命令都必须显式传入 --execute，默认只预演。
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

ESP_TYPE = "{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}"
DEFAULT_BACKUP_ROOT = Path(r"E:\EFI_Backups") if os.name == "nt" else Path.home() / "EFI_Backups"


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def safe_tree(root):
    root = Path(root).resolve()
    if not root.is_dir() or root.is_symlink():
        raise ValueError(f"EFI 目录不存在或是链接：{root}")
    result = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"EFI 树不能包含符号链接：{path}")
        if os.name == "nt" and getattr(path.stat(), "st_file_attributes", 0) & 0x400:
            raise ValueError(f"EFI 树不能包含重解析点：{path}")
        if path.is_file():
            result.append({"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size,
                           "sha256": sha256_file(path)})
    return result


def compare_manifests(left, right):
    def normalized(items):
        out = {}
        for item in items:
            path = str(item["path"])
            if path in out:
                raise ValueError(f"清单存在重复路径：{path}")
            out[path] = (int(item["bytes"]), str(item["sha256"]).lower())
        return out
    return normalized(left) == normalized(right)


def validate_relative(path):
    p = PurePosixPath(str(path).replace("\\", "/"))
    if p.is_absolute() or not p.parts or any(part in ("", ".", "..") for part in p.parts):
        raise ValueError(f"非法清单路径：{path}")
    return p


def validate_efi_shape(root):
    for rel in ("BOOT/BOOTx64.efi", "BOOT/.contentVisibility", "OC/OpenCore.efi", "OC/config.plist"):
        path = Path(root) / rel
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"EFI 缺少必要文件：{rel}")
    if (Path(root) / "BOOT/.contentVisibility").read_bytes() != b"Disabled":
        raise ValueError("EFI/BOOT/.contentVisibility 内容异常")


@dataclass
class Target:
    disk: str
    unique_id: str
    disk_guid: str
    esp_guid: str
    esp: Path
    bus: str
    filesystem: str
    boot: bool = False
    system: bool = False
    readonly: bool = False

    @property
    def fingerprint(self):
        # 与旧 PowerShell 实现兼容：JSON 紧凑数组、大写 SHA-256。
        raw = json.dumps([self.unique_id, self.disk_guid, self.esp_guid], separators=(",", ":"), ensure_ascii=False).encode()
        return hashlib.sha256(raw).hexdigest().upper()

    def validate(self):
        if str(self.disk) in ("0", "/dev/disk0"):
            raise ValueError("拒绝 Disk 0/内置系统磁盘")
        if self.boot or self.system or self.readonly:
            raise ValueError("拒绝启动盘、系统盘或只读磁盘")
        if self.bus.upper() not in ("USB", "USB4"):
            raise ValueError(f"拒绝非 USB 外置盘：{self.bus}")
        if self.filesystem.upper() not in ("FAT32", "MS-DOS FAT32", "VFAT"):
            raise ValueError(f"ESP 不是 FAT32：{self.filesystem}")
        if not self.unique_id or not self.disk_guid or not self.esp_guid:
            raise ValueError("目标缺少磁盘或 ESP 唯一身份")
        if not self.esp.is_dir():
            raise ValueError(f"ESP 挂载目录不存在：{self.esp}")


class StorageBackend:
    """平台后端接口；测试可注入内存/临时目录后端，避免触碰真实磁盘。"""
    def discover(self, disk):
        raise NotImplementedError

    def mount(self, target):
        return target.esp

    def unmount(self, target):
        return None


class DirectoryBackend(StorageBackend):
    def __init__(self, root, disk="test", bus="USB", filesystem="FAT32", unique_id="test-disk", disk_guid="test-disk-guid", esp_guid="test-esp-guid"):
        self.root = Path(root).resolve()
        self.info = Target(str(disk), unique_id, disk_guid, esp_guid, self.root, bus, filesystem)

    def discover(self, disk):
        if str(disk) != self.info.disk:
            raise ValueError("测试后端没有这个磁盘")
        self.info.validate()
        return self.info


class CommandBackend(StorageBackend):
    """真实平台的保守发现后端；缺少可靠身份时宁可失败，不猜测目标。"""
    def discover(self, disk):
        system = platform.system()
        if system == "Darwin":
            return self._darwin(disk)
        if system == "Linux":
            return self._linux(disk)
        if system == "Windows":
            return self._windows(disk)
        raise RuntimeError(f"不支持的平台：{system}")

    def _darwin(self, disk):
        raw = subprocess.check_output(["diskutil", "info", "-plist", str(disk)], text=False)
        import plistlib
        data = plistlib.loads(raw)
        if data.get("WholeDisk") or data.get("DeviceNode") == "/dev/disk0":
            raise ValueError("必须指定外置 ESP 分区而不是内置整盘")
        parent = data.get("PartOfWholeDisk", "")
        whole = plistlib.loads(subprocess.check_output(["diskutil", "info", "-plist", parent], text=False))
        target = Target(str(disk), str(whole.get("DiskUUID") or whole.get("DeviceIdentifier")), str(whole.get("DiskUUID")), str(data.get("VolumeUUID") or data.get("DiskUUID")), Path(data.get("MountPoint") or ""), str(whole.get("BusProtocol", "")), str(data.get("FilesystemType", "")))
        target.validate(); return target

    def _linux(self, disk):
        raw = subprocess.check_output(["lsblk", "-J", "-o", "PATH,TYPE,TRAN,FSTYPE,UUID,PARTUUID,MOUNTPOINT,RO"], text=True)
        data = json.loads(raw)
        rows = [x for x in data.get("blockdevices", []) if x.get("path") == str(disk)]
        if len(rows) != 1: raise ValueError("lsblk 未找到唯一目标")
        row = rows[0]
        if row.get("type") != "part": raise ValueError("必须指定 ESP 分区")
        target = Target(str(disk), str(row.get("serial") or row.get("path")), str(row.get("ptuuid") or row.get("partuuid")), str(row.get("partuuid")), Path(row.get("mountpoint") or ""), str(row.get("tran") or ""), str(row.get("fstype") or ""), readonly=bool(row.get("ro")))
        target.validate(); return target

    def _windows(self, disk):
        raise RuntimeError("Windows 磁盘后端需要管理员权限和原生存储 API；当前未能安全获取唯一 GUID，拒绝猜测")


def copy_tree(source, destination):
    source, destination = Path(source), Path(destination)
    if destination.exists(): raise ValueError(f"目标目录已存在：{destination}")
    shutil.copytree(source, destination, symlinks=False)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_snapshot(snapshot, target):
    snapshot = Path(snapshot).resolve()
    expected_root = Path(snapshot.parent.parent).resolve()
    if snapshot.parent.name != target.fingerprint:
        raise ValueError("快照指纹目录与当前目标不一致")
    efi = snapshot / "EFI"
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8-sig"))
    layout = json.loads((snapshot / "disk-layout.json").read_text(encoding="utf-8-sig"))
    receipt = json.loads((snapshot / "receipt.json").read_text(encoding="utf-8-sig"))
    if receipt.get("operation") != "external-efi-backup" or receipt.get("target_fingerprint") != target.fingerprint:
        raise ValueError("快照回执无效")
    if layout.get("target_fingerprint") != target.fingerprint or layout.get("disk", {}).get("guid") != target.disk_guid or layout.get("esp", {}).get("guid") != target.esp_guid:
        raise ValueError("快照磁盘身份不匹配")
    actual = safe_tree(efi)
    if not compare_manifests(manifest, actual): raise ValueError("快照 manifest 校验失败")
    validate_efi_shape(efi)
    return efi, manifest


def backup(target, backup_root, execute):
    target.validate()
    root = Path(backup_root).expanduser().resolve()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = root / "external-esp" / target.fingerprint / stamp
    print(f"目标指纹: {target.fingerprint}\n备份目录: {dest}")
    if not execute: print("DRY RUN：未挂载、未复制、未写入"); return dest
    root.mkdir(parents=True, exist_ok=True)
    dest.mkdir(parents=True)
    source = target.esp / "EFI"
    validate_efi_shape(source)
    source_manifest = safe_tree(source)
    copy_tree(source, dest / "EFI")
    manifest = safe_tree(dest / "EFI")
    if not compare_manifests(source_manifest, manifest): raise ValueError("源树与副本不一致")
    write_json(dest / "manifest.json", manifest)
    write_json(dest / "disk-layout.json", {"generated_at": now(), "target_fingerprint": target.fingerprint, "disk": {"unique_id": target.unique_id, "guid": target.disk_guid}, "esp": {"guid": target.esp_guid}})
    write_json(dest / "receipt.json", {"operation": "external-efi-backup", "completed_at": now(), "target_fingerprint": target.fingerprint, "file_count": len(manifest)})
    return dest


def replace_efi(target, source, backup_root, execute, restore=False, allow_missing_current=False):
    target.validate(); source = Path(source).resolve(); validate_efi_shape(source)
    print(f"目标指纹: {target.fingerprint}\nEFI 来源: {source}")
    if not execute: print("DRY RUN：未备份、未复制、未修改"); return
    current = target.esp / "EFI"
    if current.exists():
        backup(target, backup_root, True)
    elif not allow_missing_current:
        raise ValueError("目标 ESP 没有现有 EFI；首装请使用 install 命令")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    old = target.esp / f"EFI-before-{stamp}"
    stage = target.esp / f"EFI-stage-{stamp}"
    copy_tree(source, stage)
    if not compare_manifests(safe_tree(source), safe_tree(stage)): raise ValueError("暂存副本校验失败")
    if current.exists(): current.rename(old)
    try:
        stage.rename(current)
    except Exception:
        if old.exists() and not current.exists(): old.rename(current)
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("inspect", "backup", "update", "install", "restore"))
    ap.add_argument("--disk", required=True)
    ap.add_argument("--source", type=Path)
    ap.add_argument("--snapshot", type=Path)
    ap.add_argument("--backup-root", type=Path, default=DEFAULT_BACKUP_ROOT)
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--directory-backend", type=Path, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    backend = DirectoryBackend(args.directory_backend, disk=args.disk) if args.directory_backend else CommandBackend()
    target = backend.discover(args.disk)
    if args.command == "inspect": print(json.dumps({"disk": target.disk, "fingerprint": target.fingerprint, "esp": str(target.esp), "bus": target.bus, "filesystem": target.filesystem}, ensure_ascii=False, indent=2)); return 0
    if args.command == "backup": backup(target, args.backup_root, args.execute); return 0
    if args.command in ("update", "install"):
        if not args.source: ap.error("update/install 需要 --source")
        if args.command == "install" and (target.esp / "EFI").exists(): raise ValueError("首装拒绝覆盖已有 EFI")
        replace_efi(target, args.source, args.backup_root, args.execute); return 0
    if not args.snapshot: ap.error("restore 需要 --snapshot")
    efi, _ = load_snapshot(args.snapshot, target)
    replace_efi(target, efi, args.backup_root, args.execute, restore=True); return 0


if __name__ == "__main__":
    try: raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"EFI 操作失败：{exc}", file=sys.stderr); raise SystemExit(2)
