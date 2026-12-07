#!/usr/bin/env python3
"""HYPOTHETICAL counterfactuals on the Friday reference ledger (offline).

NOTHING HERE IS REALIZED. Inputs are only friday_reference/data/*.csv.

METHOD (a subset replay of Friday's own venue-confirmed fills):
  * FLOOR-PROTECT arm. Each Friday fill is kept, trimmed or dropped by the
    candidate's own `floor_protect` function, asked at the step the order
    was placed and at every logged decision step while it rested, against
    the counterfactual inventory at that moment (allowance 0, peak floor
    tracked). It never adds a fill. Orders the candidate would have placed
    INSTEAD (it would have quoted differently once inventory differed) are
    NOT modeled: this is a lower bound on activity, not a simulation.
  * STRANDED arm. At each logged step with unmatched inventory the
    candidate's own `stranded_completion_plan` is asked, with the logged
    bid/ask. A plan must hold on two consecutive steps (the first cancels
    our resting orders on that side) and is then MODELED as filled in full
    at the second step's offer. Displayed size was NOT logged: depth is
    ASSUMED sufficient (orders are <= 0.09 shares). A modeled fill replaces
    later Friday fills on the same side up to its quantity, so one deficit
    is not counted twice. Fees: the gate charges coef 0.11 unrounded; the
    P&L charges the same (Friday's venue records show 0.0000 on all 19
    taker fills, so this is conservative).
  * The book is known ONLY at the logged decision steps (about every 5 s,
    with gaps of up to 200 s in eight windows). Nothing is inferred between
    samples.
"""
from __future__ import annotations

import csv
import json
import os
import sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..", "..")))
sys.path.insert(0, HERE)

import replay                                        # noqa: E402
from src import l5_btc5m_controller as C             # noqa: E402
from src import l5_btc5m_execution as X              # noqa: E402

Z = D(0)
COEF = D("0.11")
NEVER_PAIRED = ("1545z", "1550z", "1620z", "1630z")


def floor_of(inv):
    return min(C._ww_outcomes(inv, []))


def add(inv, side, qty, cost):
    out = dict(inv)
    out[side] = (inv[side][0] + qty, inv[side][1] + cost)
    return out


