#!/usr/bin/env python3
"""Phase 3 item 4: is PMUS_L5_PAYOFF_KEEP=1 a whole-position lock guard in
the REAL engine? Concrete counterexamples evaluated with the unmodified
src/pmus_l5_payoff.py (imported read-only; nothing is changed).

2-vertex reduction (BUY-only orders, PMUS netting turns a SELL of s at p into
a BUY of the other side at 1 - p): over every fill state of the outstanding
orders,
    worst YES outcome = (pos_YES - C) - sum(q*p of fillable NO orders)
    worst NO  outcome = (pos_NO  - C) - sum(q*p of fillable YES orders)
so a locked floor w is safe iff, PER SIDE s,
    sum over EVERY fillable order on s (resting, cancel-pending, in-flight,
    partially filled remainder, new) of q*p  <=  O_other(s) - w.
Opposite-side orders never matter for that side's budget.
"""
import os
import sys
from decimal import Decimal as D

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, REPO)
from src import pmus_l5_payoff as PO  # noqa: E402

CFG1 = {"risk": D("0.25"), "open_risk": D(0), "keep": D(1),
        "hedge_max_cost": D("0.02"), "min_gain": D(0)}


def worst2(pos, cost, orders):
    """2-vertex worst outcome over every fill state of `orders`."""
    C = D(str(cost["YES"])) + D(str(cost["NO"]))
    y = D(str(pos["YES"])) - C - sum(q * p for s, p, q in orders if s == "NO")
    n = D(str(pos["NO"])) - C - sum(q * p for s, p, q in orders if s == "YES")
    return min(y, n)


def show(title, **kv):
    print("\n## " + title)
    for k, v in kv.items():
        print("  %-28s %s" % (k, v))


def main():
    # CE1: a resting bid admitted while UNLOCKED is never re-checked when a
    # later opposite-side fill locks the position (legacy / ladder bids; the
    # ACTIVE retain re-check covers only payoff_active bids).
    pos, cost = {"YES": D(10), "NO": D(8)}, {"YES": D("4.60"), "NO": D("3.60")}
    st0 = PO.state(pos, cost)
    rest = [("YES", D("0.45"), D(2))]
    pos1, cost1 = PO.after_buy(pos, cost, "NO", "0.40", 2)    # NO fill locks
    st1 = PO.state(pos1, cost1)
    pos2, cost2 = PO.after_buy(pos1, cost1, "YES", "0.45", 2)  # resting fills
    st2 = PO.state(pos2, cost2)
    again = PO.buy_plan(pos1, cost1, "YES", "0.45", 2, D("0.01"), CFG1, step=1)
    show("CE1 resting YES bid from before the lock, KEEP=1",
         before=(str(st0["pnl_yes"]), str(st0["pnl_no"]), "locked", st0["locked"]),
         after_NO_fill=(str(st1["pnl_yes"]), str(st1["pnl_no"]), "locked", st1["locked"]),
         after_resting_YES_fills=(str(st2["pnl_yes"]), str(st2["pnl_no"])),
         lock_lost=str(st1["worst"] - st2["worst"]),
         buy_plan_KEEP1_if_asked_now=(str(again["qty"]), again["why"]),
         two_vertex_check=str(worst2(pos1, cost1, rest)) + " < floor " +
         str(st1["worst"]))
    # CE2: two orders on the floor-lowering side, each judged ALONE (PO.retain
    # calls buy_plan without `ahead`); together they breach the lock.
    pos, cost = {"YES": D(12), "NO": D(10)}, {"YES": D("5.40"), "NO": D("3.60")}
    st = PO.state(pos, cost)
    a = PO.retain(pos, cost, "NO", "0.60", 2, None, lambda _p: D("0.01"), CFG1,
                  step=1)
    both = worst2(pos, cost, [("NO", D("0.60"), D(2)), ("NO", D("0.60"), D(2))])
    show("CE2 two resting NO bids 2 @ 0.60 (e.g. two ladder levels placed before"
         " the lock), locked YES +3 / NO +1; PO.retain judges each ALONE",
         floor=str(st["worst"]), retain_each_alone=(a["keep"], a["why"]),
         worst_if_both_fill=str(both),
         budget_NO_side=str(st["pnl_yes"] - st["worst"]), sum_qp_NO="2.40")
    # CE3: buy_plan's floor is keep x worst AFTER the `ahead` fills; when the
    # ahead orders already erode the lock, the new order is judged against
    # the eroded level, or against nothing once ahead unlocks the position.
    pos, cost = {"YES": D(10), "NO": D(10)}, {"YES": D("4.50"), "NO": D("4.50")}
    ahead = [("YES", D("0.45"), D(3))]
    r = PO.buy_plan(pos, cost, "YES", "0.40", 1, D("0.12"),
                    dict(CFG1, risk=D(0)), step=1, ahead=ahead)
    show("CE3 locked +1/+1; a resting YES 3 @ 0.45 counted as ahead; new YES"
         " 1 @ 0.40, KEEP=1, risk 0 (pure EV)",
         floor_now=str(PO.state(pos, cost)["worst"]),
         before_after_ahead=(str(r["before"]["pnl_yes"]), str(r["before"]["pnl_no"]),
                             "locked", r["before"]["locked"]),
         planned_qty=(str(r["qty"]), r["why"]),
         worst_all_fill=str(worst2(pos, cost, ahead + [("YES", D("0.40"), r["qty"])])))
    # partial fills: the outcome is linear in each order's filled fraction, so
    # the remainder rule (qty - filled) already covers every partial fill.
    print("\nPartial fills: linear in the filled fraction; the engine passes the"
          " remainder (qty - filled), so partials add nothing beyond the vertex"
          " sums above.")


if __name__ == "__main__":
    main()
