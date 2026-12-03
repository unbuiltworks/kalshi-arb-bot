"""Fee audit: the pre-registered B-E configurations (AS 0.05) on the unseen
set at the live market objects' feeCoefficient 0.11 (set PO_THETA=0.11)."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
assert str(S.THETA) == os.environ.get("PO_THETA"), S.THETA
out = {"theta": str(S.THETA), "as0.05": S.run_set(list(S.configs(0.05)), (ts, to))}
json.dump(out, open(sys.argv[1], "w"), indent=1)
