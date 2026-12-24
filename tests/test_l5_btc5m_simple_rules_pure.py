"""BTC5m SIMPLE RULES: the pure proposer (src/l5_btc5m_simple_rules.py).

No venue, no ledger, no clock. Limits are the reduced research profile
(unmatched 0.40, window loss 0.50, side 1.00, exposure 1.00, opening 0.50,
STRICT 0.5 retention). Where a test walks a quote path, EVERY FILL IS
SCRIPTED by the touch rule stated in `walk`: a quote an order could have
traded at is not a fill, and no number here is a profit claim.
"""
import copy
import inspect
import io
import os
import re
import tokenize
from decimal import Decimal as D

import pytest

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_simple_rules as SR
from src import l5_btc5m_winwin_seed as W

UP, DOWN = "UP", "DOWN"
Z, C = D(0), D("0.01")
CFG = dict(W.DEFAULTS, phased=D(2), two_sided_open=D(1))
DCFG = dict(DI.DEFAULTS)
LIMITS = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"), "side_usd": D("1.00"),
          "exposure_usd": D("1.00")}
BUDGET = "L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD"


@pytest.fixture(autouse=True)
def no_settings(monkeypatch):
    for name in list(os.environ):
        if name.startswith("L5_"):
            monkeypatch.delenv(name)


def inventory(fills):
    """[(side, quantity, unit cost)] -> the executor's qty / cost / fills."""
    qty, cost, rows = {UP: Z, DOWN: Z}, {UP: Z, DOWN: Z}, []
    for side, q, unit in fills:
        q, c = D(str(q)), D(str(q)) * D(str(unit))
        qty[side] += q
        cost[side] += c
        rows.append((side, q, c))
    return qty, cost, rows


def ask(fills=(), own=(), book=(".50", ".51"), t=60, pending=(), inflight=(), recovery_open=False,
        open_qty=".50", fee=Z, limits=LIMITS, cap="1.00", rested=60):
    """`rested`: seconds every resting order has been venue-confirmed (None: not confirmed), or one
    value per order. The default is long past REST_S, so a resting order is always looked at."""
    qty, cost, rows = inventory(fills)
    rested = list(rested) if isinstance(rested, (list, tuple)) else [rested] * len(own)
    want, ptr = SR.propose(
        qty=qty, cost=cost, fills=rows, pending=list(pending),
        own=[(s, D(str(q)), D(str(p))) for s, q, p in own], inflight=list(inflight),
        book=None if book is None else {"bid": D(str(book[0])), "ask": D(str(book[1]))},
        t_in_window_s=t, cfg=CFG, dcfg=DCFG, limits=limits, cap_usd=D(cap), fee=fee,
        open_qty=None if open_qty is None else D(open_qty), recovery_open=recovery_open, rested=rested)
    return want, ptr[SR.KEY]


def legs(want):
    return [(w["side"], str(w["price"]), str(w["qty"]), w["kind"]) for w in want]


def shape_ok(want):
    for w in want:
        assert set(w) == {"side", "price", "qty", "post_only", "kind"} and w["post_only"] is True
        assert D("0.01") <= w["price"] <= D("0.99") and w["price"] == W._cent(w["price"])
        assert w["qty"] > 0 and w["qty"] == W._q(w["qty"])
    assert all(sum(1 for w in want if w["side"] == s) <= 1 for s in (UP, DOWN))


def worst_case(fills, orders):
    """Brute force over every subset of `orders` filling in full: (lowest settlement payoff, largest
    one-sided unmatched cost at average cost). Independent of the module and of DI."""
    qty, cost, _ = inventory(fills)
    low, unmatched = None, Z
    for mask in range(1 << len(orders)):
        q, c = dict(qty), dict(cost)
        for i, w in enumerate(orders):
            if mask >> i & 1:
                q[w["side"]] += w["qty"]
                c[w["side"]] += w["qty"] * w["price"]
        pay = min(q[UP], q[DOWN]) - c[UP] - c[DOWN]
        low = pay if low is None else min(low, pay)
        heavy = UP if q[UP] > q[DOWN] else DOWN
        if q[heavy] > 0:
            unmatched = max(unmatched, (q[heavy] - min(q.values())) * c[heavy] / q[heavy])
    return low, unmatched


def walk(path, fills=(), own=(), **kw):
    """Walk [(UP bid, UP ask)] with SCRIPTED touch fills: a resting bid of ours fills in full when a
    later book's own-side ask is at or below its price. Mirrors the controller's keep/cancel loop: a
    resting order survives only if the proposal repeats its side and exact price for at least its
    remainder; a step that cancels places nothing."""
    fills, own, log = list(fills), [(s, D(str(q)), D(str(p))) for s, q, p in own], []
    for bid, ask_ in path:
        bid, ask_ = D(str(bid)), D(str(ask_))
        for o in list(own):
            if (ask_ if o[0] == UP else 1 - bid) <= o[2]:
                own.remove(o)
                fills.append((o[0], o[1], o[2]))                    # scripted
        want, tr = ask(fills, own, (bid, ask_), **kw)
        shape_ok(want)
        left, kept = list(want), []
        for o in own:
            hit = next((w for w in left if w["side"] == o[0] and w["price"] == o[2] and o[1] <= w["qty"]), None)
            if hit is not None:
                left.remove(hit)
                kept.append(o)
        cancelled = [o for o in own if o not in kept]
        placed = [] if cancelled else [(w["side"], w["qty"], w["price"]) for w in left]
        own = kept + placed
        log.append({"book": (str(bid), str(ask_)), "want": legs(want), "why": dict(tr["why"]),
                    "rules": [x["rule"] for x in tr["legs"]], "placed": placed, "cancelled": cancelled,
                    "fills": list(fills), "own": list(own)})
    return log


# ------------------------------------------------------------------------------ rule 1: the opening

def test_every_valid_book_opens_one_tick_under_each_bid_or_not_at_all():
    opened = refused = 0
    for b in range(1, 99):
        for a in range(b + 1, 100):
            bid, ask_ = D(b) / 100, D(a) / 100
            want, tr = ask(book=(bid, ask_))
            up, down = bid - C, (1 - ask_) - C
            # only an off-grid price or the unmatched limit (0.50 x price > 0.40) refuses
            fits = up >= C and down >= C and max(up, down) * D(".50") <= LIMITS["unmatched_usd"]
            assert bool(want) == fits, (bid, ask_, tr["why"])
            if not want:
                refused += 1
                assert tr["why"]["R1"] == ("PRICE_OFF_GRID" if min(up, down) < C else "LIMIT:UNMATCHED")
                continue
            opened += 1
            shape_ok(want)
            assert legs(want) == [(UP, str(up), "0.50", SR.OPEN_2S), (DOWN, str(down), "0.50", SR.OPEN_2S)]
            assert up + down <= SR.OPEN_PAIR_MAX and [x["rule"] for x in tr["legs"]] == ["R1_OPEN"] * 2
            low, unmatched = worst_case((), want)
            assert low >= -LIMITS["window_loss_usd"] and unmatched <= LIMITS["unmatched_usd"]
    assert (opened, refused) == (4384, 467)


def test_opening_needs_break_even_all_in_and_the_opening_phase():
    assert legs(ask(book=(".50", ".51"))[0]) == [(UP, "0.49", "0.50", "OPEN_2S"), (DOWN, "0.48", "0.50", "OPEN_2S")]
    want, tr = ask(book=(".50", ".51"), fee=D(".02"))             # 0.97 + 2 x 0.02 > 1.00
    assert want == [] and tr["why"]["R1"] == "ABOVE_BREAK_EVEN"
    want, tr = ask(book=(".50", ".51"), t=210)
    assert want == [] and tr["why"]["R1"] == "COMPLETION_ONLY_PHASE"
    want, tr = ask(book=(".50", ".51"), t=295)
    assert want == [] and tr["why"]["ALL"] == "PAST_LAST_COMPLETION_TIME"
    want, tr = ask(book=None)
    assert want == [] and tr["why"]["R1"] == "BOOK_UNREADABLE"
    want, tr = ask(open_qty=None)
    assert want == [] and tr["why"]["R1"] == "OPEN_QTY_UNREADABLE"


def test_an_unfilled_pair_keeps_a_leg_only_inside_the_bound_and_never_rests_one_leg_alone():
    """An opening pair with no unmatched fill, resting UP 0.49 / DOWN 0.48 (sent on 0.50 / 0.51)."""
    own = [(UP, ".50", ".49"), (DOWN, ".50", ".48")]
    hold = [(UP, "0.49", "0.50", "OPEN_2S"), (DOWN, "0.48", "0.50", "OPEN_2S")]
    want, tr = ask(own=own)                                       # both one tick under their bids
    assert legs(want) == hold and [x["rule"] for x in tr["legs"]] == ["R1_HOLD"] * 2 and "pair" not in tr
    assert [(x["verdict"], x["behind_ticks"], x["rested_s"], x["then"]) for x in tr["resting"]] == [
        ("INSIDE", 1, 60.0, "KEPT")] * 2
    # the UP bid two ticks above the UP leg: that leg goes, to its bid - TICK; the sibling is inside
    # the bound and 0.50 + 0.48 is at or under 1.00, so it keeps its price and its place
    want, tr = ask(own=own, book=(".51", ".52"))
    assert legs(want) == [(UP, "0.50", "0.50", "OPEN_2S"), (DOWN, "0.48", "0.50", "OPEN_2S")]
    assert [(x["rule"], x["action"]) for x in tr["legs"]] == [("R1_OPEN", "REPLACEMENT"), ("R1_HOLD", "KEPT")]
    assert tr["pair"] == "SIBLING_KEPT"
    assert [(x["verdict"], x["behind_ticks"], x["then"]) for x in tr["resting"]] == [
        ("OUTSIDE", 2, "REPLACED"), ("INSIDE", 0, "KEPT")]
    for rested in (None, 0, 2.9):                                 # not before REST_S of confirmed rest
        want, tr = ask(own=own, book=(".51", ".52"), rested=rested)
        assert legs(want) == hold and "pair" not in tr
        assert tr["resting"][0]["verdict"] == ("UNCONFIRMED" if rested is None else "WITHIN_REST")
        assert tr["resting"][0]["behind_ticks"] == 2 and tr["resting"][0]["then"] == "KEPT"
    # the pair cannot be had inside the bound at 1.00 (DOWN to 0.58 beside UP 0.49): BOTH legs go
    want, tr = ask(own=own, book=(".40", ".41"))
    assert want == [] and tr["pair"] == "WITHDRAWN" and tr["why"]["R1"] == "NO_PAIR_WITHIN_BOUND"
    assert [(x["verdict"], x["behind_ticks"], x["then"]) for x in tr["resting"]] == [
        ("INSIDE", -9, "WITHDRAWN"), ("OUTSIDE", 11, "WITHDRAWN")]
    # after the cancel: the sibling alone. The missing leg is sent beside it at its bid - TICK ...
    want, tr = ask(own=own[1:], book=(".51", ".52"))
    assert legs(want) == [(UP, "0.50", "0.50", "OPEN_2S"), (DOWN, "0.48", "0.50", "OPEN_2S")]
    assert tr["pair"] == "SIBLING_KEPT" and [(x["rule"], x["action"]) for x in tr["legs"]] == [
        ("R1_OPEN", "NEW"), ("R1_HOLD", "KEPT")]
    # ... or, when the two no longer fit under 1.00, the lone leg is withdrawn
    want, tr = ask(own=own[1:], book=(".54", ".55"))              # UP 0.53 + DOWN 0.48
    assert want == [] and tr["pair"] == "WITHDRAWN" and tr["resting"][0]["then"] == "WITHDRAWN"
    want, tr = ask(own=own[1:], book=(".51", ".52"), inflight=[(UP, D(".5"), D(".49"), Z)])
    assert legs(want) == [(DOWN, "0.48", "0.50", "OPEN_2S")] and tr["why"]["R1"] == "CANCEL_IN_FLIGHT"
    assert tr["resting"][-1]["verdict"] == "CANCEL_IN_FLIGHT" and tr["resting"][-1]["behind_ticks"] == 2
    # no fresh book: the distance is unknown. Nothing is sent and nothing is cancelled
    for mine in (own, own[1:]):
        want, tr = ask(own=mine, book=None)
        assert legs(want) == [x for x in hold if x[0] in [o[0] for o in mine]]
        assert all((x["verdict"], x["behind_ticks"], x["then"]) == ("BOOK_STALE", None, "KEPT") for x in tr["resting"])
    want, tr = ask(own=own, book=(".51", ".52"), fee=D(".01"))     # 0.50 + 0.48 + fees = 1.00: replaced
    assert legs(want)[0] == (UP, "0.50", "0.50", "OPEN_2S") and tr["pair"] == "SIBLING_KEPT"
    want, tr = ask(own=own, book=(".52", ".53"), fee=D(".01"))     # 0.51 + 0.48 + fees > 1.00: both go
    assert want == [] and tr["pair"] == "WITHDRAWN"
    want, tr = ask(own=own, fee=D(".02"))                          # 0.49 + 0.48 + fees > 1.00 as it rests
    assert want == [] and tr["why"]["R1"] == "PAIR_ABOVE_BREAK_EVEN"


