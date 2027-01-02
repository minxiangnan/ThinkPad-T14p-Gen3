#!/bin/bash
# G7 stress test: disk writes + Metal draws + WindowServer liveness for N hours.
# On clean completion it writes state/stress-result.json (which g7.stress_168h verifies).
#
# Usage: caffeinate -i bash macos/scripts/stress-test.sh --hours 168
#        bash macos/scripts/stress-test.sh --minutes 5      # smoke run (does not satisfy G7)
# If macOS panics or reboots mid-run, the script dies without writing completed=true, so a fresh
# full run is required.  Keep the machine on AC power and do not let it sleep.
set -eu
source "$(dirname "$0")/common.sh" || exit 1
LOG_TAG="stress"
LOG_FILE="$LOG_DIR/stress.log"

HOURS=168
MINUTES=0
[ "$#" = 0 ] || HOURS=0
# 必须同时提供选项和值；五分钟冒烟测试绝不可叠加默认的七天时长。
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || die '缺少时长'
  case "$1" in
    --hours) HOURS="${2:-168}"; shift 2 ;;
    --minutes) MINUTES="${2:-0}"; shift 2 ;;
    *) echo "usage: $0 [--hours N] [--minutes N]" >&2; exit 2 ;;
  esac
done
case "$HOURS" in ''|*[!0-9]*) echo "--hours must be an integer" >&2; exit 2 ;; esac
case "$MINUTES" in ''|*[!0-9]*) echo "--minutes must be an integer" >&2; exit 2 ;; esac
DURATION=$((HOURS * 3600 + MINUTES * 60))
[ "$DURATION" -gt 0 ] || { echo "duration must be > 0" >&2; exit 2; }

mkdir -p "$STATE_DIR" "$LOOP_HOME/logs"
START_TS="$(date +%s)"
START_ISO="$(utc_now)"
# 不能覆盖固定路径或写满系统卷；失败中止且不沿用上一次的成功记录。
TMP_FILE="$(mktemp "${TMPDIR:-/tmp}/t14p-stress.XXXXXXXX")"
trap 'rm -f "$TMP_FILE"' EXIT
printf '%s\n' '{"completed":false}' > "$STATE_DIR/stress-result.json"
PROBE="$STATE_DIR/bin/t14p-metalprobe"
[ -x "$PROBE" ] || PROBE="/usr/local/bin/t14p-metalprobe"
[ -x "$PROBE" ] || die "请先编译 Metal 探针"

CYCLES=0
PROBE_FAILS=0
WS_RESTARTS=0
LAST_WS="$(pgrep -x WindowServer 2>/dev/null | head -n 1)"
[ -n "$LAST_WS" ] || die "WindowServer 不可用"
log "stress test start: target=${DURATION}s probe=${PROBE:-none} state=$STATE_DIR"

while :; do
  NOW="$(date +%s)"
  ELAPSED=$((NOW - START_TS))
  [ "$ELAPSED" -ge "$DURATION" ] && break

  # 周期探测只写少量数据；大量磁盘读写由真实工作负载覆盖，避免七天重复写入数十 TB。
  AVAIL_MB="$(df -m "${TMPDIR:-/tmp}" 2>/dev/null | awk 'NR==2 {print $4}')"
  case "$AVAIL_MB" in ''|*[!0-9]*) AVAIL_MB=0 ;; esac
  [ "$AVAIL_MB" -ge 2048 ] || die "临时盘不足 2 GiB，停止测试"
  SIZE_MB=8
  dd if=/dev/zero of="$TMP_FILE" bs=1m count="$SIZE_MB" 2>/dev/null || die "磁盘写入失败"

  if [ -n "$PROBE" ]; then
    if ! "$PROBE" --stress > "$STATE_DIR/stress-probe-last.json" 2>&1; then
      PROBE_FAILS=$((PROBE_FAILS + 1))
      log "metal probe --stress failed (count=$PROBE_FAILS): $(cat "$STATE_DIR/stress-probe-last.json" 2>/dev/null)"
    fi
  fi

  WS_NOW="$(pgrep -x WindowServer 2>/dev/null | head -n 1)"
  if [ -n "$LAST_WS" ] && [ "$WS_NOW" != "$LAST_WS" ]; then
    WS_RESTARTS=$((WS_RESTARTS + 1))
    log "WindowServer PID changed: $LAST_WS -> ${WS_NOW:-none}"
  fi
  LAST_WS="$WS_NOW"

  CYCLES=$((CYCLES + 1))
  NOW2="$(date +%s)"
  ELAPSED2=$((NOW2 - START_TS))
  printf '{"updated_at": "%s", "elapsed_seconds": %s, "target_seconds": %s, "cycles": %s, "probe_fails": %s, "windowserver_restarts": %s, "last_windowserver_pid": "%s"}\n' \
    "$(utc_now)" "$ELAPSED2" "$DURATION" "$CYCLES" "$PROBE_FAILS" "$WS_RESTARTS" "${WS_NOW:-}" \
    > "$STATE_DIR/stress-progress.json"

  # 每分钟采样一次，最后一次只等待剩余时长。
  LEFT=$((DURATION - ELAPSED2))
  if [ "$LEFT" -le 0 ]; then break; fi
  NAP=60
  [ "$LEFT" -lt "$NAP" ] && NAP="$LEFT"
  sleep "$NAP"
done

END_TS="$(date +%s)"
DUR=$((END_TS - START_TS))
PANICS=0
for f in /Library/Logs/DiagnosticReports/*.panic; do
  [ -f "$f" ] || continue
  MT="$(stat -f %m "$f" 2>/dev/null || echo 0)"
  case "$MT" in ''|*[!0-9]*) MT=0 ;; esac
  [ "$MT" -ge "$START_TS" ] && PANICS=$((PANICS + 1))
done

if py_ok; then
  "$PYTHON_BIN" - "$STATE_DIR/stress-result.json" "$START_ISO" "$(utc_now)" "$DUR" "$DURATION" "$CYCLES" "$PANICS" "$PROBE_FAILS" "$WS_RESTARTS" "$PROBE" <<'PY'
import json, sys
path, start, end, dur, target, cycles, panics, pfails, ws, probe = sys.argv[1:11]
data = {
    "schema": 1, "completed": True, "started_at": start, "ended_at": end,
    "duration_seconds": int(dur), "target_seconds": int(target),
    "duration_hours": round(int(dur) / 3600.0, 4),
    "cycles": int(cycles), "panics": int(panics), "probe_fails": int(pfails),
    "windowserver_restarts": int(ws), "metal_probe": probe,
}
open(path, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
PY
else
  printf '{"schema": 1, "completed": true, "duration_seconds": %s, "duration_hours": %s, "cycles": %s, "panics": %s, "probe_fails": %s, "windowserver_restarts": %s}\n' \
    "$DUR" "$(awk "BEGIN {printf \"%.4f\", $DUR/3600}")" "$CYCLES" "$PANICS" "$PROBE_FAILS" "$WS_RESTARTS" > "$STATE_DIR/stress-result.json"
fi

sync_push || true
log "stress test complete: duration=${DUR}s cycles=$CYCLES panics=$PANICS probe_fails=$PROBE_FAILS ws_restarts=$WS_RESTARTS"
cat "$STATE_DIR/stress-result.json" 2>/dev/null || true
exit 0
