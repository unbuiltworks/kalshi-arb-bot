"""PMUS_L5_PAYOFF_KEEP=1 WHOLE-POSITION LOCK FLOOR (Phase 4, 5 Dec 2026).

Once a position is locked (both settlement outcomes >= w > 0), NO fill
state of the market's fillable orders (resting, cancel-pending, in-flight,
partial remainders, ladder levels, the new order) may take it below w.
2-vertex reduction: per side s, sum(q * p over fillable orders on s) <=
O_other(s) - w; a side over budget cancels newest first. Engine: on only
with PMUS_L5_PAYOFF=1 and PMUS_L5_PAYOFF_KEEP=1.

CE1-CE3 are the counterexamples of reports/evidence/sports_winwin_20261205/
phase3/keep1_audit.txt driven through the real engine; they fail on the
unmodified engine. No network, no orders, no money."""
import itertools
import random
import time
from decimal import Decimal as D

import pytest

from src import pmus_l5_payoff as PO
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, _fill, bb  # noqa: F401
from tests.test_pmus_l5_payoff_engine import _on
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)


# ------------------------------------------------------------- utilities
def worst_all_fills(pos, cost, orders):
    """min settlement outcome over EVERY subset of full fills (partial
    fills are convex combinations of these vertices). orders: (side, px,
    qty[, action])."""
    best = None
    ods = list(orders)
    for k in range(len(ods) + 1):
        for sub in itertools.combinations(ods, k):
            p = {s: D(str(pos[s])) for s in ("YES", "NO")}
            c = {s: D(str(cost[s])) for s in ("YES", "NO")}
            for o in sub:
                s, px, q = o[0], D(str(o[1])), D(str(o[2]))
                if len(o) > 3 and o[3] == "SELL":
                    s, px = PO.other(s), 1 - px
                p, c = PO.after_buy(p, c, s, px, q)
            w = min(PO.outcomes(p, c).values())
            best = w if best is None else min(best, w)
    return best


def _seed(e, v, side, px, qty, at=None, filled="0"):
    """an order the engine placed earlier: on the venue and in the book."""
    v.n += 1
    oid = "o%d" % v.n
    v.orders[oid] = {"slug": SLUG, "side": side, "px": D(px), "qty": D(qty),
                     "filled": D(filled), "open": True}
    e.b.m(SLUG)["orders"][oid] = {
        "side": side, "px": px, "qty": qty, "filled": filled, "open": True,
        "stage": "rn1_open", "placed_at": time.time() if at is None else at}
    return oid


def _book_orders(e, v):
    """the book's open orders (remaining qty) plus reservations."""
    mk = e.b.m(SLUG)
    out = [(o["side"], D(str(o["px"])),
            D(str(o["qty"])) - D(str(o.get("filled") or 0)))
           for oid, o in mk["orders"].items()
           if o.get("open") and v.orders.get(oid, {}).get("open", True)]
    out += [(r["side"], D(str(r["px"])), D(str(r["qty"])))
            for r in e.reserved_orders(SLUG)]
    return out


def _keep1(monkeypatch, **env):
    _on(monkeypatch, PMUS_L5_PAYOFF_KEEP="1", **env)


# ----------------------------------------------------------- pure helper
def test_helper_unlocked_or_flat_never_constrains():
    for pos, cost in ((("0", "0"), ("0", "0")), (("10", "8"), ("4.6", "3.6"))):
        r = PO.whole_floor({"YES": pos[0], "NO": pos[1]},
                           {"YES": cost[0], "NO": cost[1]},
                           [{"id": "a", "side": "YES", "px": "0.5",
                             "qty": "50"}])
        assert r["floor"] is None and r["ok"] and not r["cancel"]


