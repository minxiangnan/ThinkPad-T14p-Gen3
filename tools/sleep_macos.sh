#!/bin/bash
# 在 T14p 的 macOS 里打开或关闭睡眠，并查看最近一次睡眠的深度。
#
# 用法：sudo bash tools/sleep_macos.sh enable | disable | status
#
# 背景：T14p 只支持 S0ix（现代待机），没有可用的 S3。graphics_macos.sh 安装时会禁止睡眠，避免睡下去醒不来；
# 用 --features sleep 的 EFI 启动并确认驱动就绪后，才用本脚本放开。
# 第一次测试前请保存好 E:\\EFI_Backups 快照。醒不来时长按电源键关机，再从 Windows 恢复上一份唯一 EFI。
set -euo pipefail
export LC_ALL=C
die() { echo "错误：$*" >&2; exit 1; }
root() { [ "$(id -u)" = 0 ] || die '请使用 sudo 运行'; }
deep_idle() { ioreg -rd1 -c IOPMrootDomain | grep -q '"IOPMDeepIdleSupported" = Yes'; }

case "${1:-}" in
  enable)
    root
    deep_idle || die 'macOS 没有识别到 Deep Idle，SSDT-SLEEP-T14P 可能没有生效，不放开睡眠'
    ioreg -rc S0ixStandby -d 1 | grep -q S0ixStandby || die 'S0ixStandby.kext 没有加载，不放开睡眠'
    # 休眠（写入硬盘）、待机和后台唤醒都关闭，只保留普通睡眠，减少醒不来的可能。
    pmset -a hibernatemode 0 standby 0 powernap 0 tcpkeepalive 0
    pmset -a disablesleep 0
    echo '已允许睡眠。先接电源、再用电池，各测一次短睡眠（1 到 2 分钟），确认能唤醒后再用合盖睡眠。' ;;
  disable)
    root
    pmset -a disablesleep 1
    echo '已禁止睡眠。' ;;
  status)
    if deep_idle; then echo 'Deep Idle：支持'; else echo 'Deep Idle：不支持'; fi
    pmset -g | grep -E 'SleepDisabled|hibernatemode|standby|powernap' || true
    ioreg -rc S0ixStandby -d 1 -w0 | grep -E 'SLP_S0|C10|Last|Wake|Blocker|blocker|GPE' | cut -c1-200 || echo 'S0ixStandby 未加载' ;;
  *) die '用法：sudo bash tools/sleep_macos.sh enable | disable | status' ;;
esac
