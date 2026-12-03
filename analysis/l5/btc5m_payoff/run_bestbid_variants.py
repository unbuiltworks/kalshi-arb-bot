"""Best-bid accumulation variants on the unseen set (pre-registered AS 0.05,
PO_THETA as set): fixed join depth k=0..3 ticks below the side's best bid,
and the adaptive payoff choice over k=0..4 (B/C as before). Each with and
without selective taker completion, under the trade-through fill model and
the touch fill model (live calibration brackets the venue between them)."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
a = float(os.environ.get("PO_AS", "0.05"))
confs = []
for fm, kw in (("tt", {}), ("touch", {"touch": True})):
    for k in (0, 1, 2, 3, None):
        tag = "adaptive" if k is None else "k%d" % k
        extra = {} if k is None else {"fixk": k}
        confs.append(S.cfg("BB_%s_taker_%s" % (tag, fm), taker=True, **{"as": a}, **extra, **kw))
        confs.append(S.cfg("BB_%s_maker_%s" % (tag, fm), **{"as": a}, **extra, **kw))
out = {"theta": str(S.THETA), "as": a, "res": S.run_set(confs, (ts, to))}
json.dump(out, open(sys.argv[1], "w"), indent=1)