def simulate(window, fills, orders, steps, winner, *, protect, stranded,
             p_protect, p_strand):
    """One window, one arm. Returns the counterfactual result."""
    by_id = {o["order_id"]: o for o in orders}
    #: steps the lane logged WITHOUT a book (blocked steps) are not samples
    steps = [s for s in steps if s["yes_bid"] and s["yes_ask"]]
    st = sorted(float(s["t_s"]) for s in steps)
    book = {float(s["t_s"]): (D(s["yes_bid"]), D(s["yes_ask"]))
            for s in steps}
    events = [(float(f["t_fill_s"]), 1, f) for f in fills] + \
        [(t, 0, None) for t in st]
    events.sort(key=lambda e: (e[0], e[1]))
    inv = {C.UP: (Z, Z), C.DOWN: (Z, Z)}
    hist = []                       # (t, inv after) for state lookups
    peak = None
    credit = {C.UP: Z, C.DOWN: Z}   # modeled qty that replaces later fills
    kept, dropped, trimmed, modeled = [], [], [], []
    armed_prev = False
    lots = {C.UP: [], C.DOWN: []}
    refused_dearest = 0

    def dearest(side, qty):
        """The executor's dearest-lot basis for `qty` (its own rule)."""
        taken, cost = Z, Z
        for lp, lq in sorted(lots[side], reverse=True):
            use = min(lq, qty - taken)
            if use <= 0:
                break
            taken += use
            cost += lp * use
        return cost / taken if taken >= qty and taken > 0 else None

    def inv_at(t):
        cur = {C.UP: (Z, Z), C.DOWN: (Z, Z)}
        for tt, iv in hist:
            if tt < t:
                cur = iv
        return cur

    def peak_at(t):
        pk = None
        for tt, iv in hist:
            if tt < t and (iv[C.UP][0] > 0 or iv[C.DOWN][0] > 0):
                f = floor_of(iv)
                pk = f if pk is None or f > pk else pk
        return pk

    for t, kind, f in events:
        if kind == 0:
            if not stranded:
                continue
            bid, ask = book[t]
            plan = C.stranded_completion_plan(
                inv=inv, rest=[], pend=[], bid=bid, ask=ask,
                book={"ask_shares": "1000", "bid_shares": "1000"},
                t=t, params=p_strand, tick=D("0.01"), min_qty=D("0.01"),
                room=D("0.55") - inv[C.UP][1] - inv[C.DOWN][1],
                side_cap=D("0.30"), wl_cap=D("0.20"))
            o = plan.get("order")
            if o is None:
                armed_prev = False
                continue
            if not armed_prev:
                armed_prev = True       # step 1: cancels our resting orders
                continue
            px = ask if o["side"] == C.UP else D(1) - bid
            q = o["qty"]
            #: THE EXECUTOR'S OWN GATES, on the dearest-lot basis: the
            #: existing one (all-in pair <= 0.99 at offer + 1 tick or the
            #: limit) and the stranded one (<= 0.96 at the limit)
            hv = C.DOWN if o["side"] == C.UP else C.UP
            db = dearest(hv, q)
            worst = max(px + D("0.01"), o["price"])
            if db is None or db + worst + COEF * worst * (D(1) - worst) \
                    > D("0.99") or db + o["price"] + C.taker_fee_usd(
                        COEF, o["price"], q) / q > D("0.96"):
                refused_dearest += 1
                armed_prev = False
                continue
            fee = COEF * q * px * (D(1) - px)
            lots[o["side"]].append((px, q))
            inv = add(inv, o["side"], q, px * q + fee)
            hist.append((t, inv))
            credit[o["side"]] += q
            modeled.append({"t_s": t, "side": o["side"], "qty": str(q),
                            "price": str(px), "limit": str(o["price"]),
                            "fee_usd": str(fee),
                            "pair_cost_all_in": plan["pair_cost_all_in"],
                            "floor_after": str(floor_of(inv)),
                            "label": "MODELED"})
            armed_prev = False
            continue
        side, q, px = f["side"], D(f["qty"]), D(f["own_price"])
        q0 = q
        if credit[side] > 0:
            use = min(credit[side], q)
            credit[side] -= use
            q -= use
        if q > 0 and protect:
            o = by_id[f["order_id"]]
            t_ins = float(o["t_insert_s"])
            checks = [t_ins] + [x for x in st if t_ins < x < t]
            for tc in checks:
                iv = inv_at(tc + 1e-9)
                order = C._place(side, D(o["limit_own"]), q, "STRADDLE_LEG",
                                 post_only=(o["post_only"] == "1"))
                #: OUR OTHER ORDERS OUTSTANDING AT THAT MOMENT (Friday's
                #: own, from orders.csv), counted as still fillable. A
                #: lighter-side order is judged against the lighter-side
                #: orders only -- the guard admits those first and would
                #: have cancelled a heavier-side one in its favour; a
                #: heavier-side order is judged against all of them.
                #: APPROXIMATE: Friday's others, not the counterfactual's.
                lt = None if iv[C.UP][0] == iv[C.DOWN][0] else (
                    C.UP if iv[C.UP][0] < iv[C.DOWN][0] else C.DOWN)
                others = []
                for o2 in orders:
                    if o2["order_id"] == o["order_id"] \
                            or o2["venue_state"] == "ORDER_STATE_REJECTED":
                        continue
                    try:
                        a2, b2 = float(o2["t_insert_s"]), float(o2["t_last_s"])
                    except ValueError:
                        continue
                    if not (a2 <= tc < b2):
                        continue
                    if side == lt and o2["side"] != lt:
                        continue
                    if o2["side"] != lt and a2 > t_ins:
                        continue
                    others.append(C._place(
                        o2["side"], D(o2["limit_own"]), D(o2["qty"]),
                        "STRADDLE_LEG", post_only=(o2["post_only"] == "1")))
                rep = C.floor_protect(iv, [], others, [order], p_protect,
                                      peak=peak_at(tc + 1e-9))
                if rep["_drop"]:
                    q = Z
                    break
                for _, qq in rep["_trim"]:
                    q = min(q, qq)
        if q <= 0:
            dropped.append(f["order_id"])
            continue
        if q < q0:
            trimmed.append(f["order_id"])
        inv = add(inv, side, q, q * px)
        lots[side].append((px, q))
        hist.append((t, inv))
        kept.append(f["order_id"])
    up, dn = C._ww_outcomes(inv, [])
    net = up if winner == "UP" else dn
    return {"window": window, "winner": winner, "net": net,
            "if_up": up, "if_down": dn, "floor": min(up, dn),
            "qty_up": inv[C.UP][0], "qty_down": inv[C.DOWN][0],
            "kept": len(kept), "dropped": len(dropped),
            "trimmed": len(trimmed), "modeled": modeled,
            "stranded_refused_on_dearest_basis": refused_dearest,
            "win_win_at_end": min(up, dn) >= 0
            and (inv[C.UP][0] > 0 or inv[C.DOWN][0] > 0)}


def opportunities(window, fills, steps):
    """(a) Never-paired opening legs: every logged step after the fill."""
    f = fills[0]
    side, q, px = f["side"], D(f["qty"]), D(f["own_price"])
    light = C.DOWN if side == C.UP else C.UP
    out = []
    for s in steps:
        t = float(s["t_s"])
        if t <= float(f["t_fill_s"]) or not s["yes_bid"] \
                or not s["yes_ask"]:
            continue
        bid, ask = D(s["yes_bid"]), D(s["yes_ask"])
        a = ask if light == C.UP else D(1) - bid
        fee = COEF * a * (D(1) - a)
        pair = px + a
        allin = pair + fee
        band = ("<=0.90" if allin <= D("0.90") else
                "(0.90,0.96]" if allin <= D("0.96") else
                "(0.96,1.00)" if allin < D(1) else ">=1.00")
        out.append({"t_s": t, "offer": str(a), "pair_cost": str(pair),
                    "fee_per_share": str(fee.quantize(D("0.0001"))),
                    "pair_cost_all_in": str(allin.quantize(D("0.0001"))),
                    "band": band, "depth": "NOT_LOGGED"})
    return out


