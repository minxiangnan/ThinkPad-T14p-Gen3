#!/bin/bash
# Sync the loop state between this Mac and the shared exFAT partition (T14P-SHARED) that the
# Windows controller also reads/writes.  Usage: sync-state.sh pull|push|both
set -u
source "$(dirname "$0")/common.sh" || exit 1
LOG_TAG="sync"
LOG_FILE="$LOG_DIR/sync.log"

case "${1:-}" in
  pull) sync_pull || die '拉取失败，请检查共享卷、Windows 状态和同步锁' ;;
  push) sync_push || die '未成功同步：本次启动未拉取状态、共享卷缺失或同步忙' ;;
  both)
    sync_pull || die '拉取失败，已阻止后续推送'
    sync_push || die '推送失败'
    ;;
  *) echo "usage: $0 pull|push|both" >&2; exit 2 ;;
esac
exit 0