SAMPLE = [(D(b) / 100, D(b + s) / 100) for b in range(3, 97, 4) for s in (1, 2, 3) if b + s <= 97]


@pytest.mark.parametrize("filled", [
    {UP: ".50"}, {DOWN: ".50"}, {UP: ".50", DOWN: ".50"}, {UP: ".20"}, {DOWN: ".20"},
    {UP: ".20", DOWN: ".30"}, {UP: ".50", DOWN: ".20"}, {UP: ".01", DOWN: ".49"}])
def test_every_fill_subset_of_an_opening_keeps_the_sibling_under_break_even(filled):
    seen = 0
    for bid, ask_ in SAMPLE:
        opening, _ = ask(book=(bid, ask_))
        if not opening:
            continue
        price = {w["side"]: w["price"] for w in opening}
        fills = [(s, q, price[s]) for s, q in filled.items()]
        own = [(s, D(".50") - D(filled.get(s, "0")), price[s]) for s in (UP, DOWN)
               if D(filled.get(s, "0")) < D(".50")]
        for shift in (0, -3, 3):
            book = (bid + shift * C, ask_ + shift * C)
            if not (C <= book[0] < book[1] <= D(".99")):
                continue
            for recovery in (False, True):
                want, tr = ask(fills, own, book, recovery_open=recovery)
                shape_ok(want)
                seen += 1
                held = SR.lots(inventory(fills)[2])
                for w in want:
                    if w["kind"] == SR.COMPLEMENT:                 # never above break-even, per lot
                        assert w["side"] != held["side"]
                        ok = sum((q for q, u in held["open"] if u + w["price"] <= SR.OPEN_PAIR_MAX), Z)
                        resting = sum((q for s, q, p in own if s != w["side"] and p == price[s]), Z)
                        assert Z < w["qty"] <= ok + resting, (bid, ask_, shift, legs(want))
                low, unmatched = worst_case(fills, want)
                assert low >= -LIMITS["window_loss_usd"]
                assert unmatched <= LIMITS["unmatched_usd"], (bid, ask_, shift, legs(want))
                if shift == 0 and ask_ - bid == C and held["open"]:
                    # the book has not moved: the sibling keeps its price and its remainder
                    light = DOWN if held["side"] == UP else UP
                    mine = [(s, str(p), str(q)) for s, q, p in own if s == light]
                    assert [(w["side"], str(w["price"]), str(w["qty"])) for w in want
                            if w["side"] == light] == mine, (bid, ask_, legs(want), tr["why"])
    assert seen > 200


# ------------------------------------------------------------------------------ the lot ledger

def test_lot_ledger_pairs_the_cheapest_lot_first():
    """Lots DOWN 0.36 then DOWN 0.20; UP fills 0.79 then 0.63. Cheapest first: 0.99 and 0.99.
    First-in-first-out would call the first pair 0.36 + 0.79 = 1.15."""
    rows = inventory([(DOWN, ".5", ".36"), (DOWN, ".5", ".20"), (UP, ".5", ".79"), (UP, ".5", ".63")])[2]
    held = SR.lots(rows)
    assert [(p["qty"], p["cost"]) for p in held["pairs"]] == [(D(".5"), D(".99"))] * 2
    assert held["open"] == [] and held["matched"] == D("1.0") and held["unmatched"] == Z


def test_completion_bids_follow_the_ledger_and_never_bid_twice_for_one_lot():
    lots2 = [(DOWN, ".25", ".36"), (DOWN, ".25", ".20")]
    want, tr = ask(lots2, book=(".80", ".81"), t=220)
    assert legs(want) == [(UP, "0.79", "0.25", "COMPLEMENT")] and tr["u_min"] == "0.20"
    after = lots2 + [(UP, ".25", ".79")]                           # that bid fills: the 0.20 lot is matched
    want, tr = ask(after, book=(".80", ".81"), t=220)             # 0.79 is above 0.99 - 0.36: no bid
    assert want == [] and tr["u_min"] == "0.36" and tr["why"]["R2"] == "ABOVE_COMPLETION_CAP"
    want, tr = ask(after, book=(".64", ".65"), t=220)
    assert legs(want) == [(UP, "0.63", "0.25", "COMPLEMENT")]
    want, tr = ask(lots2, book=(".64", ".65"), t=220)             # one bid, at one price, for both lots
    assert legs(want) == [(UP, "0.63", "0.50", "COMPLEMENT")]
    done = after + [(UP, ".25", ".63")]
    held = SR.lots(inventory(done)[2])
    assert [p["cost"] for p in held["pairs"]] == [D(".99"), D(".99")] and not held["open"]
    want, tr = ask(done, book=(".80", ".81"), t=220)               # matched contracts are never priced again
    assert want == [] and tr["why"] == {"R1": "COMPLETION_ONLY_PHASE"}


def test_partial_completion_leaves_the_rest_of_the_lot_open():
    held = SR.lots(inventory([(DOWN, ".5", ".36"), (UP, ".2", ".60")])[2])
    assert held["side"] == DOWN and held["open"] == [(D(".3"), D(".36"))]
    assert [(p["qty"], p["cost"]) for p in held["pairs"]] == [(D(".2"), D(".96"))]    # per contract
    assert (held["matched"], held["unmatched"]) == (D(".2"), D(".3"))
    want, _ = ask([(DOWN, ".5", ".36"), (UP, ".2", ".60")], book=(".70", ".71"), t=220)
    assert want == []                                             # 0.69 is above 0.63: nothing deeper
    want, _ = ask([(DOWN, ".5", ".36"), (UP, ".2", ".60")], book=(".64", ".65"), t=220)
    assert legs(want) == [(UP, "0.63", "0.30", "COMPLEMENT")]


def test_matched_inventory_is_counted_once():
    rows = inventory([(UP, ".5", ".40"), (DOWN, ".3", ".55"), (DOWN, ".4", ".50"), (UP, ".2", ".30"),
                      (UP, ".1", ".45")])[2]
    held = SR.lots(rows)
    q, c, _ = inventory([(UP, ".5", ".40"), (DOWN, ".3", ".55"), (DOWN, ".4", ".50"), (UP, ".2", ".30"),
                         (UP, ".1", ".45")])
    assert held["matched"] == min(q.values()) == sum(p["qty"] for p in held["pairs"])
    assert held["unmatched"] == max(q.values()) - min(q.values()) == sum(x for x, _ in held["open"])
    assert sum(p["qty"] * p["cost"] for p in held["pairs"]) + sum(
        x * u for x, u in held["open"]) == c[UP] + c[DOWN]


def test_completion_is_judged_per_lot_not_on_the_whole_position():
    """01:35Z shape: a matched pair in profit must not fund a pair above 1.00. Lot UP 0.20 against a
    DOWN ask of 0.92: 1.12 is never bid, whatever the matched profit."""
    fills = [(UP, ".5", ".30"), (DOWN, ".5", ".55"), (UP, ".1", ".20")]   # +0.075 matched, lot UP 0.20
    want, tr = ask(fills, book=(".07", ".08"), t=215)             # DOWN bid 0.92, ask 0.93
    assert want == [] and tr["why"]["R2"] == "ABOVE_COMPLETION_CAP" and tr["completion_cap"] == "0.79"
    for bid_, px in ((".18", None), (".19", "0.79"), (".25", "0.73")):   # DOWN bid 0.81 / 0.80 / 0.74
        want, tr = ask(fills, book=(bid_, str(D(bid_) + C)), t=215)
        assert legs(want) == ([(DOWN, px, "0.10", "COMPLEMENT")] if px else [])
        assert all(w["price"] + D(".20") <= SR.COMPLETE_PAIR_MAX for w in want)


# ------------------------------------------------------------------------------ rule 2 keep / requote

