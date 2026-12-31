#!/bin/bash
cd /tmp/claude-0/s/105684595738/scratchpad/pm
while ! grep -q ALL_DONE sim/oos.log; do sleep 5; done
python3 -I scripts/sim2.py pmd/20260715 '{"fill_share":0.02,"reversal":false}' sim/20260715_V_norev.parquet 2>&1 | grep -v Warning | sed "s/^/20260715 VOLMATCH /"
python3 -I scripts/sim2.py pmd/20261230 '{"fill_share":0.09,"reversal":false}' sim/20261230_V_norev.parquet 2>&1 | grep -v Warning | sed "s/^/20261230 VOLMATCH /"
python3 -I scripts/sim2.py pmd/20260715 '{"fill_share":0.02,"reversal":true,"rev_max_px":0.7,"cheap_px":0.03}' sim/20260715_V_selrev.parquet 2>&1 | grep -v Warning | sed "s/^/20260715 VOLMATCH-C /"
python3 -I scripts/sim2.py pmd/20261230 '{"fill_share":0.09,"reversal":true,"rev_max_px":0.7,"cheap_px":0.03}' sim/20261230_V_selrev.parquet 2>&1 | grep -v Warning | sed "s/^/20261230 VOLMATCH-C /"
echo VOL_DONE
