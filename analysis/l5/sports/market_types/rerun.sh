#!/bin/bash
# One-command rerun of the market-types validation on whatever the recorder has accumulated.
# usage (repo root):  bash analysis/l5/sports/market_types/rerun.sh <rec_dir> [inventory.json]
# Writes REPLAY_<UTC stamp>.txt/.json and INDEPENDENCE_<UTC stamp>.txt next to this script. Read-only, THEORETICAL.
set -e
REC="$1"; INV="$2"; A="$(dirname "$0")"; T="$(date -u +%Y%m%d_%H%MZ)"
python3 "$A/replay.py" "$REC" "$REC/market_meta.json" --json "$A/REPLAY_$T.json" > "$A/REPLAY_$T.txt"
python3 "$A/independence.py" "$REC" $INV > "$A/INDEPENDENCE_$T.txt"
grep -A40 "Interim verdict" "$A/REPLAY_$T.txt" | sed -n 1,20p
tail -1 "$A/INDEPENDENCE_$T.txt"
