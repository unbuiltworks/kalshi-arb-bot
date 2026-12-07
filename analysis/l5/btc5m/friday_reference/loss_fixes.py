#!/usr/bin/env python3
"""HYPOTHETICAL counterfactuals on the Friday reference ledger (LOSS_FIXES.md).

Inputs: data/fills.csv, data/orders.csv, data/steps.csv, data/settlement.csv.
No PMData, no modelled fills. A counterfactual may only
  * drop or shrink a fill that really happened (an order not sent, or sent
    smaller, cannot fill more than it did), or
  * add a taker buy at an ask that a recorded STEP shows, inside the displayed
    size at that STEP, or
  * (bounds only) assume an order that was really resting fills at its limit.
The settled winner is used only to score a counterfactual, never to trigger a
rule. The book exists only at STEP samples (~5 s apart); nothing is
interpolated between them.

Writes data/loss_fixes.json and data/never_paired_steps.csv; prints the tables.
"""
from __future__ import annotations

import csv
import json
import os
from collections import defaultdict
from decimal import ROUND_FLOOR, Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
Z, ONE, CENT = D(0), D(1), D("0.01")
FEE_COEF = D("0.11")          # the executor's taker fee-coefficient floor
OTHER = {"UP": "DOWN", "DOWN": "UP"}


def read(name):
    with open(os.path.join(DATA, name)) as fh:
        return list(csv.DictReader(fh))


def fee(p, coef):
    return coef * p * (ONE - p)


class Pos:
    def __init__(self):
        self.q = {"UP": Z, "DOWN": Z}
        self.c = Z

    def copy(self):
        n = Pos()
        n.q, n.c = dict(self.q), self.c
        return n

    def buy(self, side, qty, px, f=Z):
        self.q[side] += qty
        self.c += qty * px + qty * f
        return self

    def flat(self):
        return self.q["UP"] == 0 and self.q["DOWN"] == 0

    def floor(self):
        return min(self.q["UP"], self.q["DOWN"]) - self.c

    def net(self, winner):
        return self.q[winner] - self.c


def replay(fs):
    p = Pos()
    for f in fs:
        p.buy(f["side"], f["q"], f["p"])
    return p


