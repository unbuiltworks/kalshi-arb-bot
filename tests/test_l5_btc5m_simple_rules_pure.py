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
        open_qty=".50", fee=Z, limits=LIMITS, cap="1.00"):
    qty, cost, rows = inventory(fills)
    want, ptr = SR.propose(
        qty=qty, cost=cost, fills=rows, pending=list(pending),
        own=[(s, D(str(q)), D(str(p))) for s, q, p in own], inflight=list(inflight),
        book=None if book is None else {"bid": D(str(book[0])), "ask": D(str(book[1]))},
        t_in_window_s=t, cfg=CFG, dcfg=DCFG, limits=limits, cap_usd=D(cap), fee=fee,
        open_qty=None if open_qty is None else D(open_qty), recovery_open=recovery_open)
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


def test_resting_pair_is_held_at_the_same_prices_until_a_bid_moves_two_ticks():
    own = [(UP, ".50", ".49"), (DOWN, ".50", ".48")]
    for book in ((".50", ".51"), (".51", ".52"), (".49", ".50")):   # each bid within one tick
        want, tr = ask(own=own, book=book)
        assert legs(want) == [(UP, "0.49", "0.50", "OPEN_2S"), (DOWN, "0.48", "0.50", "OPEN_2S")], book
        assert [x["rule"] for x in tr["legs"]] == ["R1_HOLD"] * 2
    for book in ((".52", ".53"), (".48", ".49")):                 # two ticks: both cancelled, priced later
        want, tr = ask(own=own, book=book)
        assert want == [] and tr["why"]["R1"] == "PAIR_REQUOTE"
    want, tr = ask(own=own[:1])                                   # one leg alone, nothing filled
    assert want == [] and tr["why"]["R1"] == "LONE_LEG"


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
    want, tr = ask(after, book=(".80", ".81"), t=220)
    assert legs(want) == [(UP, "0.63", "0.25", "COMPLEMENT")] and tr["u_min"] == "0.36"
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
    want, tr = ask(fills, book=(".07", ".08"), t=215)             # DOWN ask 0.93
    assert legs(want) == [(DOWN, "0.79", "0.10", "COMPLEMENT")]
    assert all(w["price"] + D(".20") <= SR.COMPLETE_PAIR_MAX for w in want)


# ------------------------------------------------------------------------------ rule 2 keep / requote

def test_a_resting_completion_is_priced_again_only_for_a_cheaper_lot():
    """A resting completion bid keeps its place. It moves only when the cheapest lot's completion price
    is a full ladder step above it (a rung has filled) and the new price is two ticks or more higher."""
    lot = [(DOWN, ".5", ".62")]
    for book in ((".37", ".38"), (".30", ".31"), (".48", ".49"), (".60", ".61")):
        want, tr = ask(lot, [(UP, ".5", ".36")], book, recovery_open=True)
        assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")] and tr["legs"][0]["rule"] == "R2_KEEP"
    # 01:40Z: the opening's second leg (0.61 + 0.36 = 0.97) is never re-priced after the first fill,
    # wherever the book goes, with the recovery open or handed over
    for cents in range(2, 97):
        for recovery_open in (True, False):
            want, tr = ask([(DOWN, ".5", ".61")], [(UP, ".5", ".36")], (D(cents) / 100, D(cents + 1) / 100),
                           recovery_open=recovery_open)
            assert legs(want)[0] == (UP, "0.36", "0.5", "COMPLEMENT") and "requote" not in tr, cents
            assert tr["legs"][0]["rule"] == "R2_KEEP"
    # a rung has filled (DOWN 0.18 at 0.50): its completion price 0.49 is a step above the resting 0.36
    two = [(DOWN, ".5", ".61"), (DOWN, ".18", ".50")]
    want, tr = ask(two, [(UP, ".5", ".36")], (".54", ".55"))
    assert legs(want)[0] == (UP, "0.49", "0.18", "COMPLEMENT")     # the new lot's price, the new lot's size
    assert tr["requote"] == {"side": UP, "from": "0.36", "to": "0.49"} and tr["legs"][0]["rule"] == "R2_COMPLETE"
    want, tr = ask(two, [(UP, ".5", ".36")], (".39", ".40"))      # never through the ask: 0.39
    assert legs(want)[0] == (UP, "0.39", "0.18", "COMPLEMENT")
    want, tr = ask(two, [(UP, ".5", ".36")], (".37", ".38"))      # fresh min(0.49, 0.37): one tick, stays
    assert legs(want)[0] == (UP, "0.36", "0.5", "COMPLEMENT") and "requote" not in tr
    want, tr = ask(lot, [(UP, ".5", ".39")], (".48", ".49"))      # 0.62 + 0.39 > 1.00: never kept
    assert (UP, "0.39", "0.5", "COMPLEMENT") not in legs(want) and tr["why"]["R2"] == "RESTING_ABOVE_BREAK_EVEN"
    want, tr = ask(lot, [(UP, ".5", ".36")], None, recovery_open=True)   # no book: a passing bid stays
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")]