def test_a_completion_bid_rests_one_tick_under_its_bid_or_not_at_all():
    """The completion bid of a lot (the opening's second leg included). Its bound: 0.99 less the
    cheapest lot for a new one, 1.00 less the lot for a kept opening leg."""
    lot = [(DOWN, ".5", ".62")]                                   # a new bid: at most 0.37
    for book in ((".37", ".38"), (".36", ".37"), (".30", ".31"), (".02", ".03")):   # inside the bound
        want, tr = ask(lot, [(UP, ".5", ".36")], book, recovery_open=True)
        assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")] and tr["legs"][0]["rule"] == "R2_KEEP"
        assert tr["resting"][0]["verdict"] == "INSIDE"
    want, tr = ask(lot, [(UP, ".5", ".36")], (".38", ".39"), recovery_open=True)   # two ticks: replaced
    assert legs(want) == [(UP, "0.37", "0.50", "COMPLEMENT")]
    assert (tr["legs"][0]["rule"], tr["legs"][0]["action"], tr["resting"][0]["then"]) == (
        "R2_COMPLETE", "REPLACEMENT", "REPLACED")
    for book in ((".39", ".40"), (".48", ".49"), (".60", ".61"), (".90", ".91")):   # bid - TICK above 0.37
        want, tr = ask(lot, [(UP, ".5", ".36")], book, recovery_open=True)
        assert want == [] and tr["why"]["R2"] == "WITHDRAWN:ABOVE_COMPLETION_CAP"   # withdrawn, nothing deeper
        assert (tr["resting"][0]["verdict"], tr["resting"][0]["then"]) == ("OUTSIDE", "WITHDRAWN")
        want, tr = ask(lot, [], book, recovery_open=True)         # and nothing new while it stays there
        assert want == [] and tr["why"]["R2"] == "ABOVE_COMPLETION_CAP"
    # 01:40Z: DOWN 0.61 filled (a new bid at most 0.38), the second leg resting. 0.36 and the earlier
    # lane's 0.31 against a 0.51 bid: withdrawn, recovery open or handed over
    for px in (".36", ".31"):
        for recovery_open in (True, False):
            want, tr = ask([(DOWN, ".5", ".61")], [(UP, ".5", px)], (".51", ".52"), recovery_open=recovery_open)
            assert not [w for w in want if w["side"] == UP]
            assert tr["resting"][0]["behind_ticks"] == (15 if px == ".36" else 20)
            assert tr["resting"][0]["then"] == "WITHDRAWN" and tr["why"]["R2"] == "WITHDRAWN:ABOVE_COMPLETION_CAP"
    # every book: kept while the bid is at most one tick above it; replaced at bid - TICK while that
    # is at or under 0.38; withdrawn above
    for cents in range(2, 97):
        want, tr = ask([(DOWN, ".5", ".61")], [(UP, ".5", ".36")], (D(cents) / 100, D(cents + 1) / 100),
                       recovery_open=True)
        up = [(w["price"], w["qty"]) for w in want if w["side"] == UP]
        assert up == ([(D(".36"), D(".5"))] if cents <= 37 else [(D(cents - 1) / 100, D(".5"))] if cents <= 39
                      else []), cents
        assert tr["resting"][0]["behind_ticks"] == cents - 36
    # a kept opening leg may rest above 0.99 less the lot, up to 1.00 less the lot, inside the bound
    want, tr = ask([(DOWN, ".5", ".61")], [(UP, ".5", ".39")], (".40", ".41"), recovery_open=True)
    assert legs(want) == [(UP, "0.39", "0.5", "COMPLEMENT")] and tr["legs"][0]["rule"] == "R2_KEEP"
    want, tr = ask([(DOWN, ".5", ".61")], [(UP, ".5", ".39")], (".41", ".42"), recovery_open=True)
    assert want == [] and tr["resting"][0]["then"] == "WITHDRAWN"   # outside it: 0.40 is above 0.38
    # a rung has filled (DOWN 0.18 at 0.50): a new bid may now be as high as 0.49
    two = [(DOWN, ".5", ".61"), (DOWN, ".18", ".50")]
    want, tr = ask(two, [(UP, ".5", ".36")], (".50", ".51"))
    assert legs(want)[0] == (UP, "0.49", "0.18", "COMPLEMENT")     # the new lot's price, the new lot's size
    want, tr = ask(two, [(UP, ".5", ".36")], (".39", ".40"))      # one tick under the bid: both lots
    assert legs(want)[0] == (UP, "0.38", "0.68", "COMPLEMENT")
    want, tr = ask(two, [(UP, ".5", ".36")], (".54", ".55"))      # 0.53 is above 0.49: withdrawn
    assert not [w for w in want if w["side"] == UP] and tr["why"]["R2"] == "WITHDRAWN:ABOVE_COMPLETION_CAP"
    want, tr = ask(two, [(UP, ".5", ".36")], (".37", ".38"))      # the bid one tick above it: stays
    assert legs(want)[0] == (UP, "0.36", "0.5", "COMPLEMENT")
    want, tr = ask(lot, [(UP, ".5", ".39")], (".40", ".41"))      # 0.62 + 0.39 > 1.00: never kept
    assert (UP, "0.39", "0.5", "COMPLEMENT") not in legs(want) and tr["why"]["R2"] == "RESTING_ABOVE_BREAK_EVEN"
    want, tr = ask(lot, [(UP, ".5", ".36")], None, recovery_open=True)   # no book: distance unknown, stays
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")] and tr["resting"][0]["verdict"] == "BOOK_STALE"
    for bid_, px in ((".30", "0.29"), (".37", "0.36"), (".38", "0.37")):   # a new one: exactly bid - TICK
        want, tr = ask(lot, [], (bid_, str(D(bid_) + D(".01"))), recovery_open=True)
        assert legs(want) == [(UP, px, "0.50", "COMPLEMENT")] and tr["legs"][0]["action"] == "NEW"


def test_other_outstanding_order_freezes_the_set():
    own = [(UP, ".5", ".36")]
    want, tr = ask([(DOWN, ".5", ".62")], own, (".37", ".38"), pending=[(UP, D(".1"), D(".40"), Z)])
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")] and tr["why"]["ALL"] == "OTHER_ORDER_OUTSTANDING"
    # nothing new is sent beside it; a resting order outside the bound still goes
    want, tr = ask([(DOWN, ".5", ".62")], own, (".48", ".49"), pending=[(UP, D(".1"), D(".40"), Z)])
    assert want == [] and tr["why"]["ALL"] == "OTHER_ORDER_OUTSTANDING"
    assert (tr["resting"][0]["verdict"], tr["resting"][0]["then"]) == ("OUTSIDE", "WITHDRAWN")
    want, tr = ask([(DOWN, ".5", ".62")], [], (".37", ".38"), pending=[(UP, D(".1"), D(".40"), Z)])
    assert want == []


# ------------------------------------------------------------------------------ rule 3

def test_rung_only_when_completion_is_unavailable_a_step_below_and_recovery_is_over():
    lot = [(DOWN, ".5", ".62")]
    want, tr = ask(lot, [], (".48", ".49"), recovery_open=True)
    assert tr["why"]["R3"] == "OPENING_RECOVERY_OPEN" and want == []
    want, tr = ask(lot, [(UP, ".5", ".36")], (".36", ".37"))      # bid_L 0.36 <= 0.37: completion available
    assert tr["why"]["R3"] == "COMPLETION_AVAILABLE" and legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")]
    want, tr = ask(lot, [], (".40", ".41"))                       # DOWN bid 0.59: 0.58 is above 0.57
    assert tr["why"]["R3"] == "NOT_A_STEP_BELOW_CHEAPEST_LOT" and want == [] and tr["rung_cap"] == "0.57"
    want, tr = ask(lot, [], (".48", ".49"))                       # DOWN bid 0.51: rung 0.50
    assert legs(want) == [(DOWN, "0.50", "0.18", "LADDER_RUNG")]
    assert [x["rule"] for x in tr["legs"]] == ["R3_RUNG"] and tr["why"] == {"R2": "ABOVE_COMPLETION_CAP"}
    want, tr = ask(lot, [], (".48", ".49"), t=210)
    assert tr["why"]["R3"] == "COMPLETION_ONLY_PHASE" and want == []


def test_room_left_for_a_rung_by_a_half_contract_opening():
    """The owner's question: unmatched 0.40, exposure 1.00, a 0.50 opening leg filled at 0.62.
    Unmatched room 0.40 - 0.31 = 0.09 -> 0.18 contracts at 0.50 (0.09), 0.36 at 0.25 (0.09)."""
    lot = [(DOWN, ".5", ".62")]
    for book, rung in (((".48", ".49"), (DOWN, "0.50", "0.18", "LADDER_RUNG")),
                       ((".73", ".74"), (DOWN, "0.25", "0.36", "LADDER_RUNG")),
                       ((".89", ".90"), (DOWN, "0.09", "0.50", "LADDER_RUNG"))):
        want, _ = ask(lot, [], book)
        assert legs(want) == [rung], book
        assert D(rung[1]) * D(rung[2]) + D(".31") <= LIMITS["unmatched_usd"]
    want, tr = ask([(DOWN, ".5", ".80")], [], (".28", ".29"))     # 0.40 already unmatched: no room
    assert all(w["kind"] != "LADDER_RUNG" for w in want) and tr["why"]["R3"].startswith("LIMIT:")


def test_a_resting_rung_stays_inside_the_bound_and_goes_outside_it():
    lot = [(DOWN, ".5", ".62")]                                   # a rung at most at 0.57
    own = [(DOWN, ".18", ".50")]
    for book in ((".49", ".50"), (".48", ".49"), (".55", ".56"), (".90", ".91")):   # DOWN bid 0.51 or lower
        want, tr = ask(lot, own, book)
        assert legs(want) == [(DOWN, "0.50", "0.18", "LADDER_RUNG")] and tr["legs"][0]["rule"] == "R3_HOLD"
    want, tr = ask(lot, own, (".47", ".48"))                      # DOWN bid 0.52: two ticks above it
    assert legs(want) == [(DOWN, "0.51", "0.17", "LADDER_RUNG")]
    assert (tr["legs"][0]["rule"], tr["legs"][0]["action"], tr["resting"][0]["then"]) == (
        "R3_RUNG", "REPLACEMENT", "REPLACED")
    want, tr = ask(lot, own, (".40", ".41"))                      # DOWN bid 0.59: 0.58 is not a step under
    assert want == [] and tr["why"]["R3"] == "WITHDRAWN:NOT_A_STEP_BELOW_CHEAPEST_LOT"
    assert tr["resting"][0]["then"] == "WITHDRAWN" and tr["resting"][0]["behind_ticks"] == 9
    want, tr = ask(lot, own, (".36", ".47"))                      # outside, and a completion is available
    assert [w["side"] for w in want] == [UP] and tr["why"]["R3"] == "WITHDRAWN:COMPLETION_AVAILABLE"
    want, tr = ask(lot, own, (".47", ".48"), rested=2)            # not before REST_S
    assert legs(want) == [(DOWN, "0.50", "0.18", "LADDER_RUNG")] and tr["resting"][0]["verdict"] == "WITHIN_REST"
    want, tr = ask(lot, [(DOWN, ".1", ".60")], (".39", ".40"))    # resting above a step under the lot
    assert want == [] and tr["why"]["R3"] == "RUNG_REQUOTE"


def test_a_rung_is_never_taken_for_the_remainder_of_an_opening_pair():
    """A completion bid and a rung both resting near their bids, prices summing under 1.00: still a
    completion and a rung (a pair remainder rests at the lot's own price, not a step under it)."""
    lot = [(DOWN, ".5", ".62")]
    own = [(UP, ".5", ".36"), (DOWN, ".18", ".50")]
    want, tr = ask(lot, own, (".37", ".49"))                      # UP bid 0.37, DOWN bid 0.51
    assert [x["rule"] for x in tr["legs"]] == ["R2_KEEP", "R3_HOLD"]
    want, tr = ask(lot, own, (".37", ".49"), recovery_open=True)  # a rung never rests beside the recovery
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")] and tr["why"]["R3"] == "OPENING_RECOVERY_OPEN"
    # the real remainder: DOWN 0.30 of the 0.62 leg still resting beside its sibling
    part = [(DOWN, ".2", ".62")]
    both = [(UP, ".5", ".36"), (DOWN, ".3", ".62")]
    want, tr = ask(part, both, (".37", ".38"), recovery_open=True)
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT"), (DOWN, "0.62", "0.3", "LADDER_RUNG")]
    assert [x["rule"] for x in tr["legs"]] == ["R2_KEEP", "R1_HOLD"]
    # the sibling is outside the bound: it becomes the filled part's completion bid at bid - TICK, and
    # the heavy remainder is no longer held beside it
    want, tr = ask(part, both, (".38", ".39"), recovery_open=True)
    assert legs(want) == [(UP, "0.37", "0.20", "COMPLEMENT")] and tr["why"]["R3"] == "OPENING_RECOVERY_OPEN"
    assert [(x["side"], x["then"]) for x in tr["resting"]] == [(UP, "REPLACED"), (DOWN, "WITHDRAWN")]
    # the heavy remainder is outside the bound (DOWN bid 0.64 against 0.62): it goes, the sibling stays
    want, tr = ask(part, both, (".35", ".36"), recovery_open=True)
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")] or tr["why"].get("R2") == "RESTING_LARGER_THAN_LOTS"
    assert tr["resting"][1]["then"] == "WITHDRAWN"