def main():
    setl = {r["window"]: r for r in read("settlement.csv")}
    fills, orders, steps = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in read("fills.csv"):
        fills[r["window"]].append(dict(r, q=D(r["qty"]), p=D(r["own_price"]), t=float(r["t_fill_s"])))
    for r in read("orders.csv"):
        orders[r["window"]].append(dict(r, t_ins=float(r["t_insert_s"]), t_last=float(r["t_last_s"])))
    for r in read("steps.csv"):
        steps[r["window"]].append(dict(r, t=float(r["t_s"])))
    W = sorted(setl)
    for w in W:
        fills[w].sort(key=lambda f: (f["t"], f["order_id"]))
        steps[w].sort(key=lambda s: s["t"])
    actual = {w: replay(fills[w]).net(setl[w]["winner"]) for w in W}
    assert sum(actual.values()) == D("0.0312")
    for w in W:
        assert actual[w] == D(setl[w]["settled_net_usd"])

    def placing_step(w, oid):
        for s in steps[w]:
            if oid in s["placed_ids"].split(";"):
                return s
        return None

    def seen_step(w, oid):
        for s in steps[w]:
            if oid in s["fills_seen_ids"].split(";"):
                return s
        return None

    def opp_book(s, side):
        """Executable ask and displayed size for buying `side` at STEP s."""
        if not s["yes_bid"]:
            return None, None
        if side == "UP":
            return D(s["yes_ask"]), D(s["yes_ask_shares"] or "0")
        return ONE - D(s["yes_bid"]), D(s["yes_bid_shares"] or "0")

    def own_mid(s, side):
        if not s["yes_bid"]:
            return None
        m = (D(s["yes_bid"]) + D(s["yes_ask"])) / 2
        return m if side == "UP" else ONE - m

    out = {"actual": {w: str(actual[w]) for w in W}, "rules": {}}

    def record(name, cf, note=""):
        """cf: {window: Decimal or (lo, hi)}; windows absent are unchanged."""
        lo = hi = Z
        rows = {}
        for w in W:
            v = cf.get(w, actual[w])
            a, b = v if isinstance(v, tuple) else (v, v)
            a, b = min(a, b), max(a, b)
            lo += a
            hi += b
            if (a, b) != (actual[w], actual[w]):
                rows[w] = dict(actual=str(actual[w]), cf_low=str(a), cf_high=str(b))
        out["rules"][name] = dict(total_low=str(lo), total_high=str(hi), windows_affected=len(rows),
                                  delta_low=str(lo - D("0.0312")), delta_high=str(hi - D("0.0312")),
                                  losing_windows_low=sum(1 for w in W if (cf.get(w, actual[w])[0] if isinstance(cf.get(w, actual[w]), tuple) else cf.get(w, actual[w])) < 0),
                                  rows=rows, note=note)
        print("\n## %s\n%s\naffected %d | total %s .. %s (actual 0.0312)" % (name, note, len(rows), lo, hi))
        for w, r in rows.items():
            print("  %s actual %s -> %s .. %s" % (w, r["actual"], r["cf_low"], r["cf_high"]))

    # ------------------------------------------------------------------ rule 1
    cf_none, cf_all, cf_act, cf_rng, detail1 = {}, {}, {}, {}, {}
    for w in W:
        p, hit = Pos(), None
        for i, f in enumerate(fills[w]):
            p.buy(f["side"], f["q"], f["p"])
            if p.floor() > 0:
                hit = (i, f)
                break
        if hit is None:
            continue
        i, f = hit
        win = setl[w]["winner"]
        sd = seen_step(w, f["order_id"])
        t_det = sd["t"] if sd else 1e9
        exposed = []
        for o in orders[w]:
            if o["order_id"] == f["order_id"] or o["venue_state"] == "ORDER_STATE_REJECTED":
                continue
            ps = placing_step(w, o["order_id"])
            if o["t_last"] > f["t"] and ps is not None and ps["t"] < t_det:
                exposed.append(o)
        p_all, p_act = p.copy(), p.copy()
        fmap = {x["order_id"]: x for x in fills[w]}
        # every subset of the exposed orders: best / worst settled net and worst floor
        nets, floors = [], []
        n = len(exposed)
        for mask in range(1 << n):
            ps_ = p.copy()
            for k in range(n):
                if mask >> k & 1:
                    o = exposed[k]
                    px = fmap[o["order_id"]]["p"] if o["order_id"] in fmap else D(o["limit_own"])
                    ps_.buy(o["side"], D(o["qty"]), px)
            nets.append(ps_.net(win))
            floors.append(ps_.floor())
        for o in exposed:
            px = fmap[o["order_id"]]["p"] if o["order_id"] in fmap else D(o["limit_own"])
            p_all.buy(o["side"], D(o["qty"]), px)
            if o["order_id"] in fmap:
                p_act.buy(o["side"], D(o["qty"]), px)
        cf_none[w], cf_all[w], cf_act[w] = p.net(win), p_all.net(win), p_act.net(win)
        cf_rng[w] = (min(nets), max(nets))
        detail1[w] = dict(freeze_t_s=f["t"], detect_t_s=None if sd is None else sd["t"],
                          floor_at_freeze=str(p.floor()), exposed_orders=n,
                          exposed_that_actually_filled=sum(1 for o in exposed if o["order_id"] in fmap),
                          worst_floor_any_subset=str(min(floors)), net_none=str(cf_none[w]),
                          net_all=str(cf_all[w]), net_actual_exposed=str(cf_act[w]),
                          net_subset_low=str(min(nets)), net_subset_high=str(max(nets)),
                          actual=str(actual[w]), foregone_vs_none=str(actual[w] - cf_none[w]))
    record("1a FREEZE first floor>0, no outstanding order fills", cf_none)
    record("1b FREEZE, outstanding orders that really filled still fill", cf_act)
    record("1c FREEZE, every outstanding order fills at its limit", cf_all)
    record("1d FREEZE, worst..best over every subset of outstanding orders", cf_rng)
    out["rule1_detail"] = detail1

    # ------------------------------------------------------------------ rule 3
    def guarded(fs, completion_only_after=None):
        """Replay accepting each real fill only up to the size that keeps
        floor >= 0, or that raises a negative floor. Opening from flat is
        unchanged. Returns the simulated position and what was cut."""
        p, cut = Pos(), []
        for f in fs:
            if p.flat() and completion_only_after is None:
                p.buy(f["side"], f["q"], f["p"])
                continue
            old = p.floor() if not p.flat() else Z
            best, x = Z, f["q"]
            while x > 0:
                t = p.copy().buy(f["side"], x, f["p"])
                ok = (t.floor() >= 0 or t.floor() > old)
                if completion_only_after is not None and f["t"] >= completion_only_after:
                    ok = (not p.flat()) and t.floor() > old
                elif completion_only_after is not None:
                    ok = True
                if ok:
                    best = x
                    break
                x -= CENT
            if best > 0:
                p.buy(f["side"], best, f["p"])
            if best < f["q"]:
                cut.append((f["t"], f["side"], str(f["q"]), str(best)))
        return p, cut

    cf3, det3 = {}, {}
    for w in W:
        p, cut = guarded(fills[w])
        v = p.net(setl[w]["winner"])
        if v != actual[w]:
            cf3[w] = v
        det3[w] = dict(net=str(v), actual=str(actual[w]), fills_cut=len(cut), floor_end=str(p.floor()),
                       qty_up=str(p.q["UP"]), qty_down=str(p.q["DOWN"]))
    record("3 STRICT FLOOR GUARD after the opening (no fill may take floor below 0)", cf3)
    out["rule3_detail"] = det3

    # ------------------------------------------------------------------ rule 2
    # 2a: the never-paired openings, step by step (all single-fill windows)
    np_rows, np_sum = [], {}
    for w in W:
        if len(fills[w]) != 1:
            continue
        f = fills[w][0]
        side, o = f["side"], OTHER[f["side"]]
        pmax0 = ONE - f["p"]
        pmaxf = None
        x = D("0.99")
        while x > 0:
            if f["p"] + x + fee(x, FEE_COEF) <= ONE:
                pmaxf = x
                break
            x -= CENT
        best = None
        first = None
        for s in steps[w]:
            if s["t"] <= f["t"]:
                continue
            ask, sh = opp_book(s, o)
            if ask is None:
                continue
            lock0 = f["q"] * (ONE - f["p"] - ask)
            lockf = f["q"] * (ONE - f["p"] - ask - fee(ask, FEE_COEF))
            row = dict(window=w, t_s=s["t"], held="%s %s@%s" % (side, f["q"], f["p"]), opp_side=o,
                       opp_ask=str(ask), opp_ask_shares=str(sh), pair_cost=str(f["p"] + ask),
                       max_ask_for_floor0_fee0=str(pmax0), max_ask_for_floor0_fee011=str(pmaxf),
                       offered_floor0=int(ask <= pmaxf and sh >= f["q"]),
                       locked_net_fee0=str(lock0.quantize(D("0.0001"))),
                       locked_net_fee011=str(lockf.quantize(D("0.0001"))),
                       depth_covers=int(sh >= f["q"]), step_why=s["why"])
            np_rows.append(row)
            if first is None:
                first = row
            if sh >= f["q"] and (best is None or D(row["locked_net_fee011"]) > D(best["locked_net_fee011"])):
                best = row
        ws = [r for r in np_rows if r["window"] == w]
        np_sum[w] = dict(held=first["held"], worst_case_if_held=str(-f["q"] * f["p"]),
                         actual=str(actual[w]), steps_with_book=len(ws),
                         max_ask_fee0=str(pmax0), max_ask_fee011=str(pmaxf),
                         steps_offering_floor0=sum(r["offered_floor0"] for r in ws),
                         first_step=dict(t_s=first["t_s"], ask=first["opp_ask"], shares=first["opp_ask_shares"],
                                         locked_fee0=first["locked_net_fee0"], locked_fee011=first["locked_net_fee011"]),
                         best_step=dict(t_s=best["t_s"], ask=best["opp_ask"], shares=best["opp_ask_shares"],
                                        locked_fee0=best["locked_net_fee0"], locked_fee011=best["locked_net_fee011"]),
                         min_shares=str(min(D(r["opp_ask_shares"]) for r in ws)),
                         fill_rest_s=round(f["t"] - float(f["t_insert_s"]), 3))
    with open(os.path.join(DATA, "never_paired_steps.csv"), "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(np_rows[0].keys()), lineterminator="\n")
        wr.writeheader()
        wr.writerows(np_rows)
    out["rule2a_never_paired"] = np_sum
    print("\n## 2a never-paired openings")
    for w, r in np_sum.items():
        print(" ", w, json.dumps(r))

    # 2b: taker completion of the opening at the first STEP that has seen the fill,
    #     if still single-sided there and pair cost <= cap. Applied to all 24.
    def remove_opp(fs, side, qty, after_t):
        """Drop `qty` of the earliest real `side` fills at or after after_t."""
        res, left = [], qty
        for f in fs:
            if f["side"] == side and f["t"] >= after_t and left > 0:
                take = min(left, f["q"])
                left -= take
                if f["q"] - take > 0:
                    res.append(dict(f, q=f["q"] - take))
            else:
                res.append(f)
        return res

    for cap in ("1.00", "1.05", "1.10", "1.15", "9.99"):
        cf, n_fire = {}, 0
        for w in W:
            f = fills[w][0]
            sd = seen_step(w, f["order_id"])
            if sd is None:
                continue
            o = OTHER[f["side"]]
            if any(x["side"] == o and x["t"] < sd["t"] - 0.5 for x in fills[w]):
                continue                      # already two-sided when the step ran
            ask, sh = opp_book(sd, o)
            if ask is None or sh < f["q"] or f["p"] + ask > D(cap):
                continue
            n_fire += 1
            rest = remove_opp(fills[w][1:], o, f["q"], sd["t"] - 0.5)
            vals = []
            for px, co in ((ask, Z), (min(ask + CENT, D("0.99")), FEE_COEF)):
                p = replay([f] + rest)
                p.buy(o, f["q"], px, fee(px, co))
                vals.append(p.net(setl[w]["winner"]))
            cf[w] = (min(vals), max(vals))
        record("2b TAKER-COMPLETE the opening at first step that sees it, pair cap %s" % cap, cf,
               "fires in %d windows; low = ask + 1 tick and fee coef 0.11, high = ask and fee 0; "
               "the real later fills that paired the opening are removed" % n_fire)

    # 2c: half-size opening (and the same quantity off the earliest opposite fills)
    cf = {}
    for w in W:
        f = fills[w][0]
        keep = (f["q"] / 2).quantize(CENT, rounding=ROUND_FLOOR)
        drop = f["q"] - keep
        rest = remove_opp(fills[w][1:], OTHER[f["side"]], drop, 0.0)
        fs = ([dict(f, q=keep)] if keep > 0 else []) + rest
        cf[w] = replay(fs).net(setl[w]["winner"])
    record("2c HALF-SIZE opening fill (same quantity removed from the earliest opposite fills)", cf)

    # 2d: could the opening quote have been withdrawn before it filled?
    wd, cf_w = {}, {}
    for w in W:
        f = fills[w][0]
        t_ins = float(f["t_insert_s"])
        ps = placing_step(w, f["order_id"])
        between = [s for s in steps[w] if ps is not None and s["t"] > ps["t"] and s["t"] < f["t"] and s["yes_bid"]]
        m0 = own_mid(ps, f["side"]) if ps is not None else None
        drop = max([m0 - own_mid(s, f["side"]) for s in between], default=None) if m0 is not None else None
        wd[w] = dict(side=f["side"], price=str(f["p"]), rest_s=round(f["t"] - t_ins, 3),
                     decision_steps_between_insert_and_fill=len(between),
                     max_adverse_mid_move_seen_before_fill=None if drop is None else str(drop),
                     actual=str(actual[w]))
    out["rule2d_withdraw"] = wd
    print("\n## 2d opening quote: rest time and decision points before the fill")
    for w, r in wd.items():
        print(" ", w, json.dumps(r))
    for thr in ("0.02", "0.05"):
        cf = {}
        for w in W:
            d = wd[w]["max_adverse_mid_move_seen_before_fill"]
            if d is not None and D(d) >= D(thr):
                # the opening is prevented; what the window then does is unknown
                cf[w] = (min(Z, actual[w]), max(Z, actual[w]))
        record("2d WITHDRAW opening quote if own-side mid fell >= %s at a step before the fill" % thr, cf,
               "prevented openings: the rest of the window is NOT COMPUTABLE; range shown is "
               "[window stays flat = 0, window unchanged]")

    # ------------------------------------------------------------------ rule 4
    cf = {}
    late = {}
    for w in W:
        first_ins = min(o["t_ins"] for o in orders[w])
        late[w] = first_ins
        if first_ins > 120:
            cf[w] = Z
    record("4a FRESH-BOOK GATE: no opening if the first order would be later than 120 s", cf)
    cf = {}
    for w in W:
        ts_ = [s["t"] for s in steps[w]]
        gap_end = [b for a, b in zip(ts_[:-1], ts_[1:]) if b - a > 20]
        if ts_ and ts_[0] > 120:
            gap_end.append(ts_[0])
        if not gap_end:
            continue
        p, cut = guarded(fills[w], completion_only_after=min(gap_end))
        v = p.net(setl[w]["winner"])
        if v != actual[w]:
            cf[w] = v
    record("4b AFTER A DECISION GAP > 20 s: completion only (no new rung, no late opening)", cf)

    # ------------------------------------------------------------------ combos
    cf = {}
    for w in W:
        if late[w] > 120:
            cf[w] = Z
            continue
        v = guarded(fills[w])[0].net(setl[w]["winner"])
        if v != actual[w]:
            cf[w] = v
    record("3 + 4a combined", cf)

    with open(os.path.join(DATA, "loss_fixes.json"), "w") as fh:
        json.dump(out, fh, indent=1)


if __name__ == "__main__":
    main()