def test_other_outstanding_order_freezes_the_set():
    own = [(UP, ".5", ".36")]
    want, tr = ask([(DOWN, ".5", ".62")], own, (".48", ".49"), pending=[(UP, D(".1"), D(".40"), Z)])
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")] and tr["why"]["ALL"] == "OTHER_ORDER_OUTSTANDING"


# ------------------------------------------------------------------------------ rule 3

def test_rung_only_when_completion_is_unavailable_a_step_below_and_recovery_is_over():
    lot = [(DOWN, ".5", ".62")]
    want, tr = ask(lot, [(UP, ".5", ".36")], (".48", ".49"), recovery_open=True)
    assert tr["why"]["R3"] == "OPENING_RECOVERY_OPEN" and all(w["side"] == UP for w in want)
    want, tr = ask(lot, [(UP, ".5", ".36")], (".36", ".37"))      # bid_L 0.36 <= 0.37: completion available
    assert tr["why"]["R3"] == "COMPLETION_AVAILABLE"
    want, tr = ask(lot, [(UP, ".5", ".36")], (".40", ".41"))      # DOWN bid 0.59: rung 0.58 > 0.57
    assert tr["why"]["R3"] == "NOT_A_STEP_BELOW_CHEAPEST_LOT"
    want, tr = ask(lot, [(UP, ".5", ".36")], (".48", ".49"))      # DOWN bid 0.51: rung 0.50
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT"), (DOWN, "0.50", "0.18", "LADDER_RUNG")]
    assert [x["rule"] for x in tr["legs"]] == ["R2_KEEP", "R3_RUNG"]
    want, tr = ask(lot, [(UP, ".5", ".36")], (".48", ".49"), t=210)
    assert tr["why"]["R3"] == "COMPLETION_ONLY_PHASE" and all(w["side"] == UP for w in want)


def test_room_left_for_a_rung_by_a_half_contract_opening():
    """The owner's question: unmatched 0.40, exposure 1.00, a 0.50 opening leg filled at 0.62.
    Unmatched room 0.40 - 0.31 = 0.09 -> 0.18 contracts at 0.50 (0.09), 0.36 at 0.25 (0.09)."""
    lot = [(DOWN, ".5", ".62")]
    for book, rung in (((".48", ".49"), (DOWN, "0.50", "0.18", "LADDER_RUNG")),
                       ((".73", ".74"), (DOWN, "0.25", "0.36", "LADDER_RUNG")),
                       ((".89", ".90"), (DOWN, "0.09", "0.50", "LADDER_RUNG"))):
        want, _ = ask(lot, [(UP, ".5", ".36")], book)
        assert legs(want)[1] == rung, book
        assert D(rung[1]) * D(rung[2]) + D(".31") <= LIMITS["unmatched_usd"]
    want, tr = ask([(DOWN, ".5", ".80")], [], (".28", ".29"))     # 0.40 already unmatched: no room
    assert all(w["kind"] != "LADDER_RUNG" for w in want) and tr["why"]["R3"].startswith("LIMIT:")