FALL = [(".50", ".51")] + [(str(D(b) / 100), str(D(b + 1) / 100)) for b in range(47, 1, -3)]


def test_one_way_fall_stops_at_the_unmatched_bound():
    """No reversal: UP falls from 0.50 to 0.02 in three-tick steps. SCRIPTED: every resting UP bid the
    falling ask reaches fills; no DOWN bid ever fills."""
    log = walk(FALL)
    fills = log[-1]["fills"]
    assert [(s, str(q), str(p)) for s, q, p in fills] == [(UP, "0.50", "0.49"), (UP, "0.36", "0.43")]
    cost = sum(q * p for _, q, p in fills)
    assert cost == D("0.3998") <= LIMITS["unmatched_usd"]          # the whole loss if DOWN settles
    qty = sum(q for _, q, _ in fills)
    assert (qty, qty - cost) == (D("0.86"), D("0.4602"))           # ... and the payoff if UP settles
    # the DOWN leg of the opening was 4 ticks under its bid once UP had filled, and 0.51 does not
    # complete the 0.49 lot at 0.99: withdrawn, and no DOWN bid rests while UP falls
    assert log[1]["cancelled"] == [(DOWN, D("0.50"), D("0.48"))] and log[1]["want"] == []
    assert log[1]["why"]["R2"] == "WITHDRAWN:ABOVE_COMPLETION_CAP"
    assert all(o[0] == UP for row in log[1:] for o in row["own"])
    # one rung (0.36 at 0.43) used the room 0.40 - 0.245; from then on the unmatched limit refuses even
    # the smallest rung, with the rung alone filled: named by the plain check, which runs first
    assert log[3]["why"]["R3"] == "NOT_A_STEP_BELOW_CHEAPEST_LOT"   # 0.40 is not 0.05 under 0.43
    assert [row["why"].get("R3") for row in log[4:16]] == ["LIMIT:UNMATCHED"] * 12
    # at 0.02 the last 0.0002 of room admits a 0.02-contract bid at 0.01: 0.3998 + 0.0002 = the limit
    assert log[-1]["want"][-1] == (UP, "0.01", "0.02", "LADDER_RUNG")
    for row in log:                                               # the bound holds with every order filled
        pend = [dict(side=s, qty=q, price=p) for s, q, p in row["own"]]
        low, unmatched = worst_case(row["fills"], pend)
        assert unmatched <= LIMITS["unmatched_usd"] and low >= -LIMITS["unmatched_usd"]
        assert all(sum(1 for o in row["own"] if o[0] == s) <= 1 for s in (UP, DOWN))
        assert covered(row) and completes(row["fills"])


CYCLE = [(".50", ".51"), (".47", ".48"), (".40", ".41"), (".37", ".38"), (".38", ".39"), (".41", ".42"),
         (".42", ".43"), (".38", ".39"), (".37", ".38"), (".41", ".42"), (".43", ".44"), (".38", ".39"),
         (".36", ".37"), (".41", ".42"), (".52", ".53"), (".53", ".54"), (".55", ".56")]


def covered(row, cap=D("1.00")):
    """Independent of the module's sizing: with the resting rung filled and every open lot (the rung
    included) completed at its own completion price, 0.99 less its cost, the gross cap and the hard
    limits hold. Room a completion needs is never used by anything else."""
    qty, cost, rows = inventory(row["fills"])
    held = SR.lots(rows)
    if held["side"] is None:
        return True
    rung = [(q, p) for s, q, p in row["own"] if s == held["side"]]
    lots_ = list(held["open"]) + rung
    spent = cost[UP] + cost[DOWN] + sum(q * p for q, p in rung)
    need = sum(q * (SR.COMPLETE_PAIR_MAX - u) for q, u in lots_)
    pairs = held["matched"] + sum(q for q, _ in lots_)            # every contract matched afterwards
    side = max(cost[held["side"]] + sum(q * p for q, p in rung), cost[SR._other(held["side"])] + need)
    return (spent + need <= cap and spent + need <= LIMITS["exposure_usd"] and side <= LIMITS["side_usd"]
            and pairs - (spent + need) >= -LIMITS["window_loss_usd"])


def completes(fills):
    """Through the module: with nothing resting and the other side's bid one tick above a lot's
    completion price, every open lot, cheapest first, is bid for in full at that price, down to no
    open lot."""
    fills = list(fills)
    for _ in range(20):
        held = SR.lots(inventory(fills)[2])
        if held["side"] is None:
            return True
        qty_, unit = min(held["open"], key=lambda x: x[1])
        top = SR.COMPLETE_PAIR_MAX - unit + C                     # the light side's bid one tick above it
        book = (1 - top - C, 1 - top) if held["side"] == UP else (top, top + C)
        want, _tr = ask(fills, [], book, t=215)                   # completion-only phase: no rung beside it
        light = SR._other(held["side"])
        same = sum(q for q, u in held["open"] if u == unit)
        if legs(want) != [(light, str(SR.COMPLETE_PAIR_MAX - unit), str(same), "COMPLEMENT")]:
            return False
        fills.append((light, same, SR.COMPLETE_PAIR_MAX - unit))
    return False


def test_repeated_reversals_cycle_and_count_matched_profit_once():
    """UP opens at 0.49, dips and recovers twice, then rallies. SCRIPTED touch fills on both sides."""
    log = walk(CYCLE)
    fills = log[-1]["fills"]
    assert [(s, str(q), str(p)) for s, q, p in fills] == [
        (UP, "0.50", "0.49"),                                     # the opening leg
        (UP, "0.39", "0.39"), (DOWN, "0.39", "0.60"),             # rung, then its completion: 0.99
        (UP, "0.12", "0.42"), (DOWN, "0.12", "0.57"),             # second cycle: 0.99
        (DOWN, "0.50", "0.46")]                                   # the opening lot, one tick under a 0.47 bid
    held = SR.lots(inventory(fills)[2])
    assert [(str(p["qty"]), p["cost"]) for p in held["pairs"]] == [
        ("0.39", D(".99")), ("0.12", D(".99")), ("0.50", D(".95"))]
    assert all(p["cost"] <= SR.COMPLETE_PAIR_MAX for p in held["pairs"])
    assert held["open"] == [] and held["side"] is None            # every lot completed, none twice
    q, c, _ = inventory(fills)
    matched_profit = sum(p["qty"] * (1 - p["cost"]) for p in held["pairs"])
    assert matched_profit == D("0.0301") and held["matched"] == q[UP] == q[DOWN] == D("1.01")
    assert matched_profit == min(q.values()) - (c[UP] + c[DOWN])
    assert c[UP] + c[DOWN] == D("0.9799")
    # the opening's DOWN leg: 4 ticks under its bid after UP filled, and 0.51 is above 0.50: withdrawn
    assert log[1]["cancelled"] == [(DOWN, D("0.50"), D("0.48"))] and log[1]["want"] == []
    # a completion bid is sent only on a book whose bid - TICK completes the cheapest lot at 0.99
    assert [row["why"].get("R2") for row in log[2:4]] == ["ABOVE_COMPLETION_CAP"] * 2
    assert log[4]["placed"] == [(DOWN, D("0.39"), D("0.60"))]      # DOWN bid 0.61, the 0.39 lot
    after = SR.lots(inventory(log[5]["fills"])[2])
    assert after["pairs"] == [{"qty": D("0.39"), "cost": D("0.99")}] and after["open"] == [(D("0.50"), D("0.49"))]
    # the second rung is sized so the opening lot can still be completed: 0.6311 spent, 0.25 kept for
    # the opening lot, 0.99 a contract for the rung and its completion -> 0.12 (counting the rung
    # without its completion gives 0.29, and then the opening lot cannot be completed in full)
    assert log[5]["want"] == [(UP, "0.40", "0.12", "LADDER_RUNG")]
    assert D("0.6311") + D("0.25") + D("0.12") * D("0.99") <= 1 < D("0.6311") + D("0.25") + D("0.13") * D("0.99")
    # the rung against its bid: two ticks above it, it is cancelled and sent again one tick under; the
    # bid falling to it changes nothing
    assert log[6]["cancelled"] == [(UP, D("0.12"), D("0.40"))] and log[6]["placed"] == []
    assert log[7]["placed"] == [(UP, D("0.12"), D("0.37"))] and log[8]["rules"] == ["R3_HOLD"]
    assert log[9]["cancelled"] == [(UP, D("0.12"), D("0.37"))] and log[10]["placed"] == [(UP, D("0.12"), D("0.42"))]
    # one-sided with the completions out of reach: the room for them is kept, no further rung
    assert [row["why"] for row in log[11:13]] == [
        {"R2": "ABOVE_COMPLETION_CAP", "R3": "LIMIT:EXPOSURE_CAP_AFTER_COMPLETION"}] * 2
    assert log[13]["placed"] == [(DOWN, D("0.12"), D("0.57"))] and log[14]["placed"] == [(DOWN, D("0.50"), D("0.46"))]
    assert log[15]["rules"] == ["R2_KEEP"] and log[15]["cancelled"] == []
    # every lot is completed, and the rules go on: the next pair, as large as the retention rule allows
    assert log[16]["want"] == [(UP, "0.54", "0.02", "ACCUM_2S"), (DOWN, "0.43", "0.02", "ACCUM_2S")]
    placed = [x[3] for row in log for x in row["want"] if (x[0], D(x[2]), D(x[1])) in row["placed"]]
    assert placed.count("LADDER_RUNG") == 4 and placed.count("COMPLEMENT") == 3
    for row in log:
        pend = [dict(side=s, qty=q_, price=p) for s, q_, p in row["own"]]
        low, unmatched = worst_case(row["fills"], pend)
        assert unmatched <= LIMITS["unmatched_usd"] and low >= -LIMITS["window_loss_usd"]
        assert all(sum(1 for o in row["own"] if o[0] == s) <= 1 for s in (UP, DOWN))
        # THE PRICE RULE on every step: an order placed is exactly one tick under its own bid
        up = D(row["book"][0])
        assert all(p == (up if s == UP else 1 - D(row["book"][1])) - C for s, _q, p in row["placed"])


EXHAUST = CYCLE + [(".50", ".51"), (".47", ".48"), (".40", ".41"), (".37", ".38"), (".45", ".46"), (".52", ".53")]


def test_repeated_reversals_to_exhaustion_leave_every_lot_completable():
    """The same reversals, then more of them. At every step the room for the completion of every
    open lot is kept; what ends the cycling is the retention rule and the gross cap, by name."""
    log = walk(EXHAUST)
    for row in log:
        assert covered(row), row["book"]
        assert completes(row["fills"]), row["book"]
    assert len(log) == 23
    # the pair sent at 0.55: UP 0.54 fills as the price falls; its DOWN leg is then 6 ticks under its
    # bid and 0.48 does not complete a 0.54 lot at 0.99: withdrawn
    assert log[17]["cancelled"] == [(DOWN, D("0.02"), D("0.43"))]
    assert log[17]["why"] == {"R2": "WITHDRAWN:ABOVE_COMPLETION_CAP", "R3": "LIMIT:RETENTION"}
    for row in log[17:]:
        assert row["want"] == [] and row["own"] == [] and row["fills"] == log[17]["fills"]
    assert [row["why"]["R3"] for row in log[18:]] == [
        "LIMIT:RETENTION", "LIMIT:EXPOSURE_CAP_AFTER_COMPLETION", "LIMIT:EXPOSURE_CAP_AFTER_COMPLETION",
        "LIMIT:RETENTION", "NOT_A_STEP_BELOW_CHEAPEST_LOT"]
    q, c, rows = inventory(log[-1]["fills"])
    assert SR.lots(rows)["open"] == [(D("0.02"), D("0.54"))]
    assert (q[UP], q[DOWN], c[UP] + c[DOWN]) == (D("1.03"), D("1.01"), D("0.9907"))
    assert (q[UP] - D("0.9907"), q[DOWN] - D("0.9907")) == (D("0.0393"), D("0.0193"))


