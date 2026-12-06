#!/usr/bin/env bash
# usage: lat_parity.sh BASE_TREE TIP_TREE OUTDIR [N]  (copies lat_parity_case.py into each tree's tests/, runs, removes)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); B=$1; R=$2; OUT=$3; N=${4:-150}
run(){ tree=$1; name=$2; mode=$3
  cp "$HERE/lat_parity_case.py" "$tree/tests/test_zz_lat_parity.py"
  (cd "$tree" && LATP_MODE=$mode LATP_N=$N LATP_OUT="$OUT/lp_$name.jsonl" \
     python3 -m pytest -q -p no:cacheprovider tests/test_zz_lat_parity.py 2>&1 | tail -1)
  rm -f "$tree/tests/test_zz_lat_parity.py"; }
run "$B" base_off off; run "$B" base_off2 off
run "$R" tip_off off; run "$R" tip_hooks hooks; run "$R" tip_reuse reuse; run "$R" tip_conc conc
run "$R" tip_reuse_conc reuse_conc
python3 -I "$HERE/lat_parity_compare.py" "$OUT"
