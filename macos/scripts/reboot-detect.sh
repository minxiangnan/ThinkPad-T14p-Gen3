#!/bin/bash
# Runs as a user LaunchAgent at login (RunAtLoad, after boot-collect in practice).  If pending.json
# names an attempt, waits for the desktop to settle, runs the objective verifier for that gate
# (recording the verdict into the attempt), and pushes state back to the shared partition.
# Never changes system configuration or decides promote/rollback: that is the agent's/human's job.
set -u
source "$(dirname "$0")/common.sh" || exit 1
LOG_TAG="reboot-detect"
LOG_FILE="$LOG_DIR/reboot-detect.log"

mkdir -p "$STATE_DIR" "$LOG_DIR"

# 只等本次启动。boot-collect 已拉取过状态，再拉一次会覆盖刚追加的 boots.jsonl。
i=0
until BOOT_ID="$(current_boot_id)"; do
  i=$((i + 1))
  [ "$i" -lt 150 ] || die '等待本次开机采集超时；不使用旧启动证据'
  sleep 2
done
BOOT_DIR="$STATE_DIR/evidence/$BOOT_ID"
mkdir -p "$BOOT_DIR"

write_auto() {
  # write_auto <status> <verdict> <detail>
  local status="$1" verdict="$2" detail="$3"
  py_ok || return 0
  "$PYTHON_BIN" - "$STATE_DIR/auto-verify.json" "$status" "$verdict" "${4:-}" "${5:-}" "$detail" <<'PY' 2>/dev/null || true
import datetime, json, sys
path, status, verdict, attempt, gate, detail = sys.argv[1:7]
json.dump({
    "schema": 1, "status": status, "verdict": verdict, "attempt": attempt or None, "gate": gate or None,
    "detail": detail, "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
}

if [ ! -f "$STATE_DIR/pending.json" ]; then
  write_auto "no_pending" "" "" "no pending.json at boot; nothing to verify"
  log "no pending reboot request; done (boot $BOOT_ID)"
  sync_push || true
  exit 0
fi

ATTEMPT="$(json_get "$STATE_DIR/pending.json" attempt)"
GATE="$(json_get "$STATE_DIR/pending.json" gate)"
log "pending attempt=$ATTEMPT gate=$GATE"

if ! py_ok; then
  write_auto "error" "" "python3 missing" "$ATTEMPT" "$GATE"
  log "ERROR: python3 not usable at $PYTHON_BIN; install Xcode Command Line Tools (xcode-select --install)"
  sync_push || true
  exit 0
fi

# Expiry: do not auto-verify an expired pending request.
EXPIRED="$("$PYTHON_BIN" - "$STATE_DIR/pending.json" <<'PY' 2>/dev/null || echo 1
import datetime, json, sys
try:
    p = json.load(open(sys.argv[1], encoding="utf-8"))
    exp = p.get("expires_at")
    if not exp:
        print(1)
    else:
        dt = datetime.datetime.strptime(exp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        print(1 if datetime.datetime.now(datetime.timezone.utc) > dt else 0)
except Exception:
    print(1)
PY
)"
if [ "$EXPIRED" = "1" ]; then
  write_auto "expired" "" "pending request expired before verification" "$ATTEMPT" "$GATE"
  log "pending attempt $ATTEMPT expired; not verifying"
  sync_push || true
  exit 0
fi

# Wait for a settled desktop: uptime >= 25s and WindowServer present (max 180s).
i=0
while [ "$i" -lt 60 ]; do
  BOOT_TS="$(sysctl -n kern.boottime 2>/dev/null | sed -n 's/.*[ {]sec = \([0-9]*\).*/\1/p')"
  NOW="$(date +%s)"
  UPTIME=0
  [ -n "$BOOT_TS" ] && UPTIME=$((NOW - BOOT_TS))
  if [ "$UPTIME" -ge 25 ] && pgrep -x WindowServer >/dev/null 2>&1; then break; fi
  sleep 3
  i=$((i + 1))
done

if [ ! -f "$REPO_DIR/hackctl.py" ]; then
  write_auto "error" "" "repo missing at $REPO_DIR/hackctl.py" "$ATTEMPT" "$GATE"
  log "ERROR: $REPO_DIR/hackctl.py missing; check the local checkout"
  sync_push || true
  exit 0
fi

# 自动任务不截取用户桌面；仅记录验收结果。共享卷上的标识不得充当任意文件路径。
[[ "$ATTEMPT" =~ ^A-[0-9]+$ && "$GATE" =~ ^G[1-7]$ ]] || die '待处理实验标识或阶段非法'
cd "$REPO_DIR" || exit 0
VERIFY_LOG="$BOOT_DIR/verify.txt"
"$PYTHON_BIN" hackctl.py verify --gate "$GATE" --attempt "$ATTEMPT" --apply > "$VERIFY_LOG" 2>&1
RC=$?

VERDICT=""
REPORT="$STATE_DIR/attempts/$ATTEMPT/report-latest.json"
if [ -f "$REPORT" ]; then
  VERDICT="$(json_get "$REPORT" verdict)"
fi
if [ "$RC" = 0 ] && [ "$VERDICT" = PASS ]; then
  write_auto "verified" "${VERDICT:-PASS}" "verifier completed; review state and promote if accepted" "$ATTEMPT" "$GATE"
  log "VERDICT ${VERDICT:-PASS} for $ATTEMPT ($GATE) — awaiting promote/rollback decision"
elif [ "$RC" = 2 ] && [ "$VERDICT" = FAIL ]; then
  write_auto "verified" "${VERDICT:-FAIL}" "verifier completed; review blocking failures, then rollback" "$ATTEMPT" "$GATE"
  log "VERDICT ${VERDICT:-FAIL} for $ATTEMPT ($GATE) — see $VERIFY_LOG"
else
  write_auto "error" "" "verifier rc=$RC; see $VERIFY_LOG" "$ATTEMPT" "$GATE"
  log "verifier error rc=$RC for $ATTEMPT ($GATE); see $VERIFY_LOG"
fi

sync_push || true
exit 0
