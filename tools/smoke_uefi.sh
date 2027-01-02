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
# 日常引导不生成调试日志。检查固定空白测试介质的 OpenCanopy 菜单，排除纯黑或文字滚屏。
python3 -I - "$out" <<'PY'
from pathlib import Path
import sys
image = Path(sys.argv[1]) / 'menu.ppm'
magic, size, maximum, pixels = image.read_bytes().split(bytes([10]), 3)
width, height = map(int, size.split())
if magic != b'P6' or maximum != b'255' or len(pixels) != width*height*3:
    sys.exit('无效的虚拟机截图')
# 根据中间一行的连续非黑色区域统计三个工具图标。亮度阈值排除阴影。
def region(x):
    start = (height//2 * width + x) * 3
    return max(pixels[start:start+3]) > 20
columns = [x for x in range(width) if region(x)]
if not columns or columns[0] < width//5 or columns[-1] > width*4//5 or len(columns) < width//12:
    sys.exit('未在屏幕中央检测到图形菜单，请检查 ' + str(image))
print('临时 FAT32 逐文件回读通过，检测到居中图形，需目视检查菜单', image)
PY
