#!/bin/bash
# 在 T14p 的 macOS 里安装、卸载 Arc 130T（8086:7D51）显卡加速组件。
#
# 用法：sudo bash tools/graphics_macos.sh install | uninstall | status
#
# 前提：已用唯一安全版 EFI 装好系统并确认基本稳定。安装组件时仍使用同一份 EFI 的 setup 阶段，
# 组件安装完成后，在 Windows/WSL 备份并把同一份 dist/EFI 重建为 graphics 阶段；不生成或切换第二份 EFI。
# 组件来源（都固定版本并核对 SHA-256）：
#   ThinkBook 包：XeGfx / XeGfxAccel / XeGfxDisplay 内核驱动与 XeMTLDriver 插件。它的屏幕同为 3072x1920，优先采用。
#   HONOR 包：ThinkBook 包没有附带的基础件，即 Vulkan 库、libdrm、着色器翻译器、air-opt、libLLVM、XeGfxAGDC、XeGfxIntelFB。
#   HONOR 的 stride 守护进程只针对 3120 宽屏，T14p 每行 12288 字节已经对齐，不安装。
# 风险：两套来源的组合没有在 T14p 上验证过；XeGfx 上游仍是测试版，曾有大量磁盘读取后死机的记录。
# 保护：最终图形阶段进入用户态后由看门狗检查翻转；超时尝试卸载，成功才重启。内核卡死用 E:\\EFI_Backups 中的历史快照回退。
# 本脚本不改动 BootKernelExtensions.kc 和 SystemKernelExtensions.kc，也不直接删除系统目录里的文件：
# 卸载时把组件移到 /Library/Application Support/T14pGraphics/removed-<时间>，确认不需要后由用户自行清理。
set -euo pipefail
export LC_ALL=C

# R 只用于离线测试：指向一个空目录时，文件装到该目录，并跳过所有会影响当前系统的命令。
R=${T14P_TEST_ROOT:-}
BUILD_OK=25G342                       # 已有共同验证记录的系统：26.7.3；25G450 必须显式实验放行
WORK=${T14P_CACHE:-/var/tmp/t14p-graphics}
STATE="$R/Library/Application Support/T14pGraphics"
EXT="$R/Library/Extensions" GPU="$R/Library/GPUBundles" DAEMONS="$R/Library/LaunchDaemons"
AUXKC="$R/Library/KernelCollections/AuxiliaryKernelExtensions.kc"
KEXTS="XeGfx XeGfxAccel XeGfxDisplay XeGfxAGDC XeGfxIntelFB"
JOBS="io.github.t14p.graphics-watchdog io.github.t14p.graphics-wskick"

TB_URL=https://github.com/SorasakiHinaHusband/ThinkBook-14-G7-IAH-225H-Hackintosh/releases/download/v2026.12.29/ThinkBook-14-G7-IAH-225H-XeGfx-XeMTL-S0ix-Tahoe-v2026.12.29.zip
TB_SHA=6d78e0b041a89655805a93e48130d5cc0333aacabbd253b937fec7dca0f20ffc
HN_URL=https://github.com/change-48/HONOR-MagicBook-Art-14-2025-Hackintosh/releases/download/v1.1.0/Arc140T-Graphics-Stack-v1.0.0.tar.gz
HN_SHA=2396bd8fdbc3a7daa8a52e2592aa0e1b097e6eeab9ad008acd0e5eb477f1dc05

die() { echo "错误：$*" >&2; exit 1; }
real() { [ -z "$R" ]; }               # 是否在真实系统上执行
own() { if real; then chown -R root:wheel "$@"; fi; }

# fetch <地址> <SHA-256> <文件>：支持断点续传；校验不符就停止，由用户处理坏文件。
fetch() {
  if [ -f "$3" ] && [ "$(shasum -a 256 "$3" | cut -d' ' -f1)" = "$2" ]; then return; fi
  echo "下载 $(basename "$3")"
  curl -fL --retry 5 -C - -o "$3" "$1" || die "下载失败，重新运行会从断点继续"
  [ "$(shasum -a 256 "$3" | cut -d' ' -f1)" = "$2" ] || die "$3 校验不符，请删除这个文件后重试"
}

