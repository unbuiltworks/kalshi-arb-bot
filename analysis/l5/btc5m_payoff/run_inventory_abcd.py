"""ONE narrowly scoped inventory comparison (owner, 2026-12-03) on the
existing payoff + selective-IOC controller. Frozen: unseen 1,092 windows
incl. every failed sequence, AS 0.05, fee 0.11 venue rounding, latency 1
sample, 50 requests/window, $0.05 clips, existing caps; trade-through
fills (touch as calibrated upper bound for the maker exit).
 A  existing hold/add/complete
 B  A + never add to the heavy side while it is marked below its own cost
 C1 B + maker reduce: unmatched excess offered at the side's best ask
 C2 B + price-limited IOC reduce of the unmatched excess from t>=240 s
 D  B + adaptive hold/complete/reduce: complete via the existing IOC when it
    locks; otherwise reduce by IOC only when the payoff objective (EV at
    the book mid + risk x worst outcome, real fee, executable bid) prefers
    it to holding. No price-triggered stop."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
b = dict(taker=True, **{"as": 0.05})
confs = [S.cfg("A_hold_add_complete", **b),
         S.cfg("B_stop_add", stop_add=True, **b),
         S.cfg("C1_maker_reduce", stop_add=True, exit="maker", **b),
         S.cfg("C1_maker_reduce_touch", stop_add=True, exit="maker", touch=True, **b),
         S.cfg("C2_ioc_reduce_late", stop_add=True, exit="ioc_late", **b),
         S.cfg("D_adaptive", stop_add=True, exit="adaptive", **b)]
res = S.run_set(confs, (ts, to))
json.dump({"theta": str(S.THETA), "res": res}, open(sys.argv[1], "w"), indent=1)
for k, a in res.items():
    rec = round(a["locked_pair_usd"] + a["directional_usd"] + a["sold_pnl_usd"] - a["net_usd"], 4)
    print(k, a["net_usd"], a["net_per_window_ci95"], "lock", a["locked_pair_usd"],
          "resid", a["directional_usd"], "sold", a["sold_pnl_usd"], "recon_err", rec,
          "fees", a["fees_usd"], "subs", a["submissions"], "fail", a["failed_sequences"])
