"""Rank crypto series by MODELLED $/day for our controller at current limits.

Input: OUT/series_metrics.json (analyze.py). Output: OUT/ranking.json + table.

Why no additive anchoring: the snapshot replay is a naive, unguarded
controller with a 12-30 s through-fill test. On BTC5m it gives about -35%
per $ against the live build's about -1% per $ (97 windows), so its LEVEL is
not credible. Only SAME-SAMPLE differences between series carry information,
and those are reported as `rel_vs_btc5m` (replay r(s) - r(BTC5m), both
fill tests), never converted into dollars.

Dollar figures:
  T_day   trading: the live BTC5m return per $ (R_LIVE = -0.97%) applied to
          the capital the series would absorb at our size:
          min(K_DAY, capital/day the 1-contract replay could deploy given
          the venue's flow). K_DAY = $0.155/window x 288 = $44.6/day, the
          live BTC5m deployment. Assumes NO trading edge difference unless
          shown -- the replay shows none distinguishable from zero.
  R_cen   reward, central: modelled share x pool / legs sharing the
          programme (equal split; "never summed per market"). Nothing paid.
  R_hi    reward, upper: per-contract basis (whole pool per leg) x 0.365
          (sports pooled venue/modelled calibration -- a TRANSFER; for a
          100-leg ladder this basis implies payouts far above the pool and
          is implausible).
  central = T_day + R_cen.  range = [T_day(r=-3%/$) + 0, T_day(r=+1%/$) + R_hi]
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import gw  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    gw.REPO, "reports/evidence/crypto_opportunities_20261205")
R_LIVE = (0.004 - 0.0055) / 0.155        # about -0.0097 per $ (BTC5m live)
R_LO, R_HI = -0.03, 0.01
K_DAY = 0.155 * 288
CAL = 0.365
HOURS = {"5m": 24, "15m": 24, "1h": 24, "1d": 23, "hourly": 24, "daily": 23,
         "weekly": 24}


def horizon(series):
    return series.rsplit("-", 1)[-1]


def main():
    m = json.load(open(os.path.join(OUT, "series_metrics.json")))["series"]
    base = {t: (m.get("btc-updown-5m", {}).get("replay", {}).get(t) or {})
            .get("net_per_capital") for t in ("through", "volume")}
    rows = []
    for s, r in m.items():
        rep, rw, bk, pr = (r.get("replay") or {}, r.get("reward") or {},
                           r["book"], r["prints"])
        th, vo = rep.get("through") or {}, rep.get("volume") or {}
        out = {"series": s}
        out["r_sim_through"] = th.get("net_per_capital")
        out["r_sim_volume"] = vo.get("net_per_capital")
        out["rel_vs_btc5m"] = [None if out[f"r_sim_{t}"] is None or base[t] is None
                               else round(out[f"r_sim_{t}"] - base[t], 3)
                               for t in ("through", "volume")]
        n_first = (th.get("pairs") or 0) + (th.get("resid_markets") or 0)
        out["completion_rate"] = (round(th.get("pairs", 0) / n_first, 2)
                                  if n_first else None)
        out["pairs_per_market"] = (round(th.get("pairs", 0) / th["markets"], 2)
                                   if th.get("markets") else None)
        out["fill_markout_60s_c"] = th.get("fill_markout_60s_c")
        cap_day = (th.get("capital_per_hour") or 0) * HOURS.get(horizon(s), 24)
        k = min(K_DAY, cap_day)
        out["capital_day_used"] = round(k, 2)
        out["T_day"] = round(R_LIVE * k, 3)
        pc1 = rw.get("usd_day_1c_per_contract_basis")
        out["R_cen_1c"] = rw.get("usd_day_1c_shared_basis")
        out["R_cen_1usd"] = rw.get("usd_day_1usd_shared_basis")
        out["R_hi_1c"] = None if pc1 is None else round(pc1 * CAL, 3)
        out["R_hi_1usd"] = (None if rw.get("usd_day_1usd_per_contract_basis") is None
                            else round(rw["usd_day_1usd_per_contract_basis"] * CAL, 3))
        out["pays_frac"] = rw.get("pays_frac")
        out["programme"] = ({k2: rw.get(k2) for k2 in ("pool", "target", "maxSpread",
                                                       "df", "M_sharing")}
                            if rw else None)
        out["central_usd_day"] = round(out["T_day"] + (out["R_cen_1c"] or 0), 3)
        out["range_usd_day"] = [round(R_LO * k, 3),
                                round(R_HI * k + (out["R_hi_1c"] or 0), 3)]
        # capital at risk: two resting 1-contract bids ~ $1, or BTC5m's
        # ~$0.31 resting (two bids at ~$0.155 each) -- whichever applies
        out["usd_day_per_usd_capital"] = round(
            out["central_usd_day"] / max(k / 24.0 * 2, 1.0), 4)
        out["book"] = {k2: bk[k2] for k2 in ("spread_ticks_med", "top_qty_bid_med",
                                             "top_qty_ask_med", "depth5_bid_med",
                                             "depth5_ask_med", "one_sided_frac",
                                             "mid_in_15_85_frac")}
        out["vol_per_min"] = pr["vol_per_min"]
        out["print_markout_60s_c"] = pr.get("maker_markout_60s_c")
        rows.append(out)
    b = next(x for x in rows if x["series"] == "btc-updown-5m")
    for x in rows:
        better_money = x["central_usd_day"] > b["central_usd_day"] + 0.05
        x["verdict"] = ("better (loses less; no positive edge shown)"
                        if better_money and x["central_usd_day"] <= 0.05 else
                        "better" if better_money else "not better")
    rows.sort(key=lambda x: -x["central_usd_day"])
    json.dump({"label": "MODELLED ranking; nothing here is a fill, P&L or a "
                        "paid reward", "R_LIVE_BTC5M_per_usd": R_LIVE,
               "K_DAY": K_DAY, "base_r_sim_btc5m": base, "rows": rows},
              open(os.path.join(OUT, "ranking.json"), "w"), indent=1)
    for x in rows:
        print(f"{x['series']:20s} cen={x['central_usd_day']:7.3f} "
              f"rng={x['range_usd_day']} T={x['T_day']} Rc={x['R_cen_1c']} "
              f"Rh={x['R_hi_1c']} pays={x['pays_frac']} rel={x['rel_vs_btc5m']} "
              f"compl={x['completion_rate']} mk60={x['fill_markout_60s_c']} "
              f"capday={x['capital_day_used']} {x['verdict']}")


if __name__ == "__main__":
    main()