def test_resting_rung_is_held_then_requoted():
    lot = [(DOWN, ".5", ".62")]
    own = [(UP, ".5", ".36"), (DOWN, ".18", ".50")]
    want, tr = ask(lot, own, (".49", ".50"))                      # DOWN bid 0.50: within one tick
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT"), (DOWN, "0.50", "0.18", "LADDER_RUNG")]
    assert [x["rule"] for x in tr["legs"]] == ["R2_KEEP", "R3_HOLD"]
    want, tr = ask(lot, own, (".55", ".56"))                      # DOWN bid 0.44: two ticks or more
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT")] and tr["why"]["R3"] == "RUNG_REQUOTE"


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
    want, tr = ask(part, [(UP, ".5", ".36"), (DOWN, ".3", ".62")], (".37", ".38"), recovery_open=True)
    assert legs(want) == [(UP, "0.36", "0.5", "COMPLEMENT"), (DOWN, "0.62", "0.3", "LADDER_RUNG")]
    assert [x["rule"] for x in tr["legs"]] == ["R2_KEEP", "R1_HOLD"]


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
    # one rung (0.36 at 0.43) used the room 0.40 - 0.245; from then on the unmatched limit refuses even
    # the smallest rung, with the rung alone filled. It is reported under the name of the check that
    # runs first (the rung and its completion together).
    assert [row["why"].get("R3") for row in log[4:16]] == ["LIMIT:UNMATCHED_AFTER_COMPLETION"] * 12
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
         (".36", ".37"), (".41", ".42"), (".52", ".53"), (".53", ".54")]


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
    """Through the module: with nothing resting and the other side's ask out of reach, every open lot,
    cheapest first, is bid for in full at its completion price, down to no open lot."""
    fills = list(fills)
    for _ in range(20):
        held = SR.lots(inventory(fills)[2])
        if held["side"] is None:
            return True
        qty_, unit = min(held["open"], key=lambda x: x[1])
        book = (".02", ".03") if held["side"] == UP else (".97", ".98")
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
        (UP, "0.12", "0.40"), (DOWN, "0.12", "0.59"),             # second cycle: 0.99
        (DOWN, "0.50", "0.50")]                                   # the whole opening lot: 0.99
    held = SR.lots(inventory(fills)[2])
    assert [(str(p["qty"]), p["cost"]) for p in held["pairs"]] == [
        ("0.39", D(".99")), ("0.12", D(".99")), ("0.50", D(".99"))]
    assert all(p["cost"] <= SR.COMPLETE_PAIR_MAX for p in held["pairs"])
    assert held["open"] == [] and held["side"] is None            # every lot completed, none twice
    q, c, _ = inventory(fills)
    matched_profit = sum(p["qty"] * (1 - p["cost"]) for p in held["pairs"])
    assert matched_profit == D("0.0101") and held["matched"] == q[UP] == q[DOWN] == D("1.01")
    assert matched_profit == min(q.values()) - (c[UP] + c[DOWN])
    assert c[UP] + c[DOWN] == D("0.9999")
    assert (q[UP] - D("0.9999"), q[DOWN] - D("0.9999")) == (D("0.0101"), D("0.0101"))
    # a filled rung moves the completion bid up to the new lot's price, and the fill pairs with that lot
    assert log[3]["cancelled"] == [(DOWN, D("0.50"), D("0.48"))] and log[3]["want"] == [
        (DOWN, "0.60", "0.39", "COMPLEMENT")]
    assert log[4]["placed"] == [(DOWN, D("0.39"), D("0.60"))]
    after = SR.lots(inventory(log[5]["fills"])[2])
    assert after["pairs"] == [{"qty": D("0.39"), "cost": D("0.99")}] and after["open"] == [(D("0.50"), D("0.49"))]
    # the second rung is sized so the opening lot can still be completed: 0.6311 spent, 0.25 kept for
    # the opening lot, 0.99 a contract for the rung and its completion -> 0.12 (counting the rung
    # without its completion gives 0.29, and then the opening lot cannot be completed in full)
    assert log[5]["want"] == [(DOWN, "0.50", "0.50", "COMPLEMENT"), (UP, "0.40", "0.12", "LADDER_RUNG")]
    assert D("0.6311") + D("0.25") + D("0.12") * D("0.99") <= 1 < D("0.6311") + D("0.25") + D("0.13") * D("0.99")
    placed = [x[3] for row in log for x in row["want"] if (x[0], D(x[2]), D(x[1])) in row["placed"]]
    assert placed.count("LADDER_RUNG") == 2 and placed.count("COMPLEMENT") == 4
    for row in log:
        pend = [dict(side=s, qty=q_, price=p) for s, q_, p in row["own"]]
        low, unmatched = worst_case(row["fills"], pend)
        assert unmatched <= LIMITS["unmatched_usd"] and low >= -LIMITS["window_loss_usd"]
        assert all(sum(1 for o in row["own"] if o[0] == s) <= 1 for s in (UP, DOWN))


EXHAUST = CYCLE + [(".50", ".51"), (".47", ".48"), (".40", ".41"), (".37", ".38"), (".45", ".46"), (".52", ".53")]


