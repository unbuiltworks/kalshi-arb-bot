"""Best-bid mode A/B (30 Nov): the production trading-first controller vs
PMUS_BEST_BID_MODE on IDENTICAL recorded two-venue tapes.
REPLAY / SIMULATED: conservative queue-position fills (an order joins
behind the displayed size at its price; it fills only by traded volume
beyond the queue ahead of it, or when the level is traded through; a level
not recorded never fills), 3 s latency, maker fee 0, gap guard on, recorded
settlement of the simulated fills. Rewards = 0 (none credited). Nothing
here is realized.

  PROD      live trading-first policy (common.LIVE_POL), 3 slots, ladder 2,
            $60 campaign, pauses on, open pace 3/min, 120 s idle release
  PROD_ACT  PROD + activity-aware slots (activity_s=900)
  BEST_BID  best-bid mode: one bid per side at the touch, admission
            fair_c - px - fee - 0.01 >= 0.01, queue kept (no touch-move
            cancel), any pause holds new bids, qty min(5, max 2) fit
            to $12/market and $10 unpaired, activity slots, same 3 slots /
            $60 / pace 3/min, no ladder

    python3 analysis/l5/sports/throughput/best_bid_replay.py
"""
import json
import multiprocessing as mp
import sys
from collections import Counter
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402

OUT = "analysis/l5/sports/throughput/best_bid_replay_result.json"
BASE = dict(SCM.LIVE_SIM, max_markets=3, ladder_levels=2,
            campaign_usd="60", open_pace_per_min=3)
BB_POL = {"best_bid": True, "tf_conservative": True, "bb_as_usd": "0.01",
          "bb_min_edge_usd": "0.01", "bb_qty": 5, "bb_max_qty": 2, "bb_per_market_usd": "12",
          "bb_unpaired_usd": "10"}
VARIANTS = {"PROD": (SCM.LIVE_POL, BASE),
            "PROD_ACT": (SCM.LIVE_POL, dict(BASE, activity_s=900.0)),
            "BEST_BID": (BB_POL, dict(BASE, activity_s=900.0, pauses=True,
                                      ladder_levels=1))}
JOBS = [("IS_21nov", "queue"), ("OOS_28nov", "queue"),
        ("OOS_28nov", "touch")]
_D = {}


def _data(n):
    if n not in _D:
        _D[n] = SCM.load(n)
    return _D[n]


def job(arg):
    name, fill, var = arg
    pol, sim = VARIANTS[var]
    d = _data(name)
    r = SCM.run(d, pol, dict(sim, keep_fills=True), fill)
    s = SCM.summary(r)
    dec = Counter()
    for x in r["rows"]:
        dec.update({k: int(v) for k, v in x["decisions"].items()})
    s["cancels"] = sum(int(x["cancels"]) for x in r["rows"])
    s["cancel_reasons"] = {k: v for k, v in dec.items()
                           if k.startswith("bb_cancel") or
                           k in ("gap_cancel",)}
    s["limit_hits"] = {k: v for k, v in dec.items()
                       if k in ("campaign_cap", "risk_gate", "paced",
                                "bb_market_caps", "bb_pair_cap", "no_slot")}
    s["refusals"] = {k: v for k, v in dec.items()
                     if k.startswith(("bb_refused", "tf_", "guard",
                                      "paused"))}
    s["markets"] = [{"slug": x["slug"], "fills": x["fills"],
                     "pos": x["pos"], "matched_qty": x["matched_qty"],
                     "matched_pnl": x["matched_pnl"],
                     "residual_side": x["residual_side"],
                     "residual_qty": x["residual_qty"],
                     "residual_pnl": x["residual_pnl"],
                     "path": [[round(f["t"]), f["side"], str(f["px"]),
                               str(f["qty"])]
                              for f in x.get("fill_list") or []]}
                    for x in r["rows"] if int(x["fills"])]
    s["hours"] = round(SCM.hours(d), 2)
    return (name, fill, var), s


def main():
    args = [(n, f, v) for n, f in JOBS for v in VARIANTS]
    with mp.Pool(min(4, len(args))) as p:
        got = p.map(job, args)
    out = {"label": "REPLAY / SIMULATED fills; settled = recorded settlement "
                    "of simulated fills; rewards 0; NOT realized",
           "rows": [{"set": k[0], "fill": k[1], "variant": k[2], **s}
                    for k, s in got]}
    for k, s in got:
        print("%-10s %-6s %-9s orders %4d cancels %4d fills %3d pnl %7.2f "
              "matched %6.2f resid %6.2f worst %6.2f unp_peak %5.2f "
              "commit_peak %6.2f %s %s" % (
                  k[0], k[1], k[2], s["orders"], s["cancels"], s["fills"],
                  s["pnl"], s["matched"], s["residual"], s["worst"],
                  s["unp_peak"], s["commit_peak"], s["cancel_reasons"],
                  s["limit_hits"]))
    open(OUT, "w").write(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
