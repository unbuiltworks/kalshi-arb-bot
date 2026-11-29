"""MEASURED INPUTS for the capacity model (OFFLINE, THEORETICAL, pre-reward).
Every recorded market quotes (no slot limit, no portfolio cap) under the
live trading-first policy; per tape x fill model x sport x phase:

  market-hours recorded, side-hours whose bid passes the 2c edge, side-hours
  an opening bid rested, opening orders, cancels, median order life, fills,
  contracts, fills per resting side-hour and per order, settled P&L per
  market that traded (with SE), share of side-time with fair-2c at or
  inside the touch.

Writes analysis/l5/sports/throughput/scale_inputs.json; rerun as tapes
accumulate (add them to scale_common.SETS)."""
import json
import math
import statistics
import sys
from collections import defaultdict
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402

OUT = "analysis/l5/sports/throughput/scale_inputs.json"


def measure(data, pol, fill, extra_sim=None):
    sim = dict(SCM.UNL, decompose=True, keep_fills=True, **(extra_sim or {}))
    r = SCM.run(data, pol, sim, fill)
    mk = r.pop("markets_obj")
    rows = {x["slug"]: x for x in r["rows"]}
    out = defaultdict(lambda: defaultdict(float))
    lives = defaultdict(list)
    pnl = defaultdict(list)
    for slug, m in mk.items():
        sp = SCM.C.sport(slug)
        st = m.start_t
        for ph in ("live", "pre"):
            k = (sp, ph)
            o = out[k]
            o["market_h"] += m.dec_t.get("open@" + ph, 0.0) / 3600
            o["side_pass_h"] += m.dec_t.get("side_pass@" + ph, 0.0) / 3600
            o["side_rest_h"] += m.dec_t.get("side_resting@" + ph, 0.0) / 3600
            o["at_or_inside_h"] += m.dec_t.get(
                "loc_at_or_inside@" + ph, 0.0) / 3600
        end = m.last_t or 0.0
        for od in m.order_log:
            if od.get("role") == "complete":
                continue
            ph = "live" if st is None or od["placed_t"] >= st else "pre"
            k = (sp, ph)
            out[k]["orders"] += 1
            e_ = od.get("end_t") or od.get("dies_t") or end
            lives[k].append(max(0.0, e_ - od["placed_t"]))
            if od.get("dies_t") is not None:
                out[k]["cancels"] += 1
        for fl in m.fills:
            ph = "live" if st is None or fl["t"] >= st else "pre"
            k = (sp, ph)
            out[k]["fills"] += 1
            out[k]["contracts"] += float(fl["qty"])
            if fl["role"] == "complete":
                out[k]["completion_fills"] += 1
        if m.fills:
            ph = "live" if st is None or m.fills[0]["t"] >= st else "pre"
            if rows[slug]["trading_pnl"] is not None:
                pnl[(sp, ph)].append(float(rows[slug]["trading_pnl"]))
    res = {}
    for k, o in sorted(out.items()):
        p = pnl.get(k, [])
        n = len(p)
        se = (statistics.stdev(p) * math.sqrt(n)) if n > 1 else None
        res["%s/%s" % k] = {
            **{a: round(b, 3) for a, b in o.items()},
            "order_life_median_s": round(statistics.median(lives[k]), 1)
            if lives.get(k) else None,
            "fills_per_rest_h": round(o["fills"] / o["side_rest_h"], 3)
            if o["side_rest_h"] > 0 else None,
            "fills_per_order": round(o["fills"] / o["orders"], 4)
            if o["orders"] else None,
            "markets_traded": n, "pnl_usd": round(sum(p), 3),
            "pnl_se_usd": None if se is None else round(se, 3)}
    s = SCM.summary(r)
    res["ALL"] = {k: s[k] for k in ("pnl", "matched", "residual", "fills",
                                    "orders", "traded", "worst",
                                    "unp_peak", "cap_tw", "stale")}
    return res


def main():
    doc = {"label": "OFFLINE / THEORETICAL / PRE-REWARD; unlimited slots; "
                    "live trading-first policy (2c edge vs conservative "
                    "fair, 2-contract clip, hedge at fair+1c)",
           "live_calibration": {
               "source": "parent session production logs (not this study)",
               "campaign_87": {"hours": 3, "slots": 2, "fills": 8},
               "campaign_89": {"hours": 3, "slots": 2, "fills": 10,
                               "orders": 192, "realized_usd": 0.25},
               "fills_in_cfb_in_play": 17, "fills_total": 18,
               "signed_rps_2_slots": 0.31}}
    for name in SCM.SETS:
        d = SCM.load(name)
        doc[name] = {"hours": round(SCM.hours(d), 2),
                     "markets": len(d[0])}
        for fill in SCM.FILLS:
            doc[name][fill] = measure(d, SCM.LIVE_POL, fill)
            doc[name][fill + "_inside"] = measure(
                d, dict(SCM.LIVE_POL, inside=True), fill)
            print(name, fill, doc[name][fill]["ALL"], flush=True)
    json.dump(doc, open(OUT, "w"), indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
