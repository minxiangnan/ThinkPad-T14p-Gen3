#!/bin/bash
# Runs as a user LaunchAgent at login (RunAtLoad).  It pulls pending state from the shared
# partition, records this boot in state/boots.jsonl, and captures raw system evidence under
# state/evidence/<boot_id>/ for the objective verifier and for post-mortem debugging.
# It never changes system configuration.
set -u
source "$(dirname "$0")/common.sh" || exit 1
LOG_TAG="boot-collect"
LOG_FILE="$LOG_DIR/boot-collect.log"

wait_for_windowserver() {
  local i=0
  while [ "$i" -lt 36 ]; do
    if pgrep -x WindowServer >/dev/null 2>&1; then return 0; fi
    sleep 5
    i=$((i + 1))
  done
  return 1
}

mkdir -p "$STATE_DIR" "$STATE_DIR/evidence" "$LOG_DIR"
rm -f "$LOOP_HOME/boot-collect.done"

# Pull the latest state (pending.json, rollback-request.json) written by the Windows controller.
# 启动后 exFAT 可能晚挂载。失败时停止，不拿上次实验的 pending 生成本次结论。
i=0
until sync_pull; do
  i=$((i + 1))
  [ "$i" -lt 15 ] || die '共享状态不可用，请检查 T14P-SHARED 和 Windows -Push'
  sleep 2
done

BOOT_TS="$(sysctl -n kern.boottime 2>/dev/null | sed -n 's/.*[ {]sec = \([0-9]*\).*/\1/p')"
[ -n "$BOOT_TS" ] || BOOT_TS="$(date +%s)"
SESS="$(sysctl -n kern.bootsessionuuid 2>/dev/null | tr -d '-' | cut -c1-8)"
[ -n "$SESS" ] || SESS="boot"
BOOT_ID="$(date -u -r "$BOOT_TS" '+%Y%m%d-%H%M%S' 2>/dev/null || date -u '+%Y%m%d-%H%M%S')-${SESS}"
BOOT_DIR="$STATE_DIR/evidence/$BOOT_ID"
mkdir -p "$BOOT_DIR"

PENDING_ATTEMPT=""
PENDING_GATE=""
if [ -f "$STATE_DIR/pending.json" ]; then
  PENDING_ATTEMPT="$(json_get "$STATE_DIR/pending.json" attempt)"
  PENDING_GATE="$(json_get "$STATE_DIR/pending.json" gate)"
  cp "$STATE_DIR/pending.json" "$BOOT_DIR/pending-at-boot.json" 2>/dev/null || true
fi

# Append this boot to boots.jsonl (atomic enough: single O_APPEND line).
printf '{"boot_id": "%s", "ts": "%s", "boot_time": "%s", "pending": "%s", "gate": "%s"}\n' \
  "$BOOT_ID" "$(utc_now)" "$BOOT_TS" "$PENDING_ATTEMPT" "$PENDING_GATE" >> "$STATE_DIR/boots.jsonl"

log "boot $BOOT_ID started; pending=${PENDING_ATTEMPT:-none} gate=${PENDING_GATE:-none}; waiting for WindowServer"
wait_for_windowserver || log "WindowServer did not appear within 180s; collecting anyway"

# ---- raw evidence (all read-only commands) ----------------------------------------------------
{
  sw_vers
  uname -a
  sysctl -n hw.model 2>/dev/null || true
  sysctl -n machdep.cpu.brand_string 2>/dev/null || true
  sysctl -n kern.bootargs 2>/dev/null || true
} > "$BOOT_DIR/os.txt" 2>&1

nvram boot-args > "$BOOT_DIR/nvram-boot-args.txt" 2>&1 || true
sysctl debug 2>/dev/null | grep -i xegfx > "$BOOT_DIR/xegfx-sysctl.txt" 2>&1 || true
kmutil showloaded > "$BOOT_DIR/kmutil-showloaded.txt" 2>&1 || kextstat > "$BOOT_DIR/kmutil-showloaded.txt" 2>&1 || true
ioreg -l -w0 > "$BOOT_DIR/ioreg.txt" 2>&1 || true
system_profiler SPHardwareDataType SPDisplaysDataType SPSoftwareDataType -detailLevel mini > "$BOOT_DIR/system-profiler.txt" 2>&1 || true
pmset -g > "$BOOT_DIR/pmset-g.txt" 2>&1 || true
ifconfig > "$BOOT_DIR/ifconfig.txt" 2>&1 || true
diskutil list > "$BOOT_DIR/diskutil-list.txt" 2>&1 || true
ls -la /Library/Extensions > "$BOOT_DIR/library-extensions.txt" 2>&1 || true
ls -la /Library/GPUBundles >> "$BOOT_DIR/library-extensions.txt" 2>&1 || true
if [ -f /Library/KernelCollections/AuxiliaryKernelExtensions.kc ]; then
  kmutil inspect -a x86_64 -A /Library/KernelCollections/AuxiliaryKernelExtensions.kc > "$BOOT_DIR/auxkc-inspect.txt" 2>&1 || true
fi
find /Library/Logs/DiagnosticReports -maxdepth 1 -type f -name '*.panic' -exec ls -l {} \; > "$BOOT_DIR/panics.txt" 2>&1 || true
df -h > "$BOOT_DIR/df.txt" 2>&1 || true

if py_ok; then
  "$PYTHON_BIN" - "$BOOT_DIR" "$BOOT_ID" "$PENDING_ATTEMPT" "$PENDING_GATE" <<'PY' > "$BOOT_DIR/boot.json" 2>/dev/null || true
import datetime, json, os, sys
boot_dir, boot_id, attempt, gate = sys.argv[1:5]
files = sorted(os.listdir(boot_dir))
print(json.dumps({
    "boot_id": boot_id, "pending": attempt, "gate": gate,
    "collected_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "files": files,
}, ensure_ascii=False, indent=2))
PY
fi

printf '%s' "$BOOT_ID" > "$LOOP_HOME/boot-collect.done"
log "boot $BOOT_ID evidence collected in $BOOT_DIR"
exit 0
