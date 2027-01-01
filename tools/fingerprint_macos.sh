#!/bin/bash
# 在 T14p 的 macOS 里安装或卸载指纹工具，并可选择让 sudo 接受指纹。
#
# 用法：sudo bash tools/fingerprint_macos.sh install      安装工具，不改变任何登录方式
#       sudo bash tools/fingerprint_macos.sh sudo-on      允许 sudo 使用指纹，密码仍然可用
#       sudo bash tools/fingerprint_macos.sh sudo-off     恢复为只用密码
#       sudo bash tools/fingerprint_macos.sh uninstall    停用并移走程序，登记表保留
#
# 所有文件放在只有 root 能写的目录，不用 /usr/local：Homebrew 会让普通用户拥有那里，程序可能被替换。
# 出问题时 sudo 会自动回到密码；也可以在恢复模式中把 /etc/pam.d/sudo_local 移走。
set -euo pipefail
R=${T14P_TEST_ROOT:-}                                  # 只用于离线测试：改为安装到指定目录
ROOT=$(cd "$(dirname "$0")/.." && pwd)
DIR="$R/Library/T14pFingerprint" PAM="$R/etc/pam.d/sudo_local"
MOD="/Library/T14pFingerprint/pam_t14p_fp.so.2"
MARK='# T14p 指纹（由 fingerprint_macos.sh 添加，下一行为同一组）'
# PAM 配置用空格分隔字段，所以安装目录不能带空格
LINE="auth       sufficient     $MOD"
die() { echo "错误：$*" >&2; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || die '请使用 sudo 运行'

sudo_off() {
  [ -f "$PAM" ] || return 0
  local t; t=$(mktemp "$PAM.XXXXXX")
  grep -vxF -e "$MARK" -e "$LINE" "$PAM" > "$t" || true
  chmod 444 "$t"; mv -f "$t" "$PAM"
}

case "${1:-}" in
  install)
    bash "$ROOT/tools/build_fingerprint.sh"
    mkdir -p "$DIR"; chmod 755 "$DIR"
    for f in t14p-fp pam_t14p_fp.so.2; do install -m 755 "$ROOT/dist/fingerprint/$f" "$DIR/$f"; done
    [ -n "$R" ] || chown -R root:wheel "$DIR"
    echo "已安装。接下来依次运行："
    echo "  sudo $DIR/t14p-fp info"
    echo "  sudo $DIR/t14p-fp enroll 右手食指"
    echo "  sudo $DIR/t14p-fp verify" ;;
  sudo-on)
    [ -x "$DIR/pam_t14p_fp.so.2" ] || die '请先运行 install'
    # 至少录入过一枚、并且能读到登记表，才值得打开
    [ -s "$DIR/users" ] || die '还没有录入指纹'
    mkdir -p "$(dirname "$PAM")"
    sudo_off
    t=$(mktemp "$PAM.XXXXXX")
    { printf '%s\n%s\n' "$MARK" "$LINE"; if [ -f "$PAM" ]; then cat "$PAM"; fi; } > "$t"
    chmod 444 "$t"; mv -f "$t" "$PAM"
    echo '已打开。请保留当前终端，另开一个窗口运行 sudo -k; sudo true 测试；有问题就在这里运行 sudo-off。' ;;
  sudo-off) sudo_off; echo '已恢复为只用密码。' ;;
  uninstall)
    sudo_off
    B="$DIR/removed-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$B"
    for f in t14p-fp pam_t14p_fp.so.2; do if [ -e "$DIR/$f" ]; then mv "$DIR/$f" "$B/"; fi; done
    echo "已停用，程序移到 $B。传感器里的指纹要先用 t14p-fp delete 删除。" ;;
  *) die '用法：sudo bash tools/fingerprint_macos.sh install | sudo-on | sudo-off | uninstall' ;;
esac
