"""FROZEN UNSEEN COMPARISON (handoff #251 comment 7378764370). Pre-registered
before running, no regime selection: AS 0.05, fee 0.11 (PO_THETA), latency
1 sample, 50 submissions/window, $0.05 clips (equal DOLLAR risk), existing
campaign caps, all windows incl. failed sequences.
Baselines: A = deployed fixed straddle; PAYOFF = payoff best-bid accumulation
with selective IOC completion. Entry variants x execution (maker / selective
IOC / taker-only). Trade-through fills; touch as the calibrated upper bound."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
A = 0.05
confs = [S.cfg("BASE_A_straddle", policy="A"),
         S.cfg("BASE_PAYOFF_ioc", taker=True, **{"as": A})]
EX = {"maker": {}, "ioc": {"taker": True}, "taker": {"taker": True, "exec": "taker"}}
for e in ("early4060", "underdog", "favorite", "simul"):
    for x, kw in EX.items():
        confs.append(S.cfg("%s_%s_tt" % (e, x), entry=e, **{"as": A}, **kw))
        if x != "taker":
            confs.append(S.cfg("%s_%s_touch" % (e, x), entry=e, touch=True,
                               **{"as": A}, **kw))
out = {"theta": str(S.THETA), "as": A, "res": S.run_set(confs, (ts, to))}
json.dump(out, open(sys.argv[1], "w"), indent=1)
