#!/bin/bash
# Informational helper for G3: dumps accelerator / VideoToolbox related facts.  Not a gate check.
set -u
source "$(dirname "$0")/common.sh" || exit 1
OUT="${1:-$LOG_DIR/videotoolbox-check.txt}"
mkdir -p "$(dirname "$OUT")"
{
  echo "== date =="; date
  echo "== Graphics/Displays =="; system_profiler SPDisplaysDataType 2>&1
  echo "== IOAccelerator / Metal =="; ioreg -l -w0 2>/dev/null | grep -E "IOAccelerator|MetalPluginName|IOGVA|VideoToolbox|XeGfx" | head -80
  echo "== XeGfx sysctls =="; sysctl debug 2>/dev/null | grep -i xegfx
  echo "== LaunchAgents/Daemons =="; ls -la /Library/LaunchDaemons 2>/dev/null | grep -iE "xegfx|xemtl|wskick|t14p" || true
} > "$OUT" 2>&1
echo "wrote $OUT"
