"""Calibrate BTC5m maker fill probability (marginal and JOINT) and post-fill
markouts from our own venue-confirmed order lifecycles, with a held-out time
split. Also audits fees and timestamps.

DATA: analysis/l5/calibration/data/btc5m_orders.jsonl.gz and
btc5m_book_series.jsonl.gz (built by build_dataset.py from Railway STEP and
SESSION_REPORT log reads, BTC5m live service, 2026-12-04/05).
SPLIT: train = windows on 2026-12-04, test = windows on 2026-12-05 (time split,
no window in both). Intervals: Wilson for proportions; bootstrap over WINDOWS
(clusters) for means and ratios.

Run from the repo root: python analysis/l5/calibration/calibrate.py
"""
from __future__ import annotations

import collections
import gzip
import json
import math
import statistics
import sys
from decimal import Decimal as D

sys.path.insert(0, "analysis/l5/calibration")
import calib_lib as L  # noqa: E402

DATA = "analysis/l5/calibration/data/"
OUT = "analysis/l5/calibration/calibration_result.json"
HORIZONS = (5, 15, 30, 60)
TOL_S = 8.0           # STEP cadence is ~5-8 s; a markout needs a row within this
LIFE_S = 10.0         # the replay's requote life
TRAIN_DAY = "2026-12-04"
TEST_DAY = "2026-12-05"


def load():
    orders = [json.loads(l) for l in gzip.open(DATA + "btc5m_orders.jsonl.gz", "rt")]
    series = collections.defaultdict(list)
    for l in gzip.open(DATA + "btc5m_book_series.jsonl.gz", "rt"):
        r = json.loads(l)
        r["_t"] = L.ts(r["utc"])
        b, a = r["bid"], r["ask"]
        r["_mid"] = None if b is None or a is None else (float(b) + float(a)) / 2
        series[r["market"]].append(r)
    for m in series:
        series[m].sort(key=lambda r: r["_t"])
    return orders, dict(series)


def outcomes(series):
    out = {}
    for m, rows in series.items():
        last = [r for r in rows if r["_mid"] is not None]
        out[m] = L.outcome_from_last_mid(last[-1]["_mid"], last[-1]["t"]) if last else None
    return out


def vol30(rows, t0):
    """|UP mid change| over the 30 s before t0, ticks (causal)."""
    prev = [r for r in rows if t0 - 35 <= r["_t"] <= t0 and r["_mid"] is not None]
    if len(prev) < 2:
        return None
    return abs(prev[-1]["_mid"] - prev[0]["_mid"]) / L.TICK


def features(o, series):
    bk = o["book"]
    if not bk:
        return None
    sb, sa, sbs, sas = L.side_book(bk["bid"], bk["ask"], bk["bid_shares"],
                                   bk["ask_shares"], o["side"])
    if sb is None or sa is None:
        return None
    px = float(o["price"])
    rows = series.get(o["market"], [])
    v = vol30(rows, L.ts(bk["utc"]))
    return {"off": L.offset_ticks(px, sb), "spread": int(round((sa - sb) / L.TICK)),
            "tte": 300 - float(bk["t"]), "queue": sbs or 0.0, "vol": v,
            "fav": px > 0.5, "up": o["side"] == "UP", "px": px,
            "marketable": px >= sa - 1e-9}


def xrow(f):
    return [max(-5, min(3, f["off"])), f["tte"] / 300.0, min(5, f["spread"]),
            math.log1p(f["queue"]) / 10.0, min(20.0, f["vol"] or 0.0) / 10.0,
            1.0 if f["fav"] else 0.0, 1.0 if f["up"] else 0.0]


XNAMES = ["offset_ticks(clip -5..3)", "tte/300", "spread_ticks(clip 5)",
          "log1p(queue_at_side_bid)/10", "vol30_ticks(clip20)/10",
          "favourite(px>0.5)", "side_UP"]


