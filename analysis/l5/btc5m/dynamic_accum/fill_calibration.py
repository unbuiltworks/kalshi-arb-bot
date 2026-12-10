#!/usr/bin/env python3
"""Calibration of q on ACTUAL venue-confirmed BTC5m orders of ours (filled and
unfilled), chronological holdout, window-clustered bootstrap. OFFLINE.

Source: Friday campaign btc5m-campaign-20261204-1505z, venue order/fill/settlement
tables on branch dev/l5-btc5m-friday-reference
(analysis/l5/btc5m/friday_reference/data/{orders,fills,steps,settlement}.csv).
Settlement: VENUE_SETTLEMENT_PNL (venue-settled). Fees: venue_fee column.
Quote-time features come from the STEP that placed the order (placed_ids).
Venue order ids are NOT written to outputs; rows are keyed by window + seq.

Usage: fill_calibration.py --src <dir with the 4 csv> --out <json> [--rows <jsonl>]
"""
import argparse, csv, json, math, os, random
from bisect import bisect_right

TRAIN_W = 14          # first 14 of 24 windows train (chronological), last 10 test
B = 2000


def load(src):
    rd = lambda n: list(csv.DictReader(open(os.path.join(src, n + ".csv"))))
    orders, fills, steps, sett = rd("orders"), rd("fills"), rd("steps"), rd("settlement")
    winner = {r["window"]: r["winner"] for r in sett}
    placed_at = {}
    st_by_w = {}
    for s in steps:
        st_by_w.setdefault(s["window"], []).append(s)
        for i in filter(None, s["placed_ids"].split(";")):
            placed_at.setdefault(i, s)
    for v in st_by_w.values():
        v.sort(key=lambda s: float(s["t_s"]))
    fl_by_o = {}
    for f in fills:
        fl_by_o.setdefault(f["order_id"], []).append(f)
    fl_by_w = {}
    for f in fills:
        fl_by_w.setdefault(f["window"], []).append(f)
    for v in fl_by_w.values():
        v.sort(key=lambda f: float(f["t_fill_s"]))
    return orders, fl_by_o, fl_by_w, st_by_w, placed_at, winner


def side_view(side, yb, ya, p):
    if side == "UP":
        return yb, ya, p
    return 1 - ya, 1 - yb, (None if p is None else 1 - p)


def mid_at(steps, t, side):
    ts = [float(s["t_s"]) for s in steps]
    i = bisect_right(ts, t) - 1
    while i >= 0 and not (steps[i]["yes_bid"] and steps[i]["yes_ask"]):
        i -= 1
    if i < 0:
        return None
    s = steps[i]
    m = (float(s["yes_bid"]) + float(s["yes_ask"])) / 2
    return m if side == "UP" else 1 - m


def inv_before(wfills, t):
    q = {"UP": 0.0, "DOWN": 0.0}
    for f in wfills:
        if float(f["t_fill_s"]) < t - 1e-9:
            q[f["side"]] += float(f["qty"])
    return q


def build(src):
    orders, fl_by_o, fl_by_w, st_by_w, placed_at, winner = load(src)
    wins = sorted(winner)
    rows = []
    for k, o in enumerate(sorted(orders, key=lambda o: (o["window"], float(o["t_insert_s"])))):
        w, side = o["window"], o["side"]
        s = placed_at.get(o["order_id"])
        if s is None or w not in winner or not (s["yes_bid"] and s["yes_ask"]):
            continue
        p = float(s["p_up"]) if s["p_up"] else None
        bid, ask, q = side_view(side, float(s["yes_bid"]), float(s["yes_ask"]), p)
        depth_bid = float(s["yes_bid_shares"] or 0) if side == "UP" else float(s["yes_ask_shares"] or 0)
        fl = fl_by_o.get(o["order_id"], [])
        fq = sum(float(f["qty"]) for f in fl)
        t_ins = float(o["t_insert_s"])
        tref = float(fl[0]["t_fill_s"]) if fl else t_ins
        inv = inv_before(fl_by_w.get(w, []), tref)
        role = "ACQUIRE" if inv[side] >= inv["UP" if side == "DOWN" else "DOWN"] - 1e-9 else "COMPLETE"
        px = (sum(float(f["qty"]) * float(f["own_price"]) for f in fl) / fq) if fq > 0 else float(o["limit_own"])
        win = 1.0 if winner[w] == side else 0.0
        mid = (bid + ask) / 2
        mk = {}
        if fl:
            for h in (10, 30, 60):
                m1 = mid_at(st_by_w[w], tref + h, side)
                m0 = mid_at(st_by_w[w], tref, side)
                mk[h] = (m1 - px) if m1 is not None else None
        rows.append(dict(window=w, wi=wins.index(w), seq=k, side=side, maker=o["post_only"] == "1",
                         liquidity=(fl[0]["liquidity"] if fl else None),
                         limit=float(o["limit_own"]), px=px, qty=float(o["qty"]), filled_qty=fq, filled=fq > 0,
                         t_in_window=float(s["t_s"]), age_s=(float(o["t_last_s"]) - t_ins),
                         time_to_fill_s=(tref - t_ins) if fl else None,
                         bid=bid, ask=ask, mid=mid, spread=ask - bid, depth_bid=depth_bid, q=q,
                         leader=mid >= 0.5, at_or_inside_bid=float(o["limit_own"]) >= bid - 1e-9,
                         role=role, win=win, fee=float(o["venue_fee"] or 0),
                         markout_from_px={str(h): v for h, v in mk.items()}))
    return rows, wins


