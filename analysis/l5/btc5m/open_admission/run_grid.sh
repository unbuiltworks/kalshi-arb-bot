#!/bin/bash
# Run the opening-admission grid (4 parallel jobs). Usage (from the repo root):
#   run_grid.sh <out dir> [<scratch dir for pytest tmp, default /dev/shm/oa_bt>] [POLICY ...]
# Every (policy x fill config) job writes <out dir>/<POL>_<FILL>_<BRACKET>_s<SEED>_lat<LAT>.jsonl.
OUTD=${1:?out dir}; BT=${2:-/dev/shm/oa_bt}; shift 2 2>/dev/null
POLS=${*:-BAND_40_60 BAND_30_70 BAND_20_80 PAIR_ECON}
mkdir -p "$OUTD" "$BT"
for POL in $POLS; do
  for CFG in "HAZ central 0 0" "HAZ central 1 0" "HAZ central 2 0" "HAZ pess 0 0" "HAZ opt 0 0" \
             "THROUGH central 0 0" "TOUCH central 0 0" "HAZ central 0 2" "HAZ central 0 5"; do
    echo "$POL $CFG"
  done
done | xargs -P 4 -L 1 bash -c '
  POL=$0; FILL=$1; BR=$2; SEED=$3; LAT=$4
  TAG=${POL}_${FILL}_${BR}_s${SEED}_lat${LAT}
  OUT='"$OUTD"'/$TAG.jsonl
  rm -rf "$OUT" '"$BT"'/$TAG
  TMPDIR='"$BT"' OA_POLICY=$POL OA_FILL=$FILL OA_BRACKET=$BR OA_SEED=$SEED OA_LAT=$LAT OA_OUT=$OUT \
    python3 -m pytest -q -p no:cacheprovider -p tests.conftest --basetemp='"$BT"'/$TAG \
    analysis/l5/btc5m/open_admission/replay_harness.py > "$OUT.log" 2>&1
  rm -rf '"$BT"'/$TAG
  echo "$TAG -> $(tail -1 $OUT.log)"'