def test_repeated_reversals_to_exhaustion_leave_every_lot_completable():
    """The same reversals, then more of them. At every step every open lot has its completion bid
    resting or the room for it kept; what ends the cycling is the gross cap, by name."""
    log = walk(EXHAUST)
    for row in log:
        assert covered(row), row["book"]
        assert completes(row["fills"]), row["book"]
    # one-sided, room for the completions only: no further rung
    assert [row["why"] for row in log[9:14]] == [{"R3": "LIMIT:EXPOSURE_CAP_AFTER_COMPLETION"}] * 5
    assert all(row["own"] == [(DOWN, D("0.50"), D("0.50"))] for row in log[9:14])
    # every lot completed: 0.9999 of the 1.00 cap is spent, and no further pair fits
    assert len(log) == 22 and len(log[14:]) == 8
    for row in log[14:]:
        assert row["want"] == [] and row["own"] == [] and row["why"] == {"R1": "LIMIT:EXPOSURE_CAP"}
        assert row["fills"] == log[14]["fills"]
    q, c, rows = inventory(log[-1]["fills"])
    assert SR.lots(rows)["open"] == [] and q[UP] == q[DOWN] == D("1.01") and c[UP] + c[DOWN] == D("0.9999")
    assert (q[UP] - D("0.9999"), q[DOWN] - D("0.9999")) == (D("0.0101"), D("0.0101"))


def test_a_walk_that_ends_one_sided_keeps_its_lot_completable():
    """The second dip, then no reversal: the opening lot is still open at the end, its completion bid
    is still resting in full, and no rung has taken its room."""
    log = walk(CYCLE[:10] + [(".30", ".31"), (".20", ".21"), (".10", ".11"), (".03", ".04")])
    for row in log:
        assert covered(row) and completes(row["fills"]), row["book"]
    last = log[-1]
    assert SR.lots(inventory(last["fills"])[2])["open"] == [(D("0.50"), D("0.49"))]
    assert last["own"] == [(DOWN, D("0.50"), D("0.50"))] and last["rules"] == ["R2_KEEP"]
    assert [row["why"] for row in log[10:]] == [{"R3": "LIMIT:EXPOSURE_CAP_AFTER_COMPLETION"}] * 4
    q, c, _ = inventory(last["fills"])
    assert c[UP] + c[DOWN] == D("0.7499") and D("0.7499") + D("0.25") <= 1      # the lot's completion fits


def test_a_thin_first_profit_leaves_no_room_for_another_pair():
    """Stated as it is: after a first pair at 0.99 (+0.005 on 0.50) the unchanged STRICT 0.5 retention
    keeps 0.0025, and no 0.01 pair near 0.50 fits in the other 0.0025. A floor of +0.015 admits 0.01."""
    want, tr = ask([(UP, ".5", ".49"), (DOWN, ".5", ".50")], book=(".48", ".49"))
    assert want == [] and tr["why"]["R1"] == "LIMIT:RETENTION"
    want, tr = ask([(UP, ".5", ".49"), (DOWN, ".5", ".48")], book=(".48", ".49"))
    assert legs(want) == [(UP, "0.47", "0.01", "ACCUM_2S"), (DOWN, "0.50", "0.01", "ACCUM_2S")]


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
    want, tr = ask(after, [(UP, ".1", ".47")], (".60", ".61"))    # the budget is in use: no rung
    assert legs(want) == [(UP, "0.47", "0.1", "COMPLEMENT")] and tr["why"]["R3"] == "LIMIT:RETENTION"
    assert tr["legs"][0]["rule"] == "R2_KEEP"                     # the second leg keeps its price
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
    assert (SR.TICK, SR.OPEN_PAIR_MAX, SR.COMPLETE_PAIR_MAX, SR.REQUOTE_TICKS, SR.LADDER_STEP) == (
        D("0.01"), D("1.00"), D("0.99"), 2, D("0.05"))


def test_unreadable_inputs_propose_nothing():
    qty, cost, rows = inventory([(DOWN, ".5", ".62")])
    base = dict(qty=qty, cost=cost, fills=rows, pending=[], own=[], inflight=[],
                book={"bid": D(".48"), "ask": D(".49")}, t_in_window_s=100, cfg=CFG, dcfg=DCFG,
                limits=LIMITS, cap_usd=D("1.00"), fee=Z, open_qty=D(".50"), recovery_open=False)
    for bad in (dict(fills=[]), dict(t_in_window_s=None), dict(qty={UP: Z}), dict(fee=None)):
        want, ptr = SR.propose(**dict(base, **bad))
        assert want == [] and ptr[SR.KEY]["why"], bad
