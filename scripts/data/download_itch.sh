#!/usr/bin/env bash
# Download Nasdaq sample ITCH days one at a time, resumable (Phase 3).
#   scripts/data/download_itch.sh FOLDER/FILE [FOLDER/FILE ...]
# FOLDER is the server folder (e.g. "Nasdaq ITCH"). Each file lands in its own
# new directory data/raw/itch/<stem>/ (untrusted data: nothing is executed
# from it). Done = byte count equals Content-Length AND gzip -t passes.
# Log: data/raw/itch/downloads.log (speed, size, integrity, free disk).
# MIN_FREE_GB=N (default 0, off): before each file, stop the whole chain if
# finishing it would leave less than N GB free on the data drive.
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
LOG="$ROOT/data/raw/itch/downloads.log"
BASE="https://emi.nasdaq.com/ITCH"
UA="Mozilla/5.0"
for spec in "$@"; do
  folder="${spec%/*}"; file="${spec##*/}"; stem="${file%%.*}"
  dir="$ROOT/data/raw/itch/$stem"; mkdir -p "$dir"; out="$dir/$file"
  url="$BASE/${folder// /%20}/$file"
  if [ -f "$dir/.verified" ]; then echo "$(date -u +%FT%TZ) $file already verified" >> "$LOG"; continue; fi
  want=$(curl -sIL -A "$UA" --retry 10 --retry-all-errors "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{n=$2} END{print n}')
  if [ "${MIN_FREE_GB:-0}" -gt 0 ] && [ -n "$want" ]; then  # disk guard: stop the chain
    have=$(stat -c %s "$out" 2>/dev/null || echo 0); free=$(df -B1 --output=avail "$ROOT" | tail -1 | tr -d ' ')
    if [ $(( free - (want - have) )) -lt $(( MIN_FREE_GB * 1000000000 )) ]; then
      echo "$(date -u +%FT%TZ) stopped before $file: needs $(( (want - have) / 1000000 )) MB, D: free $(( free / 1000000 )) MB, keeping ${MIN_FREE_GB} GB free" >> "$LOG"
      exit 2
    fi
  fi
  echo "$(date -u +%FT%TZ) start $file want=$want bytes" >> "$LOG"
  start=$(date +%s); have0=$(stat -c %s "$out" 2>/dev/null || echo 0)
  for attempt in $(seq 1 200); do
    have=$(stat -c %s "$out" 2>/dev/null || echo 0)
    [ -n "$want" ] && [ "$have" = "$want" ] && break
    curl -sS -L --fail -A "$UA" --retry 30 --retry-all-errors --retry-delay 30 -C - -o "$out" "$url" 2>>"$LOG" || sleep 60
  done
  have=$(stat -c %s "$out" 2>/dev/null || echo 0); secs=$(( $(date +%s) - start ))
  speed=$(( (have - have0) / (secs > 0 ? secs : 1) / 1024 ))
  if [ "$have" = "$want" ] && gzip -t "$out" 2>>"$LOG"; then
    touch "$dir/.verified"; status=verified
  else
    status="FAILED (have $have, want $want)"
  fi
  echo "$(date -u +%FT%TZ) $file $status; ${secs}s at ${speed} KB/s; D: free $(df -h "$ROOT" | tail -1 | awk '{print $4}')" >> "$LOG"
done