def test_a_walk_that_ends_one_sided_keeps_its_lots_completable():
    """The second dip, then no reversal: the opening lot and a rung are still open at the end. No
    completion bid rests (the other side's bid is far above both lots' prices) and no rung has taken
    the room their completions need."""
    log = walk(CYCLE[:10] + [(".30", ".31"), (".20", ".21"), (".10", ".11"), (".03", ".04")])
    for row in log:
        assert covered(row) and completes(row["fills"]), row["book"]
    last = log[-1]
    assert SR.lots(inventory(last["fills"])[2])["open"] == [(D("0.50"), D("0.49")), (D("0.12"), D("0.29"))]
    assert last["own"] == [] and last["want"] == []
    assert [row["why"] for row in log[11:]] == [
        {"R2": "ABOVE_COMPLETION_CAP", "R3": "LIMIT:EXPOSURE_CAP_AFTER_COMPLETION"}] * 3
    q, c, _ = inventory(last["fills"])
    assert c[UP] + c[DOWN] == D("0.6659")
    assert D("0.6659") + D("0.50") * D("0.50") + D("0.12") * D("0.70") <= 1      # both completions fit


def test_a_thin_first_profit_leaves_no_room_for_another_pair():
    """Stated as it is: after a first pair at 0.99 (+0.005 on 0.50) the unchanged STRICT 0.5 retention
    keeps 0.0025, and no 0.01 pair near 0.50 fits in the other 0.0025. A floor of +0.015 admits 0.01."""
    want, tr = ask([(UP, ".5", ".49"), (DOWN, ".5", ".50")], book=(".48", ".49"))
    assert want == [] and tr["why"]["R1"] == "LIMIT:RETENTION"
    want, tr = ask([(UP, ".5", ".49"), (DOWN, ".5", ".48")], book=(".48", ".49"))
    assert legs(want) == [(UP, "0.47", "0.01", "ACCUM_2S"), (DOWN, "0.50", "0.01", "ACCUM_2S")]


# ------------------------------------------------------------------------------ the distance bound

def mirror(fills=(), own=(), book=None):
    """the same state with UP and DOWN exchanged."""
    flip = {UP: DOWN, DOWN: UP}
    return ([(flip[s], q, u) for s, q, u in fills], [(flip[s], q, p) for s, q, p in own],
            None if book is None else (str(1 - D(book[1])), str(1 - D(book[0]))))


#: (fills, resting orders): an unfilled pair, one leg of it, a second leg, a second leg and a pair
#: remainder, a rung, a completion bid beside a rung, a balanced position, flat
STATES = [
    ([], [(UP, ".5", ".49"), (DOWN, ".5", ".48")]),
    ([], [(DOWN, ".5", ".48")]),
    ([(DOWN, ".5", ".61")], [(UP, ".5", ".36")]),
    ([(DOWN, ".5", ".61")], [(UP, ".5", ".31")]),
    ([(DOWN, ".2", ".62")], [(UP, ".5", ".36"), (DOWN, ".3", ".62")]),
    ([(DOWN, ".5", ".62")], [(DOWN, ".18", ".50")]),
    ([(DOWN, ".5", ".62")], [(UP, ".5", ".36"), (DOWN, ".18", ".50")]),
    ([(DOWN, ".5", ".62")], []),
    ([(DOWN, ".5", ".61"), (UP, ".5", ".36")], []),
    ([], []),
]
BOOKS = [(D(b) / 100, D(b + w) / 100) for b in range(2, 97) for w in (1, 3) if b + w < 100]


def test_assess_is_a_distance_and_a_confirmed_rest_and_nothing_else():
    """One resting order against the fresh bid of its side."""
    assert SR.assess(None, D(".36"), 60) == ("BOOK_STALE", None)   # no bid: the distance is unknown
    for bid_, d in ((".12", -24), (".24", -12), (".36", 0), (".37", 1)):
        for rested in (None, 0, 2, 3, 600):                        # inside: whatever the timer says
            assert SR.assess(D(bid_), D(".36"), rested) == ("INSIDE", d)
    for bid_, d in ((".38", 2), (".39", 3), (".48", 12), (".60", 24)):
        assert SR.assess(D(bid_), D(".36"), None) == ("UNCONFIRMED", d)
        assert SR.assess(D(bid_), D(".36"), 0) == SR.assess(D(bid_), D(".36"), 2.999) == ("WITHIN_REST", d)
        assert SR.assess(D(bid_), D(".36"), 3) == SR.assess(D(bid_), D(".36"), 600) == ("OUTSIDE", d)


@pytest.mark.parametrize("state", range(len(STATES)))
def test_every_new_order_is_exactly_one_tick_under_its_bid_and_no_order_rests_deeper(state):
    """THE RULE, on every book (bids 0.02 to 0.96, spreads of one and three ticks), with and without
    the opening recovery, in both phases: an order of the wanted set is either a resting order at its
    own price, inside the bound, or exactly one tick under the fresh bid of its side. A resting order
    outside the bound is never wanted at its price. Nothing else is ever proposed."""
    fills, own = STATES[state]
    seen = set()
    for book in BOOKS:
        bid = {UP: book[0], DOWN: 1 - book[1]}
        for recovery_open in (False, True):
            for t in (60, 215):
                want, tr = ask(fills, own, book, t=t, recovery_open=recovery_open)
                shape_ok(want)
                mine = {s: D(p) for s, _q, p in own}
                for w in want:
                    kept = mine.get(w["side"]) == w["price"]
                    assert kept or w["price"] == bid[w["side"]] - C, (book, w)
                    if kept:
                        assert int((bid[w["side"]] - w["price"]) / C) <= SR.BEHIND_TICKS, (book, w)
                for r in tr["resting"]:
                    assert (r["then"] == "KEPT") <= (r["behind_ticks"] <= SR.BEHIND_TICKS), (book, r)
                    seen.add((r["verdict"], r["then"]))
                assert all(w["price"] + D(tr["u_min"]) <= 1 for w in want if w["kind"] == "COMPLEMENT")
    if own:
        assert ("INSIDE", "KEPT") in seen and {v for v, _ in seen} == {"INSIDE", "OUTSIDE"}


@pytest.mark.parametrize("state", range(len(STATES)))
def test_both_sides_are_treated_alike(state):
    fills, own = STATES[state]
    flip = {UP: DOWN, DOWN: UP}
    for book in BOOKS[::7]:
        for recovery_open in (False, True):
            a, tra = ask(fills, own, book, recovery_open=recovery_open)
            mf, mo, mb = mirror(fills, own, book)
            b, trb = ask(mf, mo, mb, recovery_open=recovery_open)
            assert sorted(legs(a)) == sorted((flip[s], p, q, k) for s, p, q, k in legs(b)), book
            assert tra["why"] == trb["why"]
            assert sorted((r["side"], r["behind_ticks"], r["then"]) for r in tra["resting"]) == sorted(
                (flip[r["side"]], r["behind_ticks"], r["then"]) for r in trb["resting"])


@pytest.mark.parametrize("ticks", [12, 24])
def test_a_12_and_a_24_tick_move_under_an_unfilled_pair(ticks):
    """UP 0.39 / DOWN 0.58 resting, sent on 0.40 / 0.41. One side's bid alone falling away leaves both
    where they are. The whole book moving 12 / 24 ticks, either way, puts one leg outside the bound
    and its replacement beside the other leg above 1.00: both are withdrawn, and the pair is sent
    again, one tick under each new bid, once nothing rests."""
    own = [(UP, ".5", ".39"), (DOWN, ".5", ".58")]
    held = [(UP, "0.39", "0.5", "OPEN_2S"), (DOWN, "0.58", "0.5", "OPEN_2S")]
    assert legs(ask(own=own, book=(".40", ".41"))[0]) == held
    assert legs(ask(own=own, book=(D(40 - ticks) / 100, ".41"))[0]) == held        # the UP bid alone falls
    assert legs(ask(own=own, book=(".40", D(41 + ticks) / 100))[0]) == held        # the DOWN bid alone falls
    for move in (ticks, -ticks):
        book = (D(40 + move) / 100, D(41 + move) / 100)
        want, tr = ask(own=own, book=book)
        assert want == [] and tr["pair"] == "WITHDRAWN" and tr["why"]["R1"] == "NO_PAIR_WITHIN_BOUND"
        assert sorted((r["behind_ticks"], r["verdict"], r["then"]) for r in tr["resting"]) == [
            (1 - ticks, "INSIDE", "WITHDRAWN"), (1 + ticks, "OUTSIDE", "WITHDRAWN")]
        want, tr = ask(book=book)                                 # the next step, nothing resting
        up, down = book[0] - C, 1 - book[1] - C
        if max(up, down) * D(".50") <= LIMITS["unmatched_usd"]:    # else the unmatched limit refuses the pair
            assert legs(want) == [(UP, str(up), "0.50", "OPEN_2S"), (DOWN, str(down), "0.50", "OPEN_2S")]
        else:
            assert want == [] and tr["why"]["R1"] == "LIMIT:UNMATCHED"
        for rested in (None, 2.9):                                # not before REST_S of confirmed rest
            assert legs(ask(own=own, book=book, rested=rested)[0]) == held


@pytest.mark.parametrize("fills,own,side,bid0", [
    ([(DOWN, ".5", ".33")], [(UP, ".5", ".39")], UP, 40),         # the opening's second leg
    ([(UP, ".5", ".25")], [(DOWN, ".5", ".39")], DOWN, 40),
    ([(DOWN, ".5", ".70")], [(DOWN, ".1", ".39")], DOWN, 40),     # a rung
    ([(UP, ".5", ".70")], [(UP, ".1", ".39")], UP, 40),
])
@pytest.mark.parametrize("ticks", [12, 24])
def test_a_12_and_a_24_tick_move_against_and_towards_a_resting_order(fills, own, side, bid0, ticks):
    """A resting order at 0.39, one tick under its bid. The bid falls 12 / 24 ticks: it stays, at its
    price. The bid rises 12 / 24 ticks: it goes, and what is wanted on its side afterwards is one
    tick under the new bid or nothing."""
    def book(cents):                                              # the book whose `side` bid is `cents`
        return (D(cents) / 100, D(cents + 1) / 100) if side == UP else (1 - D(cents + 1) / 100, 1 - D(cents) / 100)
    order = next((s, D(q), D(p)) for s, q, p in own if s == side)
    want, tr = ask(fills, own, book(bid0 - ticks))
    assert [(w["side"], w["qty"], w["price"]) for w in want if w["side"] == side] == [order]
    assert next(r for r in tr["resting"] if r["side"] == side)["behind_ticks"] == 1 - ticks
    want, tr = ask(fills, own, book(bid0 + ticks))
    mine = next(r for r in tr["resting"] if r["side"] == side)
    assert (mine["verdict"], mine["behind_ticks"]) == ("OUTSIDE", 1 + ticks)
    after = [w["price"] for w in want if w["side"] == side]
    assert mine["then"] == ("REPLACED" if after else "WITHDRAWN")
    assert after in ([], [D(bid0 + ticks - 1) / 100])
    for rested in (None, 0, 2.9):                                 # never before REST_S of confirmed rest
        want, tr = ask(fills, own, book(bid0 + ticks), rested=rested)
        assert [(w["side"], w["qty"], w["price"]) for w in want if w["side"] == side] == [order]
        mine = next(r for r in tr["resting"] if r["side"] == side)
        assert mine["then"] == "KEPT" and mine["verdict"] == ("UNCONFIRMED" if rested is None else "WITHIN_REST")


