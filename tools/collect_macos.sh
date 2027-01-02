#!/bin/bash
# 在 T14p 的 macOS 里收集排错日志，结果放在 t14p-logs/<时间>/，供提交到仓库后分析。
#
# 用法：sudo bash tools/collect_macos.sh
# 只读取信息，不修改系统。只用系统自带命令（bash、perl），新装的 Tahoe 不需要先装开发工具。
# 隐私：为 OpenCore 生成的序列号、主板号、UUID、ROM 以及用户名、电脑名会先替换成占位符；
#       最后再整体检查一遍，只要还能找到任何一个原值，就删除本次结果并报错。
set -u
export LC_ALL=C
[ "$(uname)" = Darwin ] || { echo '请在 macOS 中运行'; exit 1; }
[ "$(id -u)" = 0 ] || { echo '请使用 sudo 运行，否则读不到内核日志'; exit 1; }

ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/t14p-logs/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT"

# run <文件名> <命令...>：保存输出；命令失败也继续，把失败原因一并留在文件里。
run() { local f="$OUT/$1"; shift; echo "  $*"; "$@" >"$f" 2>&1 || echo "[退出码 $?] $*" >>"$f"; }

echo '系统与驱动'
run system.txt sw_vers
run sysctl.txt sysctl hw.model hw.ncpu hw.physicalcpu hw.memsize machdep.cpu kern.boottime kern.osversion kern.bootargs vm.swapusage
run kexts.txt kmutil showloaded --list-only
run profiler.txt system_profiler -detailLevel mini SPHardwareDataType SPDisplaysDataType SPAudioDataType SPUSBDataType SPBluetoothDataType SPEthernetDataType SPNVMeDataType SPPowerDataType
echo '设备树（体积较大）'
run ioreg.txt ioreg -l -w0
run ioreg-usb.txt ioreg -p IOUSB -l -w0
run ioreg-acpi.txt ioreg -p IOACPIPlane -w0
echo '内核日志'
run dmesg.txt dmesg
run kernel-log.txt log show --last boot --style compact --predicate 'processID == 0' --info
echo '电源、睡眠与网络接口'
run pmset.txt pmset -g everything
run pmset-log.txt sh -c 'pmset -g log | tail -n 2000'
run ifconfig.txt ifconfig -a
# 默认采集仍完全被动；仅显式选择时才访问 Apple，失败也保留具体卡在哪一步。
if [ "${1:-}" = --wired ]; then
  run wired-recovery.txt /bin/bash "$ROOT/tools/recovery_network.sh"
fi
run xegfx.txt sh -c 'sysctl -a 2>/dev/null | grep -i xegfx'

echo '崩溃报告与 OpenCore 日志'
mkdir -p "$OUT/panic" "$OUT/opencore"
find /Library/Logs/DiagnosticReports -maxdepth 2 \( -name '*.panic' -o -name 'panic-*' -o -name 'WindowServer*' -o -name '*.hang' \) -mtime -30 -exec cp {} "$OUT/panic/" \; 2>/dev/null
# 只看已经挂载、并且含有 OpenCore 的卷；不主动挂载其他分区，避免碰到 Windows 的引导分区。
found=0
for v in /Volumes/*; do
  [ -f "$v/EFI/OC/config.plist" ] || continue
  found=1
  ls -t "$v"/opencore-*.txt 2>/dev/null | head -n 5 | while IFS= read -r f; do cp "$f" "$OUT/opencore/"; done
  cp "$v"/panic-*.txt "$OUT/opencore/" 2>/dev/null
done
[ $found = 1 ] || echo '  没有找到已挂载的 OpenCore 分区，本次不含引导日志；请先在“磁盘工具”里挂载它再运行'

echo '去除身份信息'
# 收集需要隐藏的原值。长度小于 4 的值跳过，否则会误伤正常文本。
expert() { ioreg -rd1 -c IOPlatformExpertDevice | awk -F'"' -v k="$1" '$2 == k {print $4}'; }
nv() { nvram "4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14:$1" 2>/dev/null | cut -f2-; }
USER_NAME=${SUDO_USER:-}
[ "$USER_NAME" = root ] && USER_NAME=   # root 不是身份信息，替换它会破坏日志
SECRETS=$(printf '%s\n' "$(expert IOPlatformSerialNumber)" "$(expert IOPlatformUUID)" "$(nv MLB)" "$(nv ROM)" \
  "$USER_NAME" "$(id -F "$USER_NAME" 2>/dev/null)" "$(scutil --get ComputerName 2>/dev/null)" "$(scutil --get LocalHostName 2>/dev/null)" \
  | awk 'length($0) >= 4' | sort -u)
# ioreg 和 nvram 会用不同写法显示同一个值：UUID 可能不带连字符，字符串可能显示为十六进制。
# 因此每个值都同时匹配原文、去掉连字符的写法和十六进制写法，不区分大小写。
export SECRETS
filter='BEGIN {
  for my $s (split /\n/, $ENV{SECRETS}) {
    (my $n = $s) =~ s/-//g;
    my $rom = $s; $rom =~ s/%([0-9a-fA-F]{2})/chr hex $1/ge;
    push @v, map { quotemeta } grep { length($_) >= 4 } ($s, $n, unpack("H*", $s), unpack("H*", $rom));
  }
  $re = @v ? join("|", @v) : "(?!)";
}'
find "$OUT" -type f -exec perl -pi -e "$filter"' s/$re/<REDACTED>/gi; s{/Users/[^/\s"]+}{/Users/<USER>}g' {} +
LEFT=$(find "$OUT" -type f -exec perl -ne "$filter"' if (/$re/i) { print "$ARGV\n"; close ARGV }' {} +)
if [ -n "$LEFT" ]; then
  echo '仍有身份信息残留，已删除本次结果：'; echo "$LEFT"
  rm -rf "$OUT"; exit 1
fi
[ -n "$USER_NAME" ] && chown -R "$USER_NAME" "$ROOT/t14p-logs"
echo "完成：$OUT"
echo '提交前请再看一遍内容，然后：git add t14p-logs && git commit && git push'
