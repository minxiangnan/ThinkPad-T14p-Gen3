#!/bin/bash
# 在 T14p 的 macOS 里安装或卸载内置麦克风的系统组件（守护进程、CoreAudio 插件和 Intel 音频固件）。
#
# 用法：sudo bash tools/mic_macos.sh install | uninstall | status
#
# 前提：先备份当前 EFI，再用 build_efi.py --features mic 更新唯一的 dist/EFI，让 ArlDmic.kext 加载。
# 说明：录音时音频 DSP 会接管扬声器的数据通路，所以装好后要同时测试“边放边录”。
# 出问题时：运行 uninstall，或在启动参数里加 -arldmicoff，或直接换回原来的 EFI。
set -euo pipefail
export LC_ALL=C
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SRC="$ROOT/third_party/ThinkBook-14-G7-IAH/kexts/ArlDmic"
ZIP="$ROOT/third_party/prebuilt/ArlDmic-1.0.0-t14p.zip"
LABEL=com.thinkbook.arldmicd        # 上游固定的服务名，CoreAudio 插件按这个名字连接，不能改
die() { echo "错误：$*" >&2; exit 1; }

loaded() { ioreg -rc ArlDmic -d 1 | grep -q ArlDmic; }

case "${1:-}" in
  install)
    [ "$(id -u)" = 0 ] || die '请使用 sudo 运行'
    loaded || die 'ArlDmic.kext 没有加载。请先用 --features mic 生成唯一的 dist/EFI 并重启'
    # 成品与 sources.json 中登记的哈希一致才使用
    sha=$(shasum -a 256 "$ZIP" | cut -d' ' -f1)
    grep -q "$sha" "$ROOT/tools/sources.json" || die '成品校验不符，请重新拉取仓库'
    T=$(mktemp -d /tmp/t14p-mic.XXXXXX)          # 系统临时区，重启后自动清理
    ditto -x -k "$ZIP" "$T"
    codesign --force --sign - "$T/arldmicd" "$T/ArlDmic.driver" 2>/dev/null
    FW="/Library/Application Support/ArlDmic/sof-arl.ri"
    [ -f "$FW" ] || bash "$SRC/fetch-firmware.sh"     # 下载 Intel 签名固件并核对 SHA-256
    bash "$SRC/userspace/install.sh" "$T"
    echo '安装完成。在“系统设置 → 声音 → 输入”里选择 Internal Microphone (DMIC)。'
    echo '录不到声音时，把 /var/log 或 log show 中含 arldmicd 的内容一并收集。' ;;
  uninstall)
    [ "$(id -u)" = 0 ] || die '请使用 sudo 运行'
    bash "$SRC/userspace/install.sh" uninstall ;;
  status)
    if loaded; then echo '内核驱动：已加载'; else echo '内核驱动：未加载'; fi
    if launchctl print "system/$LABEL" >/dev/null 2>&1; then echo '守护进程：运行中'; else echo '守护进程：未运行'; fi
    system_profiler SPAudioDataType | grep -A4 DMIC || echo '系统中没有出现 DMIC 输入设备'
    log show --last 10m --style compact --predicate 'process == "arldmicd"' 2>/dev/null | tail -n 20 ;;
  *) die '用法：sudo bash tools/mic_macos.sh install | uninstall | status' ;;
esac