def test_the_timer_alone_never_cancels_and_never_acts_early():
    lot, own = [(DOWN, ".5", ".61")], [(UP, ".5", ".36")]
    kept = [(UP, "0.36", "0.5", "COMPLEMENT")]
    for rested in (None, 0, 1, 2, 3, 4, 5, 30, 120, 290):          # at the bid, one tick under it, above it
        for book in ((".36", ".37"), (".37", ".38"), (".20", ".21")):
            assert legs(ask(lot, own, book, recovery_open=True, rested=rested)[0]) == kept
    for rested, acts in ((None, False), (0, False), (2, False), (2.99, False), (3, True), (5, True), (290, True)):
        want, tr = ask(lot, own, (".38", ".39"), recovery_open=True, rested=rested)   # two ticks under
        assert legs(want) == ([(UP, "0.37", "0.50", "COMPLEMENT")] if acts else kept), rested
        assert tr["resting"][0]["rested_s"] == (None if rested is None else float(rested))


def test_the_rest_time_and_the_distance_are_the_two_module_constants(monkeypatch):
    lot, own = [(DOWN, ".5", ".61")], [(UP, ".5", ".35")]
    assert (SR.BEHIND_TICKS, SR.REST_S) == (1, 3)
    for rest_s in (2, 3, 4, 5):
        monkeypatch.setattr(SR, "REST_S", rest_s)
        for rested in (1.9, 2, 2.9, 3, 3.9, 4, 4.9, 5):
            want, _ = ask(lot, own, (".37", ".38"), recovery_open=True, rested=rested)
            assert legs(want)[0][1] == ("0.36" if rested >= rest_s else "0.35"), (rest_s, rested)
    monkeypatch.setattr(SR, "REST_S", 3)
    monkeypatch.setattr(SR, "BEHIND_TICKS", 2)                    # the labelled alternative, never the rule
    assert legs(ask(lot, own, (".37", ".38"), recovery_open=True)[0])[0][1] == "0.35"   # two ticks: stays
    assert legs(ask(lot, own, (".38", ".39"), recovery_open=True)[0])[0][1] == "0.37"   # three: one under


def test_a_cap_conflict_on_any_rule_sends_nothing_deeper(monkeypatch):
    """Where bid - TICK breaks a rule's own bound or a limit, that side gets NO order: never the
    same order at a lower price."""
    # rule 1, the pair cap: 0.49 + 0.48 + four cents of fees is above 1.00
    want, tr = ask(fee=D(".02"))
    assert want == [] and tr["why"]["R1"] == "ABOVE_BREAK_EVEN" and tr["open_prices"] == {UP: "0.49", DOWN: "0.48"}
    # rule 1, the unmatched limit: 0.50 x 0.89 is above 0.40
    want, tr = ask(book=(".90", ".91"))
    assert want == [] and tr["why"]["R1"] == "LIMIT:UNMATCHED"
    # rule 1, the gross cap
    want, tr = ask(cap="0.40")
    assert want == [] and tr["why"]["R1"] == "LIMIT:EXPOSURE_CAP"
    # rule 1, retention after a thin profit
    want, tr = ask([(UP, ".5", ".49"), (DOWN, ".5", ".50")], book=(".48", ".49"))
    assert want == [] and tr["why"]["R1"] == "LIMIT:RETENTION"
    # rule 2, the completion cap: with a lot at 0.61 only 0.38 or less completes it
    lot = [(DOWN, ".5", ".61")]
    for own in ([], [(UP, ".5", ".36")], [(UP, ".5", ".31")]):
        want, tr = ask(lot, own, (".51", ".52"), recovery_open=True)
        assert want == [] and tr["why"]["R2"].endswith("ABOVE_COMPLETION_CAP")
    # rule 2, a limit: the side limit leaves no room for the completion at bid - TICK
    tight = dict(LIMITS, side_usd=D("0.10"))
    want, tr = ask([(DOWN, ".1", ".61")], [], (".39", ".40"), limits=tight, recovery_open=True)
    assert legs(want) == [(UP, "0.38", "0.10", "COMPLEMENT")]
    want, tr = ask([(DOWN, ".5", ".20")], [], (".79", ".80"), limits=tight, recovery_open=True)
    assert all(w["price"] == D(".78") for w in want) and sum(w["qty"] * w["price"] for w in want) <= D("0.10")
    # rule 3: a step under the lot, the unmatched limit, the gross cap, retention
    lot = [(DOWN, ".5", ".62")]
    want, tr = ask(lot, [], (".40", ".41"))
    assert want == [] and tr["why"]["R3"] == "NOT_A_STEP_BELOW_CHEAPEST_LOT"
    want, tr = ask([(DOWN, ".5", ".79")], [], (".30", ".31"))     # 0.395 unmatched already
    assert want == [] and tr["why"]["R3"] == "LIMIT:UNMATCHED"
    want, tr = ask(lot, [], (".48", ".49"), cap="0.50")
    assert want == [] and tr["why"]["R3"].startswith("LIMIT:EXPOSURE_CAP")
    monkeypatch.setenv(BUDGET, "0.05")
    want, tr = ask(LOSS_PAIR + [(DOWN, ".1", ".50")], [], (".60", ".61"))
    assert want == [] and tr["why"] == {"R2": "ABOVE_COMPLETION_CAP", "R3": "LIMIT:RETENTION"}


def test_a_stale_or_missing_book_sends_nothing_and_cancels_nothing():
    for fills, own in STATES:
        want, tr = ask(fills, own, None)
        assert sorted((w["side"], w["qty"], w["price"]) for w in want) == sorted(
            (s, D(q), D(p)) for s, q, p in own), (fills, own)
        assert all((r["verdict"], r["behind_ticks"], r["then"]) == ("BOOK_STALE", None, "KEPT")
                   for r in tr["resting"]) and len(tr["resting"]) == len(own)


# ------------------------------------------------------------------------------ opening loss, retention

LOSS_PAIR = [(DOWN, ".5", ".61"), (UP, ".5", ".41")]              # a recovered opening at 1.02: -0.01


def test_accumulation_continues_after_a_small_opening_loss(monkeypatch):
    want, tr = ask(LOSS_PAIR, book=(".48", ".49"))
    assert legs(want) == [(UP, "0.47", "0.50", "ACCUM_2S"), (DOWN, "0.50", "0.50", "ACCUM_2S")]
    assert tr["matched"] == "0.5" and tr["unmatched"] == "0" and "R1" not in tr["why"]
    # the last package's loss-opening budget, as configured (read by the retention check, not here)
    monkeypatch.setenv(BUDGET, "0.05")
    want, tr = ask(LOSS_PAIR, book=(".48", ".49"))
    assert legs(want) == [(UP, "0.47", "0.10", "ACCUM_2S"), (DOWN, "0.50", "0.10", "ACCUM_2S")]
    low, _ = worst_case(LOSS_PAIR, want)
    assert low == D("-0.06") and low >= D("-0.01") - D("0.05")     # at most the budget under the -0.01
    # one leg fills, the price falls: the rung is sized inside the same budget
    after = LOSS_PAIR + [(DOWN, ".1", ".50")]
    want, tr = ask(after, [(UP, ".1", ".47")], (".48", ".49"))
    assert legs(want) == [(UP, "0.47", "0.1", "COMPLEMENT")] and tr["why"]["R3"] == "COMPLETION_AVAILABLE"
    assert tr["legs"][0]["rule"] == "R2_KEEP"                     # one tick under its bid: it keeps its price
    want, tr = ask(after, [(UP, ".1", ".47")], (".60", ".61"))    # the budget is in use: no rung, and the
    assert want == [] and tr["why"] == {"R2": "WITHDRAWN:ABOVE_COMPLETION_CAP", "R3": "LIMIT:RETENTION"}
    want, tr = ask(after, [], (".50", ".51"))                     # second leg comes back with its price
    assert legs(want) == [(UP, "0.49", "0.10", "COMPLEMENT")]
    monkeypatch.setenv(BUDGET, "0.02")
    want, tr = ask(LOSS_PAIR, book=(".48", ".49"))
    assert legs(want) == [(UP, "0.47", "0.04", "ACCUM_2S"), (DOWN, "0.50", "0.04", "ACCUM_2S")]


@pytest.mark.parametrize("pair,size,keep", [
    ([(DOWN, ".5", ".61"), (UP, ".5", ".36")], "0.01", "0.0075"),   # floor +0.015
    ([(DOWN, ".5", ".50"), (UP, ".5", ".30")], "0.10", "0.05"),     # floor +0.10
    ([(DOWN, ".5", ".30"), (UP, ".5", ".30")], "0.20", "0.10"),     # floor +0.20
])
def test_positive_floor_adds_keep_half_the_high_water_and_do_not_stop(pair, size, keep):
    want, tr = ask(pair, book=(".48", ".49"))
    assert legs(want) == [(UP, "0.47", size, "ACCUM_2S"), (DOWN, "0.50", size, "ACCUM_2S")]
    low, _ = worst_case(pair, want)
    q, c, _ = inventory(pair)
    floor = min(q.values()) - c[UP] - c[DOWN]
    assert low >= min(floor / 2, floor) == D(keep)                 # the reserved worst case keeps half
    assert low < floor                                            # ... and the add is not refused for profit
    bigger = D(size) + C                                          # one grid step more would break it
    over = [dict(w, qty=bigger) for w in want]
    assert worst_case(pair, over)[0] < D(keep)


def test_no_profit_ceiling():
    """A large locked profit never stops the rules: the next pair is still proposed."""
    rich = [(DOWN, ".5", ".10"), (UP, ".5", ".10")]               # floor +0.40
    want, tr = ask(rich, book=(".48", ".49"))
    assert legs(want) == [(UP, "0.47", "0.40", "ACCUM_2S"), (DOWN, "0.50", "0.40", "ACCUM_2S")]


# ------------------------------------------------------------------------------ purity

def test_same_inputs_same_output_and_inputs_untouched():
    fills = [(DOWN, ".5", ".62"), (UP, ".2", ".30")]
    qty, cost, rows = inventory(fills)
    args = dict(qty=qty, cost=cost, fills=rows, pending=[], own=[(UP, D(".3"), D(".36"))], inflight=[],
                book={"bid": D(".48"), "ask": D(".49")}, t_in_window_s=100, cfg=CFG, dcfg=DCFG,
                limits=LIMITS, cap_usd=D("1.00"), fee=Z, open_qty=D(".50"), recovery_open=False)
    before = copy.deepcopy(args)
    first = SR.propose(**args)
    assert args == before
    assert all(SR.propose(**copy.deepcopy(args)) == first for _ in range(5))