def main():
    orders, series = load()
    outc = outcomes(series)
    res = {"data": {"orders_total": len(orders),
                    "orders_joined_to_step": sum(1 for o in orders if o["book"]),
                    "windows_with_steps": len(series),
                    "outcome_proxy_resolved": sum(1 for v in outc.values() if v),
                    "outcome_proxy_unresolved": sum(1 for v in outc.values() if not v)}}

    # ---------------- maker sample
    mk = []
    for o in orders:
        if not o["post_only"] or not o["book"]:
            continue
        f = features(o, series)
        if f is None:
            continue
        o["_f"] = f
        c, l = L.ts(o["create"]), L.ts(o["last"])
        o["_fill"] = 1 if float(o["filled_qty"] or 0) > 0 else 0
        o["_ttf"] = (l - c) if (o["_fill"] and c and l) else None
        o["_fill10"] = 1 if (o["_fill"] and o["_ttf"] is not None and o["_ttf"] <= LIFE_S) else 0
        o["_rej"] = o["venue_state"] == "ORDER_STATE_REJECTED"
        o["_day"] = o["market"].split("-5m-")[1][:10]
        mk.append(o)
    acc = [o for o in mk if not o["_rej"]]
    rej = [o for o in mk if o["_rej"]]
    partial = sum(1 for o in acc if o["_fill"] and D(o["filled_qty"]) < D(o["qty"]))
    res["maker_sample"] = {"post_only_orders": len(mk), "rejected_post_only": len(rej),
                           "accepted": len(acc), "filled": sum(o["_fill"] for o in acc),
                           "partially_filled": partial,
                           "windows": len({o["market"] for o in mk})}

    # post-only rejections vs decision-time book: a rejection at an offset
    # that did NOT cross the decision-time book means the book had moved
    # between the decision and the venue's insert (stale book / latency).
    rj = collections.Counter("crossed_at_decision" if o["_f"]["marketable"]
                             else "non_crossing_at_decision" for o in rej)
    res["post_only_rejections_by_side"] = {
        sd: {"n": sum(1 for o in mk if o["side"] == sd),
             "rejected": sum(1 for o in rej if o["side"] == sd)} for sd in ("UP", "DOWN")}
    res["post_only_rejections_by_fav"] = {
        k: {"n": sum(1 for o in mk if o["_f"]["fav"] == v),
            "rejected": sum(1 for o in rej if o["_f"]["fav"] == v)} for k, v in (("fav", True), ("dog", False))}
    res["fill_per_attempt"] = {"attempts": len(mk), "filled": sum(1 for o in mk if float(o["filled_qty"] or 0) > 0),
                               "p": round(sum(1 for o in mk if float(o["filled_qty"] or 0) > 0) / len(mk), 4),
                               "ci95": [round(x, 4) for x in L.wilson(sum(1 for o in mk if float(o["filled_qty"] or 0) > 0), len(mk))]}
    res["post_only_rejections"] = {"n": len(rej), "by_decision_book": dict(rj),
                                   "reject_rate": round(len(rej) / len(mk), 4),
                                   "reject_rate_ci95": [round(x, 4) for x in L.wilson(len(rej), len(mk))]}

    # ---------------- marginal fill tables
    def tab(key, rows, tgt):
        g = collections.defaultdict(lambda: [0, 0])
        for o in rows:
            k = key(o)
            g[k][0] += o[tgt]
            g[k][1] += 1
        return [{"bucket": k, "n": n, "fills": f, "p": round(f / n, 3),
                 "ci95": [round(x, 3) for x in L.wilson(f, n)]}
                for k, (f, n) in sorted(g.items(), key=lambda kv: str(kv[0]))]

    def offb(o):
        x = o["_f"]["off"]
        return "<=-3" if x <= -3 else ("+2+" if x >= 2 else "%+d" % x)

    def tteb(o):
        t = o["_f"]["tte"]
        return "tte>200" if t > 200 else ("tte100-200" if t > 100 else "tte<=100")

    res["fill_by_offset"] = {"any": tab(offb, acc, "_fill"), "within10s": tab(offb, acc, "_fill10")}
    res["fill_by_offset_x_tte"] = tab(lambda o: (offb(o), tteb(o)), acc, "_fill10")
    res["fill_by_spread"] = tab(lambda o: min(4, o["_f"]["spread"]), acc, "_fill10")
    res["fill_by_side_fav"] = tab(lambda o: ("UP" if o["_f"]["up"] else "DOWN",
                                             "fav" if o["_f"]["fav"] else "dog"), acc, "_fill10")
    qs = sorted(o["_f"]["queue"] for o in acc)
    q1, q2 = qs[len(qs) // 3], qs[2 * len(qs) // 3]
    res["fill_by_queue_tercile"] = {"cuts": [q1, q2], "rows": tab(
        lambda o: "q_lo" if o["_f"]["queue"] <= q1 else ("q_mid" if o["_f"]["queue"] <= q2 else "q_hi"),
        acc, "_fill10")}
    res["fill_by_vol30"] = tab(lambda o: "vol_na" if o["_f"]["vol"] is None else
                               ("vol0-1" if o["_f"]["vol"] <= 1 else ("vol2-4" if o["_f"]["vol"] <= 4 else "vol5+")),
                               acc, "_fill10")
    ttfs = sorted(o["_ttf"] for o in acc if o["_ttf"] is not None)
    res["time_to_fill_s"] = {"n": len(ttfs), "p25": ttfs[len(ttfs) // 4], "median": ttfs[len(ttfs) // 2],
                             "p75": ttfs[3 * len(ttfs) // 4], "p90": ttfs[int(0.9 * len(ttfs))]}

    # ---------------- out-of-sample model
    tr = [o for o in acc if o["_day"] == TRAIN_DAY]
    te = [o for o in acc if o["_day"] == TEST_DAY]
    oos = {"train_orders": len(tr), "test_orders": len(te),
           "train_windows": len({o["market"] for o in tr}),
           "test_windows": len({o["market"] for o in te})}
    for tgt in ("_fill10", "_fill"):
        w = L.logistic_fit([xrow(o["_f"]) for o in tr], [o[tgt] for o in tr], l2=1.0)
        p_te = L.logistic_predict(w, [xrow(o["_f"]) for o in te])
        y = [o[tgt] for o in te]
        base = sum(o[tgt] for o in tr) / len(tr)
        # binned (offset) empirical model fit on train only
        bt = collections.defaultdict(lambda: [0, 0])
        for o in tr:
            bt[offb(o)][0] += o[tgt]
            bt[offb(o)][1] += 1
        p_bin = [(bt[offb(o)][0] + base) / (bt[offb(o)][1] + 1) for o in te]
        cal = collections.defaultdict(lambda: [0, 0.0, 0])
        for p, yy in zip(p_te, y):
            k = min(4, int(p * 5))
            cal[k][0] += 1
            cal[k][1] += p
            cal[k][2] += yy
        oos[tgt.strip("_")] = {
            "coef": dict(zip(["intercept"] + XNAMES, [round(float(c), 4) for c in w])),
            "test_base_rate": round(sum(y) / len(y), 4),
            "brier": {"logit": round(L.brier(p_te, y), 4), "binned_offset": round(L.brier(p_bin, y), 4),
                      "train_base_rate": round(L.brier([base] * len(y), y), 4),
                      "hybrid_constant_0.3": round(L.brier([0.3] * len(y), y), 4)},
            "logloss": {"logit": round(L.logloss(p_te, y), 4), "binned_offset": round(L.logloss(p_bin, y), 4),
                        "train_base_rate": round(L.logloss([base] * len(y), y), 4),
                        "hybrid_constant_0.3": round(L.logloss([0.3] * len(y), y), 4)},
            "reliability": [{"pred_bin": "%.1f-%.1f" % (k / 5, (k + 1) / 5), "n": n,
                             "mean_pred": round(s / n, 3), "observed": round(f / n, 3),
                             "obs_ci95": [round(x, 3) for x in L.wilson(f, n)]}
                            for k, (n, s, f) in sorted(cal.items())]}
        if tgt == "_fill10":
            # refit on ALL data for the comparison rerun (coefficients saved)
            wa = L.logistic_fit([xrow(o["_f"]) for o in acc], [o[tgt] for o in acc], l2=1.0)
            res["model_all_fill10"] = {"names": ["intercept"] + XNAMES, "coef": [float(c) for c in wa]}
    res["out_of_sample"] = oos

    # ---------------- JOINT fill of the two legs placed in the same step
    grp = collections.defaultdict(list)
    for o in mk:
        if o["group"]:
            grp[(o["market"], o["group"])].append(o)
    pairs = [g for g in grp.values() if len(g) == 2 and {o["side"] for o in g} == {"UP", "DOWN"}]
    pa = [g for g in pairs if not any(o["_rej"] for o in g)]
    # ATTEMPT level: a post-only rejection is a non-fill of that leg
    ua = [next(o for o in g if o["side"] == "UP")["_fill"] for g in pairs]
    da = [next(o for o in g if o["side"] == "DOWN")["_fill"] for g in pairs]
    ra = [(next(o for o in g if o["side"] == "UP")["_rej"],
           next(o for o in g if o["side"] == "DOWN")["_rej"]) for g in pairs]
    na = len(pairs)
    pua, pda = sum(ua) / na, sum(da) / na
    pba = sum(x * y for x, y in zip(ua, da)) / na
    cl = collections.defaultdict(list)
    for g, x, y in zip(pairs, ua, da):
        cl[g[0]["market"]].append((x, y))

    def ratio_a(vals):
        a = sum(x for x, _ in vals) / len(vals)
        c = sum(y for _, y in vals) / len(vals)
        j = sum(x * y for x, y in vals) / len(vals)
        return None if a * c == 0 else j / (a * c)

    lo_a, hi_a = L.cluster_boot(cl, ratio_a)
    attempt = {"n_pairs": na, "p_up": round(pua, 4), "p_down": round(pda, 4),
               "p_both": round(pba, 4),
               "p_both_ci95": [round(x, 4) for x in L.wilson(round(pba * na), na)],
               "p_both_if_independent": round(pua * pda, 4),
               "ratio_joint_over_independent": round(pba / (pua * pda), 3),
               "ratio_ci95_window_bootstrap": [round(lo_a, 3), round(hi_a, 3)],
               "p_neither": round(sum(1 for x, y in zip(ua, da) if not x and not y) / na, 4),
               "rejections": {"up_only": sum(1 for a, b in ra if a and not b),
                              "down_only": sum(1 for a, b in ra if b and not a),
                              "both": sum(1 for a, b in ra if a and b),
                              "none": sum(1 for a, b in ra if not a and not b)}}
    joint = {"attempt_level_fill_any": attempt, "pair_steps": len(pairs), "pairs_both_accepted": len(pa),
             "pairs_one_or_both_rejected": len(pairs) - len(pa)}
    for tgt in ("_fill10", "_fill"):
        u = [next(o for o in g if o["side"] == "UP")[tgt] for g in pa]
        d = [next(o for o in g if o["side"] == "DOWN")[tgt] for g in pa]
        b = [x * y for x, y in zip(u, d)]
        n = len(pa)
        pu, pd, pb = sum(u) / n, sum(d) / n, sum(b) / n
        clusters = collections.defaultdict(list)
        for g, x, y in zip(pa, u, d):
            clusters[g[0]["market"]].append((x, y))

        def ratio(vals):
            if not vals:
                return None
            a = sum(x for x, _ in vals) / len(vals)
            c = sum(y for _, y in vals) / len(vals)
            j = sum(x * y for x, y in vals) / len(vals)
            return None if a * c == 0 else j / (a * c)

        lo, hi = L.cluster_boot(clusters, ratio)
        # phi correlation
        cov = pb - pu * pd
        phi = cov / math.sqrt(pu * (1 - pu) * pd * (1 - pd)) if 0 < pu < 1 and 0 < pd < 1 else None
        joint[tgt.strip("_")] = {
            "n_pairs": n, "p_up": round(pu, 4), "p_down": round(pd, 4), "p_both": round(pb, 4),
            "p_both_ci95": [round(x, 4) for x in L.wilson(sum(b), n)],
            "p_both_if_independent": round(pu * pd, 4),
            "ratio_joint_over_independent": round(pb / (pu * pd), 3) if pu * pd else None,
            "ratio_ci95_window_bootstrap": [None if x is None else round(x, 3) for x in (lo, hi)],
            "phi": None if phi is None else round(phi, 3),
            "p_neither": round(sum(1 for x, y in zip(u, d) if not x and not y) / n, 4),
            "p_exactly_one": round(sum(1 for x, y in zip(u, d) if x != y) / n, 4),
            "hybrid_assumed_p_both": 0.09}
    # window level: did both sides get any fill in the window
    wins = collections.defaultdict(lambda: {"UP": 0, "DOWN": 0})
    for o in acc:
        wins[o["market"]][o["side"]] += o["_fill"]
    wl = list(wins.values())
    joint["window_level"] = {"windows": len(wl),
                             "both_sides_filled": sum(1 for w in wl if w["UP"] and w["DOWN"]),
                             "one_side_only": sum(1 for w in wl if bool(w["UP"]) != bool(w["DOWN"])),
                             "none": sum(1 for w in wl if not w["UP"] and not w["DOWN"])}
    res["joint_fill"] = joint

    # ---------------- markouts
    def markouts(sample, label):
        per_h = {h: collections.defaultdict(list) for h in HORIZONS}
        drift = {h: collections.defaultdict(list) for h in HORIZONS}
        settle = collections.defaultdict(list)
        n = 0
        for o in sample:
            rows = series.get(o["market"])
            tf = L.ts(o["last"])
            if not rows or tf is None:
                continue
            n += 1
            times = [r["_t"] for r in rows]
            mids = [None if r["_mid"] is None else (r["_mid"] if o["side"] == "UP" else 1 - r["_mid"]) for r in rows]
            pre = [m for t, m in zip(times, mids) if t <= tf and m is not None]
            px = L.fill_price(o["side"], o["price"], o["avg_px"])
            for h in HORIZONS:
                v = L.value_at(times, mids, tf + h, TOL_S)
                if v is not None:
                    per_h[h][o["market"]].append(v - px)
                    if pre:
                        drift[h][o["market"]].append(v - pre[-1])
            oc = outc.get(o["market"])
            if oc:
                settle[o["market"]].append((1.0 if oc == o["side"] else 0.0) - px)

        def summ(g):
            vals = [x for v in g.values() for x in v]
            if not vals:
                return {"n": 0, "status": "UNSUPPORTED_NO_DATA"}
            lo, hi = L.cluster_boot(g, L.mean)
            return {"n": len(vals), "windows": len([k for k in g if g[k]]),
                    "mean": round(L.mean(vals), 4), "ci95": [round(lo, 4), round(hi, 4)]}

        return {"label": label, "fills": n,
                "markout_vs_fill_price": {str(h): summ(per_h[h]) for h in HORIZONS},
                "mid_drift_since_fill (adverse selection)": {str(h): summ(drift[h]) for h in HORIZONS},
                "settlement_proxy_minus_price": summ(settle)}

    mf = [o for o in acc if o["_fill"]]
    res["markouts"] = {
        "maker_all": markouts(mf, "maker fills, all"),
        "maker_train": markouts([o for o in mf if o["_day"] == TRAIN_DAY], "maker fills, 2026-12-04"),
        "maker_test": markouts([o for o in mf if o["_day"] == TEST_DAY], "maker fills, 2026-12-05"),
        "maker_fav": markouts([o for o in mf if o["_f"]["fav"]], "maker fills, favourite side"),
        "maker_dog": markouts([o for o in mf if not o["_f"]["fav"]], "maker fills, underdog side"),
        "taker_all": markouts([o for o in orders if not o["post_only"] and float(o["filled_qty"] or 0) > 0
                               and o["market"] in series], "taker fills"),
        "hybrid_assumed_adverse_per_share": 0.01}

    # ---------------- fee audit (every order with a venue fee field)
    fa = {"taker_fills": [], "maker_fills_nonzero_fee": 0, "maker_fills": 0,
          "maker_bps_values": collections.Counter()}
    for o in orders:
        q = D(o["filled_qty"] or "0")
        if q <= 0:
            continue
        px = D(str(L.fill_price(o["side"], o["price"], o["avg_px"])))
        fa.setdefault("fill_at_or_better_than_limit", collections.Counter())[
            str(px <= D(o["price"]))] += 1
        vf = None if o["venue_fees"] is None else D(o["venue_fees"])
        fa["maker_bps_values"][str(o["maker_bps"])] += 1
        if o["post_only"]:
            fa["maker_fills"] += 1
            fa["maker_fills_nonzero_fee"] += bool(vf)
            continue
        fa["taker_fills"].append({
            "market": o["market"], "id": o["id"], "px": str(px), "qty": str(q),
            "venue_fees": None if vf is None else str(vf),
            "model_0.095_cents": str(L.fee_cents("0.095", q, px)),
            "model_0.11_cents": str(L.fee_cents("0.11", q, px)),
            "exact_0.095": str(L.fee_exact("0.095", q, px)),
            "exact_0.11": str(L.fee_exact("0.11", q, px))})
    tf_ = fa["taker_fills"]
    fa["maker_bps_values"] = dict(fa["maker_bps_values"])
    fa["fill_at_or_better_than_limit"] = dict(fa["fill_at_or_better_than_limit"])
    fa["taker_summary"] = {
        "n": len(tf_),
        "venue_fee_total": str(sum(D(x["venue_fees"] or 0) for x in tf_)),
        "model_0.095_cents_total": str(sum(D(x["model_0.095_cents"]) for x in tf_)),
        "model_0.11_cents_total": str(sum(D(x["model_0.11_cents"]) for x in tf_)),
        "exact_0.095_total": str(sum(D(x["exact_0.095"]) for x in tf_)),
        "exact_0.11_total": str(sum(D(x["exact_0.11"]) for x in tf_)),
        "matches_0.095_cents": sum(1 for x in tf_ if x["venue_fees"] is not None and D(x["venue_fees"]) == D(x["model_0.095_cents"])),
        "matches_0.11_cents": sum(1 for x in tf_ if x["venue_fees"] is not None and D(x["venue_fees"]) == D(x["model_0.11_cents"])),
        "venue_fee_null": sum(1 for x in tf_ if x["venue_fees"] is None),
        "qty_distribution": dict(collections.Counter(x["qty"] for x in tf_))}
    res["fee_audit"] = fa

    # ---------------- timestamp audit
    lat = [L.ts(o["create"]) - L.ts(o["book"]["utc"]) for o in orders if o["book"] and o["create"]]
    allrows = [r for rows in series.values() for r in rows]
    sa = [float(r["stream_age_s"]) for r in allrows if r["stream_age_s"] is not None]
    logl = [L.ts(r["log_ts"]) - r["_t"] for r in allrows if r["log_ts"]]
    ia = [r["index_age_s"] for r in allrows if r["index_age_s"] is not None]
    rl = [r["receive_lag_s"] for r in allrows if r["receive_lag_s"] is not None]
    pnone = collections.Counter(r["p_reason"] for r in allrows if r["p_up"] is None)
    # reference vs book: |p_up - UP mid| at decision steps
    div = [abs(r["p_up"] - r["_mid"]) for r in allrows if r["p_up"] is not None and r["_mid"] is not None]
    # does the book lead or lag the reference? correlate step changes
    lead = {}
    for k in (-1, 0, 1):
        xs, ys = [], []
        for rows in series.values():
            rr = [r for r in rows if r["p_up"] is not None and r["_mid"] is not None]
            for i in range(1, len(rr)):
                j = i + k
                if 1 <= j < len(rr):
                    xs.append(rr[i]["p_up"] - rr[i - 1]["p_up"])
                    ys.append(rr[j]["_mid"] - rr[j - 1]["_mid"])
        lead[str(k)] = round(statistics.correlation(xs, ys), 3) if len(xs) > 2 else None

    def q(v):
        v = sorted(v)
        return {"n": len(v), "p50": round(v[len(v) // 2], 4), "p90": round(v[int(.9 * len(v))], 4),
                "p99": round(v[int(.99 * len(v))], 4), "max": round(v[-1], 4)} if v else {"n": 0}

    res["timestamp_audit"] = {
        "decision_to_venue_createTime_s": q(lat),
        "book_stream_age_at_decision_s": q(sa),
        "book_stream_age_gt_1s": sum(1 for x in sa if x > 1),
        "step_utc_to_log_line_s": q(logl),
        "reference_index_age_s_late_block": q(ia),
        "reference_index_age_gt_5s": sum(1 for x in ia if x > 5),
        "reference_receive_lag_s_late_block": q(rl),
        "steps_without_p_up": dict(pnone),
        "steps_total": len(allrows),
        "abs_p_up_minus_book_mid": q(div),
        "corr_dp_up_t_vs_dmid_t_plus_k_steps": lead,
        "note": "k=+1: reference change at step i vs book change at the NEXT step; "
                "a larger k=+1 than k=0 would mean the book lags the reference"}
    with open(OUT, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True, default=str)
    print(json.dumps({k: res[k] for k in ("data", "maker_sample", "post_only_rejections", "out_of_sample",
                                          "joint_fill", "time_to_fill_s")}, indent=1, default=str))


if __name__ == "__main__":
    main()
