#!/bin/bash
# 编译红外摄像头工具 t14p-ircam，并先运行描述符解析测试。只需要 Command Line Tools。
# 用法：tools/build_ircam.sh   输出到 dist/ircam/t14p-ircam
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
S="$ROOT/drivers/ircam" O="$ROOT/dist/ircam" B="$ROOT/.cache/ircam"
mkdir -p "$O" "$B"
clang -Wall -Wextra -Werror -g -fsanitize=address,undefined "$S/test_uvc.c" -o "$B/test"
"$B/test" > "$B/test.log"; tail -n 1 "$B/test.log"
clang -fobjc-arc -O2 -Wall -Wextra -Werror -arch x86_64 -mmacosx-version-min=13.0 "$S/ircam.m" \
  -framework Foundation -framework AVFoundation -framework CoreMedia -framework CoreVideo -framework CoreImage \
  -framework ImageIO -framework CoreGraphics -framework IOKit -o "$O/t14p-ircam"
codesign --force --sign - "$O/t14p-ircam" 2>/dev/null
echo "已生成 $O/t14p-ircam"