def test_module_reads_no_environment_clock_or_chance_and_holds_no_state():
    code = " ".join(tok.string for tok in tokenize.generate_tokens(io.StringIO(inspect.getsource(SR)).readline)
                    if tok.type == tokenize.NAME).lower()
    for word in ("os", "environ", "getenv", "time", "datetime", "random", "open", "global", "nonlocal"):
        assert word not in code.split(), word
    for part in ("probab", "forecast", "predict", "score", "model"):
        assert part not in code, part
    imported = {n for n, v in vars(SR).items() if inspect.ismodule(v)}
    assert imported == {"DI", "W"}
    names = {n for n, v in vars(SR).items() if not n.startswith("__") and not callable(v)
             and not inspect.ismodule(v)}
    assert all(re.fullmatch(r"[A-Z0-9_]+", n) for n in names)     # constants only
    assert (SR.TICK, SR.OPEN_PAIR_MAX, SR.COMPLETE_PAIR_MAX, SR.LADDER_STEP) == (
        D("0.01"), D("1.00"), D("0.99"), D("0.05"))
    assert (SR.BEHIND_TICKS, SR.REST_S) == (1, 3)


def test_unreadable_inputs_propose_nothing():
    qty, cost, rows = inventory([(DOWN, ".5", ".62")])
    base = dict(qty=qty, cost=cost, fills=rows, pending=[], own=[], inflight=[],
                book={"bid": D(".48"), "ask": D(".49")}, t_in_window_s=100, cfg=CFG, dcfg=DCFG,
                limits=LIMITS, cap_usd=D("1.00"), fee=Z, open_qty=D(".50"), recovery_open=False)
    for bad in (dict(fills=[]), dict(t_in_window_s=None), dict(qty={UP: Z}), dict(fee=None)):
        want, ptr = SR.propose(**dict(base, **bad))
        assert want == [] and ptr[SR.KEY]["why"], bad


# ------------------------------------------------------------------------------ independent review 8042368962

#: the review's cancel race as the ledger holds it: order rows in creation order (side, price), and
#: the fills in the order they happened (row, quantity): the opening's UP leg fills last
RACE_ROWS = [(UP, ".36"), (DOWN, ".61"), (DOWN, ".50")]
RACE_FILLS = [(1, ".50"), (2, ".19"), (0, ".50")]
#: (order rows, fills as they happened) for the ledger properties
LEDGER_CASES = [
    (RACE_ROWS, RACE_FILLS),
    (RACE_ROWS, [(1, ".50"), (2, ".19"), (0, ".20")]),                                # 0.20 of the leg
    ([(DOWN, ".61"), (UP, ".41"), (UP, ".47"), (DOWN, ".50")], [(0, ".50"), (1, ".50"), (3, ".10")]),
    ([(UP, ".49"), (DOWN, ".48"), (UP, ".39"), (DOWN, ".60"), (UP, ".29")],
     [(0, ".50"), (2, ".39"), (3, ".39"), (4, ".12")]),
    ([(UP, ".30"), (DOWN, ".55"), (UP, ".20")], [(2, ".10"), (1, ".50"), (0, ".50")]),
]


def rows_of(orders, arrivals):
    """what the state reader hands over: one entry per order row that has filled, in creation order,
    with the row's total, whatever order and in however many parts its fills arrived."""
    total = [Z] * len(orders)
    for i, q in arrivals:
        total[i] += D(str(q))
    return [(s, str(q), p) for (s, p), q in zip(orders, total) if q > 0]


def by_hand(fills):
    """Independent of the module, one 0.01 contract at a time, in the order given: a contract pairs
    with the cheapest open contract of the other side, else it is open. -> (side, {unit cost: qty})."""
    held = {UP: [], DOWN: []}
    for s, q, p in fills:
        other = held[DOWN if s == UP else UP]
        for _ in range(int(D(str(q)) * 100)):
            if other:
                other.remove(min(other))
            else:
                held[s].append(D(str(p)))
    side = UP if held[UP] else DOWN if held[DOWN] else None
    return side, {u: D(held[side].count(u)) / 100 for u in set(held[side])} if side else {}


def open_cost(fills):
    return sum((q * u for u, q in by_hand(fills)[1].items()), Z)


def lots_view(held):
    out = {}
    for q, u in held["open"]:
        out[u] = out.get(u, Z) + q
    return held["side"], out


@pytest.mark.parametrize("orders,happened", LEDGER_CASES)
def test_the_lot_ledger_is_a_function_of_the_order_rows(orders, happened):
    """THE convention: the ledger is built from the order rows (per-order totals, creation order). So
    any order of arrival of the same fills, any split of a fill into partial deltas, and reading the
    same rows again (a restart) give the same rows, hence identical lots, caps and proposals."""
    import itertools
    rows = rows_of(orders, happened)
    parts = [(i, x) for i, q in happened for x in (D(".01"), D(str(q)) - D(".01"))]
    views = [rows_of(orders, v) for v in itertools.permutations(happened)]
    views += [rows_of(orders, parts), rows_of(orders, list(reversed(parts))), rows_of(orders, sorted(parts, key=str))]
    assert all(v == rows for v in views)
    held = SR.lots(inventory(rows)[2])
    assert lots_view(held) == by_hand(rows)
    assert held == SR.lots(inventory(rows)[2]) == SR.lots(copy.deepcopy(inventory(rows)[2]))   # read again
    for book in ((".37", ".38"), (".48", ".49"), (".59", ".60"), (".20", ".21")):
        for t in (60, 215):
            first = ask(rows, book=book, t=t)
            assert all(ask(v, book=book, t=t) == first for v in views[:3])


def test_review_cancel_race_under_the_convention():
    """Review finding 2, stated as it is. Rows in creation order: UP 0.50 at 0.36 (the opening's
    second leg), DOWN 0.50 at 0.61, the rung DOWN 0.19 at 0.50. The UP leg filled LAST, as its cancel
    arrived. The ledger books it at its own row, so it pairs with its original partner (0.97) and
    leaves 0.19 DOWN open at 0.50, completion cap 0.49: an UP bid is sent one tick under an UP bid
    of 0.49 or 0.50, and none above. The fills in the order they happened would leave 0.19 at 0.61
    (cap 0.38); that is NOT what the ledger records. The payoffs are the same either way."""
    rows = rows_of(RACE_ROWS, RACE_FILLS)
    assert rows == [(UP, "0.50", ".36"), (DOWN, "0.50", ".61"), (DOWN, "0.19", ".50")]
    held = SR.lots(inventory(rows)[2])
    assert held["side"] == DOWN and held["open"] == [(D("0.19"), D("0.5"))]
    assert [(p["qty"], p["cost"]) for p in held["pairs"]] == [(D("0.50"), D("0.97"))]
    for up_bid, px in ((".49", "0.48"), (".50", "0.49"), (".51", None), (".60", None)):
        want, tr = ask(rows, book=(up_bid, str(D(up_bid) + C)))
        assert tr["completion_cap"] == "0.49"
        assert [x for x in legs(want) if x[0] == UP] == ([(UP, px, "0.19", "COMPLEMENT")] if px else [])
    in_time = [(DOWN, ".50", ".61"), (DOWN, ".19", ".50"), (UP, ".50", ".36")]
    assert by_hand(in_time) == (DOWN, {D(".61"): D("0.19")}) and by_hand(rows) == (DOWN, {D(".50"): D("0.19")})
    q, c, _ = inventory(rows)
    assert (q[UP] - c[UP] - c[DOWN], q[DOWN] - c[UP] - c[DOWN]) == (D("-0.08"), D("0.11"))
    # WHILE THE CANCEL IS UNCONFIRMED the leg's fill is not settled: nothing is priced on either side
    before = rows_of(RACE_ROWS, RACE_FILLS[:2])
    for up_bid in (".30", ".48", ".49"):
        want, tr = ask(before, book=(up_bid, str(D(up_bid) + C)), inflight=[(UP, D(".50"), D(".36"), Z)])
        assert want == [] and tr["why"] == {"R2": "CANCEL_IN_FLIGHT", "R3": "CANCEL_IN_FLIGHT"}


def test_no_order_is_priced_while_a_cancel_is_unconfirmed():
    """Review finding 2. An order whose cancel is requested and not confirmed can still fill, so the
    ledger is not settled: no completion bid, no rung and no opening leg is priced. Resting orders are
    held at their own prices or withdrawn, and the refusal is named."""
    fly = [(UP, D(".30"), D(".36"), Z)]                           # 0.30 of the opening's UP leg, cancel sent
    lot = [(DOWN, ".50", ".61"), (UP, ".20", ".36")]
    want, tr = ask(lot, book=(".30", ".31"), inflight=fly)         # 0.29 would complete at 0.90
    assert want == [] and tr["why"] == {"R2": "CANCEL_IN_FLIGHT", "R3": "CANCEL_IN_FLIGHT"}
    assert [(r["verdict"], r["then"]) for r in tr["resting"]] == [("CANCEL_IN_FLIGHT", "CANCEL_IN_FLIGHT")]
    assert legs(ask(lot, book=(".30", ".31"))[0]) == [(UP, "0.29", "0.30", "COMPLEMENT")]   # once it is confirmed
    # a completion bid outside the bound goes; nothing is named in its place while the cancel is open
    want, tr = ask(lot, [(UP, ".10", ".25")], (".30", ".31"), inflight=fly)
    assert want == [] and tr["why"]["R2"] == "WITHDRAWN:CANCEL_IN_FLIGHT"
    assert tr["resting"][0]["verdict"] == "OUTSIDE" and tr["resting"][0]["then"] == "WITHDRAWN"
    # inside the bound it keeps its own price (nothing new is priced)
    want, tr = ask(lot, [(UP, ".10", ".29")], (".30", ".31"), inflight=fly)
    assert legs(want) == [(UP, "0.29", "0.10", "COMPLEMENT")] and tr["legs"][0]["rule"] == "R2_KEEP"
    # flat, an opening pair resting with one leg outside the bound: both stay, no leg is re-priced
    pair = [(UP, ".50", ".36"), (DOWN, ".50", ".61")]
    want, tr = ask([], pair, (".40", ".41"), inflight=[(DOWN, D(".08"), D(".45"), Z)])
    assert legs(want) == [(UP, "0.36", "0.50", "OPEN_2S"), (DOWN, "0.61", "0.50", "OPEN_2S")]
    assert tr["why"] == {"R1": "CANCEL_IN_FLIGHT"} and {x["rule"] for x in tr["legs"]} == {"R1_HOLD"}
    assert legs(ask([], pair, (".40", ".41"))[0])[0] == (UP, "0.39", "0.50", "OPEN_2S")     # confirmed: replaced
    want, tr = ask([], book=(".40", ".41"), inflight=fly)          # flat: no opening
    assert want == [] and tr["why"] == {"R1": "CANCEL_IN_FLIGHT"}


#: review finding 3: DOWN 0.50 at 0.62 and 0.18 at 0.50, UP 0.18 at 0.36; UP 0.59 / 0.60
REVIEW_3 = [(DOWN, ".50", ".62"), (DOWN, ".18", ".50"), (UP, ".18", ".36")]


