"""Taker-only entries re-measured (entry-quality ledger at sample 0) at the
venue rounding and at a cent-ceiling fee (every taker fill >= $0.01)."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
confs = []
for e in ("early4060", "underdog", "favorite", "simul"):
    for fee in ("venue", "ceil"):
        confs.append(S.cfg("%s_taker_%s" % (e, fee), entry=e, taker=True,
                           exec="taker", fee=fee, **{"as": 0.05}))
json.dump({"theta": str(S.THETA), "res": S.run_set(confs, (ts, to))},
          open(sys.argv[1], "w"), indent=1)
