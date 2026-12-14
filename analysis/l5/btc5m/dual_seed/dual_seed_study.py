"""Dual taker seed vs maker seeds, offline (MODELED; offline only; never a live path; no network, no account data).

Owner request (issue #251, 2026-12-14 00:46/00:50/00:57Z). Compares opening-acquisition arms that all hand over to
ONE identical post-seed maker accumulation proxy (ACC, a stand-in for arm D's maker accumulation):

  D              maker two-sided seed, 0.50/side, `SEED_TICKS` below each touch at the first eligible row (t >= 8 s).
  DUAL_c         OFFLINE-ONLY: at the first eligible row, simultaneous price-capped marketable-limit buys on UP and
                 DOWN at the recorded asks if ask_up + ask_down + taker fees <= c (PMUS taker fee
                 0.0695*p*(1-p)/share, rebate not counted). Latency: decided on row i, executed against row i+1
                 (~2 s later). Each leg fills independently only if its row-i+1 ask is <= its limit (non-atomic:
                 one leg can fill alone). Depth: the tapes carry none; DUAL assumes the visible ask covers 0.5
                 shares (FLAGGED, optimistic). If not executable at the opening, falls back to D's maker seed.
  MF_TK_c        D seed; after the first seed fill, TAKE the complement at the ask (decided row i, executed row
                 i+1, price-capped) when first price + ask + taker fee <= c; else keep resting (no forced completion).
  STAGED         maker seed in 0.10/side increments at the same price as D; the next increment on a side is posted
                 only after the previous one fills and only if the unmatched-cost limit would still hold.

ACC (identical for every arm, after the seed phase is resolved or 60 s after the opening): one resting maker bid of
0.10 per side at touch - `ACC_TICKS`; a fill is accepted only if, afterwards, side cost <= $1.20, unmatched cost <=
$0.40 and worst-case settlement payoff >= -$0.50; a buy on the light side must have incremental pair cost (heavy avg
+ price) <= 1.00; a buy on the heavy side (EXTEND) is checked only against those limits. No forced completion.

Fill models: CENTRAL - a resting buy fills when a later row's opposite touch trades at/through it; PESSIMISTIC -
one tick through, and taker legs pay one extra tick. No oracle fills, no queue position.
Score: settled net per window ($), maker fee 0, rewards 0, rebates 0. Chronological split: Nov 17-18 = TRAIN,
Nov 19-20 = TEST (selection on TRAIN only). The 24-window held-out set is not used.

  python analysis/l5/btc5m/dual_seed/dual_seed_study.py ROWS.json LIVE_STEPS.json
"""
import collections
import json
import sys

THETA = 0.0695
SEED_Q = 0.5
STAGE_Q = 0.10
ACC_Q = 0.10
SEED_TICKS = 5
ACC_TICKS = 2
T_OPEN, T_END, T_ACC = 8.0, 270.0, 60.0
SIDE_CAP, UNM_CAP, WIN_LOSS = 1.20, 0.40, 0.50
CAPS = (0.98, 0.99, 1.00)
DIAG_CAPS = (1.02, 1.03, 1.05)   # outside the request; shows what the dual seed costs when it is forced


def tfee(p):
    return THETA * p * (1 - p)


def r2(x):
    return round(x + 1e-9, 2)


class Book:
    def __init__(s):
        s.q = {"U": 0.0, "D": 0.0}
        s.c = {"U": 0.0, "D": 0.0}
        s.fee = 0.0
        s.t_inv = None

    def payoff(s, side):  # settlement payoff if `side` wins
        return s.q[side] - s.c["U"] - s.c["D"] - s.fee

    def after(s, side, qty, px, fee=0.0):
        b = Book()
        b.q, b.c, b.fee = dict(s.q), dict(s.c), s.fee + fee * qty
        b.q[side] += qty
        b.c[side] += qty * px
        return b

    def unmatched_cost(s):
        h = "U" if s.q["U"] >= s.q["D"] else "D"
        if s.q[h] <= 0:
            return 0.0
        return (s.q[h] - s.q["D" if h == "U" else "U"]) * s.c[h] / s.q[h]

    def ok(s):
        return (s.c["U"] <= SIDE_CAP + 1e-9 and s.c["D"] <= SIDE_CAP + 1e-9 and s.unmatched_cost() <= UNM_CAP + 1e-9
                and min(s.payoff("U"), s.payoff("D")) >= -WIN_LOSS - 1e-9)

    def add(s, side, qty, px, fee=0.0):
        s.q[side] += qty
        s.c[side] += qty * px
        s.fee += fee * qty


