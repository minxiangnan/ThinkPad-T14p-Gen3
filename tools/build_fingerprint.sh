#!/bin/bash
# 编译指纹工具 t14p-fp 和 PAM 模块，并先运行模拟传感器测试。只需要 Command Line Tools。
# 用法：tools/build_fingerprint.sh   输出到 dist/fingerprint/
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
S="$ROOT/drivers/fingerprint" P="$ROOT/third_party/libfprint-synaptics" O="$ROOT/dist/fingerprint" B="$ROOT/.cache/fingerprint"
mkdir -p "$O" "$B"
CF=(-std=gnu11 -O2 -Wall -Wextra -Werror -arch x86_64 -mmacosx-version-min=13.0 -I"$S" -I"$P" -I"$S/compat")
clang "${CF[@]}" -g -fsanitize=address,undefined "$S/test_fp.c" "$S/fp_core.c" "$P/bmkt_message.c" -o "$B/test"
"$B/test"
FW=(-framework IOKit -framework CoreFoundation)
clang "${CF[@]}" "$S/main.c" "$S/fp_core.c" "$S/fp_usb.c" "$P/bmkt_message.c" "${FW[@]}" -o "$O/t14p-fp"
# 只导出 PAM 入口，避免与加载它的程序重名
clang "${CF[@]}" -bundle "$S/pam_t14p_fp.c" "$S/fp_core.c" "$S/fp_usb.c" "$P/bmkt_message.c" "${FW[@]}" -lpam \
  -Wl,-exported_symbol,_pam_sm_authenticate -Wl,-exported_symbol,_pam_sm_setcred -o "$O/pam_t14p_fp.so.2"
# 入口没有导出时，系统会找不到模块；在这里就要发现
for f in _pam_sm_authenticate _pam_sm_setcred; do nm -gU "$O/pam_t14p_fp.so.2" | grep -q " T $f\$" || { echo "没有导出 $f" >&2; exit 1; }; done
codesign --force --sign - "$O/t14p-fp" "$O/pam_t14p_fp.so.2" 2>/dev/null
echo "已生成 $O"
