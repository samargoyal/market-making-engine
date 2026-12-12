# Sourced by phase3_days.sh and selection_check.sh: one heavy step (an ITCH
# conversion or a backtest) at a time across both scripts (memory, and the
# two configs of one day share its conversion folder). The lock is a
# directory, created atomically by mkdir; a stopped script leaves it behind,
# so remove outputs/top50/.heavy.lock by hand if no run is alive.
LOCK="$ROOT/outputs/top50/.heavy.lock"
HELD=0
lock() { until mkdir "$LOCK" 2>/dev/null; do sleep 60; done; HELD=1; echo "$1 $$" > "$LOCK/owner"; }
unlock() { [ "$HELD" = 1 ] && rm -rf "$LOCK"; HELD=0; }
trap unlock EXIT
