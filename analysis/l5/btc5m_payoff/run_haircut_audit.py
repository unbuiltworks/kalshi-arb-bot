"""Haircut audit: the identical B-E configurations on the unseen set with
the adverse-selection haircut at 0, 1c and 2c (the 5c run is result.json).
The haircut only enters the DECISION edge (mid - px - AS); P&L is always
actual fill prices against the settled outcome."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
out = {}
for a in (0.0, 0.01, 0.02):
    confs = [c for c in S.configs(a) if not c["name"].startswith("A_")]
    out["as%g" % a] = S.run_set(confs, (ts, to))
json.dump(out, open(sys.argv[1], "w"), indent=1)
