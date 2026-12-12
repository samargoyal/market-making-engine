#!/usr/bin/env bash
# Run one heavy command under the Phase 3 heavy lock (heavy_lock.sh), so it
# never overlaps a conversion or backtest of phase3_days.sh or
# selection_check.sh (memory). Logs start and exit to outputs/top50/pipeline.log.
#   scripts/data/with_lock.sh LABEL LOGFILE command [args ...]
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
LABEL="$1"; OUT="$2"; shift 2
LOG="$ROOT/outputs/top50/pipeline.log"
. "$ROOT/scripts/data/heavy_lock.sh"
lock "$LABEL"
echo "$(date -u +%FT%TZ) $LABEL: start" >> "$LOG"
"$@" > "$OUT" 2>&1
code=$?
echo "$(date -u +%FT%TZ) $LABEL: exit $code" >> "$LOG"
unlock
exit $code