def test_helper_budget_newest_first_and_opposite_side_ignored():
    pos, cost = {"YES": "12", "NO": "10"}, {"YES": "5.40", "NO": "3.60"}
    ods = [{"id": "old", "side": "NO", "px": "0.60", "qty": "2", "at": 1},
           {"id": "new", "side": "NO", "px": "0.60", "qty": "2", "at": 2},
           {"id": "y", "side": "YES", "px": "0.10", "qty": "9", "at": 3}]
    r = PO.whole_floor(pos, cost, ods)
    assert r["floor"] == D("1.00") and r["budget"]["NO"] == D("2.00")
    assert "new" in r["cancel"] and "old" not in r["cancel"]
    assert not r["breach"]
    # the YES side's budget is O_NO - w = 0: the YES order is cancelled on
    # its own side's sum, and the NO side's cut is the same without it
    assert "y" in r["cancel"]
    r2 = PO.whole_floor(pos, cost, ods[:2])
    assert r2["cancel"] == ["new"]
    assert PO.whole_floor(pos, cost, [ods[2]])["cancel"] == ["y"]


def test_helper_sell_is_the_other_side_and_reservations_count():
    pos, cost = {"YES": "12", "NO": "10"}, {"YES": "5.40", "NO": "3.60"}
    # SELL YES 3 @ 0.30 == BUY NO 3 @ 0.70 = 2.10 > NO budget 2.00
    r = PO.whole_floor(pos, cost, [{"id": "s", "side": "YES", "px": "0.30",
                                    "qty": "3", "action": "SELL"}])
    assert r["cancel"] == ["s"]
    # an in-flight reservation (no id) cannot be cancelled: a breach
    r = PO.whole_floor(pos, cost, [{"id": None, "side": "NO", "px": "0.60",
                                    "qty": "4"}])
    assert r["breach"] == {"NO": D("0.40")} and not r["cancel"]
    # and it leaves no room for anything new on that side
    r = PO.whole_floor(pos, cost, [{"id": None, "side": "NO", "px": "0.60",
                                    "qty": "3"}],
                       new={"side": "NO", "px": "0.50", "qty": "1"})
    assert r["new_max_qty"] == D("0.40") and not r["new_ok"]


# ------------------------------------------ CE1-CE3 through the engine
def test_ce1_bid_from_before_the_lock_is_cancelled(bb, monkeypatch):
    """CE1: YES 10 / NO 8 (unlocked) with a legacy YES 2 @ 0.48 resting;
    the resting NO 2 @ 0.50 fills and LOCKS +0.80 / +0.80. The YES bid was
    judged only when it was admitted (unlocked); if it now fills, the NO
    outcome drops to -0.16. The engine must not leave it resting."""
    e, v, box = bb
    _keep1(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "10", "NO": "8"}
    mk["cost"] = {"YES": "4.60", "NO": "3.60"}
    _seed(e, v, "YES", "0.48", "2", at=time.time() - 60)
    _seed(e, v, "NO", "0.50", "2", at=time.time() - 30)
    _fill(v, "NO")                         # the lock forms on this fill
    e.step_market(SLUG)
    st = PO.state(mk["pos"], mk["cost"])
    assert st["locked"] and st["worst"] == D("0.80")
    assert worst_all_fills(mk["pos"], mk["cost"], _book_orders(e, v)) >= \
        st["worst"]


def test_ce2_two_levels_each_fine_alone_breach_together(bb, monkeypatch):
    """CE2: locked YES +3 / NO +1; two resting NO levels 2 @ 0.60 and
    2 @ 0.59 (levels path, never payoff-checked). Each alone leaves the
    floor; both filling takes the YES outcome to 3 - 2.38 = 0.62 < 1."""
    e, v, box = bb
    _keep1(monkeypatch)
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1))
    box["prob"] = dict(PROB, p=D("0.33"), lo=D("0.32"), hi=D("0.34"))
    v.bid, v.ask = D("0.39"), D("0.40")
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "12", "NO": "10"}
    mk["cost"] = {"YES": "5.40", "NO": "3.60"}
    _seed(e, v, "NO", "0.60", "2", at=time.time() - 60)
    _seed(e, v, "NO", "0.59", "2", at=time.time() - 30)
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert worst_all_fills(mk["pos"], mk["cost"], _book_orders(e, v)) >= \
        D("1.00")
    # the older level keeps its queue place: newest first is cancelled
    assert ("NO", "0.60", "2") in resting(v)


