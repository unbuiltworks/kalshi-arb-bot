#!/usr/bin/env bash
# usage: exec_parity.sh BASE_TREE RC_TREE OUTDIR [N]   (copies exec_parity_case.py into each tree's tests/, runs, removes)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); B=$1; R=$2; OUT=$3; N=${4:-200}
run(){ tree=$1; name=$2; mode=$3; arm=$4
  cp "$HERE/exec_parity_case.py" "$tree/tests/test_zz_cgate_exec_parity.py"
  (cd "$tree" && CGATE_MODE=$mode CGATE_ARM=$arm CGATE_PARITY_N=$N CGATE_PARITY_OUT="$OUT/ep_$name.jsonl" \
     python3 -m pytest -q -p no:cacheprovider tests/test_zz_cgate_exec_parity.py 2>&1 | tail -1)
  rm -f "$tree/tests/test_zz_cgate_exec_parity.py"; }
run "$B" base_unset - -; run "$B" base_unset2 - -
run "$R" rc_unset - -; run "$R" rc_bad on -; run "$R" rc_shadow SHADOW -; run "$R" rc_altC ON ALTERNATE; run "$R" rc_on ON -
python3 -I "$HERE/exec_parity_compare.py" "$OUT"