check_machine() {
  real || return 0
  ioreg -l -w0 | grep '"device-id" = <517d0000>' >/dev/null || die '没有找到 8086:7D51 核显，这个脚本只适用于 T14p Gen 3'
  local build; build=$(sw_vers -buildVersion)
  [ "$build" = "$BUILD_OK" ] || [ "${T14P_EXPERIMENTAL:-0}" = 1 ] ||
    die "当前系统是 $build，组件只在 $BUILD_OK（26.7.3）上验证过。25G450 尚未验证；确实要做单变量实验，请显式执行 sudo env T14P_EXPERIMENTAL=1 bash tools/graphics_macos.sh install"
  sysctl -n kern.bootargs | grep 'amfi_get_out_of_my_way=0x1' >/dev/null || die '请先用唯一 EFI 的 setup 阶段启动（build_efi.py --graphics-stage setup）'
}

# write_job <标签> <脚本名>：生成开机运行一次的守护任务。
write_job() {
  cat > "$DAEMONS/$1.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$1</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>/Library/Application Support/T14pGraphics/$2</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
EOF
  plutil -lint -s "$DAEMONS/$1.plist"; chmod 644 "$DAEMONS/$1.plist"; own "$DAEMONS/$1.plist"
}

# 把本脚本装的全部文件移到一个新的备份目录，并恢复安装前的辅助内核集合。
set_aside() {
  local dest item k j
  dest="$STATE/removed-$(date +%Y%m%d-%H%M%S)-$$"
  mkdir -p "$dest"
  local items=("$GPU/XeMTLDriver.bundle" "$GPU/xemtl" "$GPU/xemtl-allow.txt" "$GPU/.xemtl-no-pageoff" "$AUXKC"
               "$STATE/armed" "$STATE/passed" "$STATE/installed" "$STATE/wskick.sh" "$STATE/watchdog.sh")
  for k in $KEXTS; do items+=("$EXT/$k.kext"); done
  for j in $JOBS; do items+=("$DAEMONS/$j.plist"); done
  # 单个文件移不动时继续处理其余文件（SIP 完整时系统会保护部分目录），最后统一报告，
  # 并保留安装记录，换用过渡版 EFI 启动后可以再次运行 uninstall。
  local failed=0
  for item in "${items[@]}"; do
    if [ -e "$item" ] && ! mv "$item" "$dest/"; then failed=1; fi
  done
  if [ $failed = 1 ]; then
    touch "$STATE/installed"
    echo '有文件没能移走。请用唯一 EFI 的 setup 阶段启动后再运行一次 uninstall' >&2
    return 1
  fi
  # 安装前没有辅助内核集合时不放回任何文件，系统按“没有第三方内核扩展”启动。
  if [ -f "$STATE/AuxiliaryKernelExtensions.kc.before" ]; then
    mv "$STATE/AuxiliaryKernelExtensions.kc.before" "$AUXKC"
  fi
  echo "文件已移到 $dest"
}

