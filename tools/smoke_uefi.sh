#!/bin/bash
# 在 Ubuntu WSL 里从临时 FAT32 USB 镜像启动 OpenCore，不挂物理盘、不联网、不烧录主机 NVRAM。
# 只验证固件入口和菜单。无 Apple 恢复镜像，不能据此推断 T14p 上的驱动或安装结果。
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
for tool in qemu-system-x86_64 mcopy mdir mkfs.vfat python3; do
  command -v "$tool" >/dev/null || { printf '缺少 %s\n' "$tool" >&2; exit 2; }
done
python3 -I -B tools/preflight.py
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
out=$(mktemp -d dist/uefi-smoke-XXXXXXXX)
fw=/usr/share/OVMF
cp "$fw/OVMF_VARS_4M.fd" "$work/vars.fd"
image="$work/usb.img"
truncate -s 128M "$image"
mkfs.vfat -F 32 -n T14P "$image" >/dev/null
mcopy -s -i "$image" dist/EFI ::/
# 先从虚拟盘读回所有文件。与部署 EFI 完全一致才启动；调试日志只在临时目录读取，不公开身份。
mkdir "$work/readback"
mcopy -s -i "$image" ::/EFI "$work/readback/"
diff -qr dist/EFI "$work/readback/EFI"
# 使用软件模拟，不依赖 WSL 开启嵌套虚拟化。菜单无倒计时，给固件 20 秒后截图并正常退出。
{ sleep 20; printf 'screendump %s/menu.ppm\nquit\n' "$out"; } | qemu-system-x86_64 \
  -machine q35,accel=tcg -cpu max -smp 1 -m 2048 -nodefaults -display none -monitor stdio \
  -device VGA -nic none -no-reboot -device qemu-xhci -device usb-kbd \
  -drive "if=pflash,unit=0,format=raw,readonly=on,file=$fw/OVMF_CODE_4M.fd" \
  -drive "if=pflash,unit=1,format=raw,file=$work/vars.fd" \
  -drive "if=none,format=raw,id=stick,file=$image" -device usb-storage,drive=stick,bootindex=1 >/dev/null
mcopy -i "$image" '::/opencore-*.txt' "$work/"
# 不回显原始日志。只报告菜单与驱动相关的固定字段，避免在终端或 CI 留下私人信息。
python3 -I - "$work" "$out" <<'PY'
from pathlib import Path
import sys
work, out = map(Path, sys.argv[1:])
log = max(work.glob('opencore-*.txt')).read_bytes().rstrip(b'\0').decode('utf-8', 'replace')
print('OpenCore 日志长度：', len(log), '菜单截图：', out / 'menu.ppm')
for key in ('OpenCore DBG-109', 'OpenCanopy.efi', 'OpenRuntime.efi', 'Showing menu', 'picker', 'OpenShell.efi'):
    print(key, log.lower().count(key.lower()))
required = ('OpenCore DBG-109', 'OpenCanopy.efi', 'OpenRuntime.efi', 'Showing menu')
if not all(key in log for key in required) or not (out / 'menu.ppm').is_file():
    sys.exit('未确认菜单驱动及引导画面，请核查虚拟机')
print('已执行 OpenCore；需核对截图是否真正显示选择菜单。')
PY
