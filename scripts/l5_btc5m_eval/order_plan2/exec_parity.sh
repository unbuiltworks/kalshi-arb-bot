#!/usr/bin/env bash
# usage: exec_parity.sh BASE_TREE TIP_TREE OUTDIR [N]  (copies exec_parity_case.py into each tree's tests/, runs, removes)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); B=$1; R=$2; OUT=$3; N=${4:-150}
run(){ tree=$1; name=$2; ae=$3
  cp "$HERE/exec_parity_case.py" "$tree/tests/test_zz_oplan_exec_parity.py"
  (cd "$tree" && OPLAN_ACTION_EVAL=$ae OPLAN_PARITY_N=$N OPLAN_PARITY_OUT="$OUT/ep_$name.jsonl" \
     python3 -m pytest -q -p no:cacheprovider tests/test_zz_oplan_exec_parity.py 2>&1 | tail -1)
  rm -f "$tree/tests/test_zz_oplan_exec_parity.py"; }
run "$B" base_unset -; run "$B" base_unset2 -; run "$B" base_shadow SHADOW
run "$R" tip_unset -; run "$R" tip_bad shadow; run "$R" tip_shadow SHADOW
python3 -I "$HERE/exec_parity_compare.py" "$OUT"
