#!/usr/bin/env python3
"""Trading-first replay (existing harness, gap guard ON) on tri-venue frames.
THEORETICAL: recorded public books, modelled maker fills, 3 s latency, maker
fee 0, rewards not modelled; settled markets only. Nothing here is realized.

Tennis frames are admitted only while PMUS reported the match live in set 1
or 2 outside a tie-break (src/pmus_tennis.open_why); the gap guard voids any
resting bid across the frames dropped by that rule.
usage (repo root): replay_tri.py <frames_dir> <meta_cache.json> [intl|kalshi] [family]"""
import glob, json, sys
from collections import defaultdict
from decimal import Decimal as D
sys.path.insert(0, ".")
sys.path.insert(0, "analysis/l5/sports/throughput")
from src import pmus_directional_backtest as B
import common as C


def load(d, src, family):
    fam, out = {}, defaultdict(list)
    b, a, t = ("ib", "ia", "ti") if src == "intl" else ("kb", "ka", "tk")
    for p in sorted(glob.glob(d + "/tri_*.jsonl")):
        for ln in open(p):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if "games" in r:
                for g in r["games"]:
                    fam[g["slug"]] = g["family"]
                continue
            if fam.get(r.get("slug")) != family or r.get("ub") is None or r.get("ua") is None:
                continue
            if family == "tennis" and not (r.get("lv") and str(r.get("per")) in ("S1", "S2")):
                continue
            fr = {"t": float(r["tu"]), "yes_bid": D(str(r["ub"])), "yes_ask": D(str(r["ua"])),
                  "bid_q": r.get("ubq"), "ask_q": r.get("uaq"), "state": r.get("us"),
                  "ib": None if r.get(b) is None else D(str(r[b])),
                  "ia": None if r.get(a) is None else D(str(r[a])), "ti": r.get(t)}
            if r.get("ub3") is not None:
                fr["bl"], fr["al"] = r["ub3"], r["ua3"]
            if r.get("ush") is not None:
                fr["vol"] = float(r["ush"])
            out[r["slug"]].append(fr)
    for s in out:
        out[s].sort(key=lambda f: f["t"])
    return dict(out)


if __name__ == "__main__":
    src = sys.argv[3] if len(sys.argv) > 3 else "intl"
    family = sys.argv[4] if len(sys.argv) > 4 else "tennis"
    fr = load(sys.argv[1], src, family)
    meta = B.fetch_meta(sorted(fr), sys.argv[2])
    for s in fr:
        meta.setdefault(s, {})["flip"] = False      # frames already carry the YES token / YES market
    for fill in ("touch", "through"):
        for slots in (2, None):
            r = B.run(fr, meta, dict(C.LIVE_POL), dict(C.LIVE_SIM, max_markets=slots, fill=fill))
            print(json.dumps({"fair": src, "family": family, "fill": fill, "slots": slots,
                              "markets_recorded": len(fr),
                              "settled": sum(1 for s in fr if meta[s].get("outcome_yes") is not None),
                              "traded": r["markets_traded"], "fills": r["fills"],
                              "orders": sum(int(x["decisions"].get("placed", 0)) for x in r["rows"]),
                              "spend_usd": r["spend_usd"],
                              "settled_trading_pnl_usd_THEORETICAL": r["1_settled_trading_pnl_after_fees_usd"],
                              "matched": r["6_matched_pnl_usd"], "residual": r["6_residual_pnl_usd"]}))