def asks(q, slip):
    return q["ask"] + slip, (1 - q["bid"]) + slip


def bids(q):
    return q["bid"], 1 - q["ask"]


def run(qs, arm, cap, fm):
    th = 0.0 if fm == "CENTRAL" else 0.01
    slip = 0.0 if fm == "CENTRAL" else 0.01
    qs = [q for q in qs if q["t"] >= T_OPEN]
    if len(qs) < 20:
        return None
    y = qs[0]["y"]
    b = Book()
    info = {"exec": False, "partial": False, "seed_mode": "maker"}
    q0 = qs[0]
    au, ad = asks(q0, 0.0)
    info["asksum"] = au + ad
    info["asksum_fee"] = au + ad + tfee(au) + tfee(ad)
    start = 1
    rest = {}   # side -> (price, qty, kind)
    if arm == "DUAL":
        if info["asksum_fee"] <= cap + 1e-9:
            info["exec"] = True
            info["seed_mode"] = "taker"
            q1 = qs[1]
            a1u, a1d = asks(q1, slip)
            for side, lim, a1 in (("U", au, a1u), ("D", ad, a1d)):
                if a1 <= lim + 1e-9:
                    b.add(side, SEED_Q, a1, tfee(a1))
            if (b.q["U"] > 0) != (b.q["D"] > 0):
                info["partial"] = True
            if b.q["U"] >= SEED_Q and b.q["D"] >= SEED_Q:
                b.t_inv = q1["t"]
            start = 2
    if not info["exec"]:
        bu, bd = bids(q0)
        pu, pd = r2(bu - SEED_TICKS * 0.01), r2(bd - SEED_TICKS * 0.01)
        sq = STAGE_Q if arm == "STAGED" else SEED_Q
        if pu > 0:
            rest["U"] = [pu, sq, "seed"]
        if pd > 0:
            rest["D"] = [pd, sq, "seed"]
    seed_px = {s: rest[s][0] for s in rest}
    seed_done = info["exec"]
    for i in range(start, len(qs)):
        q = qs[i]
        if q["t"] > T_END:
            break
        bu, bd = bids(q)
        cau, cad = asks(q, 0.0)
        ca = {"U": cau, "D": cad}
        cb = {"U": bu, "D": bd}
        # 1) resting maker orders fill on trade-through of this row
        for side in list(rest):
            px, qty, kind = rest[side]
            if ca[side] <= px - th + 1e-9:
                nb = b.after(side, qty, px)
                if kind == "seed" or nb.ok():
                    b = nb
                del rest[side]
                if kind == "seed" and arm == "STAGED" and b.q[side] < SEED_Q - 1e-9:
                    nxt = b.after(side, STAGE_Q, px)
                    if nxt.unmatched_cost() <= UNM_CAP + 1e-9:
                        rest[side] = [px, STAGE_Q, "seed"]
        if b.t_inv is None and b.q["U"] >= SEED_Q - 1e-9 and b.q["D"] >= SEED_Q - 1e-9:
            b.t_inv = q["t"]
        # 2) MF_TK: after exactly one seed side filled, take the complement (latency: execute on next row)
        if arm == "MF_TK" and not seed_done and i + 1 < len(qs):
            one = [s for s in "UD" if b.q[s] > 0]
            if len(one) == 1:
                f = one[0]
                o = "D" if f == "U" else "U"
                lim = ca[o]
                pa = b.c[f] / b.q[f]
                if pa + lim + tfee(lim) <= cap + 1e-9:
                    a1 = asks(qs[i + 1], slip)[0 if o == "U" else 1]
                    if a1 <= lim + 1e-9:
                        need = b.q[f] - b.q[o]
                        b.add(o, need, a1, tfee(a1))
                        rest.pop(o, None)
                        seed_done = True
                        info["taker_completion"] = True
                        if b.t_inv is None and b.q["U"] >= SEED_Q - 1e-9 and b.q["D"] >= SEED_Q - 1e-9:
                            b.t_inv = qs[i + 1]["t"]
        # 3) ACC after the seed phase
        if not seed_done:
            seed_left = any(v[2] == "seed" for v in rest.values())
            if not seed_left or q["t"] - qs[0]["t"] >= T_ACC:
                seed_done = True
                for s in list(rest):
                    if rest[s][2] == "seed" and not (b.q["U"] > 0) ^ (b.q["D"] > 0):
                        del rest[s]
        if seed_done:
            for side in "UD":
                if side in rest and rest[side][2] == "seed":
                    continue   # D keeps the unfilled seed complement resting
                px = r2(cb[side] - ACC_TICKS * 0.01)
                if px <= 0:
                    rest.pop(side, None)
                    continue
                o = "D" if side == "U" else "U"
                nb = b.after(side, ACC_Q, px)
                light = b.q[side] < b.q[o] - 1e-9
                okp = nb.ok()
                if light:
                    okp = okp and (b.c[o] / b.q[o] + px) <= 1.00 + 1e-9
                if okp:
                    rest[side] = [px, ACC_Q, "acc"]
                else:
                    rest.pop(side, None)
    pay_u, pay_d = b.payoff("U"), b.payoff("D")
    net = pay_u if y == 1 else pay_d
    m = min(b.q["U"], b.q["D"])
    cost_m = 0.0
    if m > 0:
        cost_m = m * (b.c["U"] / b.q["U"] + b.c["D"] / b.q["D"])
    matched = m - cost_m
    resid = net + b.fee - matched
    return dict(net=net, matched=matched, resid=resid, fee=b.fee, t_inv=b.t_inv, qU=b.q["U"], qD=b.q["D"],
                y=y, **info)


