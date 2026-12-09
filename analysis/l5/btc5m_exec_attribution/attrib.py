"""BTC5m execution attribution + maker-hybrid on identical windows (OFFLINE). See PREREGISTRATION.md.

usage (repo root):
  python3 analysis/l5/btc5m_exec_attribution/attrib.py ROWS.jsonl OQ_FEATURES.json REC_DIR
ROWS = exp40 analyzer rows (e0f8d6b1); REC_DIR holds read-only recorder log dumps rec_*.json
(PMUS_LADDER_ROWS / PMUS_TRADE_ROWS). Writes aggregates only to result.json.
Labels: markouts are DIAGNOSTICS; settlement arithmetic on venue-confirmed fills is the outcome.
"""
from __future__ import annotations

import bisect
import calendar
import glob
import json
import random
import statistics as st
import sys
import time
from collections import defaultdict

sys.path[:0] = ["analysis/l5/btc5m_hybrid_repro", ".", "analysis/l5/btc5m_hybrid_act",
                "analysis/l5/calibration", "analysis/l5/btc5m_hybrid"]
import repro as R  # noqa: E402

OUT = "analysis/l5/btc5m_exec_attribution/result.json"
W = 300.0
HS = (1, 5, 15, 30)
ACK, CXL = 0.45, 0.13
EPS = 1e-9


# ------------------------------------------------------------------ recorder tape
class Tape:
    def __init__(self, d):
        lad, tr = defaultdict(list), defaultdict(list)
        for f in sorted(glob.glob(d + "/rec_*.json")):
            for e in json.load(open(f))["deploy"]:
                m = e["message"]
                for tag, store in (("PMUS_LADDER_ROWS ", lad), ("PMUS_TRADE_ROWS ", tr)):
                    if not m.startswith(tag):
                        continue
                    try:
                        p = json.loads(m[len(tag):])
                    except ValueError:
                        continue
                    for k, v in p["markets"].items():
                        if "btc-updown-5m" in k:
                            store[k] += v
        self.L, self.T = {}, {}
        for k, v in lad.items():
            rows = {}
            for x in v:
                if x.get("bid") is None or x.get("ask") is None:
                    continue
                rows[x["t"]] = (x["t"], float(x["bid"]), float(x["ask"]),
                                sum(float(q) for _, q in (x.get("bids") or [])[:4]),
                                sum(float(q) for _, q in (x.get("asks") or [])[:4]))
            s = sorted(rows.values())
            self.L[k] = (s, [r[0] for r in s])
        for k, v in tr.items():
            seen = {}
            for x in v:
                seen[(x.get("trade_time"), x["px"], x["qty"], x.get("dir"))] = (
                    x["t"], float(x["px"]), float(x["qty"]), x.get("dir"))
            s = sorted(seen.values())
            self.T[k] = (s, [r[0] for r in s])

    def asof(self, m, t, side):
        s, ts = self.L.get(m, ([], []))
        i = bisect.bisect_right(ts, t) - 1
        if i < 0:
            return None
        _, b, a, db, da = s[i]
        return (b, a, db, t - s[i][0]) if side == "UP" else (round(1 - a, 4), round(1 - b, 4), da, t - s[i][0])

    def mid(self, m, t, side):
        v = self.asof(m, t, side)
        return None if v is None else (v[0] + v[1]) / 2

    def books_between(self, m, t0, t1):
        s, ts = self.L.get(m, ([], []))
        i = max(0, bisect.bisect_right(ts, t0) - 1)
        j = bisect.bisect_right(ts, t1)
        return s[i:j]

    def prints_between(self, m, t0, t1):
        s, ts = self.T.get(m, ([], []))
        return s[bisect.bisect_left(ts, t0):bisect.bisect_right(ts, t1)]


def ws_of(m):
    return calendar.timegm(time.strptime(m[-16:-1], "%Y-%m-%d-%H%M"))


def seller_px(p, d, side):
    """Side-equivalent price at which a taker SOLD `side` into resting bids (None if not)."""
    if side == "UP":
        return p if d == "sell" else None
    return round(1 - p, 4) if d == "buy" else None


