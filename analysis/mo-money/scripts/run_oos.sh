#!/bin/bash
# usage: run_oos.sh '<params json>' tag
cd /tmp/claude-0/s/105684595738/scratchpad/pm
P="$1"; T="$2"
for d in 20261230 20260715 20261204; do
  python3 -I scripts/sim2.py pmd/$d "$P" sim/${d}_${T}.parquet 2>&1 | grep -v Warning | sed "s/^/$d /"
done
echo OOS_DONE