# ---- calibrators -----------------------------------------------------------
def logit(x):
    x = min(max(x, 1e-4), 1 - 1e-4)
    return math.log(x / (1 - x))


def fit_platt(xs, ys, it=500, lr=0.1):
    a, b = 1.0, 0.0
    for _ in range(it):
        ga = gb = 0.0
        for x, y in zip(xs, ys):
            z = logit(x); p = 1 / (1 + math.exp(-(a * z + b)))
            ga += (p - y) * z; gb += (p - y)
        a -= lr * ga / len(xs); b -= lr * gb / len(xs)
    return lambda x: 1 / (1 + math.exp(-(a * logit(x) + b))), (a, b)


def fit_isotonic(xs, ys):
    pts = sorted(zip(xs, ys))
    blocks = []  # [sum_y, n, x_hi]
    for x, y in pts:
        blocks.append([y, 1, x])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            y2, n2, x2 = blocks.pop(); blocks[-1][0] += y2; blocks[-1][1] += n2; blocks[-1][2] = x2
    his = [b[2] for b in blocks]; vals = [b[0] / b[1] for b in blocks]
    def f(x):
        i = min(bisect_right(his, x - 1e-12), len(vals) - 1)
        return min(max(vals[i], 0.01), 0.99)
    return f


# ---- stats -----------------------------------------------------------------
def boot(rs, f, n=B, seed=11):
    if not rs:
        return None
    by = {}
    for r in rs:
        by.setdefault(r["window"], []).append(r)
    W = list(by)
    rng = random.Random(seed)
    mean = lambda s: sum(f(r) for r in s) / len(s)
    bs = []
    for _ in range(n):
        s = [r for w in (rng.choice(W) for _ in W) for r in by[w]]
        bs.append(mean(s))
    bs.sort()
    return [round(mean(rs), 4), round(bs[int(.025 * n)], 4), round(bs[int(.975 * n)], 4), len(rs), len(W)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rows")
    a = ap.parse_args()
    rows, wins = build(a.src)
    if a.rows:
        with open(a.rows, "w") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
    Q = [r for r in rows if r["q"] is not None]
    tr = [r for r in Q if r["wi"] < TRAIN_W]
    te = [r for r in Q if r["wi"] >= TRAIN_W]
    platt, ab = fit_platt([r["q"] for r in tr], [r["win"] for r in tr])
    iso = fit_isotonic([r["q"] for r in tr], [r["win"] for r in tr])
    trf = [r for r in tr if r["filled"]]
    shift = sum(r["win"] - r["mid"] for r in trf) / len(trf)
    preds = {"mid": lambda r: r["mid"], "q_model": lambda r: r["q"], "q_platt": lambda r: platt(r["q"]),
             "q_isotonic": lambda r: iso(r["q"]), "mid_plus_train_fill_shift": lambda r: min(max(r["mid"] + shift, 0.01), 0.99)}
    res = {"label": "LIVE venue-confirmed orders (Friday btc5m-campaign-20261204-1505z), VENUE_SETTLEMENT outcomes; "
                    "per-row values are settlement arithmetic per contract, not P&L; window-clustered bootstrap 95% CI",
           "fmt": "[point, lo, hi, n_rows, n_windows]",
           "n_orders": len(rows), "n_filled": sum(r["filled"] for r in rows), "n_with_q": len(Q),
           "windows": len(wins), "train_windows": TRAIN_W, "test_windows": len(wins) - TRAIN_W,
           "platt_a_b": [round(x, 3) for x in ab], "train_fill_shift_win_minus_mid": round(shift, 4)}
    # 1. selection: filled vs unfilled, all windows
    def block(rs):
        return {"value_win_minus_px": boot(rs, lambda r: r["win"] - r["px"]),
                "win_minus_mid": boot(rs, lambda r: r["win"] - r["mid"]),
                "win_minus_q": boot([r for r in rs if r["q"] is not None], lambda r: r["win"] - r["q"]),
                "q_minus_mid": boot([r for r in rs if r["q"] is not None], lambda r: r["q"] - r["mid"]),
                "px_minus_bid": boot(rs, lambda r: r["px"] - r["bid"])}
    M = [r for r in rows if r["maker"]]
    res["all_orders_maker"] = {"filled": block([r for r in M if r["filled"]]),
                               "unfilled": block([r for r in M if not r["filled"]])}
    res["by_role_filled_maker"] = {k: block([r for r in M if r["filled"] and r["role"] == k]) for k in ("ACQUIRE", "COMPLETE")}
    res["by_role_unfilled_maker"] = {k: block([r for r in M if not r["filled"] and r["role"] == k]) for k in ("ACQUIRE", "COMPLETE")}
    res["taker_filled"] = block([r for r in rows if not r["maker"] and r["filled"]])
    # markouts
    res["markout_mid_minus_px_filled_maker"] = {
        role: {h: boot([r for r in M if r["filled"] and r["role"] == role and r["markout_from_px"].get(h) is not None],
                       lambda r, h=h: r["markout_from_px"][h]) for h in ("10", "30", "60")} for role in ("ACQUIRE", "COMPLETE")}
    mk30 = [r["markout_from_px"]["30"] for r in M if r["filled"] and r["markout_from_px"].get("30") is not None]
    mu = sum(mk30) / len(mk30)
    res["markout30_sd"] = round(math.sqrt(sum((x - mu) ** 2 for x in mk30) / (len(mk30) - 1)), 4)
    # 2. holdout predictor comparison (test windows), Brier and bias
    def pblock(rs):
        out = {}
        for k, f in preds.items():
            out[k] = {"brier": boot(rs, lambda r, f=f: (r["win"] - f(r)) ** 2),
                      "bias_win_minus_pred": boot(rs, lambda r, f=f: r["win"] - f(r)),
                      "value_pred_minus_px": boot(rs, lambda r, f=f: f(r) - r["px"])}
        return out
    teM = [r for r in te if r["maker"]]
    res["holdout"] = {"all_maker": pblock(teM), "filled_maker": pblock([r for r in teM if r["filled"]]),
                      "unfilled_maker": pblock([r for r in teM if not r["filled"]]),
                      "filled_acquire": pblock([r for r in teM if r["filled"] and r["role"] == "ACQUIRE"])}
    # reliability by bucket (all windows, maker, rows with q): mean q, mean mid, win rate
    def rel(rs, key, edges):
        out = {}
        for lo, hi in edges:
            s = [r for r in rs if lo <= key(r) < hi]
            if len(s) >= 8:
                out[f"{lo}..{hi}"] = {"n": len(s), "windows": len({r['window'] for r in s}),
                                      "mean_q": round(sum(r["q"] for r in s) / len(s), 3),
                                      "mean_mid": round(sum(r["mid"] for r in s) / len(s), 3),
                                      "win_rate": boot(s, lambda r: r["win"]),
                                      "win_minus_q": boot(s, lambda r: r["win"] - r["q"])}
        return out
    QM = [r for r in Q if r["maker"]]
    E = [(0, .2), (.2, .35), (.35, .5), (.5, .65), (.65, .8), (.8, 1.01)]
    res["reliability"] = {
        "by_q_filled": rel([r for r in QM if r["filled"]], lambda r: r["q"], E),
        "by_q_unfilled": rel([r for r in QM if not r["filled"]], lambda r: r["q"], E),
        "by_side_filled": {s: boot([r for r in QM if r["filled"] and r["side"] == s], lambda r: r["win"] - r["q"]) for s in ("UP", "DOWN")},
        "by_time_filled": rel([r for r in QM if r["filled"]], lambda r: r["t_in_window"], [(0, 60), (60, 150), (150, 301)]),
        "by_leader_filled": {k: boot([r for r in QM if r["filled"] and r["leader"] == v], lambda r: r["win"] - r["q"]) for k, v in (("leader", True), ("underdog", False))},
        "by_leader_filled_value": {k: boot([r for r in QM if r["filled"] and r["leader"] == v], lambda r: r["win"] - r["px"]) for k, v in (("leader", True), ("underdog", False))},
    }
    # fill selection: P(fill) by features
    res["fill_rate"] = {
        "all_maker": boot(M, lambda r: r["filled"]),
        "at_or_inside_bid": boot([r for r in M if r["at_or_inside_bid"]], lambda r: r["filled"]),
        "below_bid": boot([r for r in M if not r["at_or_inside_bid"]], lambda r: r["filled"]),
        "acquire": boot([r for r in M if r["role"] == "ACQUIRE"], lambda r: r["filled"]),
        "complete": boot([r for r in M if r["role"] == "COMPLETE"], lambda r: r["filled"])}
    res["acquire_fills_per_window"] = round(sum(1 for r in M if r["filled"] and r["role"] == "ACQUIRE") / len(wins), 2)
    print(json.dumps(res, indent=1))
    json.dump(res, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