def fill_bounds(tape, m, t0, t1, side, c):
    """Fill predicates for a resting BUY of `side` at c over [t0, t1]."""
    sp = [seller_px(p, d, side) for _, p, _, d in tape.prints_between(m, t0, t1)]
    sp = [x for x in sp if x is not None]
    bk = tape.books_between(m, t0, t1)
    sides = [(b, a) if side == "UP" else (1 - a, 1 - b) for _, b, a, _, _ in bk]
    through = any(x < c - EPS for x in sp) or any(a <= c + EPS for _, a in sides)
    touch = through or any(x <= c + EPS for x in sp)
    opt = touch or any(b < c - EPS for b, _ in sides)
    return {"STRICT_PRINT": through, "TOUCH_PRINT": touch, "OPT_PRINT": opt}


# ------------------------------------------------------------------ stats
def cboot(pairs, B=2000, seed=11):
    """pairs = [(cluster, x)]; mean with window-cluster bootstrap CI95."""
    pairs = [(c, x) for c, x in pairs if x is not None]
    if not pairs:
        return {"n": 0}
    g = defaultdict(list)
    for c, x in pairs:
        g[c].append(x)
    keys = list(g)
    r = random.Random(seed)
    bs = []
    for _ in range(B):
        xs = [x for k in (r.choice(keys) for _ in keys) for x in g[k]]
        bs.append(st.mean(xs))
    bs.sort()
    return {"n": len(pairs), "clusters": len(keys), "mean": round(st.mean(x for _, x in pairs), 4),
            "ci95": [round(bs[int(.025 * B)], 4), round(bs[int(.975 * B) - 1], 4)]}


