"""Aggregate + autopsy for replay_open.py output (OFFLINE; SIMULATED). python aggregate.py <dir> [--autopsy]"""
from __future__ import annotations

import glob
import json
import math
import os
import random
import sys
from decimal import Decimal as D

FEE = 0.11


def load(d):
    rows = {}
    for fn in glob.glob(os.path.join(d, "replay_*.jsonl")):
        for line in open(fn):
            r = json.loads(line)
            rows[(r["cfg"], r["model"], r["slug"])] = r
    return rows


def boot(vals, n=2000, seed=7):
    """Window-bootstrap se of the SUM over the windows given."""
    rnd = random.Random(seed)
    k = len(vals)
    sums = []
    for _ in range(n):
        sums.append(sum(vals[rnd.randrange(k)] for _ in range(k)))
    m = sum(sums) / n
    return math.sqrt(sum((x - m) ** 2 for x in sums) / (n - 1))


def summary(rows, cfg, model, slugs, base="P0_BASE"):
    rs = [rows[(cfg, model, s)] for s in slugs if (cfg, model, s) in rows]
    err = [r for r in rs if r.get("error")]
    rs = [r for r in rs if not r.get("error")]
    net = [float(r["net"] or 0) for r in rs]
    bs = [rows.get((base, model, r["slug"])) for r in rs]
    diff = [float(r["net"] or 0) - float(b["net"] or 0) for r, b in zip(rs, bs) if b and not b.get("error")]
    tk = [r for r in rs if any(o["post_only"] is False and float(o["filled"] or 0) > 0 for o in r["orders"])]
    return {"n": len(rs), "errors": len(err), "opened": sum(1 for r in rs if r["opened"]),
            "filled_any": sum(1 for r in rs if r["init_complete"] or r["init_one_leg"]),
            "two_sided": sum(1 for r in rs if r["init_complete"]),
            "one_leg": sum(1 for r in rs if r["init_one_leg"]),
            "taker_windows": len(tk), "taker_fees": round(sum(float(r["taker_fees"]) for r in rs), 4),
            "net": round(sum(net), 4), "se": round(boot(net), 3) if net else None,
            "diff": round(sum(diff), 4), "diff_se": round(boot(diff), 3) if diff else None,
            "worst": round(min(net), 4) if net else None,
            "max_unmatched_qty": max((float(r["unmatched_qty"]) for r in rs), default=0),
            "max_side_usd": max((float(r["held"]["side_usd"]) for r in rs), default=0),
            "max_exposure_usd": max((float(r["held"]["exposure_usd"]) for r in rs), default=0),
            "resv_violations": sum(r["resv_violations"] for r in rs)}


def autopsy(r):
    """One one-legged window -> a row of facts from the step trace and the order list."""
    opens = [o for o in r["orders"] if o["kind"] == "MH_OPEN" and o["sent"]]
    filled = [o for o in r["orders"] if float(o["filled"] or 0) > 0]
    hv = filled[0]
    heavy, a = hv["side"], float(hv["price"])
    light = "DOWN" if heavy == "UP" else "UP"
    lp = next((float(o["price"]) for o in opens if o["side"] == light), None)
    t_fill = float(hv["first_fill_t"]) if hv.get("first_fill_t") is not None else None
    tr = [s for s in r["trace"] if s["t"] is not None and t_fill is not None and float(s["t"]) >= t_fill
          and s["bid"] is not None]
    fbs, whys = {}, {}
    best = None
    for s in tr:
        k = s["fb"] or "-"
        fbs[k] = fbs.get(k, 0) + 1
        if s["why"]:
            whys[s["why"]] = whys.get(s["why"], 0) + 1
        la = (1 - s["bid"]) if light == "DOWN" else s["ask"]          # light ask (taker price)
        lb = (1 - s["ask"]) if light == "DOWN" else s["bid"]          # light best bid
        allin = a + la + FEE * la * (1 - la)
        if best is None or allin < best[0]:
            best = (round(allin, 4), float(s["t"]), round(la, 2), round(lb, 2))
    first = tr[0] if tr else None
    la0 = None if first is None else round((1 - first["bid"]) if light == "DOWN" else first["ask"], 2)
    #: the light maker bid that actually rested (max over kept opening leg / rungs) after the first fill
    rest = [float(o["price"]) for o in r["orders"] if o["side"] == light and o["sent"]]
    last_fb = [s["fb"] for s in tr if s["fb"]]
    return {"slug": r["slug"][-17:], "model": r["model"], "open_t": r["open_t"],
            "open_px": {o["side"]: o["price"] for o in opens}, "heavy": heavy, "heavy_px": a, "t_fill": t_fill,
            "light_px": lp, "light_ask_at_fill": la0,
            "all_in_at_fill": None if la0 is None else round(a + la0 + FEE * la0 * (1 - la0), 4),
            "cap_px": round(math.floor((0.98 - a) * 100 + 1e-9) / 100, 2),
            "best_all_in": best, "fb": fbs, "why": whys, "final_fb": last_fb[-1] if last_fb else None,
            "light_bids_sent": sorted(set(rest)), "n_orders": len([o for o in r["orders"] if o["sent"]]),
            "taker_sent": any(o["post_only"] is False and o["sent"] for o in r["orders"]),
            "outcome": r["outcome"], "net": r["net"]}


def main():
    d = sys.argv[1]
    rows = load(d)
    slugs = sorted({k[2] for k in rows})
    h1, h2 = slugs[:45], slugs[45:]
    cfgs = sorted({k[0] for k in rows})
    out = {"n_windows": len(slugs), "summary": {}, "autopsy": []}
    for cfg in cfgs:
        base = "A0_C103" if cfg.startswith("A") else "P0_BASE"
        for model in sorted({k[1] for k in rows}):
            for nm, ss in (("ALL", slugs), ("H1", h1), ("H2", h2)):
                out["summary"]["%s|%s|%s" % (cfg, model, nm)] = summary(rows, cfg, model, ss, base)
    for model in sorted({k[1] for k in rows}):
        for s in slugs:
            r = rows.get(("P0_BASE", model, s))
            if r and not r.get("error") and r["init_one_leg"]:
                out["autopsy"].append(autopsy(r))
    json.dump(out, sys.stdout, indent=1, default=str)


if __name__ == "__main__":
    main()
