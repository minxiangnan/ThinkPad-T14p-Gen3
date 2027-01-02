#!/bin/bash
# Builds the two small Swift probes used by the objective verifier:
#   state/bin/t14p-metalprobe     (Metal device + render + readback test)
#   state/bin/t14p-displayprobe   (current display mode + advertised refresh rates)
# Needs Xcode Command Line Tools: xcode-select --install
# Usage: bash macos/scripts/build-probes.sh [--install-system]
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
OUT="$ROOT/state/bin"
mkdir -p "$OUT"

if ! command -v swiftc >/dev/null 2>&1; then
  echo "ERROR: swiftc not found. Install Xcode Command Line Tools first: xcode-select --install" >&2
  exit 1
fi

echo "Compiling t14p-metalprobe ..."
swiftc -parse-as-library -O "$ROOT/tools/probes/metal_probe.swift" -o "$OUT/t14p-metalprobe"
echo "Compiling t14p-displayprobe ..."
swiftc -parse-as-library -O "$ROOT/tools/probes/display_probe.swift" -o "$OUT/t14p-displayprobe"
chmod 755 "$OUT/t14p-metalprobe" "$OUT/t14p-displayprobe"

echo "Built: $OUT/t14p-metalprobe $OUT/t14p-displayprobe"
echo "--- t14p-metalprobe smoke output ---"
"$OUT/t14p-metalprobe" || echo "(metal probe returned non-zero; expected before a working GPU driver)"
echo "--- t14p-displayprobe summary ---"
"$OUT/t14p-displayprobe" > "$OUT/display-probe.json" || true
if command -v python3 >/dev/null 2>&1; then
  python3 - "$OUT/display-probe.json" <<'PY' || true
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    for disp in d.get("displays", []):
        cur = disp.get("current", {})
        rates = sorted({round(float(m.get("refresh_hz", 0)), 2) for m in disp.get("modes", [])}, reverse=True)[:8]
        print(f"display {disp.get('id')} main={disp.get('is_main')} current={cur.get('width')}x{cur.get('height')} "
              f"pixels={cur.get('pixel_width')}x{cur.get('pixel_height')} @ {cur.get('refresh_hz')} Hz; rates>=: {rates}")
except Exception as exc:
    print("could not parse display probe output:", exc)
PY
fi

if [ "${1:-}" = "--install-system" ]; then
  if [ "$(id -u)" = "0" ]; then
    install -m 755 -o root -g wheel "$OUT/t14p-metalprobe" /usr/local/bin/t14p-metalprobe
    install -m 755 -o root -g wheel "$OUT/t14p-displayprobe" /usr/local/bin/t14p-displayprobe
    echo "Installed probes to /usr/local/bin"
  else
    echo "Not root: skipping /usr/local/bin install (the verifier also looks in state/bin/)"
  fi
fi
