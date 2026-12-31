#!/bin/bash
cd /tmp/claude-0/s/105684595738/scratchpad/pm
run(){ python3 -I scripts/sim2.py pmd/$1 "$2" sim/$1_$3.parquet 2>&1 | grep -v Warning | sed "s/^/$1 $3 /"; }
for spec in "20261204 0.08" "20261230 0.09" "20260715 0.02"; do set -- $spec
  run $1 "{\"fill_share\":$2}" v4_nocap
  run $1 "{\"fill_share\":$2,\"cost_cap\":1000}" v4_cap1000
  run $1 "{\"fill_share\":$2,\"cost_cap\":1000,\"cheap2_px\":0.0}" v4_cap1000_nocheap2
done
echo V4_DONE