def test_ce3_new_bid_judged_against_the_current_lock(bb, monkeypatch):
    """CE3: locked +1 / +1 with a resting YES 3 @ 0.45. buy_plan's floor is
    keep x worst AFTER that order fills (-0.35: unlocked -> no floor), so a
    new YES 1 @ 0.40 is sized and sent. Against the CURRENT lock the YES
    side's budget is O_NO - 1 = 0: nothing more may rest on YES."""
    e, v, box = bb
    _keep1(monkeypatch, PMUS_L5_PAYOFF_RISK="0")
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "10", "NO": "10"}
    mk["cost"] = {"YES": "4.50", "NO": "4.50"}
    _seed(e, v, "YES", "0.45", "3", at=time.time() - 60)
    fair = dict(PROB, p=D("0.53"), lo=D("0.52"), hi=D("0.54"))
    q, _why = e._payoff_qty(SLUG, mk, fair, "YES", D("0.40"), D("1"), "new",
                            "0.01")
    n0 = len(v.orders)
    if q > 0:
        e.place(SLUG, "YES", D("0.40"), q, "rn1_extend")
    # the new bid is refused at admission (and by the place() backstop)
    assert q == 0 and len(v.orders) == n0
    e.place(SLUG, "YES", D("0.40"), D("1"), "rn1_extend")
    assert len(v.orders) == n0
    # the resting YES 3 @ 0.45 already breaches the current lock on its
    # own: the next pass cancels it, after which nothing on YES can rest
    box["prob"] = fair
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert worst_all_fills(mk["pos"], mk["cost"], _book_orders(e, v)) >= \
        D("1.00")


# ---------------------------------------------------- property (pure)
def _gen(rng):
    """a random LOCKED inventory and a random mix of fillable orders:
    resting (old), cancel-pending, ladder levels, partial remainders,
    reservations (no id), SELL exits."""
    while True:
        y, n = rng.randint(1, 30), rng.randint(1, 30)
        cy = D(rng.randint(5, 95)) / 100 * y
        cn = D(rng.randint(5, 95)) / 100 * n
        st = PO.state({"YES": y, "NO": n}, {"YES": cy, "NO": cn})
        if st["locked"] and st["worst"] > 0:
            break
    ods = []
    for i in range(rng.randint(1, 7)):
        kind = rng.choice(("resting", "pending", "ladder", "partial",
                           "reservation", "sell"))
        side = rng.choice(("YES", "NO"))
        px = D(rng.randint(2, 98)) / 100
        q = D(rng.randint(1, 40)) / 10
        o = {"id": None if kind == "reservation" else "o%d" % i,
             "side": side, "px": px, "qty": q, "at": rng.random() * 100,
             "action": "SELL" if kind == "sell" else "BUY"}
        ods.append(o)
    return {"YES": y, "NO": n}, {"YES": cy, "NO": cn}, ods


def _buy(o):
    """test-local SELL -> BUY of the other side (independent of the
    module under test, so the negative control runs on any engine)."""
    if o["action"] == "SELL":
        return ("NO" if o["side"] == "YES" else "YES"), 1 - o["px"], o["qty"]
    return o["side"], o["px"], o["qty"]


def _tuples(ods):
    return [(o["side"], o["px"], o["qty"], o["action"]) for o in ods]


