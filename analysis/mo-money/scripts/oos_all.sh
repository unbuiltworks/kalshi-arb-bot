#!/bin/bash
cd /tmp/claude-0/s/105684595738/scratchpad/pm
while ! grep -q GRID_DONE sim/grid_dec4.log; do sleep 5; done
scripts/run_oos.sh '{"fill_share":0.08,"reversal":false}' A_norev
scripts/run_oos.sh '{"fill_share":0.08,"reversal":true}' B_rev
scripts/run_oos.sh '{"fill_share":0.08,"reversal":true,"rev_max_px":0.7,"cheap_px":0.03}' C_selrev
echo ALL_DONE
