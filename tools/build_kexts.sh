#!/bin/bash
# 编译睡眠与 CPU 频率相关的内核扩展：S0ixStandby、DeepIdleInputWake、ThinkBookHWPFix。
#
# 用法：tools/build_kexts.sh      在 macOS 上运行，只需要 Command Line Tools。
# 源码与改动：见 third_party/README.md。
# 输出：third_party/prebuilt/T14p-kexts.zip。重新编译后哈希变化时，要同步更新 tools/sources.json。
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
C="$ROOT/.cache" O="$ROOT/.cache/kexts" S0="$ROOT/third_party/S0ixStandby"
SDK="$C/mausi/sdk" SDK_REV=3f750085caa17ec3a7880f11c11bf4f48cd6a164   # 与 build_mausi.sh 相同
LILU="$C/lilu" LILU_REV=05001c3997eb2d7f342ebf006068702732710e37      # 1.7.3，与 EFI 中的 Lilu 同版本
mkdir -p "$C/mausi" "$O" "$ROOT/third_party/prebuilt"
[ -d "$SDK/.git" ] || git clone -q https://github.com/acidanthera/MacKernelSDK "$SDK"
[ "$(git -C "$SDK" rev-parse HEAD)" = "$SDK_REV" ] || git -C "$SDK" checkout -q "$SDK_REV"
[ -d "$LILU/.git" ] || git -c advice.detachedHead=false clone -q --depth 1 --branch 1.7.3 https://github.com/acidanthera/Lilu "$LILU"
[ "$(git -C "$LILU" rev-parse 'HEAD^{commit}')" = "$LILU_REV" ] || [ "$(git -C "$LILU" rev-parse 1.7.3)" = "$LILU_REV" ] ||
  { echo 'Lilu 版本不符' >&2; exit 1; }

# 把源码复制到缓存目录再编译，避免中间文件落进 third_party。
W=$(mktemp -d "$O/work.XXXXXX")
cp -R "$S0" "$W/s0"
# 三个项目互不依赖，并行编译，各自写日志。
make -C "$W/s0" SDK="$SDK" > "$O/s0ix.log" 2>&1 & p1=$!
make -C "$W/s0/DeepIdleInputWake" SDK="$SDK" LILU="$LILU" MACKERNELSDK="$SDK" > "$O/wake.log" 2>&1 & p2=$!
MAC_KERNEL_SDK="$SDK" LILU_DIR="$LILU/Lilu" OUT_DIR="$W/hwp" \
  bash "$ROOT/third_party/ThinkBook-14-G7-IAH/kexts/ThinkBookHWPFix/build.sh" > "$O/hwp.log" 2>&1 & p3=$!
ok=1
wait $p1 || { ok=0; tail -n 20 "$O/s0ix.log"; }
wait $p2 || { ok=0; tail -n 20 "$O/wake.log"; }
wait $p3 || { ok=0; tail -n 20 "$O/hwp.log"; }
[ $ok = 1 ]

mkdir "$W/out"
for n in S0ixStandby DeepIdleInputWake ThinkBookHWPFix; do
  k=$(find "$W" -type d -name "$n.kext" -not -path "$W/out/*" | head -n 1)
  [ -n "$k" ] && [ -f "$k/Contents/MacOS/$n" ]
  ditto "$k" "$W/out/$n.kext"
done
find "$W/out" -exec touch -t 202601010000 {} +   # 固定时间戳，让两次编译的压缩包一致
(cd "$W/out" && zip -qrX "$W/out.zip" ./*.kext)
mv -f "$W/out.zip" "$ROOT/third_party/prebuilt/T14p-kexts.zip"
shasum -a 256 "$ROOT/third_party/prebuilt/T14p-kexts.zip"
