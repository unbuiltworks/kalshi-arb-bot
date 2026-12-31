#!/bin/bash
cd /tmp/claude-0/s/105684595738/scratchpad/pm
for fs in 0.05 0.08 0.12 0.2; do
  for rev in true false; do
    python3 -I scripts/sim2.py pmd/20261204 "{\"fill_share\":$fs,\"reversal\":$rev}" sim/dec4_fs${fs}_rev${rev}.parquet 2>&1 | grep -v Warning
  done
done
echo GRID_DONE
