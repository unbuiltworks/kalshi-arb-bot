#!/usr/bin/env python3
"""Read-only ESCAPE-HATCH study for deteriorating BTC5m positions.

At every decision step after the first fill (t < 270 s, the live entry
window), from the inventory our own fills had built by then and the
recorded decision book, five alternatives are priced:

  A HOLD       do nothing
  B FAVOURITE  buy the side whose mid is > 0.50
  C AVG_DOWN   buy the first-fill side, only while its price < its avg cost
  D IMPROVE    buy whichever side most raises the whole-position worst
               case, ignoring the historical pair cost (no 0.96 - avg cap)
  E REDUCE     sell the unmatched (heavy) side at its bid

Executable = TAKER at the recorded top of book, inside 0.75 x displayed
depth, one order <= $0.10 (the live taker cap), fee 0.11*p*(1-p) (the
live fee floor), and the live window caps after the action: side $0.30,
aggregate $0.55, worst-case loss $0.20. A sell needs no capital and is
bounded by the unmatched quantity held.

Two SIZINGS per alternative:
  FIXED    the live clip, floor($0.05 / price)
  DYNAMIC  the quantity that maximises the post-trade worst case (0 if no
           quantity improves it), i.e. recovery sized to the position

Per alternative/sizing it records qty, price, fee, notional, depth, total
inventory cost, both settlement payoffs, EV at the step's mid (the
real-time value), worst case, the remaining capital under each cap, and
the hindsight settled value.

Then, separating REAL-TIME from HINDSIGHT:
  * every-decision-point averages, by group (winners / losers / runaway /
    favourite-reversal);
  * real-time TRIGGERS (first step whose mark <= -x, or single-leg with own
    markout <= -x) at which the alternative is taken once, either as an
    ADD-ON (the controller otherwise unchanged) or followed by a FREEZE;
  * per-window hindsight best (upper bound, not a policy);
  * calibration of the mid at triggers (is the deteriorating side really
    worth its mid?), fitted on one campaign and checked on the other;
  * B vs E equivalence: a sell of q at b and a buy of q of the other side
    at 1-b have identical payoffs and fee on a binary market.

LABELS: counterfactual on recorded books and fills; nothing is realized.

Usage: l5_btc5m_escape_hatch.py LOGS... --date 2026-12-04
          --windows 1505-1700 --windows 1800-1955
          --settled base1505.json --settled full1800.json [--json out]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import statistics
import sys
from decimal import Decimal as D
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l5_btc5m_opportunity_audit as A  # noqa: E402
import l5_btc5m_sizing_audit as S  # noqa: E402
import l5_btc5m_winners_losers as W  # noqa: E402

ZERO, ONE = D(0), D(1)
COEF = D("0.11")
TAKER_CAP = D("0.10")
CLIP = D("0.05")
HAIRCUT = D("0.75")
Q = D("0.01")
T_STOP = 270.0
ALTS = ("A_HOLD", "B_FAVOURITE", "C_AVG_DOWN", "D_IMPROVE", "E_REDUCE")


def fee(p: D) -> D:
    return COEF * p * (ONE - p)


def inv_at(fills, t):
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    for f in fills:
        if f["t"] <= t:
            k = f["px"] + (fee(f["px"]) if f["taker"] else ZERO)
            inv[f["side"]][0] += f["qty"]
            inv[f["side"]][1] += f["qty"] * k
    return inv


def cp(inv):
    return {a: [b[0], b[1]] for a, b in inv.items()}


def payoffs(inv):
    """(payoff if UP, payoff if DOWN), cash-inclusive: a sale is booked as
    negative cost on its side."""
    c = inv["UP"][1] + inv["DOWN"][1]
    return inv["UP"][0] - c, inv["DOWN"][0] - c


def quotes(bk):
    """Executable taker prices and depth per side, from the UP book."""
    b, a = bk["bid"], bk["ask"]
    return {"buy": {"UP": (a, bk["ask_shares"]), "DOWN": (ONE - b,
                                                         bk["bid_shares"])},
            "sell": {"UP": (b, bk["bid_shares"]), "DOWN": (ONE - a,
                                                           bk["ask_shares"])}}


def room(inv):
    tot = inv["UP"][1] + inv["DOWN"][1]
    return {"side_UP": S.CAPS["side"] - inv["UP"][1],
            "side_DOWN": S.CAPS["side"] - inv["DOWN"][1],
            "aggregate": S.CAPS["aggregate"] - tot,
            "loss": S.CAPS["window_loss"] + min(payoffs(inv))}


def apply(inv, side, q, px, sell=False):
    i2 = cp(inv)
    k = px - fee(px) if sell else px + fee(px)
    if sell:
        i2[side][0] -= q
        i2[side][1] -= q * k
    else:
        i2[side][0] += q
        i2[side][1] += q * k
    return i2


def ok_caps(inv0, inv):
    """Live caps after the action (a sale only has to stay >= 0)."""
    for s in ("UP", "DOWN"):
        if inv[s][0] < 0:
            return False
        if inv[s][1] > S.CAPS["side"] and inv[s][1] > inv0[s][1]:
            return False
    tot = inv["UP"][1] + inv["DOWN"][1]
    if tot > S.CAPS["aggregate"] and tot > inv0["UP"][1] + inv0["DOWN"][1]:
        return False
    if min(payoffs(inv)) < -S.CAPS["window_loss"]:
        return False
    return True


def qmax(inv, side, px, depth, sell):
    if px is None or depth is None or not (ZERO < px < ONE):
        return ZERO
    lim = [A.floor_q(depth * HAIRCUT)]
    if sell:
        o = S._other(side)
        lim.append(max(inv[side][0] - inv[o][0], ZERO))
    else:
        lim.append(A.floor_q(TAKER_CAP / px))
    return A.floor_q(min(lim))


def best_q(inv, side, px, depth, sell, mode):
    """FIXED: clip; DYNAMIC: argmax worst-case (ties -> smaller)."""
    mx = qmax(inv, side, px, depth, sell)
    if mx <= 0:
        return ZERO
    if mode == "FIXED":
        q = min(A.floor_q(CLIP / px), mx)
        while q > 0 and not ok_caps(inv, apply(inv, side, q, px, sell)):
            q -= Q
        return q
    w0 = min(payoffs(inv))
    best, bq = w0, ZERO
    q = Q
    while q <= mx:
        i2 = apply(inv, side, q, px, sell)
        if ok_caps(inv, i2):
            w = min(payoffs(i2))
            if w > best + D("0.000001"):
                best, bq = w, q
        q += Q
    return bq


def evaluate(inv, bk, s0, mode):
    """{alt: record} for one decision state."""
    qt = quotes(bk)
    mu = (bk["bid"] + bk["ask"]) / 2
    out = {}
    pu0, pd0 = payoffs(inv)
    heavy = "UP" if inv["UP"][0] > inv["DOWN"][0] else (
        "DOWN" if inv["DOWN"][0] > inv["UP"][0] else None)
    fav = "UP" if mu > D("0.5") else ("DOWN" if mu < D("0.5") else None)
    cands = {"A_HOLD": None,
             "B_FAVOURITE": (fav, False) if fav else "NO_FAVOURITE",
             "C_AVG_DOWN": None, "D_IMPROVE": None,
             "E_REDUCE": (heavy, True) if heavy else "NOTHING_UNMATCHED"}
    if inv[s0][0] > 0 and qt["buy"][s0][0] < inv[s0][1] / inv[s0][0]:
        cands["C_AVG_DOWN"] = (s0, False)
    else:
        cands["C_AVG_DOWN"] = "NOT_BELOW_COST"
    # D: the side whose dynamic quantity raises worst-case the most
    bestd = None
    for s in ("UP", "DOWN"):
        px, dep = qt["buy"][s]
        q = best_q(inv, s, px, dep, False, "DYNAMIC")
        if q > 0:
            w = min(payoffs(apply(inv, s, q, px)))
            if bestd is None or w > bestd[0]:
                bestd = (w, s)
    cands["D_IMPROVE"] = (bestd[1], False) if bestd else "NO_IMPROVING_BUY"
    for alt, c in cands.items():
        rec = {"alt": alt}
        if alt == "A_HOLD":
            i2, q, px, s, sell = inv, ZERO, None, None, False
        elif isinstance(c, str):
            rec["na"] = c
            out[alt] = rec
            continue
        else:
            s, sell = c
            px, dep = qt["sell" if sell else "buy"][s]
            q = best_q(inv, s, px, dep, sell,
                       "DYNAMIC" if alt == "D_IMPROVE" else mode)
            if q <= 0:
                rec["na"] = "NO_EXECUTABLE_QTY"
                out[alt] = rec
                continue
            i2 = apply(inv, s, q, px, sell)
            rec.update(side=s, sell=sell, px=float(px), qty=float(q),
                       fee=float(q * fee(px)), notional=float(q * px),
                       depth=float(dep))
        pu, pd = payoffs(i2)
        rec.update(inv=i2, cost=float(i2["UP"][1] + i2["DOWN"][1]),
                   pay_up=float(pu), pay_down=float(pd),
                   ev_mid=float(mu * pu + (ONE - mu) * pd),
                   worst=float(min(pu, pd)),
                   room={k: float(v) for k, v in room(i2).items()})
        out[alt] = rec
    return out, float(mu), fav


def settled_of(inv, yes):
    pu, pd = payoffs(inv)
    return pu if yes == 1 else pd


def add_on(fills, t, rec_inv, inv_t, yes):
    """Action taken at t, everything the controller later did unchanged
    (first-order: later fills held fixed)."""
    final = inv_at(fills, 1e9)
    d = {s: [rec_inv[s][0] - inv_t[s][0], rec_inv[s][1] - inv_t[s][1]]
         for s in ("UP", "DOWN")}
    for s in d:
        final[s][0] += d[s][0]
        final[s][1] += d[s][1]
    return final


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--date", required=True)
    ap.add_argument("--windows", action="append", required=True)
    ap.add_argument("--settled", action="append", default=[])
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    over, metrics = {}, {}
    for pth in a.settled:
        for w in json.load(open(pth)).get("windows") or []:
            metrics[w["window"]] = w
            if w.get("settled_net_usd") is not None:
                over[w["window"]] = D(str(w["settled_net_usd"]))
    steps, reps, settle = A.load(a.logs)
    wins = []
    for sp in a.windows:
        lo, hi = sp.replace("z", "").split("-")
        for w in S.campaign(steps, reps, settle, a.date, (lo, hi), over):
            mk = next(m for m in steps if m.endswith(w["window"]) and
                      a.date in m)
            w["market"], w["campaign"] = mk, "%sz" % lo
            if w["yes"] is None or not w["fills"] or abs(
                    S.replay(w["fills"], w["yes"], {}, coupled=False)
                    ["settled"] - w["pnl"]) > D("0.0001"):
                continue
            wins.append(w)
    # -- equivalence check: sell q at b  ==  buy q of the other at 1-b ------
    eq_max = ZERO
    for w in wins:
        for b in steps[w["market"]]:
            bk = W.book(b)
            if None in bk.values():
                continue
            inv = inv_at(w["fills"], float(b.get("t_in_window_s") or 0))
            if inv["UP"][0] <= 0:
                continue
            q = min(inv["UP"][0], D("0.05"))
            x = payoffs(apply(inv, "UP", q, bk["bid"], sell=True))
            y = payoffs(apply(inv, "DOWN", q, ONE - bk["bid"]))
            eq_max = max(eq_max, abs(x[0] - y[0]), abs(x[1] - y[1]))
    print("E == buy-the-other-side equivalence: max payoff difference "
          "over all states %s (fee p(1-p) is symmetric)" % eq_max)
    # -- per-decision-point evaluation ---------------------------------------
    rows = []
    for w in wins:
        st = steps[w["market"]]
        f0 = w["fills"][0]
        s0 = f0["side"]
        final_set = w["pnl"]
        for b in st:
            t = float(b.get("t_in_window_s") or 0)
            if t < f0["t"] or t >= T_STOP:
                continue
            bk = W.book(b)
            if None in bk.values():
                continue
            inv = inv_at(w["fills"], t)
            if inv["UP"][0] + inv["DOWN"][0] == 0:
                continue
            for mode in ("FIXED", "DYNAMIC"):
                ev, mu, fav = evaluate(inv, bk, s0, mode)
                hold = ev["A_HOLD"]
                fav_won = None if fav is None else (
                    (w["yes"] == 1) == (fav == "UP"))
                mark0 = hold["ev_mid"]
                single = min(inv["UP"][0], inv["DOWN"][0]) == 0
                own_mo = float((mu if s0 == "UP" else 1 - mu) - float(f0["px"]))
                for alt, r in ev.items():
                    if "na" in r:
                        rows.append(dict(window=w["window"],
                                         campaign=w["campaign"], t=t,
                                         mode=mode, alt=alt, na=r["na"]))
                        continue
                    fz = float(settled_of(r["inv"], w["yes"]))
                    ad = float(settled_of(add_on(w["fills"], t, r["inv"],
                                                 inv, w["yes"]), w["yes"]))
                    rows.append(dict(
                        window=w["window"], campaign=w["campaign"], t=t,
                        mode=mode, alt=alt, mid_up=mu, fav=fav,
                        fav_won=fav_won, mark0=mark0, single=single,
                        own_mo=own_mo, s0=s0,
                        qty=r.get("qty", 0.0), px=r.get("px"),
                        side=r.get("side"), fee=r.get("fee", 0.0),
                        notional=r.get("notional", 0.0),
                        depth=r.get("depth"), cost=r["cost"],
                        pay_up=r["pay_up"], pay_down=r["pay_down"],
                        ev_mid=r["ev_mid"], worst=r["worst"],
                        d_ev=r["ev_mid"] - hold["ev_mid"],
                        d_worst=r["worst"] - hold["worst"],
                        room=r["room"], freeze_settled=fz,
                        hold_freeze_settled=float(settled_of(
                            hold["inv"], w["yes"])),
                        addon_settled=ad, actual=float(final_set),
                        winner=final_set > 0))
    runaway = {"1620z", "1550z", "1545z", "1915z", "1630z"}

    def grp(r, g):
        return {"all": True, "winners": r["winner"],
                "losers": not r["winner"],
                "runaway": r["window"] in runaway,
                "fav_reversal": r.get("fav_won") is False}[g]
    groups = ("all", "winners", "losers", "runaway", "fav_reversal")
    print("\nEVERY DECISION POINT (t >= first fill, < 270 s), taker "
          "executable. Mean per decision; Δ vs HOLD at that point.")
    print("  add-on: action, then the controller exactly as it was;  "
          "real-time ΔEV is at the step's mid (no hindsight)")
    every = {}
    for mode in ("FIXED", "DYNAMIC"):
        for alt in ALTS[1:]:
            line = []
            for g in groups:
                rs = [r for r in rows if r["mode"] == mode and r["alt"] ==
                      alt and "na" not in r and grp(r, g)]
                na = [r for r in rows if r["mode"] == mode and r["alt"] ==
                      alt and "na" in r]
                if not rs:
                    continue
                d_set = statistics.mean(r["addon_settled"] - r["actual"]
                                        for r in rs)
                every[(mode, alt, g)] = dict(
                    n=len(rs), d_settled=d_set,
                    d_ev=statistics.mean(r["d_ev"] for r in rs),
                    d_worst=statistics.mean(r["d_worst"] for r in rs),
                    qty=statistics.mean(r["qty"] for r in rs),
                    fee=statistics.mean(r["fee"] for r in rs),
                    na=len(na))
                line.append("%s n=%d Δset %+.4f ΔEV %+.4f Δw %+.4f" % (
                    g, len(rs), d_set, every[(mode, alt, g)]["d_ev"],
                    every[(mode, alt, g)]["d_worst"]))
            print("  %-7s %-12s %s" % (mode, alt, " | ".join(line)))
    # -- real-time triggers ---------------------------------------------------
    print("\nREAL-TIME TRIGGERS: first decision point meeting the trigger; "
          "the alternative is taken once. Σ over windows, Δ vs ACTUAL.")
    trig_defs = []
    for x in (0.005, 0.01, 0.02):
        trig_defs.append(("mark<=-%.3f" % x,
                          lambda r, x=x: r["mark0"] <= -x))
    for x in (0.03, 0.05, 0.08):
        trig_defs.append(("single&own_mo<=-%.2f" % x,
                          lambda r, x=x: r["single"] and r["own_mo"] <= -x))
    trig = {}
    for name, cond in trig_defs:
        for mode in ("FIXED", "DYNAMIC"):
            for alt in ALTS:
                for how in ("addon", "freeze"):
                    by = {}
                    for w in wins:
                        rs = sorted([r for r in rows if r["window"] ==
                                     w["window"] and r["campaign"] ==
                                     w["campaign"] and r["mode"] == mode
                                     and r["alt"] == "A_HOLD"
                                     and cond(r)], key=lambda r: r["t"])
                        if not rs:
                            continue
                        t0 = rs[0]["t"]
                        r = next((r for r in rows if r["window"] ==
                                  w["window"] and r["campaign"] ==
                                  w["campaign"] and r["mode"] == mode and
                                  r["alt"] == alt and r["t"] == t0), None)
                        if r is None or "na" in r:
                            r = rs[0]       # not executable -> hold
                        v = r["addon_settled"] if how == "addon" else \
                            r["freeze_settled"]
                        by[(w["campaign"], w["window"])] = (
                            v - r["actual"], r["d_ev"], r["d_worst"],
                            r["winner"], w["window"] in runaway,
                            r.get("fav_won") is False, r["actual"])
                    trig[(name, mode, alt, how)] = by
        # print the compact table for this trigger
        print(" trigger %s: fires in %d windows (%d winners, %d runaway)" % (
            name, len(trig[(name, "FIXED", "A_HOLD", "addon")]),
            sum(1 for v in trig[(name, "FIXED", "A_HOLD", "addon")].values()
                if v[3]),
            sum(1 for v in trig[(name, "FIXED", "A_HOLD", "addon")].values()
                if v[4])))
        for mode in ("FIXED", "DYNAMIC"):
            for alt in ALTS:
                for how in ("addon", "freeze"):
                    if alt == "A_HOLD" and (how == "addon" or
                                            mode == "DYNAMIC"):
                        continue
                    by = trig[(name, mode, alt, how)]

                    def sm(sel, i=0):
                        return sum(v[i] for v in by.values() if sel(v))
                    c15 = sum(v[0] for k, v in by.items() if k[0] == "1505z")
                    c18 = sum(v[0] for k, v in by.items() if k[0] == "1800z")
                    print("   %-7s %-12s %-6s Δset win %+.4f lose %+.4f "
                          "runaway %+.4f favrev %+.4f | 1505z %+.4f 1800z "
                          "%+.4f | ΔEV %+.4f Δw %+.4f" % (
                              mode, alt, how, sm(lambda v: v[3]),
                              sm(lambda v: not v[3]), sm(lambda v: v[4]),
                              sm(lambda v: v[5]), c15, c18,
                              sm(lambda v: True, 1), sm(lambda v: True, 2)))
    # -- hindsight upper bound ----------------------------------------------------
    print("\nHINDSIGHT (not a policy): best single action+freeze or add-on "
          "per window, any decision point")
    hs = {}
    for w in wins:
        rs = [r for r in rows if r["window"] == w["window"] and
              r["campaign"] == w["campaign"] and "na" not in r]
        if not rs:
            continue
        b = max(rs, key=lambda r: max(r["addon_settled"],
                                      r["freeze_settled"]))
        hs[(w["campaign"], w["window"])] = (
            max(b["addon_settled"], b["freeze_settled"]) - b["actual"],
            b["alt"], b["mode"], b["t"], b["winner"])
    for g, sel in (("winners", lambda v: v[4]),
                   ("losers", lambda v: not v[4])):
        vs = [v for v in hs.values() if sel(v)]
        print("  %s: Σ hindsight gain %+.4f; best alt %s" % (
            g, sum(v[0] for v in vs),
            dict(collections.Counter(v[1] for v in vs))))
    for k in sorted(hs):
        if k[1] in runaway:
            v = hs[k]
            print("  runaway %s %s: +%.4f via %s/%s at t=%.0f" % (
                k[0], k[1], v[0], v[1], v[2], v[3]))
    # -- calibration at deterioration -------------------------------------------
    print("\nCALIBRATION of the heavy (first-fill) side's mid at the first "
          "mark<=-0.01 point: does it win as often as its mid says?")
    cal = {}
    for c in sorted({w["campaign"] for w in wins}):
        xs = []
        for w in wins:
            if w["campaign"] != c:
                continue
            rs = sorted([r for r in rows if r["window"] == w["window"] and
                         r["campaign"] == c and r["alt"] == "A_HOLD" and
                         r["mode"] == "FIXED" and r["mark0"] <= -0.01],
                        key=lambda r: r["t"])
            if not rs:
                continue
            r = rs[0]
            m = r["mid_up"] if r["s0"] == "UP" else 1 - r["mid_up"]
            won = (w["yes"] == 1) == (r["s0"] == "UP")
            xs.append((m, 1.0 if won else 0.0))
        cal[c] = xs
        if xs:
            print("  %s n=%d first-fill side won %d, mid-implied %.2f" % (
                c, len(xs), int(sum(o for _, o in xs)),
                sum(m for m, _ in xs)))
    # -- budget commitment and room at deterioration ------------------------------
    print("\nBUDGET: cost committed by the first fill and by 30 s, and room "
          "left at the first mark<=-0.01 point")
    bud = []
    for w in wins:
        f0 = w["fills"][0]
        i30 = inv_at(w["fills"], f0["t"] + 30)
        rs = sorted([r for r in rows if r["window"] == w["window"] and
                     r["campaign"] == w["campaign"] and
                     r["alt"] == "A_HOLD" and r["mode"] == "FIXED" and
                     r["mark0"] <= -0.01], key=lambda r: r["t"])
        bud.append(dict(window=w["window"], campaign=w["campaign"],
                        first_cost=float(f0["qty"] * f0["px"]),
                        cost30=float(i30["UP"][1] + i30["DOWN"][1]),
                        runaway=w["window"] in runaway, winner=w["pnl"] > 0,
                        room_at_det=rs[0]["room"] if rs else None))
    for g, sel in (("runaway", lambda b: b["runaway"]),
                   ("winners", lambda b: b["winner"]),
                   ("other losers", lambda b: not b["winner"] and
                    not b["runaway"])):
        bs = [b for b in bud if sel(b)]
        rl = [b["room_at_det"]["loss"] for b in bs if b["room_at_det"]]
        ra = [b["room_at_det"]["aggregate"] for b in bs if b["room_at_det"]]
        print("  %-12s n=%2d first fill $%.4f (%.0f%% of $0.20 loss cap)  "
              "by 30 s $%.4f  | at deterioration: loss room %s, "
              "aggregate room %s" % (
                  g, len(bs), statistics.median(b["first_cost"] for b in bs),
                  100 * statistics.median(b["first_cost"] for b in bs) / 0.2,
                  statistics.median(b["cost30"] for b in bs),
                  "%.3f" % statistics.median(rl) if rl else "-",
                  "%.3f" % statistics.median(ra) if ra else "-"))
    if a.json:
        def clean(o):
            if isinstance(o, dict):
                return {str(k): clean(v) for k, v in o.items()
                        if k != "inv"}
            if isinstance(o, (list, tuple)):
                return [clean(v) for v in o]
            if isinstance(o, D):
                return float(o)
            return o
        json.dump(clean({"rows": rows, "every": {"|".join(k): v for k, v in
                                                  every.items()},
                         "trig": {"|".join(k): {"|".join(kk): vv for kk, vv
                                                in v.items()}
                                  for k, v in trig.items()},
                         "hindsight": {"|".join(k): v for k, v in
                                       hs.items()},
                         "budget": bud, "calibration": cal}),
                  open(a.json, "w"), default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