def test_property_floor_holds_at_every_fill_state():
    rng = random.Random(20261205)
    n_cases = n_cut = 0
    for _ in range(600):
        pos, cost, ods = _gen(rng)
        r = PO.whole_floor(pos, cost, ods)
        w = r["floor"]
        left = [o for o in ods if o["id"] not in set(r["cancel"])]
        if r["breach"]:
            # only uncancellable reservations can be left over budget
            for s in r["breach"]:
                assert all(o["id"] is None for o in left
                           if _buy(o)[0] == s)
            continue
        n_cases += 1
        n_cut += bool(r["cancel"])
        assert worst_all_fills(pos, cost, _tuples(left)) >= w
        # a new order admitted beside them keeps it at every fill state
        new = {"id": "n", "side": rng.choice(("YES", "NO")),
               "px": D(rng.randint(2, 98)) / 100, "qty": D("1"),
               "action": "BUY"}
        r2 = PO.whole_floor(pos, cost, left, new=new)
        if r2["new_ok"]:
            assert worst_all_fills(pos, cost, _tuples(left + [new])) >= w
        mq = r2["new_max_qty"]
        if mq and mq > 0:
            assert worst_all_fills(pos, cost, _tuples(
                left + [dict(new, qty=mq)])) >= w
    assert n_cases > 300 and n_cut > 50


def test_property_negative_control_breaches_without_the_floor():
    """the same generator, judged as the UNMODIFIED engine judges resting
    orders (each alone by buy_plan / PO.retain at KEEP=1, nothing else):
    some kept sets breach the lock at some fill state."""
    rng = random.Random(20261205)
    cfg = {"risk": D("0.25"), "open_risk": D(0), "keep": D(1),
           "hedge_max_cost": D("0.02"), "min_gain": D(0)}
    breaches = 0
    for _ in range(600):
        pos, cost, ods = _gen(rng)
        w = PO.state(pos, cost)["worst"]
        kept = []
        for o in ods:
            s, p, q = _buy(o)
            if not (D(0) < p < 1):
                continue
            r = PO.retain(pos, cost, s, p, q, None, lambda _p: D("0.01"),
                          cfg, step="0.01")
            if r["keep"] or o["id"] is None:
                kept.append(o)
        if worst_all_fills(pos, cost, _tuples(kept)) < w:
            breaches += 1
    assert breaches > 20


# --------------------------------------- engine property + its control
def _engine_case(e, v, box, rng):
    pos, cost, _ods = _gen(rng)
    mk = e.b.m(SLUG)
    for oid in list(mk["orders"]):
        mk["orders"].pop(oid)
    v.orders.clear()
    mk["pos"] = {s: str(pos[s]) for s in pos}
    mk["cost"] = {s: str(cost[s]) for s in cost}
    # fair near the book so both sides can be admitted at several levels
    p = D(rng.randint(30, 70)) / 100
    box["prob"] = dict(PROB, p=p, lo=p - D("0.01"), hi=p + D("0.01"))
    v.bid, v.ask = p - D("0.03"), p + D("0.03")
    t0 = time.time() - 100
    for i in range(rng.randint(1, 4)):
        side = rng.choice(("YES", "NO"))
        top = v.bid if side == "YES" else 1 - v.ask
        _seed(e, v, side, str(top - D(rng.randint(0, 1)) / 100),
              str(rng.randint(1, 4)), at=t0 + i)
    for _ in range(2):
        e.step_market(SLUG)
    st = PO.state(mk["pos"], mk["cost"])
    if not (st["locked"] and st["worst"] > 0):
        return None
    left = _book_orders(e, v)
    return worst_all_fills(mk["pos"], mk["cost"], left) - st["worst"], \
        len(left)


@pytest.mark.parametrize("keep, expect_breach", [("1", False),
                                                 ("0.5", True)])
def test_engine_property_levels_path(bb, monkeypatch, keep, expect_breach):
    """random locked inventories with random resting levels, the levels
    ladder (no per-order payoff check of its own): with KEEP=1 no fill
    state of what the engine leaves out goes below the lock; with KEEP
    unset (0.5 = the unchanged engine) the same cases breach."""
    e, v, box = bb
    _on(monkeypatch, PMUS_L5_PAYOFF_KEEP=keep)
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1))
    rng = random.Random(7)
    cases = [c for c in (_engine_case(e, v, box, rng) for _ in range(40))
             if c is not None]
    assert len(cases) >= 20
    breached = sum(m < 0 for m, _n in cases)
    if expect_breach:
        assert breached > 0
    else:
        assert breached == 0
        # not a blanket cancel: orders that fit the budget keep resting
        assert sum(n > 0 for _m, n in cases) >= 5
