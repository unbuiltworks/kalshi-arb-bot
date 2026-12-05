"""Reward-adjusted net per resting share-hour, per $ and at capacity, by series.

Input: touch_edge.json (touch_edge.py). Output: touch_ranking.json + a
markdown table on stdout. RESEARCH ONLY: markouts are not P&L; rewards are
MODELLED, not verified (no crypto reward has been paid to us).

Why calibration: the REST-snapshot fill proxy detects fills mostly when the
book moved through the order, so its +60 s edge is biased negative. Against
MEASURED references (market_edge_priors.json / queue_position README):
  BTC5m  proxy -11.7 c   vs measured -0.58 c [-1.80, +0.57] (own fills)
  BTC15m proxy -7.5 / -7.1 c (FRONT/BACK) vs +0.12 / -0.33 c (signed tape)
so  edge_cal(s) = measured(BTC, same horizon) + [proxy(s) - proxy(BTC)].
1h / 1d up/down: BTC's edge is ~0 where measured (5m, 15m), so it is
ASSUMED ~0 at 1h/1d too (CI = the BTC proxy CI half-width) and the alt is
anchored by its proxy difference from BTC (`anchor0`).
Ladders (no up/down reference): the proxy is a
pessimistic bound; edge_cal is reported as the interval
[proxy, proxy + 7.4 c] (the smaller of the two measured biases) and the
central value is its midpoint. Flagged `bounded`.

AS_cal ($/resting share-h) = -edge_cal x fills / resting share-hours
(proxy fill rate, which UNDER-counts fills: BTC15m proxy 0.51-0.57 vs tape
0.67-0.83, so AS magnitude is understated as well).
R(q) ($/resting share-h) at q shares a side, CENTRAL (equal split) / UPPER.
net(q) = R(q) - AS_cal;  per $ = net / median resting price.
"""
from __future__ import annotations

import json
import os
import sys

E = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(__file__), "..", "..",
    "reports/evidence/crypto_opportunities_20261205")
MEAS = {"5m": {"FRONT": (-0.58, -1.80, 0.57), "BACK": (-0.58, -1.80, 0.57)},
        "15m": {"FRONT": (0.12, -0.62, 0.99), "BACK": (-0.33, -1.39, 0.89)}}
BIAS_MIN_C = 7.4


def hz(series):
    return series.rsplit("-", 1)[-1]


