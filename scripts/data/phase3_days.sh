#!/usr/bin/env bash
# Phase 3: run each top-50 universe day as soon as its ITCH file is verified.
#   scripts/data/phase3_days.sh ITCH_PYTHON DATE [DATE ...]
# Per day (configs/top50/<DATE>.yaml): wait for the download's .verified
# marker (a file already in place without one, e.g. 2019-07-30, counts as
# verified), then run_universe.py, then the cheap robustness subset. Days run
# one at a time (memory). A day whose summary exists is not re-run. Never
# deletes a raw ITCH file. Log: outputs/top50/pipeline.log. Heavy steps take
# the lock in heavy_lock.sh; a day whose universe run fails is not robustness-run.
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/.venv/Scripts/python"
ITCH_PY="$1"; shift
LOG="$ROOT/outputs/top50/pipeline.log"; mkdir -p "$ROOT/outputs/top50"
. "$ROOT/scripts/data/heavy_lock.sh"
log() { echo "$(date -u +%FT%TZ) $*" >> "$LOG"; }
for date in "$@"; do
  cfg="$ROOT/configs/top50/$date.yaml"
  itch="$ROOT/$(awk '/^  itch_path:/{print $2; exit}' "$cfg")"
  dir="$(dirname "$itch")"
  if [ "$dir" != "$ROOT/data/raw/itch" ]; then  # a downloaded day: wait for its marker
    until [ -f "$dir/.verified" ]; do sleep 60; done
  fi
  [ -f "$itch" ] || { log "$date: no ITCH file $itch, skipped"; continue; }
  out="$ROOT/outputs/top50/$date"
  lock "$date"
  if [ ! -f "$out/summary.md" ]; then
    log "$date: universe start"
    "$PY" -X utf8 "$ROOT/scripts/run_universe.py" --config "$cfg" --itch-python "$ITCH_PY" \
      > "$ROOT/outputs/top50/$date.universe.log" 2>&1
    log "$date: universe exit $?; $(df -h "$ROOT" | tail -1 | awk '{print $4}') free on D:"
  fi
  if [ ! -f "$out/summary.md" ]; then
    log "$date: universe failed, robustness skipped"; unlock; continue
  fi
  if [ ! -f "$out/robustness/bootstrap/summary.md" ]; then
    log "$date: robustness (cheap) start"
    "$PY" -X utf8 "$ROOT/scripts/robustness/run_all.py" --config "$cfg" --cheap \
      > "$ROOT/outputs/top50/$date.robustness.log" 2>&1
    log "$date: robustness exit $?"
  fi
  unlock
done
log "done: $*"
