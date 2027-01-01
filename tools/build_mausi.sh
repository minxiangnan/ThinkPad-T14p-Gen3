#!/bin/bash
# 从上游源码编译支持 T14p 有线网卡（Intel I219-V，8086:57A1）的 IntelMausiEthernet.kext。
#
# 背景：上游最新发行版 3.0.1 不认识 57A1；源码 3.1.0（b50f9d2）已经加入，但作者还没有发布成品。
# 用法：tools/build_mausi.sh            在 macOS 上运行，只需要 Command Line Tools，不需要完整 Xcode。
# 源码：third_party/IntelMausiEthernet/（上游提交 b50f9d2 + 57A1 专用补丁，改动记录见 third_party/README.md）。
# 输出：third_party/prebuilt/IntelMausiEthernet-3.1.0-b50f9d2-57a1.zip（build_efi.py 会按 sources.json 里的 SHA-256 校验它）。
# 注意：重新编译后哈希会变化，必须同步更新 tools/sources.json。
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK="$ROOT/.cache/mausi"
# 内核头文件是未改动的编译工具，体积 16 MB，因此不收录进仓库，只按固定提交下载。
SDK_REV=3f750085caa17ec3a7880f11c11bf4f48cd6a164
VERSION=3.1.0 BUILD=3.1.002
ID=com.insanelymac.IntelMausiEthernet

mkdir -p "$WORK"
[ -d "$WORK/sdk/.git" ] || git clone -q https://github.com/acidanthera/MacKernelSDK "$WORK/sdk"
[ "$(git -C "$WORK/sdk" rev-parse HEAD)" = "$SDK_REV" ] || git -C "$WORK/sdk" checkout -q "$SDK_REV"
[ "$(git -C "$WORK/sdk" rev-parse HEAD)" = "$SDK_REV" ]

S="$ROOT/third_party/IntelMausiEthernet/IntelMausiEthernet" O="$WORK/obj"
rm -rf "$O"; mkdir -p "$O"
# 内核扩展的固定编译选项：无标准库、无红区、无栈保护，最低系统 10.15 与上游工程一致。
FLAGS=(-arch x86_64 -mmacosx-version-min=10.15 -O2 -mkernel -nostdinc -fno-builtin -fno-stack-protector
       -fno-common -DKERNEL -DKERNEL_PRIVATE -DDRIVER_PRIVATE -DAPPLE -DNeXT -D__KERNEL__ -DNDEBUG
       -I"$WORK/sdk/Headers" -I"$S" -include "$S/IntelMausiEthernetV2-Prefix.pch" -w)

# kmod_info 由 Xcode 自动生成；这里手写等价内容，IOKit 驱动的启动入口由 libkmod 提供。
cat > "$O/info.c" <<EOF
#include <mach/mach_types.h>
extern kern_return_t _start(kmod_info_t *ki, void *d);
extern kern_return_t _stop(kmod_info_t *ki, void *d);
__attribute__((visibility("default"))) KMOD_EXPLICIT_DECL($ID, "$BUILD", _start, _stop)
__private_extern__ kmod_start_func_t *_realmain = 0;
__private_extern__ kmod_stop_func_t *_antimain = 0;
__private_extern__ int _kext_apple_cc = __APPLE_CC__;
EOF

pids=()
for f in netdev mac phy nvm manage ich8lan; do
  clang "${FLAGS[@]}" -std=gnu17 -c "$S/$f.c" -o "$O/$f.o" & pids+=($!)
done
for f in IntelMausiEthernet IntelMausiHardware IntelMausiSetup IntelMausiVTD MausiRxPool; do
  clang++ "${FLAGS[@]}" -std=gnu++17 -fno-exceptions -fno-rtti -fapple-kext -c "$S/$f.cpp" -o "$O/$f.o" & pids+=($!)
done
clang "${FLAGS[@]}" -std=gnu17 -c "$O/info.c" -o "$O/info.o" & pids+=($!)
# 逐个等待，任何一个文件编译失败都让脚本失败。
for p in "${pids[@]}"; do wait "$p"; done

K="$O/IntelMausiEthernet.kext"
mkdir -p "$K/Contents/MacOS"
# 保留链接器生成的 UUID：它由内容计算，方便在崩溃日志里确认加载的是哪一个成品。
clang++ -arch x86_64 -mmacosx-version-min=10.15 -nostdlib -Xlinker -kext -Xlinker -export_dynamic \
  "$O"/*.o -L"$WORK/sdk/Library/x86_64" -lkmod -o "$K/Contents/MacOS/IntelMausiEthernet"

# 展开 Info.plist 中的 Xcode 变量。
sed -e "s/\${PRODUCT_NAME:rfc1034identifier}/IntelMausiEthernet/g" -e "s/\${PRODUCT_NAME}/IntelMausiEthernet/g" \
    -e "s/\${EXECUTABLE_NAME}/IntelMausiEthernet/g" -e "s/\$(MODULE_VERSION)/$BUILD/g" -e "s/\$MODULE_VERSION/$BUILD/g" \
    -e "s/\$(MARKETING_VERSION)/$VERSION/g" "$S/Info.plist" > "$K/Contents/Info.plist"
plutil -lint -s "$K/Contents/Info.plist"
! grep -q '\$' "$K/Contents/Info.plist"
# GPL 要求随成品附带许可证，源码位置写在 third_party/README.md。
cp "$S/gpl.txt" "$K/Contents/gpl.txt"

mkdir -p "$ROOT/third_party/prebuilt"
OUT="$ROOT/third_party/prebuilt/IntelMausiEthernet-$VERSION-b50f9d2-57a1.zip"
rm -f "$OUT"
# 固定时间戳并去掉额外属性，让同一工具链的两次编译得到相同压缩包。
find "$K" -exec touch -t 202601010000 {} +
(cd "$O" && zip -qrX "$OUT" IntelMausiEthernet.kext)
shasum -a 256 "$OUT"