def main():
    d = json.load(open(os.path.join(E, "touch_edge.json")))["series"]
    rows = []
    for s, r in d.items():
        h = hz(s)
        out = {"series": s, "settlement_index": r["settlement_index"],
               "capacity_usd": r["capacity_usd"],
               "capacity_shares_per_side": r["capacity_shares_per_side"],
               "median_touch_size": r["median_touch_size"],
               "mean_traded_per_5min": r["mean_traded_per_5min"]}
        for cls in ("FRONT", "BACK"):
            c = r["classes"][cls]
            px = c["edge60_c"]
            ci = c["edge60_c_ci90"]
            fills_per_sh = (c["fills"] / c["rest_share_h"]) if c["rest_share_h"] else None
            if px is None:
                e = lo = hi = None
                mode = "no_fills"
            elif (h in MEAS or h in ("1h", "1d")) and "updown" in s:
                bref = d[f"btc-updown-{h}"]["classes"][cls]
                base = bref["edge60_c"]
                if base is None:
                    base = px
                if h in MEAS:
                    m, mlo, mhi = MEAS[h][cls]
                else:      # BTC edge ~0 measured at 5m and 15m; assumed at 1h/1d
                    bci = bref["edge60_c_ci90"]
                    hb = ((bci[1] - bci[0]) / 2) if bci else 2.0
                    m, mlo, mhi = 0.0, -hb, hb
                diff = px - base
                half = ((ci[1] - ci[0]) / 2) if ci else 0.0
                e, lo, hi = m + diff, mlo + diff - half, mhi + diff + half
                if s.startswith("btc"):
                    lo, hi = mlo, mhi
                mode = ("calibrated_vs_btc_same_horizon" if h in MEAS
                        else "anchored_btc_zero_same_horizon")
            else:
                e, lo, hi = px + BIAS_MIN_C / 2, px, px + BIAS_MIN_C
                mode = "bounded_no_reference"
            out[cls] = {"p_fill": c["p_fill"], "edge_proxy_c": px,
                        "edge_proxy_ci90": ci, "edge_cal_c": None if e is None else round(e, 2),
                        "edge_cal_range_c": None if e is None else [round(lo, 2), round(hi, 2)],
                        "mode": mode,
                        "fills_per_resting_share_h": None if fills_per_sh is None
                        else round(fills_per_sh, 3),
                        "AS_cal_usd_per_share_h": None if e is None or fills_per_sh is None
                        else round(-e / 100 * fills_per_sh, 4),
                        "AS_cal_range": None if e is None or fills_per_sh is None
                        else [round(-hi / 100 * fills_per_sh, 4),
                              round(-lo / 100 * fills_per_sh, 4)],
                        "AS_upper_if_no_fill": c.get("AS_upper_if_no_fill")}
        rw = r.get("reward")
        curve = (rw or {}).get("curve") or {}
        out["programme"] = None if not rw else {**rw["programme"],
                                                "evidence": rw["evidence"],
                                                "verified_paid": False,
                                                "legs_sharing": rw["M_sharing"]}
        out["reward_curve"] = curve
        b = out["BACK"]
        as_c = b["AS_cal_usd_per_share_h"]
        if as_c is None:
            as_c = 0.0
            out["AS_note"] = (f"no fills in sample; AS <= "
                              f"{b['AS_upper_if_no_fill']} $/share-h at one -4c fill")
        px_rest = r["median_resting_px"] or 0.5
        best_q, best_net = None, None
        for q, v in curve.items():
            n = v["central"] - as_c
            if best_net is None or n > best_net:
                best_q, best_net = q, n
        r_c1 = curve.get("1", {}).get("central", 0.0) if curve else 0.0
        r_u1 = curve.get("1", {}).get("upper", 0.0) if curve else 0.0
        out["net_per_share_h_central"] = round(r_c1 - as_c, 4)
        out["net_per_share_h_range"] = (None if b["AS_cal_range"] is None else
                                        [round(r_c1 - b["AS_cal_range"][1], 4),
                                         round(r_u1 - b["AS_cal_range"][0], 4)])
        out["net_per_usd_h_central"] = round((r_c1 - as_c) / max(px_rest, 0.01), 4)
        cap_sh = r["capacity_shares_per_side"] or 0.0
        out["net_per_resting_h_at_capacity"] = round((r_c1 - as_c) * 2 * cap_sh, 3)
        max_r_upper = max([v["upper"] for v in curve.values()] or [0.0])
        if b["AS_cal_range"] is not None and b["AS_cal_range"][0] > max_r_upper:
            v = "REJECT: adverse selection > reward at every size (even upper basis)"
        elif b["AS_cal_usd_per_share_h"] is not None and as_c > max_r_upper:
            v = ("~BASELINE at best: edge CI spans 0; central AS > best reward "
                 "at every size" + ("" if curve else " (no programme)"))
        elif b["edge_cal_c"] is None:
            v = "UNMEASURED: no flow; reward cents; not a candidate"
        else:
            v = "NOT SHOWN: edge ~0 (CI spans 0), reward negligible"
        out["verdict"] = v
        out["fills_back"] = r["classes"]["BACK"]["fills"]
        out["beats_btc5m_zero_edge"] = bool(out["net_per_share_h_range"]
                                            and out["net_per_share_h_range"][0] > 0
                                            and out["fills_back"] >= 20)
        if out["net_per_share_h_range"] and out["net_per_share_h_range"][0] > 0 \
                and out["fills_back"] < 20:
            out["verdict"] = (f"NOT SHOWN: positive on {out['fills_back']} fills only; "
                              "reward negligible")
        tier = {"calibrated_vs_btc_same_horizon": 0,
                "anchored_btc_zero_same_horizon": 1,
                "bounded_no_reference": 2, "no_fills": 3}[out["BACK"]["mode"]]
        out["tier"] = tier
        rows.append(out)
    rows.sort(key=lambda x: (x["tier"], -x["net_per_share_h_central"]))
    json.dump({"label": "markouts not P&L; rewards MODELLED, unverified; "
                        "edge calibrated to measured BTC priors where available",
               "rows": rows}, open(os.path.join(E, "touch_ranking.json"), "w"),
              indent=1)
    print("| # | Series | Programme (pool/day, target, legs) · verified? | Touch size / traded per 5 min (shares) | P(fill) FRONT / BACK (BACK fills) | Maker edge +60 s, c/share [range] (mode) | AS $/resting share-h | Reward $/share-h at 1 share: central / upper | Net $/share-h central [range] | Net per $ per h | Capacity $ | Settlement | Verdict |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, x in enumerate(rows, 1):
        p = x["programme"]
        ps = "none" if not p else f"${p['rewardPool']:.0f}, {p['targetSize']}, {p['legs_sharing']} · NO"
        b, f = x["BACK"], x["FRONT"]
        c1 = x["reward_curve"].get("1") if x["reward_curve"] else None
        rs = "—" if not c1 else f"{c1['central']:.5f} / {c1['upper']:.4f}"
        mode = {"calibrated_vs_btc_same_horizon": "cal",
                "anchored_btc_zero_same_horizon": "anchor0",
                "bounded_no_reference": "bound", "no_fills": "—"}[b["mode"]]
        e = "—" if b["edge_cal_c"] is None else f"{b['edge_cal_c']:+.2f} {b['edge_cal_range_c']} ({mode})"
        a = (x.get("AS_note") or "—") if b["AS_cal_usd_per_share_h"] is None else \
            f"{b['AS_cal_usd_per_share_h']:.3f} {b['AS_cal_range']}"
        print(f"| {i} | {x['series']} | {ps} | {x['median_touch_size']:.0f} / {x['mean_traded_per_5min']} | "
              f"{f['p_fill']} / {b['p_fill']} ({x['fills_back']}) | {e} | {a} | {rs} | "
              f"{x['net_per_share_h_central']:+.4f} {x['net_per_share_h_range']} | "
              f"{x['net_per_usd_h_central']:+.4f} | {x['capacity_usd']} | "
              f"{','.join(x['settlement_index']) or '—'} | {x['verdict']} |")


if __name__ == "__main__":
    main()
