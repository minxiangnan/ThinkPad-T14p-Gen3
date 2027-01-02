#!/bin/bash
# Tahoe Recovery 自带工具即可执行，不修改网卡配置、不重置 DHCP、不跳过 TLS 证书校验。
# 先识别 PCI 控制器下的驱动与 BSD 接口，再沿该接口检查链路、IP 和 Apple 下载服务。
set -euo pipefail
export LC_ALL=C

# ioreg 的每一层以 +-o 缩进。只看同一条父子链，避免把隔壁 Wi-Fi 或 USB 网口的 en0 当成机载网口。
parse_ioreg() {
  awk '
    /^[ |]*\+-o / {
      n=index($0,"+-o "); node=n
      if (n<=nic) {nic=0; vendor=0; device=0}
      if (n<=driver) driver=0
      if (n<=iface) iface=0
      if ($0 ~ /<class IOPCIDevice[, >]/) {nic=n; vendor=0; device=0; driver=0; iface=0}
      if (nic && n>nic && vendor && device && $0 ~ /<class IntelMausi[, >]/) driver=n
      if (driver && n>driver && $0 ~ /<class IOEthernetInterface[, >]/) iface=n
      next
    }
    nic && node==nic && /"vendor-id" = <86800000>/ {vendor=1}
    nic && node==nic && tolower($0) ~ /"device-id" = <a1570000>/ {device=1}
    iface && node==iface && /"BSD Name" = "en[0-9]+"/ {split($0, a, "\""); print a[4]}
  '
}

if [ "${1:-}" = --parse-ioreg ]; then parse_ioreg; exit 0; fi
fail() { printf '[BLOCK] %s\n' "$*" >&2; exit 2; }
[ "$(uname -s)" = Darwin ] || fail '请在 T14p 的 Tahoe 恢复环境或已安装系统中执行。'
[[ "$(uname -r)" = 25.* ]] || fail '本项目仅验收 Tahoe（Darwin 25）。'
for tool in ioreg ifconfig ipconfig route curl awk grep; do
  command -v "$tool" >/dev/null || fail "当前恢复环境缺少 $tool，不能确认联网。"
done
nic=$(ioreg -p IOService -l -w0 | parse_ioreg) || fail '无法读取 IORegistry。'
if ! [[ "$nic" =~ ^en[0-9]+$ ]]; then
  ioreg -p IOService -w0 | grep -E 'GLAN@|IntelMausi|IOEthernetInterface' || true
  fail '未找到唯一的 8086:57A1 → IntelMausi → enN。核对 BIOS Ethernet LAN、GLAN 补丁和驱动加载日志。'
fi
printf '[OK] 机载 I219-V (24) 已绑定 IntelMausi：%s\n' "$nic"
link=$(ifconfig "$nic") || fail '接口已消失。'
grep -E 'media:|status:' <<< "$link" || true
grep -q 'status: active' <<< "$link" || fail '物理链路未建立，请检查网线、交换机端口和协商状态。'
ip=$(ipconfig getifaddr "$nic" 2>/dev/null || true)
case "$ip" in ''|169.254.*|0.*|127.*) fail '没有可用 IPv4 地址。检查路由器 DHCP，等待后重试。';; esac
# 退出码 0 仅代表基本联网前提通过，不声称已经下载或安装成功。
route_dev=$(route -n get default 2>/dev/null | awk '/interface:/{print $2}') || fail '缺少 IPv4 默认路由。'
[ "$route_dev" = "$nic" ] || fail "默认出口不是 $nic，请断开其他网络后复测。"
printf '[OK] IPv4 和默认路由就绪，正在通过机载网口检查 Apple 软件目录。\n'
result=$(curl -q -4 --noproxy '*' --interface "$ip" --connect-timeout 10 --max-time 35 -sS \
  -o /dev/null -w '%{http_code} %{local_ip} %{remote_ip}' https://gdmf.apple.com/v2/pmv) || fail 'Apple HTTPS 请求失败。检查 DNS、网络准入、系统日期和证书。'
read -r code local_ip remote_ip <<< "$result"
[ "$local_ip" = "$ip" ] && [ "$code" = 200 ] || fail "Apple 服务响应异常（HTTP $code），不能判定在线安装就绪。"
[ "$(route -n get "$remote_ip" | awk '/interface:/{print $2}')" = "$nic" ] || fail 'Apple 的实际路由不走机载网口。'
printf '[OK] %s 可访问 Apple 软件目录。请继续在恢复界面确认安装器能开始下载。\n' "$nic"