def main():
    fills, orders, steps = replay.rows("fills.csv"), replay.rows(
        "orders.csv"), replay.rows("steps.csv")
    settle = {r["window"]: r for r in replay.rows("settlement.csv")}
    base = replay.friday_params(C, X)
    p_protect = type(base)(**dict(vars(base), straddle_floor_protect=True))
    p_strand = type(base)(**dict(
        vars(base), straddle_stranded_completion=True,
        straddle_stranded_max_usd=D("0.10")))
    arms = {"FRIDAY_AS_IS": (False, False), "FLOOR_PROTECT": (True, False),
            "STRANDED_COMPLETION": (False, True), "BOTH": (True, True)}
    wins = sorted(settle)
    res = {a: {} for a in arms}
    for w in wins:
        fw = sorted([f for f in fills if f["window"] == w],
                    key=lambda f: float(f["t_fill_s"]))
        ow = [o for o in orders if o["window"] == w]
        sw = [s for s in steps if s["window"] == w]
        for a, (pr, sc) in arms.items():
            res[a][w] = simulate(w, fw, ow, sw, settle[w]["winner"],
                                 protect=pr, stranded=sc,
                                 p_protect=p_protect, p_strand=p_strand)
    #: the as-is arm must reproduce the settled figures exactly
    for w in wins:
        assert abs(res["FRIDAY_AS_IS"][w]["net"]
                   - D(settle[w]["settled_net_usd"])) < D("0.00005"), w
    opp = {w: opportunities(
        w, sorted([f for f in fills if f["window"] == w],
                  key=lambda f: float(f["t_fill_s"])),
        [s for s in steps if s["window"] == w]) for w in NEVER_PAIRED}
    out = {"label": "HYPOTHETICAL counterfactual, not realized",
           "arms": {a: {w: {k: (str(v) if isinstance(v, D) else v)
                            for k, v in r.items()}
                        for w, r in res[a].items()} for a in arms},
           "totals": {a: str(sum((r["net"] for r in res[a].values()), Z))
                      for a in arms},
           "never_paired_opportunities": opp}
    with open(os.path.join(HERE, "data", "counterfactual.json"), "w") as fh:
        json.dump(out, fh, indent=1)
    L = []
    L.append("| window | winner | Friday as-is (settled) | floor-protect |"
             " stranded completion | both | fills kept/dropped/trimmed (FP) |"
             " modeled taker fills (SC) |")
    L.append("|---|---|---|---|---|---|---|---|")
    for w in wins:
        r = {a: res[a][w] for a in arms}
        L.append("| %s | %s | %+.4f | %+.4f | %+.4f | %+.4f | %d/%d/%d | %d |"
                 % (w, r["FRIDAY_AS_IS"]["winner"], r["FRIDAY_AS_IS"]["net"],
                    r["FLOOR_PROTECT"]["net"],
                    r["STRANDED_COMPLETION"]["net"], r["BOTH"]["net"],
                    r["FLOOR_PROTECT"]["kept"], r["FLOOR_PROTECT"]["dropped"],
                    r["FLOOR_PROTECT"]["trimmed"],
                    len(r["STRANDED_COMPLETION"]["modeled"])))
    L.append("| **total** | | %+.4f | %+.4f | %+.4f | %+.4f | | |" % tuple(
        sum((r["net"] for r in res[a].values()), Z) for a in arms))
    with open(os.path.join(HERE, "data", "counterfactual_table.md"),
              "w") as fh:
        fh.write("\n".join(L) + "\n")
    print("\n".join(L))
    for a in arms:
        n_ww = sum(1 for r in res[a].values() if r["win_win_at_end"])
        n_loss = sum(1 for r in res[a].values() if r["net"] < 0)
        print(a, "win-win at end", n_ww, "losing windows", n_loss,
              "sum of losses", sum((r["net"] for r in res[a].values()
                                    if r["net"] < 0), Z))
    for w in NEVER_PAIRED:
        bands = {}
        for o in opp[w]:
            bands[o["band"]] = bands.get(o["band"], 0) + 1
        best = min(opp[w], key=lambda o: D(o["pair_cost_all_in"]))
        print(w, "steps after fill", len(opp[w]), bands, "best all-in",
              best["pair_cost_all_in"], "at", best["t_s"])
    for w in wins:
        for m in res["STRANDED_COMPLETION"][w]["modeled"]:
            print("MODELED", w, m)


if __name__ == "__main__":
    main()