def split(rows, key, name):
    v = sorted(key(r) for r in rows if key(r) is not None)
    if not v:
        return {}
    med = v[len(v) // 2]
    return {"median": round(med, 4),
            "lo": [r for r in rows if key(r) is not None and key(r) < med],
            "hi": [r for r in rows if key(r) is not None and key(r) >= med]}


# ------------------------------------------------------------------ main
def main(rows_p, oq_p, rec_d):
    rows = [json.loads(l) for l in open(rows_p)]
    oq = json.load(open(oq_p))
    tape = Tape(rec_d)
    out = {"labels": "OFFLINE aggregates. Markouts are diagnostics, not costs. Settlement values on "
                     "venue-confirmed fills are settlement arithmetic (REALIZED only where the venue credited "
                     "redemption). Non-fills/shadows are COUNTERFACTUAL. Hybrid arms are REPLAY. Rewards $0."}
    # outcomes per window (exp40 value_at_settlement_per_share = settled value minus price)
    oup = {}
    for r in rows:
        v = r.get("value_at_settlement_per_share")
        if v is not None:
            won = round(v + r["price"])          # field is value - price per share (exp40)
            oup.setdefault(r["market"], won if r["side"] == "UP" else 1 - won)
    # ---------------- fills by role
    fills = sorted([r for r in rows if r.get("fill") and (r.get("filled_qty") or 0) > 0],
                   key=lambda r: (r["market"], r["fill"]["t_in_window_s"]))
    net = defaultdict(float)
    F = []
    for r in fills:
        m, side, px = r["market"], r["side"], r["price"]
        ws = ws_of(m)
        tf, td = ws + r["fill"]["t_in_window_s"], ws + r["t_in_window_at_create_s"]
        other = "DOWN" if side == "UP" else "UP"
        if not net[(m, "UP")] and not net[(m, "DOWN")]:
            role = "OPEN"
        elif net[(m, side)] >= net[(m, other)]:
            role = "EXTEND"
        else:
            role = "COMPLETE"
        net[(m, side)] += r["filled_qty"]
        val = oup[m] if side == "UP" else 1 - oup[m]
        md, mf = tape.mid(m, td, side), tape.mid(m, tf, side)
        bd = tape.asof(m, td, side)
        mo = {}
        for h in HS:
            mo[h] = None if tf + h >= ws + W or mf is None else round(tape.mid(m, tf + h, side) - px, 4)
        pre_mv = None
        if md is not None and tape.mid(m, td - 5, side) is not None:
            pre_mv = md - tape.mid(m, td - 5, side)
        f = next((o for o in oq if o["campaign"] == r["campaign"] and o["window"] == r["window_start"]
                  and o["side"] == side and abs(o["price"] - px) < EPS
                  and abs(o["t_in_window"] - r["t_in_window_at_create_s"]) < 1.0), None)
        F.append(dict(m=m, role=role, lane_role=r["role"], side=side, px=px, qty=r["filled_qty"],
                      val=val, fee=r.get("fee") or 0.0, mo=mo, settle=val - px,
                      edge=None if md is None else md - px, rest=None if None in (md, mf) else mf - md,
                      post=None if mf is None else val - mf, t_left=W - r["fill"]["t_in_window_s"],
                      ttf=r["fill"]["time_to_fill_s"], qage=r.get("lane_quote_age_s"),
                      tape_age=(r.get("at_decision") or {}).get("book", {}) and r["at_decision"]["book"].get("tape_age_s"),
                      spread=None if bd is None else round(bd[1] - bd[0], 4), depth=None if bd is None else bd[2],
                      queue=r.get("queue_ahead_at_place_ESTIMATE"), pre_mv=pre_mv,
                      fv_gap=None if f is None or f.get("p_fv") is None else
                      (f["p_fv"] if side == "UP" else 1 - f["p_fv"]) - (f["p_now"] if side == "UP" else 1 - f["p_now"]),
                      btc_rest=None if f is None or f.get("dA_1s_our") is None else f["dA_1s_our"],
                      ws=ws))
    out["fills"] = {"n": len(F), "windows": len({x["m"] for x in F}),
                    "role_counts": {k: sum(1 for x in F if x["role"] == k) for k in ("OPEN", "EXTEND", "COMPLETE")},
                    "role_vs_lane_label": {f"{a}|{b}": sum(1 for x in F if x["role"] == a and x["lane_role"] == b)
                                           for a in ("OPEN", "EXTEND", "COMPLETE") for b in ("OPENING", "COMPLETION")}}

    def table(sub):
        d = {f"mo_{h}s": cboot([(x["m"], x["mo"][h]) for x in sub]) for h in HS}
        d["settlement"] = cboot([(x["m"], x["settle"]) for x in sub])
        return d

    MT = {}
    for role in ("OPEN", "EXTEND", "COMPLETE", "ALL"):
        sub = [x for x in F if role in ("ALL", x["role"])]
        MT[role] = {"all": table(sub)}
        if role == "EXTEND" and not sub:
            MT[role] = {"all": {"n": 0, "note": "no EXTEND fills in exp40 (lane design: one opening, then completion)"}}
            continue
        for cname, key in (("time_left", lambda x: x["t_left"]), ("quote_age_lane", lambda x: x["qage"]),
                           ("time_to_fill", lambda x: x["ttf"]), ("pre_move_5s_sidemid", lambda x: x["pre_mv"]),
                           ("fv_minus_mid_at_decision", lambda x: x["fv_gap"]),
                           ("btc_move_1s_after_place_POST", lambda x: x["btc_rest"]),
                           ("spread", lambda x: x["spread"]), ("depth_L4_ourside", lambda x: x["depth"]),
                           ("queue_ahead_ESTIMATE", lambda x: x["queue"])):
            s = split(sub, key, cname)
            if s:
                MT[role][cname] = {"median": s["median"], "below": table(s["lo"]), "at_or_above": table(s["hi"])}
    out["markout_table"] = MT

    # ---------------- attribution identity: settle = edge + rest + post ; post = queue_sel + fv_err
    ok = [x for x in F if None not in (x["edge"], x["rest"], x["post"])]
    # unfilled comparables: acked-not-filled live quotes + never-placed shadow at bid
    U = []
    for r in rows:
        if r.get("rejected") or (r.get("filled_qty") or 0) > 0:
            continue
        m, side = r["market"], r["side"]
        if m not in oup:
            continue
        ws = ws_of(m)
        tp = ws + (r.get("t_in_window_at_create_s") if r.get("t_in_window_at_create_s") is not None
                   else (r.get("at_placement") or {}).get("t_in_window_s", None) or 0)
        if r["role"].startswith("SHADOW"):
            tp = ws + (r.get("t_in_window_s") or r.get("t_in_window_at_create_s") or 0)
        val = oup[m] if side == "UP" else 1 - oup[m]
        mtf = tape.mid(m, tp + st.median(x["ttf"] for x in F), side)
        U.append(dict(m=m, kind=r["role"], px=r["price"], val=val,
                      post=None if mtf is None else val - mtf, settle=val - r["price"]))
    qs = cboot([(x["m"], x["post"]) for x in ok])
    fe = cboot([(x["m"], x["post"]) for x in U])
    out["attribution_per_share"] = {
        "identity": "value - px - fee = quoted_edge(mid_dec-px) + stale_rest(mid_fill-mid_dec) + post_fill(value-mid_fill); "
                    "post_fill = queue_selection(filled post - unfilled post) + fv_error(unfilled post)",
        "n_fills": len(ok),
        "settled_value_minus_px": cboot([(x["m"], x["settle"]) for x in ok]),
        "quoted_edge": cboot([(x["m"], x["edge"]) for x in ok]),
        "stale_rest_drift": cboot([(x["m"], x["rest"]) for x in ok]),
        "post_fill_filled": qs,
        "post_fill_unfilled_comparables_FV_ERROR": fe,
        "queue_selection_point": None if fe.get("n", 0) == 0 else round(qs["mean"] - fe["mean"], 4),
        "fees": round(st.mean(x["fee"] / x["qty"] for x in ok), 6),
        "by_role": {ro: {k: cboot([(x["m"], x[k]) for x in ok if x["role"] == ro]) for k in ("settle", "edge", "rest", "post")}
                    for ro in ("OPEN", "COMPLETE")},
        "unfilled_n_by_kind": {k: sum(1 for x in U if x["kind"] == k) for k in {x["kind"] for x in U}},
    }
    # queue-selection CI: bootstrap difference by window clusters
    r_ = random.Random(5)
    ws_all = sorted({x["m"] for x in ok} | {x["m"] for x in U})
    diffs = []
    for _ in range(2000):
        pick = [r_.choice(ws_all) for _ in ws_all]
        a = [x["post"] for w in pick for x in ok if x["m"] == w]
        b = [x["post"] for w in pick for x in U if x["m"] == w and x["post"] is not None]
        if a and b:
            diffs.append(st.mean(a) - st.mean(b))
    diffs.sort()
    out["attribution_per_share"]["queue_selection_ci95"] = [round(diffs[int(.025 * len(diffs))], 4),
                                                           round(diffs[int(.975 * len(diffs)) - 1], 4)]

    # ---------------- filled vs unfilled, pre-placement features only
    live = [r for r in rows if r["role"] in ("OPENING", "COMPLETION") and not r.get("rejected")]
    fv = {}
    for nm, key in (("t_in_window", lambda r: r["t_in_window_at_create_s"]),
                    ("lane_quote_age", lambda r: r.get("lane_quote_age_s")),
                    ("dist_from_tape_bid_ticks", lambda r: r.get("dist_from_tape_bid_ticks")),
                    ("spread_at_place", lambda r: ((r.get("at_placement") or {}).get("book") or {}).get("spread")),
                    ("imb_l1_at_place", lambda r: ((r.get("at_placement") or {}).get("book") or {}).get("imbalance_l1")),
                    ("flow_5s_pre", lambda r: (r.get("flow_at_placement") or {}).get("flow_5s")),
                    ("queue_ahead_ESTIMATE", lambda r: r.get("queue_ahead_at_place_ESTIMATE"))):
        a = [key(r) for r in live if (r.get("filled_qty") or 0) > 0 and key(r) is not None]
        b = [key(r) for r in live if not (r.get("filled_qty") or 0) > 0 and key(r) is not None]
        fv[nm] = {"filled_median": None if not a else round(st.median(a), 4), "n_f": len(a),
                  "unfilled_median": None if not b else round(st.median(b), 4), "n_u": len(b)}
    fv["value_minus_px_filled"] = cboot([(r["market"], r["value_at_settlement_per_share"])
                                         for r in live if (r.get("filled_qty") or 0) > 0])
    fv["value_minus_px_unfilled_COUNTERFACTUAL"] = cboot(
        [(r["market"], r["value_at_settlement_per_share"])
         for r in live if not (r.get("filled_qty") or 0) > 0 and r.get("value_at_settlement_per_share") is not None])
    fv["value_minus_px_shadow_other_side_COUNTERFACTUAL"] = cboot(
        [(r["market"], r["value_at_settlement_per_share"]) for r in rows
         if r["role"].startswith("SHADOW") and r.get("value_at_settlement_per_share") is not None])
    out["filled_vs_unfilled_no_lookahead"] = fv

    # fill-model check on live acked orders (interval create .. create+lifetime)
    conf = defaultdict(lambda: [0, 0, 0, 0])   # tp fp fn tn
    for r in live:
        if r.get("lifetime_s") is None:
            continue
        ws = ws_of(r["market"])
        t0 = ws + r["t_in_window_at_create_s"]
        t1 = t0 + (r["fill"]["time_to_fill_s"] + 0.5 if r.get("fill") else r["lifetime_s"])
        b = fill_bounds(tape, r["market"], t0, max(t0, t1), r["side"], r["price"])
        y = (r.get("filled_qty") or 0) > 0
        for k, v in b.items():
            conf[k][(0 if y else 1) if v else (2 if y else 3)] += 1
    out["fill_model_check_through_fill_plus_0p5s"] = {
        k: dict(zip(("pred_fill_actual_fill", "pred_fill_actual_none", "pred_none_actual_fill", "pred_none_actual_none"), v))
        for k, v in conf.items()}

    # ---------------- hybrid on identical windows
    wins = sorted({x["m"] for x in F if x["m"] in tape.L})
    grid = {}
    for m in wins:
        ws = ws_of(m)
        g = []
        t = 0.0
        while t < W:
            v = tape.asof(m, ws + t, "UP")
            if v is not None and v[3] < 5:
                g.append({"t": t, "bid": v[0], "ask": v[1]})
            t += 2.0
        grid[m] = g
    # live actual on the same windows, per-share-equivalent (net / opening qty)
    actual = []
    for m in wins:
        fx = [x for x in F if x["m"] == m]
        nu = sum(x["qty"] for x in fx if x["side"] == "UP")
        nd = sum(x["qty"] for x in fx if x["side"] == "DOWN")
        cu = sum(x["qty"] * x["px"] for x in fx if x["side"] == "UP")
        cd = sum(x["qty"] * x["px"] for x in fx if x["side"] == "DOWN")
        pnl = nu * oup[m] + nd * (1 - oup[m]) - cu - cd - sum(x["fee"] for x in fx)
        q0 = fx[0]["qty"]
        actual.append({"m": m, "usd": pnl, "per_share": pnl / q0,
                       "matched": min(nu, nd), "resid": abs(nu - nd)})
    H = {"windows": len(wins), "first": wins[0], "last": wins[-1],
         "up_share": round(st.mean(oup[m] for m in wins), 3),
         "LIVE_ACTUAL_settled_usd": {"sum": round(sum(a["usd"] for a in actual), 4),
                                     "per_window": cboot([(a["m"], a["usd"]) for a in actual])},
         "LIVE_ACTUAL_per_share_equiv": cboot([(a["m"], a["per_share"]) for a in actual])}
    H["quote_grid_models_q1_zero_latency"] = R.compare(grid, {m: oup[m] for m in wins}, 1.0)

    # print-based fill bounds with latency, via repro.sim with a fill hook
    class Q(tuple):
        pass

    def run(model, ack, cxl):
        res = {}
        orig_sides, orig_filled = R.sides, R.filled
        for a in R.ARMS:
            per = []
            for m in wins:
                ws = ws_of(m)
                g = grid[m]
                ctx = {}

                def sides(r, _m=m, _ws=ws, _g=g):
                    s = orig_sides(r)
                    out_ = {}
                    for x, (b, a_) in s.items():
                        q = Q((b, a_))
                        q.ctx = (_m, _ws, r, x)
                        out_[x] = q
                    return out_

                def filled(model_, c, nxt, _ctx=ctx):
                    m_, ws_, r2, x = nxt.ctx
                    i = _ctx["idx"][id(r2)]
                    t_dec = ws_ + _ctx["g"][i - 1]["t"]
                    arr = t_dec + ack
                    v = tape.asof(m_, arr, x)
                    if v is not None and v[1] <= c + EPS:
                        return False             # post-only would be rejected: crossed on arrival
                    return fill_bounds(tape, m_, arr, ws_ + r2["t"] + cxl, x, c)[model_]

                ctx["g"] = g
                ctx["idx"] = {id(r): i for i, r in enumerate(g)}
                R.sides, R.filled = sides, filled
                try:
                    per.append(R.sim(a, g, oup[m], 1.0, model))
                finally:
                    R.sides, R.filled = orig_sides, orig_filled
            res[a] = R.summarize(per, None if a == "LIVE_SIM_APPROX" else None)
            res[a].pop("paired_vs_LIVE_SIM_APPROX", None)
        return res

    H["print_models_q1"] = {f"latency_ack{ack}_cxl{cxl}": {mo: run(mo, ack, cxl)
                                                           for mo in ("STRICT_PRINT", "TOUCH_PRINT", "OPT_PRINT")}
                            for ack, cxl in ((0.0, 0.0), (ACK, CXL), (2 * ACK, 2 * CXL))}
    out["hybrid_identical_windows"] = H
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    print("ok", len(F), len(wins))


if __name__ == "__main__":
    main(*sys.argv[1:4])
