#!/bin/bash
# 编译内置数字麦克风驱动 ArlDmic：内核扩展、守护进程、CoreAudio 插件和诊断工具。
#
# 用法：tools/build_mic.sh        在 macOS 上运行，只需要 Command Line Tools。
# 源码：third_party/ThinkBook-14-G7-IAH/kexts/ArlDmic（我们改了守护进程，见 third_party/README.md）。
# 输出：third_party/prebuilt/ArlDmic-1.0.0-t14p.zip。重新编译后哈希变化时，要同步更新 tools/sources.json。
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
S="$ROOT/third_party/ThinkBook-14-G7-IAH/kexts/ArlDmic" O="$ROOT/.cache/mic"
SDK_REV=3f750085caa17ec3a7880f11c11bf4f48cd6a164   # 与 build_mausi.sh 使用同一份内核头文件
SDK="$ROOT/.cache/mausi/sdk"
mkdir -p "$O" "$ROOT/.cache/mausi" "$ROOT/third_party/prebuilt"
[ -d "$SDK/.git" ] || git clone -q https://github.com/acidanthera/MacKernelSDK "$SDK"
[ "$(git -C "$SDK" rev-parse HEAD)" = "$SDK_REV" ] || git -C "$SDK" checkout -q "$SDK_REV"

# 先跑解析测试：配置取错会导致录音静音，离线就能发现。
clang -g -fsanitize=address,undefined -Wall -Wextra -Werror -I"$S/userspace" "$ROOT/tools/test_nhlt_dmic.c" -o "$O/test"
"$O/test" "$ROOT/t14p-dump/acpi/nhlt.dat"

MAC_KERNEL_SDK="$SDK" OUT_DIR="$O/build" bash "$S/build.sh" > "$O/build.log" 2>&1 || { tail -n 30 "$O/build.log"; exit 1; }
OUT="$ROOT/third_party/prebuilt/ArlDmic-1.0.0-t14p.zip"
find "$O/build" -exec touch -t 202601010000 {} +   # 固定时间戳，让两次编译的压缩包一致
TMP="$O/out.zip"
(cd "$O/build" && zip -qrX "$TMP.new" ArlDmic.kext ArlDmic.driver arldmicd arldmicctl)
mv -f "$TMP.new" "$OUT"
shasum -a 256 "$OUT"
