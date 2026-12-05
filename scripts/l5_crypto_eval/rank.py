"""Rank crypto series by MODELLED $/day for our controller at current limits.

Input: OUT/series_metrics.json (analyze.py). Output: OUT/ranking.json + table.

Trading component (MODELLED, replay on public snapshots):
  r_sim(s)   replay net / replay capital, per fill test
  r_adj(s)   r_sim(s) - r_sim(btc-updown-5m) + R_LIVE_BTC5M
             i.e. the series' DIFFERENCE from BTC5m in the same replay,
             anchored on BTC5m's live settled return per $ (97 windows,
             current build: matched ~+0.004, residual ~-0.003..-0.008 per
             window at ~$0.155 capital/window -> about -1.0% per $)
  T(s)       r_adj(s) x min(K_DAY, venue-flow capital/day at 1 contract)
             K_DAY = BTC5m's live capital rate, $0.155 per 5-minute window
             x 288 windows = ~$44.6/day of first-leg + completion capital.
Reward component (MODELLED share; NOTHING PAID for crypto):
  R_low = 0; R_cal = shared-basis $/day x 0.365 (sports pooled calibration,
  a TRANSFER assumption); R_hi = per-contract-basis $/day (uncalibrated).
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import gw  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    gw.REPO, "reports/evidence/crypto_opportunities_20261205")
R_LIVE_BTC5M = (0.004 - 0.0055) / 0.155       # about -0.0097 per $
K_DAY = 0.155 * 288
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
        rep, rw = r.get("replay") or {}, r.get("reward") or {}
        out = {"series": s}
        for t in ("through", "volume"):
            x = rep.get(t) or {}
            rs = x.get("net_per_capital")
            out[f"r_sim_{t}"] = rs
            out[f"r_adj_{t}"] = (None if rs is None or base[t] is None
                                 else round(rs - base[t] + R_LIVE_BTC5M, 4))
            cap_day = (x.get("capital_per_hour") or 0) * HOURS.get(horizon(s), 24)
            out[f"cap_day_1c_{t}"] = round(cap_day, 2)
            k = min(K_DAY, cap_day) if cap_day else 0.0
            out[f"T_day_{t}"] = (None if out[f"r_adj_{t}"] is None
                                 else round(out[f"r_adj_{t}"] * k, 3))
        out["R_low"] = 0.0
        out["R_cal_1c"] = rw.get("usd_day_1c_cal_sports_pooled_shared")
        out["R_hi_1c"] = rw.get("usd_day_1c_per_contract_basis")
        out["R_cal_1usd"] = (None if rw.get("usd_day_1usd_shared_basis") is None
                             else round(rw["usd_day_1usd_shared_basis"] * 0.365, 5))
        out["R_hi_1usd"] = rw.get("usd_day_1usd_per_contract_basis")
        out["pays_frac"] = rw.get("pays_frac")
        ts = [out[f"T_day_{t}"] for t in ("through", "volume")
              if out[f"T_day_{t}"] is not None]
        out["T_day_range"] = [min(ts), max(ts)] if ts else None
        cen = (sum(ts) / len(ts) if ts else 0.0) + (out["R_cal_1c"] or 0.0)
        out["central_usd_day"] = round(cen, 3)
        rows.append(out)
    rows.sort(key=lambda x: -x["central_usd_day"])
    b = next((x for x in rows if x["series"] == "btc-updown-5m"), None)
    for x in rows:
        x["vs_btc5m"] = (None if b is None else
                         ("better" if x["central_usd_day"] > b["central_usd_day"] + 0.05
                          else "not better"))
    json.dump({"label": "MODELLED ranking; trading = replay on public books "
                        "anchored on BTC5m live; reward = modelled share, "
                        "nothing paid", "R_LIVE_BTC5M": R_LIVE_BTC5M,
               "K_DAY": K_DAY, "base_r_sim": base, "rows": rows},
              open(os.path.join(OUT, "ranking.json"), "w"), indent=1)
    for x in rows:
        print(x["series"], x["central_usd_day"], x["T_day_range"],
              x["R_cal_1c"], x["R_hi_1c"], x["pays_frac"], x["vs_btc5m"])


if __name__ == "__main__":
    main()
