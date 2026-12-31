#!/bin/bash
cd /tmp/claude-0/s/105684595738/scratchpad/pm
run(){ python3 -I scripts/sim2.py pmd/$1 "$2" sim/$1_$3.parquet 2>&1 | grep -v Warning | sed "s/^/$1 $3 /"; }
for spec in "20261204 0.08" "20261230 0.09" "20260715 0.02"; do set -- $spec
  run $1 "{\"fill_share\":$2,\"rev_mode\":\"off\"}" v3_off
  run $1 "{\"fill_share\":$2,\"rev_mode\":\"selective\"}" v3_sel
  run $1 "{\"fill_share\":$2,\"rev_mode\":\"eager\"}" v3_eager
done
echo V3_DONE