def hand_bound(fills):
    """Independent of the module, one 0.01 contract at a time: the dearest contracts of the side that
    holds more, as many as it holds more."""
    units = {UP: [], DOWN: []}
    for s, q, p in fills:
        units[s] += [D(str(p))] * int(D(str(q)) * 100)
    heavy = UP if len(units[UP]) > len(units[DOWN]) else DOWN
    n = abs(len(units[UP]) - len(units[DOWN]))
    return sum(sorted(units[heavy], reverse=True)[:n], Z) / 100


def test_review_open_lot_cost_is_checked_exactly_beside_the_average_cost_check():
    """Review finding 3. The hard checks price the unmatched quantity at the heavy side's AVERAGE cost:
    a 0.24 DOWN rung at 0.39 passes them (0.397 against 0.40). On the ledger the open lots with that
    rung filled are 0.50 at 0.62 and 0.24 at 0.39: 0.4036. The proposer now checks the ledger as well
    and sizes the rung DOWN to 0.23 (0.3997), the largest that fits; no limit is changed."""
    qty, cost, rows = inventory(REVIEW_3)
    rung = lambda x: [(DOWN, D(x), D(".39"), Z)]                   # noqa: E731
    assert DI.set_ok(qty, cost, rung(".24"), rows, DCFG, LIMITS)["ok"]             # the existing checks pass it
    assert open_cost(REVIEW_3 + [(DOWN, ".24", ".39")]) == D("0.4036") > LIMITS["unmatched_usd"]
    want, tr = ask(REVIEW_3, book=(".59", ".60"))
    assert legs(want) == [(DOWN, "0.39", "0.23", "LADDER_RUNG")]
    # the full 0.50 breaks the average-cost check; 0.24 is refused by the exact check alone
    assert tr["sized_down"] == [{"from": "0.50", "to": "0.23", "breach": ["UNMATCHED"], "bound": [SR.OPEN_LOT_COST]}]
    assert open_cost(REVIEW_3 + [(DOWN, ".23", ".39")]) == D("0.3997")
    # FOLLOW-UP: the rung is a NEW order (the newest row), so the exact check is exact and binds; the
    # attribution-free bound is not asked of it (it would allow 0.18 only: 0.19 -> 0.4039)
    bound = lambda x: SR.dearest_open(inventory(REVIEW_3 + [(DOWN, x, ".39")])[2])   # noqa: E731
    assert [bound(x) for x in (".18", ".19", ".23", ".24")] == [D("0.40"), D("0.4039"), D("0.4195"), D("0.4234")]
    assert hand_bound(REVIEW_3 + [(DOWN, ".19", ".39")]) == D("0.4039")
    # a resting 0.24 rung at that price is no longer held: the refusal is named apart from "UNMATCHED"
    want, tr = ask(REVIEW_3, [(DOWN, ".24", ".39")], (".59", ".60"))
    assert want == [] and tr["dropped"] == [{"legs": ["R3_HOLD"], "breach": [SR.OPEN_LOT_COST]}]
    assert tr["resting"][0]["then"] == "WITHDRAWN" and SR.OPEN_LOT_COST != "UNMATCHED"


def test_every_wanted_set_leaves_open_lots_within_the_unmatched_limit_on_every_fill_subset():
    """Review finding 3, by enumeration and independent of the module: for each ledger, book and
    order with an unconfirmed cancel, with any subset of the wanted and outstanding orders filled in
    full (booked after the rows already filled), the open lots cost no more than the unmatched limit."""
    import itertools
    seen = 0
    states = [rows_of(o, h) for o, h in LEDGER_CASES] + [REVIEW_3, [(DOWN, ".50", ".61")],
                                                  [(UP, ".50", ".45"), (UP, ".20", ".33")], []]
    for fills in states:
        for b in range(4, 96, 3):
            for fly in ([], [(UP, D(".10"), D(".30"), Z)], [(DOWN, D(".10"), D(".30"), Z)]):
                want, tr = ask(fills, book=(D(b) / 100, D(b + 1) / 100), inflight=fly)
                orders = [(s, str(q), str(px)) for s, q, px, _ in fly]
                orders += [(w["side"], str(w["qty"]), str(w["price"])) for w in want]
                for n in range(len(orders) + 1):
                    for sub in itertools.combinations(orders, n):
                        assert open_cost(list(fills) + list(sub)) <= LIMITS["unmatched_usd"], (fills, b, sub)
                        if any(o in sub for o in orders[:len(fly)]):   # an old row: wherever it stands
                            assert hand_bound(list(fills) + list(sub)) <= LIMITS["unmatched_usd"], (fills, b, sub)
                        for turn in itertools.permutations(sub):       # new rows, in either order
                            assert open_cost(list(fills) + list(turn)) <= LIMITS["unmatched_usd"], (fills, b, turn)
                seen += bool(want)
    assert seen > 100


#: FOLLOW-UP 1798148722. Order rows in creation order: DOWN 0.50 at 0.62 (filled), a DOWN rung 0.50 at
#: 0.50 (RESTING), then an UP completion 0.30 at 0.36 that filled after the rung was placed.
HELD_ROWS = [(DOWN, ".62"), (DOWN, ".50"), (UP, ".36")]
HELD_FILLED = [(0, ".50"), (2, ".30")]


def test_a_held_order_whose_row_precedes_a_later_fill_is_bounded_whatever_the_attribution():
    """The gap in the exact check. The rung rests; its row stands BEFORE the UP row that filled later.
    The proposer is handed the filled rows only (DOWN 0.50 at 0.62, UP 0.30 at 0.36: 0.20 open at
    0.62) and books a fill of the rung AFTER them: open 0.20 at 0.62 + 0.50 at 0.50 = 0.374, inside
    0.40, and the existing average-cost check passes too (0.392). But when the rung does fill, the
    ledger books it at its own row: the UP 0.30 then pairs with the rung (the cheaper lot) and the
    next read leaves 0.50 at 0.62 + 0.20 at 0.50 = 0.41 open, over the limit. The bound sees 0.41
    without knowing any row's place, and the held rung is withdrawn (`OPEN_LOT_BOUND`)."""
    now = rows_of(HELD_ROWS, HELD_FILLED)
    after = rows_of(HELD_ROWS, HELD_FILLED + [(1, ".50")])        # the rung filled: the rows as the ledger has them
    assert after == [(DOWN, "0.50", ".62"), (DOWN, "0.50", ".50"), (UP, "0.30", ".36")]
    qty, cost, rows = inventory(now)
    rung = [(DOWN, D(".50"), D(".50"), Z)]
    assert DI.set_ok(qty, cost, rung, rows, DCFG, LIMITS)["ok"]                    # the existing checks pass
    assert open_cost(now + [(DOWN, ".50", ".50")]) == D("0.374") <= LIMITS["unmatched_usd"]   # booked last
    assert open_cost(after) == D("0.41") > LIMITS["unmatched_usd"]                 # booked at its own row
    held = SR.lots(inventory(after)[2])
    assert sum(q * u for q, u in held["open"]) == D("0.41") == hand_bound(after)
    assert SR.dearest_open(inventory(after)[2]) == D("0.41")
    want, tr = ask(now, [(DOWN, ".50", ".50")], (".48", ".49"))   # DOWN bid 0.51: the rung is inside the bound
    assert tr["resting"][0]["verdict"] == "INSIDE" and tr["why"]["R2"] == "ABOVE_COMPLETION_CAP"
    assert want == [] and tr["dropped"] == [{"legs": ["R3_HOLD"], "breach": [SR.OPEN_LOT_BOUND]}]
    assert tr["resting"][0]["then"] == "WITHDRAWN"
    # a rung the bound allows is held as before: 0.38 at 0.50 leaves at most 0.50 at 0.62 + 0.08 at 0.50
    want, tr = ask(now, [(DOWN, ".38", ".50")], (".48", ".49"))
    assert legs(want) == [(DOWN, "0.50", "0.38", "LADDER_RUNG")] and tr["legs"][0]["rule"] == "R3_HOLD"
    assert hand_bound(now + [(DOWN, ".38", ".50")]) == D("0.35")
    # the bound prices nothing: lots and caps are the convention's
    assert tr["lots"] == [["0.20", "0.62"]] and tr["completion_cap"] == "0.37"


def test_no_place_of_a_row_leaves_dearer_lots_open_than_the_bound():
    """Why the bound needs no attribution: with the same filled rows in ANY order, the convention
    never leaves more cost open than the heavy side's dearest unmatched contracts, and some order
    leaves exactly that (the bound is tight, not a looser stand-in). By hand, apart from the module."""
    import itertools
    for orders, arrivals in LEDGER_CASES + [(HELD_ROWS, HELD_FILLED + [(1, ".50")])]:
        rows = rows_of(orders, arrivals)
        top = hand_bound(rows)
        assert SR.dearest_open(inventory(rows)[2]) == top
        costs = [open_cost(list(perm)) for perm in itertools.permutations(rows)]
        assert max(costs) == top
        assert all(sum(q * u for q, u in SR.lots(inventory(list(perm))[2])["open"]) <= top
                   for perm in itertools.permutations(rows))


def test_every_returned_set_is_within_the_limit_wherever_a_resting_row_stands():
    """By hand, apart from the module: for each ledger, book and resting order of ours, and for every
    fill subset of the set the proposer returns, the open lots cost no more than the unmatched limit
    in EVERY ledger the next read can show: a leg that is already resting booked at any place among
    the filled rows, new legs after all of them in either order. The bound is asked only of subsets
    that hold a resting order, and it is what holds this (it refuses sets the exact check passes)."""
    import itertools
    states = [rows_of(o, h) for o, h in LEDGER_CASES] + [
        REVIEW_3, rows_of(HELD_ROWS, HELD_FILLED), [(DOWN, ".50", ".61")], [(UP, ".50", ".45"), (UP, ".20", ".33")]]
    kept = named = arrangements = 0
    for fills in states:
        for b in range(6, 94, 4):
            book = (D(b) / 100, D(b + 1) / 100)
            at = {UP: book[0] - C, DOWN: 1 - book[1] - C}         # one tick under each side's bid
            for own in ([], [(UP, ".10")], [(DOWN, ".10")], [(UP, ".30")], [(DOWN, ".30")], [(DOWN, ".50")],
                        [(UP, ".50")], [(UP, ".50"), (DOWN, ".50")]):
                resting = [(s, q, str(at[s])) for s, q in own]
                want, tr = ask(fills, resting, book)
                named += SR.OPEN_LOT_BOUND in str(tr.get("dropped")) + str(tr.get("sized_down"))
                legs_ = [(w["side"], str(w["qty"]), str(w["price"])) for w in want]
                old = [any(s == sd and D(px) == D(p) for s, _, p in resting) for sd, _, px in legs_]
                kept += any(old)
                for n in range(1, len(legs_) + 1):
                    for pick in itertools.combinations(range(len(legs_)), n):
                        first = [legs_[k] for k in pick if old[k]]
                        new = [legs_[k] for k in pick if not old[k]]
                        for places in itertools.product(range(len(fills) + 1), repeat=len(first)):
                            rows = list(fills)
                            for row, place in sorted(zip(first, places), key=lambda x: -x[1]):
                                rows.insert(place, row)
                            for turn in itertools.permutations(new):
                                arrangements += 1
                                assert open_cost(rows + list(turn)) <= LIMITS["unmatched_usd"], (
                                    fills, b, own, rows, turn)
    assert kept > 100 and named > 10 and arrangements > 1000
