#!/usr/bin/env bash
# Phase 3 selection check: run one earlier day with ITS OWN top-50 list.
#   scripts/data/selection_check.sh ITCH_PYTHON ITCHSCAN_EXE DATE STEM
# e.g. ... 2019-03-27 03272019. Waits for the download's .verified marker,
# scans the day (scripts/data/itchscan.c, built outside data/) into
# outputs/nasdaq_symbols_<DATE>_rows.csv, writes configs/top50_own/<DATE>.yaml,
# then runs the universe and the cheap robustness subset. Its heavy steps take
# the lock in heavy_lock.sh, shared with phase3_days.sh, so the two never
# convert or backtest at the same time (memory; they share D:/mmdata/<DATE>).
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/.venv/Scripts/python"
ITCH_PY="$1"; SCAN="$2"; DATE="$3"; STEM="$4"
LOG="$ROOT/outputs/top50/pipeline.log"
log() { echo "$(date -u +%FT%TZ) own-$DATE: $*" >> "$LOG"; }
. "$ROOT/scripts/data/heavy_lock.sh"
dir="$ROOT/data/raw/itch/$STEM"
until [ -f "$dir/.verified" ]; do sleep 60; done
gz="$(ls "$dir"/*.gz | head -1)"
table="$ROOT/outputs/nasdaq_symbols_${DATE}_rows.csv"
if [ ! -s "$table" ]; then
  gzip -dc "$gz" | "$SCAN" > "$table.part" 2> "$ROOT/outputs/nasdaq_symbols_${DATE}_scan.txt" \
    && mv "$table.part" "$table"
  log "scan done ($(wc -l < "$table") symbols)"
fi
"$PY" -X utf8 "$ROOT/scripts/make_top50_configs.py" | grep top50_own >> "$LOG"
cfg="$ROOT/configs/top50_own/$DATE.yaml"
out="$ROOT/outputs/top50_own/$DATE"
lock "own-$DATE"
if [ ! -f "$out/summary.md" ]; then
  log "universe start"
  "$PY" -X utf8 "$ROOT/scripts/run_universe.py" --config "$cfg" --itch-python "$ITCH_PY" \
    > "$ROOT/outputs/top50_own_$DATE.universe.log" 2>&1
  log "universe exit $?"
fi
if [ ! -f "$out/summary.md" ]; then log "universe failed, robustness skipped"; exit 1; fi
if [ ! -f "$out/robustness/bootstrap/summary.md" ]; then
  log "robustness (cheap) start"
  "$PY" -X utf8 "$ROOT/scripts/robustness/run_all.py" --config "$cfg" --cheap \
    > "$ROOT/outputs/top50_own_$DATE.robustness.log" 2>&1
  log "robustness (cheap) exit $?"
fi
unlock
log "done"
