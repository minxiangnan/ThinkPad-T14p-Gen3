#!/bin/bash
# 脚本直接跟随当前仓库运行；只写入当前用户的私有目录，不需要 root 或全局守护服务。
umask 077
export PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STATE_DIR="$REPO_DIR/state"
LOOP_HOME="${T14P_LOOP_HOME:-$STATE_DIR/local}"
LOG_DIR="$LOOP_HOME/logs"
SHARED_STATE="${T14P_SHARED_STATE:-/Volumes/T14P-SHARED/t14p/state}"
PYTHON_BIN="${T14P_PYTHON:-}"
if [ -z "$PYTHON_BIN" ]; then
  PYTHON_BIN="$(command -v python3 2>/dev/null || true)"
fi
[ -n "$PYTHON_BIN" ] || PYTHON_BIN="/usr/bin/python3"

log() {
  mkdir -p "$LOG_DIR" 2>/dev/null || true
  printf '%s [%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "${LOG_TAG:-t14p-loop}" "$*" >> "${LOG_FILE:-$LOG_DIR/loop.log}" 2>/dev/null || true
  printf '%s\n' "$*" >&2
}

die() {
  log "ERROR: $*"
  exit 1
}

have() { command -v "$1" >/dev/null 2>&1; }

py_ok() {
  [ -x "$PYTHON_BIN" ] || return 1
  "$PYTHON_BIN" -c 'import sys' >/dev/null 2>&1
}

json_get() {
  # json_get <file> <key>: print a top-level JSON value or nothing
  py_ok || return 0
  "$PYTHON_BIN" - "$1" "$2" 2>/dev/null <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    v = d.get(sys.argv[2], "")
    print("" if v is None else v)
except Exception:
    print("")
PY
}

utc_now() { date -u '+%Y-%m-%dT%H:%M:%SZ'; }

_sync_lock() {
  local i=0
  mkdir -p "$LOOP_HOME" 2>/dev/null || true
  while ! mkdir "$LOOP_HOME/.sync.lock" 2>/dev/null; do
    i=$((i + 1))
    [ "$i" -gt 30 ] && return 1
    sleep 2
  done
  return 0
}

_sync_unlock() { rmdir "$LOOP_HOME/.sync.lock" 2>/dev/null || true; }

# 不从 exFAT 导入可执行探针，也不把本地身份、原始取证、私人快照或启动标记发送出去。
copy_state() {
  /usr/bin/rsync -rt --exclude=/local --exclude=/evidence --exclude=/g0 --exclude=/lkg \
    --exclude=/smbios.json --exclude=/windows-preflight --exclude=/bin "$1/" "$2/"
}

sync_pull() {
  # shared exFAT state partition -> local repo state (only when the volume is mounted)
  [ -s "$SHARED_STATE/state.json" ] || return 1
  mkdir -p "$STATE_DIR" || return 1
  _sync_lock || return 1
  local rc=0 name session
  session="$(boot_session)"
  rm -f "$LOOP_HOME/pulled.session"
  copy_state "$SHARED_STATE" "$STATE_DIR" || rc=$?
  # 同步只合并不删除。Windows 已消耗的请求和已清除的人工结果不能在下一次开机复活。
  if [ "$rc" -eq 0 ] && [ -s "$SHARED_STATE/state.json" ] && [ -n "$session" ]; then
    for name in pending.json rollback-request.json; do
      [ -f "$STATE_DIR/$name" ] || continue
      [ -f "$SHARED_STATE/$name" ] || rm -f "$STATE_DIR/$name" || rc=1
    done
    if [ -d "$STATE_DIR/manual" ]; then
      for name in "$STATE_DIR"/manual/*.json; do
        [ -f "$name" ] || continue
        [ -f "$SHARED_STATE/manual/${name##*/}" ] || rm -f "$name" || rc=1
      done
    fi
    if [ "$rc" -eq 0 ]; then printf '%s' "$session" > "$LOOP_HOME/pulled.session" || rc=1; fi
  else
    rc=1
  fi
  _sync_unlock
  return $rc
}

sync_push() {
  # local repo state -> shared exFAT state partition
  # 本次启动未成功接收 Windows 状态时，定时任务不允许把旧实验覆盖回共享盘。
  [ -s "$SHARED_STATE/state.json" ] && [ -s "$STATE_DIR/state.json" ] || return 1
  _sync_lock || return 1
  if [ ! -s "$LOOP_HOME/pulled.session" ] || [ "$(cat "$LOOP_HOME/pulled.session")" != "$(boot_session)" ]; then
    _sync_unlock
    return 1
  fi
  copy_state "$STATE_DIR" "$SHARED_STATE" 2>/dev/null
  local rc=$?
  _sync_unlock
  return $rc
}

boot_session() {
  sysctl -n kern.bootsessionuuid 2>/dev/null | tr -d '\n-'
}

current_boot_id() {
  # 两个 launchd 任务无固定次序，不能只凭上次遗留的 done 文件判断本次已采集。
  local id session
  [ -s "$LOOP_HOME/boot-collect.done" ] || return 1
  session="$(boot_session)"
  [ -n "$session" ] || return 1
  id="$(cat "$LOOP_HOME/boot-collect.done")"
  [[ "$id" =~ ^[0-9]{8}-[0-9]{6}-[[:xdigit:]]{8}$ ]] && [ "${id##*-}" = "${session:0:8}" ] || return 1
  printf '%s' "$id"
}