do_install() {
  check_machine
  [ ! -e "$STATE/installed" ] || die '已经安装过。要重装，请先运行 uninstall'
  mkdir -p "$WORK" "$STATE" "$EXT" "$GPU" "$DAEMONS" "$(dirname "$AUXKC")"
  # 只要已有同名组件就停止，避免覆盖或在卸载时误动不是本脚本装的东西。
  local k f
  for k in $KEXTS; do [ ! -e "$EXT/$k.kext" ] || die "$EXT/$k.kext 已存在，不是本脚本安装的，请先自行处理"; done
  for f in XeMTLDriver.bundle xemtl xemtl-allow.txt .xemtl-no-pageoff; do [ ! -e "$GPU/$f" ] || die "$GPU/$f 已存在，请先自行处理"; done
  for f in $JOBS; do [ ! -e "$DAEMONS/$f.plist" ] || die "$DAEMONS/$f.plist 已存在，请先自行处理"; done

  fetch "$TB_URL" "$TB_SHA" "$WORK/thinkbook.zip"
  fetch "$HN_URL" "$HN_SHA" "$WORK/honor.tgz"
  # 解压目录放在系统临时区，重启后由系统清理。
  local X H; X=$(mktemp -d /tmp/t14p-graphics.XXXXXX); H="$X/v1.0.0"
  mkdir "$X/tb" "$X/base"
  ditto -x -k "$WORK/thinkbook.zip" "$X/tb"
  tar -xzf "$WORK/honor.tgz" -C "$X"
  tar -xzf "$H"/kexts-baseline/*.tar.gz -C "$X/base"

  if [ -f "$AUXKC" ]; then cp -p "$AUXKC" "$STATE/AuxiliaryKernelExtensions.kc.before"; fi
  # 保留一份脚本供看门狗调用；由看门狗保存的副本启动时，源和目标相同，不需要复制。
  [ "$0" -ef "$STATE/graphics_macos.sh" ] || cp "$0" "$STATE/graphics_macos.sh"
  # 从这里开始改动系统。任何一步失败都把已复制的文件移走，不留下半套驱动。
  trap 'echo "安装中断，正在撤销" >&2; set_aside' EXIT

  for k in XeGfx XeGfxAccel XeGfxDisplay; do ditto "$X/tb/$k.kext" "$EXT/$k.kext"; done
  for k in XeGfxAGDC XeGfxIntelFB; do ditto "$X/base/$k.kext" "$EXT/$k.kext"; done
  for k in $KEXTS; do
    own "$EXT/$k.kext"; chmod -R go-w "$EXT/$k.kext"
    codesign --force --sign - "$EXT/$k.kext" 2>/dev/null
  done

  ditto "$H/userland/XeMTLDriver.bundle" "$GPU/XeMTLDriver.bundle"
  ditto "$H/userland/xemtl" "$GPU/xemtl"
  # 插件主体换成 ThinkBook 针对 3072x1920 编译的版本，替换后必须重新签名，否则签名清单与文件不符。
  cp "$X/tb/XeMTLDriver" "$GPU/XeMTLDriver.bundle/Contents/MacOS/XeMTLDriver"
  chmod 755 "$GPU/XeMTLDriver.bundle/Contents/MacOS/XeMTLDriver"
  cp "$X/tb/xemtl-allow.txt" "$GPU/xemtl-allow.txt"
  touch "$GPU/.xemtl-no-pageoff"      # 避免截屏白屏，见 ThinkBook 说明
  mkdir -p "$GPU/xemtl/spvcache" "$GPU/xemtl/aircache"
  # 预编译着色器与翻译器版本 02103d12 对应，可避免首次启动时 WindowServer 长时间编译而超时。
  tar -xzf "$H"/optional-cache/spvcache-*.tar.gz -C "$GPU/xemtl"
  own "$GPU/XeMTLDriver.bundle" "$GPU/xemtl" "$GPU/xemtl-allow.txt"
  chmod 1777 "$GPU/xemtl/aircache"    # 各应用以自己的用户身份写入缓存，与上游一致
  codesign --force --deep --sign - "$GPU/XeMTLDriver.bundle" 2>/dev/null
  codesign --verify --strict "$GPU/XeMTLDriver.bundle"
  for f in "$GPU"/xemtl/*.dylib; do codesign --verify --strict "$f"; done

  # 加速驱动就绪晚于 WindowServer 时，重启一次 WindowServer 让它用上加速。
  cat > "$STATE/wskick.sh" <<'EOF'
#!/bin/bash
# 安全版和过渡版不应触发 WindowServer 重启。只在显式启用 XeGfx 时等待驱动就绪。
sysctl -n kern.bootargs | grep -e '-xedisp=1' >/dev/null || exit 0
for _ in $(seq 90); do [ "$(sysctl -n debug.xegfxaccel_boot 2>/dev/null)" = 2 ] && break; sleep 1; done
[ "$(sysctl -n debug.xegfxaccel_boot 2>/dev/null)" = 2 ] || exit 0
sleep 2
[ "$(sysctl -n debug.xegfxaccel_iop_ok 2>/dev/null || echo 0)" = 0 ] && launchctl kickstart -k system/com.apple.WindowServer
exit 0
EOF
  # 看门狗：只在 armed 存在时工作。连续三次确认同一个 WindowServer 存活且画面在翻转，才算成功。
  cat > "$STATE/watchdog.sh" <<'EOF'
#!/bin/bash
S="/Library/Application Support/T14pGraphics"
[ -f "$S/armed" ] || exit 0
# 用安全版或过渡版启动时 XeGfx 本来就不工作，不能据此判定失败，留到加速版启动时再检查。
sysctl -n kern.bootargs | grep -e '-xedisp=1' >/dev/null || exit 0
log() { echo "$(date '+%F %T') $*" >> /var/log/t14p-graphics.log; }
ok=0 last= previous=0
for _ in $(seq 60); do
  ws=$(pgrep -x WindowServer | head -n 1)
  flips=$(sysctl -n debug.xegfxaccel_iop_xe_flips 2>/dev/null || echo 0)
  # 第一次读到正数只建立基线；累计值卡在同一个正数时也可能是冻结画面。
  if [ "$(sysctl -n debug.xegfxaccel_boot 2>/dev/null)" = 2 ] && [ -n "$ws" ] && [ "$flips" -gt 0 ] 2>/dev/null; then
    if [ "$ws" = "$last" ] && [ "$flips" -gt "$previous" ]; then
      ok=$((ok + 1))
    else
      ok=1
    fi
    last=$ws previous=$flips
    if [ "$ok" -ge 3 ]; then
      mv "$S/armed" "$S/passed" || exit 1
      log "同一 WindowServer 连续两次翻转计数增长，当前 $flips 次"
      exit 0
    fi
  else
    ok=0 last=
  fi
  sleep 3
done
log '约 180 秒内未检测到持续翻转，尝试卸载'
if bash "$S/graphics_macos.sh" uninstall >> /var/log/t14p-graphics.log 2>&1; then
  shutdown -r now
else
  # 失败时保留现场，避免重新进入同一套不完整的驱动。
  log '自动卸载失败，请用过渡版 EFI 启动并手动卸载'
  exit 1
fi
EOF
  write_job io.github.t14p.graphics-wskick wskick.sh
  write_job io.github.t14p.graphics-watchdog watchdog.sh
  own "$STATE"; chmod -R go-w "$STATE"

  if real; then
    local ids=(); for k in $KEXTS; do ids+=(--bundle-identifier "org.watchthelight.$k"); done
    kmutil create -n aux --volume-root / --allow-missing-kdk "${ids[@]}" -r /Library/Extensions \
      -B /System/Library/KernelCollections/BootKernelExtensions.kc \
      -S /System/Library/KernelCollections/SystemKernelExtensions.kc -A "$AUXKC"
    [ -s "$AUXKC" ] || die '辅助内核集合没有生成'
    nvram xegfx-media-gt=%02%00%00%00   # 视频硬解单元在 225H 上会让 WindowServer 崩溃，保持关闭
    pmset -a disablesleep 1             # T14p 的 S0ix 还没适配，睡眠后可能无法唤醒
  fi
  touch "$STATE/armed" "$STATE/installed"
  trap - EXIT
  echo '组件安装完成。请回 Windows/WSL 先备份当前 EFI，再用 build_efi.py --graphics-stage graphics 更新唯一的 dist/EFI，然后重启。进入用户态后检查约 180 秒，超时尝试卸载，成功才重启。'
  echo '自动卸载后或无法启动时，从 Windows 用 restore-efi.ps1 恢复 setup 前的快照。手动卸载：用 setup 阶段启动，再运行 sudo bash tools/graphics_macos.sh uninstall'
}

do_uninstall() {
  [ -e "$STATE/installed" ] || die '没有找到本脚本的安装记录，不做任何改动'
  set_aside
  if real; then nvram -d xegfx-media-gt 2>/dev/null || true; fi
  echo '已卸载，重启后生效。'
}

do_status() {
  if [ -e "$STATE/installed" ]; then echo '已安装'; else echo '未安装'; fi
  if [ -e "$STATE/armed" ]; then echo '看门狗：等待下次启动检查'; fi
  kmutil showloaded --list-only 2>/dev/null | grep watchthelight || echo '内核中没有加载 XeGfx'
  sysctl debug.xegfxaccel_boot debug.xegfxaccel_iop_xe_flips 2>/dev/null || true
}

if real && [ "$(id -u)" != 0 ]; then die '请使用 sudo 运行'; fi
case "${1:-}" in
  install) do_install ;;
  uninstall) do_uninstall ;;
  status) do_status ;;
  *) die '用法：sudo bash tools/graphics_macos.sh install | uninstall | status' ;;
esac
