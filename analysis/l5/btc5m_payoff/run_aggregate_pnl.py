"""AGGREGATE NET P&L (owner, 2026-12-03): losing windows are acceptable;
measure win rate, average win/loss, profit factor, max drawdown, net.
Frozen: unseen 1,092 windows in time order, AS 0.05, fee 0.11 venue rounding,
latency 1, 50 requests/window, $0.05 base clip, EXISTING caps unchanged
($0.30/side, $0.10 unmatched, $0.20/window, 0.96 pair cap). Pre-declared
variants on B (stop adding below cost); sizing never depends on prior
windows' results."""
import collections
import json
import multiprocessing as mp
import os
import sys
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
b = dict(taker=True, **{"as": 0.05})
B = dict(stop_add=True, **b)


def po(keep):
    return {"risk": D("0.02"), "keep": D(str(keep)), "hedge_max_cost": D("0.02"),
            "min_gain": D(0), "open_risk": D(0)}


confs = [S.cfg("STRADDLE_deployed", policy="A"),
         S.cfg("PAYOFF_A", **b),
         S.cfg("PAYOFF_B", **B),
         S.cfg("B_lock_x2", lock_mult=2, **B),
         S.cfg("B_lock_x4", lock_mult=4, **B),
         S.cfg("B_winner_x2", win_mult=2, **B),
         S.cfg("B_keep0.25", po_cfg=po(0.25), **B),
         S.cfg("B_keep1.0", po_cfg=po(1.0), **B)]
S._DATA, S._CONFS = (ts, to), confs
per = collections.defaultdict(dict)
with mp.get_context("fork").Pool(os.cpu_count()) as pool:
    for ci, r in pool.imap_unordered(S._one, [(c, w) for c in range(len(confs)) for w in sorted(ts)], chunksize=16):
        per[ci][r["slug"]] = r


def stats(rows):
    order = sorted(rows)                       # slugs sort in time order
    nets = [rows[w]["net"] for w in order]
    tr = [rows[w]["net"] for w in order if rows[w]["traded"]]
    wins = [x for x in tr if x > 1e-9]
    loss = [x for x in tr if x < -1e-9]
    cum = peak = mdd = 0.0
    for x in nets:
        cum += x
        peak = max(peak, cum)
        mdd = min(mdd, cum - peak)
    n = len(nets)
    m = sum(nets) / n
    sd = (sum((x - m) ** 2 for x in nets) / (n - 1)) ** .5
    return {"net_usd": round(sum(nets), 4), "c_per_window": round(100 * m, 3),
            "ci95_c": [round(100 * (m - 1.96 * sd / n ** .5), 3), round(100 * (m + 1.96 * sd / n ** .5), 3)],
            "traded": len(tr), "win_rate_pct": round(100 * len(wins) / len(tr), 1) if tr else None,
            "avg_win": round(sum(wins) / len(wins), 4) if wins else 0,
            "avg_loss": round(sum(loss) / len(loss), 4) if loss else 0,
            "gross_win": round(sum(wins), 4), "gross_loss": round(sum(loss), 4),
            "profit_factor": round(sum(wins) / -sum(loss), 3) if loss else None,
            "max_drawdown_usd": round(mdd, 4),
            "largest_win": round(max(tr), 4) if tr else 0, "largest_loss": round(min(tr), 4) if tr else 0,
            "contracts_per_win": round(sum(rows[w]["contracts"] for w in rows if rows[w]["net"] > 1e-9) / max(1, len(wins)), 3)}


out = {"frozen": "unseen 1092, AS 0.05, fee 0.11, lat 1, existing caps", "res": {}}
for ci, c in enumerate(confs):
    out["res"][c["name"]] = st = stats(per[ci])
    print(c["name"], json.dumps(st))
paired = {}
for ci, c in enumerate(confs[3:], start=3):
    d = [per[ci][w]["net"] - per[2][w]["net"] for w in sorted(ts)]
    n = len(d); m = sum(d) / n; sd = (sum((x - m) ** 2 for x in d) / (n - 1)) ** .5
    paired[c["name"] + "_minus_B"] = [round(100 * m, 3), round(100 * (m - 1.96 * sd / n ** .5), 3), round(100 * (m + 1.96 * sd / n ** .5), 3)]
out["paired_c_per_window_vs_B"] = paired
print(json.dumps(paired))
json.dump(out, open(sys.argv[1], "w"), indent=1)