def split_of(slug):
    return "TRAIN" if slug[18:28] <= "2026-11-18" else "TEST"


def summarize(rs):
    n = len(rs)
    ex = sum(1 for r in rs if r["exec"])
    part = sum(1 for r in rs if r["partial"])
    ti = [r["t_inv"] for r in rs if r["t_inv"] is not None]
    return dict(n=n, exec=ex / n if n else 0, partial=part, inv=len(ti) / n if n else 0,
                t_inv=sorted(ti)[len(ti) // 2] if ti else None, resid=sum(r["resid"] for r in rs),
                matched=sum(r["matched"] for r in rs), fee=sum(r["fee"] for r in rs), net=sum(r["net"] for r in rs))


def tape_study(path):
    rows = json.load(open(path))
    W = collections.defaultdict(list)
    for r in rows:
        if 0 < r["bid"] < r["ask"] < 1:
            W[r["slug"]].append(r)
    names = sorted(W)
    arms = [("D", None)] + [("DUAL", c) for c in CAPS + DIAG_CAPS] + [("MF_TK", c) for c in CAPS] + [("STAGED", None)]
    out = {}
    for fm in ("CENTRAL", "PESSIMISTIC"):
        for a, c in arms:
            for w in names:
                r = run(sorted(W[w], key=lambda x: x["t"]), a, c, fm)
                if r:
                    out[(fm, a, c, w)] = r
    # opening executability over all windows (cap check only; depth not in tapes)
    first = [out[("CENTRAL", "D", None, w)] for w in names if ("CENTRAL", "D", None, w) in out]
    hist = collections.Counter(round(r["asksum"], 2) for r in first)
    print("MODELED (offline replay of public 2 s quotes; not realized). %d windows (%d with >= 20 rows after 8 s)."
          % (len(names), len(first)))
    print("Tapes carry NO depth: DUAL assumes 0.5 shares at the ask (optimistic). DOWN ask = 1 - UP bid.")
    print("\nOpening ask_up + ask_down distribution (first row t >= 8 s):", dict(sorted(hist.items())[:8]))
    for c in CAPS + DIAG_CAPS:
        k = sum(1 for r in first if r["asksum_fee"] <= c + 1e-9)
        print("  cap %.2f after fees: executable at opening %d/%d" % (c, k, len(first)))
    anyrow = 0
    for w in names:
        anyrow += any(q["ask"] + 1 - q["bid"] <= 1.00 + 1e-9 for q in W[w] if q["t"] >= T_OPEN)
    print("  windows with ANY row (t >= 8 s) where ask_up + ask_down <= 1.00 before fees: %d/%d" % (anyrow, len(names)))
    res = {}
    for fm in ("CENTRAL", "PESSIMISTIC"):
        print("\n### %s fill model" % fm)
        print("| arm | cap | split | n | dual exec rate | partial legs | 0.5/side inventory rate | median t_inv s |"
              " matched $ | residual $ | fees $ | net $ | net vs D $ |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for sp in ("TRAIN", "TEST"):
            ws = [w for w in names if split_of(w) == sp]
            base = summarize([out[(fm, "D", None, w)] for w in ws if (fm, "D", None, w) in out])
            for a, c in arms:
                s = summarize([out[(fm, a, c, w)] for w in ws if (fm, a, c, w) in out])
                res[(fm, a, c, sp)] = s
                print("| %s | %s | %s | %d | %.3f | %d | %.3f | %s | %+.3f | %+.3f | %.3f | %+.3f | %+.3f |" % (
                    a, "-" if c is None else ("%.2f%s" % (c, "*" if c in DIAG_CAPS else "")), sp, s["n"], s["exec"],
                    s["partial"], s["inv"], "-" if s["t_inv"] is None else "%.0f" % s["t_inv"], s["matched"],
                    s["resid"], s["fee"], s["net"], s["net"] - base["net"]))
    # selection on TRAIN (CENTRAL), evaluated on TEST
    cand = [(a, c) for a, c in arms if c not in DIAG_CAPS]
    best = max(cand, key=lambda ac: res[("CENTRAL", ac[0], ac[1], "TRAIN")]["net"])
    print("\nSelected on TRAIN/CENTRAL (requested caps only): %s cap=%s -> TEST net CENTRAL %+.3f, PESSIMISTIC %+.3f"
          " (D on TEST: %+.3f / %+.3f)" % (best[0], best[1], res[("CENTRAL",) + best + ("TEST",)]["net"],
                                           res[("PESSIMISTIC",) + best + ("TEST",)]["net"],
                                           res[("CENTRAL", "D", None, "TEST")]["net"],
                                           res[("PESSIMISTIC", "D", None, "TEST")]["net"]))
    print("(* = diagnostic cap outside the request, shown to price the forced dual seed.)")


def live_study(path):
    S = json.load(open(path))
    W = collections.defaultdict(list)
    for x in S:
        W[x["market"]].append(x)
    print("\n## Live arm D windows, 2026-12-13 19:35-20:35Z and 23:35-00:35Z (MODELED counterfactual; actual from logged"
          " fills, settlement inferred from the last logged book)")
    print("| window | t s | UP bid/ask | ask_up+ask_dn | +fees | depth UPask/DNask | exec @0.98/0.99/1.00 | outcome |"
          " actual D net $ (fills) | forced dual 0.5/side seed net $ |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    tot_a = tot_d = 0.0
    for m in sorted(W):
        xs = sorted(W[m], key=lambda x: x["step_seq"])
        q = [x for x in xs if x.get("ask") and x["t_in_window_s"] <= 30]
        if not q:
            print("| %s | - | no usable book in the first 30 s (partial window in logs) | | | | | | | |" % m[-10:])
            continue
        f = q[0]
        bu, au = float(f["bid"]), float(f["ask"])
        ad = 1 - bu
        dp = f["depth_for_pricing"] or {}
        dua, dda = dp.get("ask_shares"), dp.get("bid_shares")
        s = au + ad
        sf = s + tfee(au) + tfee(ad)
        depth_ok = dua is not None and dda is not None and float(dua) >= SEED_Q and float(dda) >= SEED_Q
        ex = "/".join("Y" if (sf <= c + 1e-9 and depth_ok) else "N" for c in CAPS)
        last = [x for x in xs if x.get("ask")][-1]
        lm = (float(last["bid"]) + float(last["ask"])) / 2
        if lm >= 0.85:
            y, lab = 1, "UP"
        elif lm <= 0.15:
            y, lab = 0, "DOWN"
        else:
            y, lab = None, "UNRESOLVED(p=%.2f)" % lm
        seen = set()
        net = 0.0
        for x in xs:
            for fl in x["fills"] or []:
                key = tuple(fl) + (x["step_seq"],)
                if key in seen:
                    continue
                seen.add(key)
                side, qty, px = fl[0], float(fl[1]), float(fl[2])
                win = (y if side == "UP" else 1 - y) if y is not None else lm if side == "UP" else 1 - lm
                net += qty * (win - px)
        dual = SEED_Q * (1 - au - ad - tfee(au) - tfee(ad))
        tot_a += net
        tot_d += dual
        print("| %s | %.1f | %s/%s | %.2f | %.4f | %s/%s | %s | %s | %+.4f | %+.4f |" % (
            m[-10:], f["t_in_window_s"], f["bid"], f["ask"], s, sf, dua, dda, ex, lab, net, dual))
    print("Totals: actual D (fills, settlement-inferred; unresolved windows at last mid) %+.4f; forced dual seed only "
          "(no cap; never allowed by caps <= 1.00) %+.4f" % (tot_a, tot_d))


if __name__ == "__main__":
    tape_study(sys.argv[1])
    if len(sys.argv) > 2:
        live_study(sys.argv[2])
