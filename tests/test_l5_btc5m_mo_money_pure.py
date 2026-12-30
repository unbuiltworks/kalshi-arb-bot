"""BTC5m MO MONEY: the pure proposer (src/l5_btc5m_mo_money.py).

No venue, no ledger, no clock, no environment. Research scale (gross 200,
downside 150) unless a test tightens it. Every book, history and fill here
is synthetic; no number is a result of anything.
"""
import inspect
import itertools
from decimal import Decimal as D

import pytest

from src import l5_btc5m_mo_money as MM

UP, DOWN = "UP", "DOWN"
Z, C = D(0), D("0.01")
RISING = [(0, ".30", ".31"), (5, ".33", ".34"), (10, ".36", ".37"), (15, ".40", ".41")]
FLAT_HIST = [(0, ".40", ".41"), (5, ".40", ".41"), (10, ".40", ".41"), (15, ".40", ".41")]


def cfg(**kw):
    import json
    out = MM.config(json.dumps(dict({"signal": "BOOK", "entry_qty": 100, "add_qty": 50, "max_side_qty": 300}, **kw)))
    assert isinstance(out, dict), out
    return out


def inventory(fills):
    qty, cost, rows = {UP: Z, DOWN: Z}, {UP: Z, DOWN: Z}, []
    for side, q, unit in fills:
        q, c = D(str(q)), D(str(q)) * D(str(unit))
        qty[side] += q
        cost[side] += c
        rows.append((side, q, c))
    return qty, cost, rows


def ask(fills=(), own=(), book=(".40", ".41"), t=20, hist=RISING, pending=(), inflight=(), fee=Z, conf=None,
        cap=None, limits=None, guard=None, rested=60, ref=None, fill_t=None):
    qty, cost, rows = inventory(fills)
    rested = list(rested) if isinstance(rested, (list, tuple)) else [rested] * len(own)
    want, ptr = MM.propose(
        qty=qty, cost=cost, fills=rows, pending=list(pending),
        own=[(s, D(str(q)), D(str(p))) for s, q, p in own], inflight=list(inflight),
        book=None if book is None else {"bid": D(book[0]), "ask": D(book[1])},
        t_in_window_s=t, cfg=conf or cfg(), fee=fee, cap_usd=cap, limits=limits, guard=guard, rested=rested,
        hist=None if hist is None else [(a, D(b), D(c)) for a, b, c in hist], ref=ref, fill_t=fill_t)
    return want, ptr[MM.KEY]


def pay(d):
    return {k: D(v) for k, v in d.items()}


def legs(want):
    return [(w["side"], str(w["price"]), str(w["qty"]), w["kind"]) for w in want]


def shape_ok(want):
    for w in want:
        assert set(w) == {"side", "price", "qty", "post_only", "kind"} and w["post_only"] is True
        assert D("0.01") <= w["price"] <= D("0.99") and w["kind"] in MM.KINDS and w["qty"] > 0
    assert all(sum(1 for w in want if w["side"] == s) <= 1 for s in (UP, DOWN))


def worst_floor(fills, orders):
    """brute force over every subset of `orders` filled in full: the lowest settlement payoff."""
    qty, cost, _ = inventory(fills)
    low = None
    for mask in range(1 << len(orders)):
        q, c = dict(qty), dict(cost)
        for i, w in enumerate(orders):
            if mask >> i & 1:
                q[w["side"]] += w["qty"]
                c[w["side"]] += w["qty"] * w["price"]
        pay = min(q[UP], q[DOWN]) - c[UP] - c[DOWN]
        low = pay if low is None else min(low, pay)
    return low


# ------------------------------------------------------------------------------ configuration

def test_defaults_parse_and_bounds_fail_closed():
    assert MM.config(None) == MM.DEFAULTS and MM.config("") == MM.DEFAULTS and MM.config("  ") == MM.DEFAULTS
    assert MM.config("{") == MM.INVALID and MM.config("[]") == MM.INVALID
    assert MM.config('{"nope": 1}') == MM.INVALID
    assert MM.config('{"stage_adds": true}') == MM.INVALID
    assert MM.config('{"signal": "MAGIC"}') == MM.INVALID
    assert MM.config('{"entry_max_px": 1.5}') == MM.INVALID
    assert MM.config('{"downside_usd": "NaN"}') == MM.INVALID
    assert MM.config('{"open_from_s": 100, "no_new_after_s": 50}') == MM.INVALID
    assert MM.config('{"pair_ceiling": 0.80, "pair_ceiling_max": 0.73}') == MM.INVALID
    assert MM.config('{"entry_qty": 10, "max_side_qty": 5}') == MM.INVALID
    assert MM.config('{"min_qty": 1, "entry_qty": 0.5, "add_qty": 1}') == MM.INVALID
    got = MM.config('{"pair_ceiling": "0.71", "cover": "FIXED"}')
    assert got["pair_ceiling"] == D("0.71") and got["signal"] == "EITHER"
    for k in MM.DEFAULTS:
        assert k in MM.BOUNDS or k in MM.ENUMS


def test_pure_module_reads_nothing():
    src = inspect.getsource(MM).replace(MM.__doc__, "")
    assert "import os" not in src and "os.environ" not in src and "os.getenv" not in src
    assert "L5_" not in src and "import datetime" not in src and "import time" not in src


def test_config_invalid_proposes_nothing_and_holds_nothing():
    want, tr = ask(own=[(UP, "10", ".40")], conf=MM.INVALID)
    assert want == [] and tr["why"]["ALL"] == "CONFIG_INVALID"


# ------------------------------------------------------------------------------ entries

def test_flat_book_each_side_is_judged_alone_never_a_forced_pair():
    want, tr = ask()
    shape_ok(want)
    assert legs(want) == [(UP, "0.40", "100.00", MM.K_ENTRY)]
    s = tr["sides"]
    assert s[UP]["decision"] == MM.ENTRY and s[UP]["signal"]["why"] == "BOOK_LEAD"
    assert s[DOWN]["decision"] == MM.SKIP and s[DOWN]["why"] == "PRICE_ABOVE_ENTRY_MAX"
    assert pay(s[UP]["payoff_after_fill"]) == {UP: D("60"), DOWN: D("-40")}
    assert D(tr["worst_reserved_after"]) == D("-40") and D(tr["gross_after"]) == D("40")


def test_no_momentum_no_entry_and_history_short_fails_closed():
    assert ask(hist=FLAT_HIST)[1]["sides"][UP]["why"] == "NO_SIGNAL:NO_MOMENTUM"
    assert ask(hist=[(20, ".30", ".31")])[1]["sides"][UP]["why"] == "NO_SIGNAL:HISTORY_SHORT"
    assert ask(hist=None)[1]["sides"][UP]["why"] == "NO_SIGNAL:HISTORY_SHORT"
    assert ask(hist=[(30, ".30", ".31")])[1]["sides"][UP]["why"] == "NO_SIGNAL:HISTORY_NOT_CAUSAL"
    assert ask(conf=cfg(signal="NONE"))[1]["sides"][UP]["why"] == "NO_SIGNAL:SIGNAL_OFF"


def test_reference_signal_modes():
    ref = {"p_up": D(".48"), "age_s": D("0.5")}            # lead over the 0.405 mid: 7.5c
    want, tr = ask(conf=cfg(signal="REF"), ref=ref, hist=FLAT_HIST)
    assert legs(want) == [(UP, "0.40", "100.00", MM.K_ENTRY)] and tr["sides"][UP]["signal"]["why"] == "REF_LEAD"
    assert ask(conf=cfg(signal="REF"), ref=dict(ref, p_up=D(".42")), hist=FLAT_HIST)[1]["sides"][UP]["why"] == "NO_SIGNAL:NO_LEAD"
    assert ask(conf=cfg(signal="REF"), ref=dict(ref, age_s=D("5")), hist=FLAT_HIST)[1]["sides"][UP]["why"] == "NO_SIGNAL:REFERENCE_STALE"
    assert ask(conf=cfg(signal="REF"), ref=None)[1]["sides"][UP]["why"] == "NO_SIGNAL:NO_REFERENCE"
    assert ask(conf=cfg(signal="REF"), ref={"p_up": "1.5", "age_s": 0})[1]["sides"][UP]["why"] == "NO_SIGNAL:REFERENCE_UNREADABLE"
    falling = [(0, ".44", ".45"), (10, ".42", ".43"), (15, ".40", ".41")]
    assert ask(conf=cfg(signal="REF"), ref=ref, hist=falling)[1]["sides"][UP]["why"] == "NO_SIGNAL:MOVING_AGAINST"
    # EITHER: a stale reference falls back to the book
    tr = ask(conf=cfg(signal="EITHER"), ref=dict(ref, age_s=D("5")))[1]["sides"][UP]
    assert tr["decision"] == MM.ENTRY and tr["signal"]["why"] == "BOOK_LEAD" and tr["signal"]["ref_why"] == "REFERENCE_STALE"


def test_entry_timing_and_price_mode():
    assert ask(t=3)[1]["sides"][UP]["why"] == "BEFORE_OPEN_FROM"
    assert ask(t=275)[1]["sides"][UP]["why"] == "COMPLETE_ONLY_PHASE"
    want, tr = ask(t=292)
    assert want == [] and tr["why"]["ALL"] == "PAST_WITHDRAW_TIME"
    want, _ = ask(conf=cfg(price_mode="BELOW_BID"))
    assert legs(want) == [(UP, "0.39", "100.00", MM.K_ENTRY)]
    # the other side can enter too, on its own signal and price
    want, tr = ask(book=(".49", ".51"), hist=[(0, ".40", ".46"), (10, ".40", ".46"), (15, ".49", ".51")])
    assert legs(want) == [(UP, "0.49", "100.00", MM.K_ENTRY)]
    assert tr["sides"][DOWN]["why"] == "NO_SIGNAL:NO_MOMENTUM"


def test_the_two_sides_cannot_both_carry_the_signal_in_one_step():
    """The mids of the two sides sum to one, so a book lead for one is a lag for the other, and a
    reference lead likewise: this mode never opens a pair in one step. Both sides are still judged."""
    hist = [(0, ".30", ".70"), (10, ".30", ".70"), (15, ".45", ".55")]
    for conf, ref in ((cfg(entry_qty=50), None), (cfg(entry_qty=50, signal="REF"), {"p_up": ".55", "age_s": 0})):
        want, tr = ask(book=(".45", ".55"), hist=hist, conf=conf, ref=ref)
        assert len(want) <= 1 and set(tr["sides"]) == {UP, DOWN}
        assert all("decision" in tr["sides"][s] for s in (UP, DOWN))
        assert [tr["sides"][s]["decision"] for s in (UP, DOWN)].count(MM.ENTRY) <= 1


# ------------------------------------------------------------------------------ staged adds

def test_staged_add_rules():
    held = [(UP, 100, ".36")]
    book, hist = (".40", ".41"), RISING
    assert ask(held, book=book, hist=hist, fill_t=None)[1]["sides"][UP]["why"] == "LAST_FILL_TIME_UNKNOWN"
    assert ask(held, book=book, hist=hist, fill_t={UP: 20})[1]["sides"][UP]["why"] == "ADD_GAP_TOO_SOON"
    want, tr = ask(held, book=book, hist=hist, fill_t={UP: 10})
    assert legs(want) == [(UP, "0.40", "50.00", MM.K_ADD)] and tr["sides"][UP]["decision"] == MM.SAME_SIDE_ADD
    assert tr["sides"][UP]["last_fill_px"] == "0.36"
    # the bid must stand add_confirm_c above the last fill: 0.38 against 0.36 is not confirmed
    assert ask(held, book=(".38", ".39"), hist=hist, fill_t={UP: 10})[1]["sides"][UP]["why"] == "ADD_NOT_CONFIRMED"
    assert ask(held, book=book, hist=hist, fill_t={UP: 10}, conf=cfg(stage_adds="OFF"))[1]["sides"][UP]["why"] == "ADDS_OFF"
    # the side ceiling bounds the add
    want, tr = ask(held, book=book, hist=hist, fill_t={UP: 10}, conf=cfg(max_side_qty=120))
    assert legs(want) == [(UP, "0.40", "20.00", MM.K_ADD)]
    assert ask(held, book=book, hist=hist, fill_t={UP: 10}, conf=cfg(max_side_qty=100))[0] == []


# ------------------------------------------------------------------------------ covers

def test_cover_fixed_ceiling_locks_pairs_cheapest_first():
    held = [(UP, 100, ".40")]
    # DOWN at 1 - 0.71 = 0.29: pair 0.69 <= 0.73 -> LOCK_PAIR, sized to the lots
    want, tr = ask(held, book=(".70", ".71"), hist=FLAT_HIST, fill_t={UP: 5})
    assert legs(want) == [(DOWN, "0.29", "100.00", MM.K_LOCK)]
    d = tr["sides"][DOWN]
    assert d["decision"] == MM.LOCK_PAIR and pay(d["payoff_after_fill"]) == {UP: D("31.00"), DOWN: D("31.00")}
    assert d["worst_improves"] is True and tr["sides"][UP]["why"] == "PRICE_ABOVE_ENTRY_MAX"
    # DOWN at 0.34: pair 0.74 > 0.73 -> nothing on DOWN
    want, tr = ask(held, book=(".65", ".66"), hist=FLAT_HIST, fill_t={UP: 5})
    assert want == [] and tr["sides"][DOWN]["why"] == "ABOVE_CEILING"
    # two lots: only the cheap one completes within the ceiling
    want, tr = ask([(UP, 60, ".40"), (UP, 40, ".50")], book=(".65", ".66"), hist=FLAT_HIST, fill_t={UP: 5},
                   conf=cfg(pair_ceiling="0.75"))
    assert legs(want) == [(DOWN, "0.34", "60.00", MM.K_LOCK)]


def test_cover_reduce_gap_class_above_one():
    held = [(UP, 100, ".70")]
    conf = cfg(pair_ceiling="1.05", pair_ceiling_max="1.10")
    want, tr = ask(held, book=(".65", ".66"), hist=FLAT_HIST, fill_t={UP: 5}, conf=conf)
    assert legs(want) == [(DOWN, "0.34", "100.00", MM.K_REDUCE)]
    d = tr["sides"][DOWN]
    assert d["decision"] == MM.REDUCE_GAP and pay(d["payoff_after_fill"]) == {UP: D("-4.00"), DOWN: D("-4.00")}
    assert d["worst_improves"] is True
    assert worst_floor(held, want) == D("-70")     # not filled: the worst case is the standing one


def test_dynamic_ceiling_relief():
    held = [(UP, 100, ".40")]
    conf = cfg(cover="DYNAMIC", pair_ceiling="0.73", dyn_time_relief="0.10", pair_ceiling_max="0.90")
    # at t = 150: ceiling 0.73 + 0.05 = 0.78; DOWN at 0.37 -> pair 0.77
    want, tr = ask(held, book=(".62", ".63"), hist=FLAT_HIST, fill_t={UP: 5}, conf=conf, t=150)
    assert D(tr["ceiling"]) == D("0.78") and legs(want) == [(DOWN, "0.37", "100.00", MM.K_LOCK)]
    want, tr = ask(held, book=(".62", ".63"), hist=FLAT_HIST, fill_t={UP: 5}, conf=conf, t=30)
    assert D(tr["ceiling"]) == D("0.74") and want == []
    conf = cfg(cover="DYNAMIC", pair_ceiling="0.73", dyn_inventory_relief="0.30", pair_ceiling_max="0.90", downside_usd=100)
    _, tr = ask(held, book=(".62", ".63"), hist=FLAT_HIST, fill_t={UP: 5}, conf=conf, t=30)
    assert D(tr["ceiling"]) == D("0.85")                 # 40 of 100 downside open -> + 0.12


def test_reverse_needs_closable_gap_and_its_own_gate():
    held = [(UP, 100, ".40")]
    rising_down = [(0, ".80", ".81"), (10, ".80", ".81"), (15, ".70", ".71")]   # DOWN mid rose 0.10
    base = dict(fills=held, book=(".70", ".71"), hist=rising_down, fill_t={UP: 5})
    want, tr = ask(conf=cfg(reverse="OFF"), **base)
    assert legs(want) == [(DOWN, "0.29", "100.00", MM.K_LOCK)] and "signal" not in tr["sides"][DOWN]
    want, tr = ask(conf=cfg(reverse="ON", entry_qty=40), **base)
    assert legs(want) == [(DOWN, "0.29", "140.00", MM.K_REVERSE)]
    d = tr["sides"][DOWN]
    assert d["decision"] == MM.REVERSE and (d["cover_qty"], d["new_risk_qty"]) == ("100.00", "40")
    assert pay(d["payoff_after_fill"]) == {UP: D("19.40"), DOWN: D("59.40")}
    # the gap is not closable within the ceiling: no reversal, whatever the signal
    want, tr = ask(conf=cfg(reverse="ON"), fills=held, book=(".65", ".66"), hist=rising_down, fill_t={UP: 5})
    assert want == [] and tr["sides"][DOWN]["reverse_why"] == "GAP_NOT_CLOSABLE"
    # the new-risk part needs the entry price: DOWN at 0.29 passes; make entry_max_px 0.20 and it is a plain lock
    want, tr = ask(conf=cfg(reverse="ON", entry_max_px="0.20"), **base)
    assert legs(want) == [(DOWN, "0.29", "100.00", MM.K_LOCK)] and tr["sides"][DOWN]["reverse_why"] == "PRICE_ABOVE_ENTRY_MAX"
    # without a signal: a plain lock
    want, tr = ask(conf=cfg(reverse="ON"), fills=held, book=(".70", ".71"), hist=FLAT_HIST, fill_t={UP: 5})
    assert legs(want) == [(DOWN, "0.29", "100.00", MM.K_LOCK)] and tr["sides"][DOWN]["signal"]["ok"] is False


# ------------------------------------------------------------------------------ risk

def test_downside_bounds_every_fill_subset_and_sizes_down():
    conf = cfg(downside_usd=30)
    want, tr = ask(conf=conf)
    assert legs(want) == [(UP, "0.40", "75.00", MM.K_ENTRY)] and tr["sized_down"][0]["breach"] == [MM.DOWNSIDE]
    assert worst_floor([], want) == D("-30.00")
    # the caller's limits only tighten
    want, _ = ask(limits={"window_loss_usd": D("20")})
    assert legs(want) == [(UP, "0.40", "50.00", MM.K_ENTRY)]
    want, _ = ask(limits={"window_loss_usd": D("500")})
    assert legs(want) == [(UP, "0.40", "100.00", MM.K_ENTRY)]
    # an outstanding order of another mode is reserved at its worst
    want, tr = ask(conf=conf, pending=[(DOWN, D("20"), D(".50"), Z)])
    assert legs(want) == [(UP, "0.40", "50.00", MM.K_ENTRY)] and tr["why"]["ALL"] == "OTHER_ORDER_OUTSTANDING" or True
    # (with another mode's order outstanding nothing new is proposed at all)
    assert want == [] and tr["why"]["ALL"] == "OTHER_ORDER_OUTSTANDING"


def test_gross_cap_and_caller_cap():
    want, tr = ask(conf=cfg(gross_usd=30))
    assert legs(want) == [(UP, "0.40", "75.00", MM.K_ENTRY)] and tr["sized_down"][0]["breach"] == [MM.GROSS]
    want, _ = ask(cap=D("20"))
    assert legs(want) == [(UP, "0.40", "50.00", MM.K_ENTRY)]
    want, _ = ask(conf=cfg(gross_usd=1))
    assert legs(want) == [(UP, "0.40", "2.50", MM.K_ENTRY)]
    want, tr = ask(conf=cfg(gross_usd=1, min_qty=5, entry_qty=100))
    assert want == [] and tr["sides"][UP]["why"] == "LIMIT:GROSS"


def test_guard_is_asked_of_every_set_and_can_only_refuse_or_shrink():
    seen = []

    def guard(legs_):
        seen.append([(w["side"], str(w["qty"])) for w in legs_])
        return ["LANE_LIMIT"] if sum(w["qty"] for w in legs_) > 40 else []
    want, tr = ask(guard=guard)
    assert legs(want) == [(UP, "0.40", "40.00", MM.K_ENTRY)] and tr["sized_down"][0]["breach"] == ["LANE_LIMIT"]
    assert seen and all(isinstance(x, list) for x in seen)
    want, tr = ask(guard=lambda legs_: ["NO"])
    assert want == [] and tr["sides"][UP]["why"] == "LIMIT:NO"


def test_stop_when_the_reserved_worst_case_has_reached_the_downside():
    held = [(UP, 100, ".40")]
    conf = cfg(downside_usd=40)
    # flat-ish book, no cover available: nothing new, a resting entry goes
    want, tr = ask(held, own=[(UP, "20", ".39")], book=(".40", ".41"), hist=RISING, fill_t={UP: 10}, conf=conf)
    assert tr["stop"] == "DOWNSIDE_REACHED" and want == []
    assert tr["sides"][UP]["decision"] == MM.CANCEL and tr["sides"][UP]["why"] == "STOP_DOWNSIDE_REACHED"
    # a gap-reducing cover is still proposed in STOP
    want, tr = ask(held, book=(".70", ".71"), hist=FLAT_HIST, fill_t={UP: 10}, conf=conf)
    assert legs(want) == [(DOWN, "0.29", "100.00", MM.K_LOCK)] and tr["stop"] == "DOWNSIDE_REACHED"
    assert tr["sides"][UP]["decision"] == MM.STOP


# ------------------------------------------------------------------------------ resting orders

def test_resting_entry_is_held_inside_the_bound_and_repriced_outside_it():
    own = [(UP, "100", ".40")]
    want, tr = ask(own=own, book=(".40", ".41"), hist=FLAT_HIST)
    assert legs(want) == [(UP, "0.40", "100", MM.K_ENTRY)] and tr["sides"][UP]["decision"] == MM.HOLD
    assert tr["legs"][0]["action"] == MM.KEPT and tr["resting"][0]["then"] == MM.KEPT
    want, tr = ask(own=own, book=(".41", ".42"), hist=FLAT_HIST)               # one tick behind: kept
    assert legs(want) == [(UP, "0.40", "100", MM.K_ENTRY)]
    want, tr = ask(own=own, book=(".43", ".44"), hist=FLAT_HIST, rested=1)     # three behind, rested 1 s
    assert legs(want) == [(UP, "0.40", "100", MM.K_ENTRY)] and tr["resting"][0]["verdict"] == MM.WITHIN_REST
    want, tr = ask(own=own, book=(".43", ".44"), hist=FLAT_HIST, rested=None)
    assert legs(want) == [(UP, "0.40", "100", MM.K_ENTRY)] and tr["resting"][0]["verdict"] == MM.UNCONFIRMED
    want, tr = ask(own=own, book=(".43", ".44"), hist=FLAT_HIST, rested=4)
    assert want == [] and tr["sides"][UP]["decision"] == MM.REPRICE and tr["sides"][UP]["replacement"] == "NEXT_STEP"
    assert tr["resting"][0]["then"] == MM.WITHDRAWN and tr["resting"][0]["verdict"] == MM.OUTSIDE
    # the bid fell through the order: inside (the bid is below it); kept
    want, tr = ask(own=own, book=(".35", ".36"), hist=FLAT_HIST)
    assert legs(want) == [(UP, "0.40", "100", MM.K_ENTRY)] and tr["resting"][0]["behind_ticks"] == -5


def test_resting_order_past_withdraw_time_or_in_completion_phase():
    own = [(UP, "100", ".40")]
    want, tr = ask(own=own, t=291, hist=FLAT_HIST)
    assert want == [] and tr["sides"][UP]["why"] == "PAST_WITHDRAW_TIME"
    want, tr = ask(own=own, t=280, hist=FLAT_HIST)
    assert want == [] and tr["sides"][UP]["why"] == "COMPLETE_ONLY_PHASE"
    # a resting cover stays in the completion phase while it completes lots within the ceiling
    want, tr = ask([(UP, 100, ".40")], own=[(DOWN, "100", ".29")], book=(".70", ".71"), t=280, hist=FLAT_HIST)
    assert legs(want) == [(DOWN, "0.29", "100", MM.K_LOCK)]
    # ... and goes when its price no longer completes a lot within the ceiling
    want, tr = ask([(UP, 100, ".40")], own=[(DOWN, "100", ".40")], book=(".59", ".60"), hist=FLAT_HIST)
    assert want == [] and tr["sides"][DOWN]["why"] == "RESTING_ABOVE_CEILING"
    # a resting order on what became the heavy side after a reversal is held as a same-side add
    want, tr = ask([(UP, 100, ".40"), (DOWN, 150, ".29")], own=[(DOWN, "50", ".29")], book=(".70", ".71"),
                   hist=FLAT_HIST, conf=cfg(entry_qty=100, add_qty=50, max_side_qty=300))
    assert legs(want) == [(DOWN, "0.29", "50", MM.K_ADD)] and tr["heavy"] == DOWN


def test_book_stale_sends_nothing_and_cancels_nothing():
    own = [(UP, "100", ".40")]
    want, tr = ask(own=own, book=None)
    assert legs(want) == [(UP, "0.40", "100", MM.K_ENTRY)] and tr["why"]["ALL"] == "BOOK_UNREADABLE"
    assert tr["resting"][0]["verdict"] == MM.BOOK_STALE
    want, tr = ask(own=own, book=(".41", ".41"))
    assert legs(want) == [(UP, "0.40", "100", MM.K_ENTRY)] and tr["why"]["ALL"] == "BOOK_UNREADABLE"


def test_cancel_in_flight_holds_and_prices_nothing():
    want, tr = ask(own=[(UP, "100", ".40")], inflight=[(DOWN, D("10"), D(".30"), Z)])
    assert legs(want) == [(UP, "0.40", "100", MM.K_ENTRY)] and tr["why"]["ALL"] == "CANCEL_IN_FLIGHT"
    assert tr["resting"][-1]["verdict"] == MM.CANCEL_IN_FLIGHT
    # the in-flight remainder is reserved at its worst in the downside
    assert tr["worst_reserved_now"] == "-3.00"


def test_unreadable_inputs_fail_closed():
    want, tr = ask(fee=D("-1"))
    assert want == [] and tr["why"]["ALL"] == "INPUT_UNREADABLE"
    qty, cost, rows = inventory([(UP, 10, ".40")])
    want, ptr = MM.propose(qty=qty, cost=cost, fills=[], pending=[], own=[], inflight=[], book={"bid": D(".4"), "ask": D(".41")},
                           t_in_window_s=20, cfg=cfg(), fee=Z)
    assert want == [] and ptr[MM.KEY]["why"]["ALL"] == "LOTS_DO_NOT_MATCH_INVENTORY"
    want, ptr = MM.propose(qty=qty, cost=cost, fills=rows, pending=[], own=[(UP, None, D(".4"))], inflight=[],
                           book={"bid": D(".4"), "ask": D(".41")}, t_in_window_s=20, cfg=cfg(), fee=Z)
    assert want == [] and ptr[MM.KEY]["why"]["ALL"] == "OWN_ORDER_UNREADABLE"
    want, tr = ask(own=[(UP, "1", ".40"), (UP, "1", ".39")], hist=FLAT_HIST)
    assert want == [] and tr["sides"][UP]["why"] == "MORE_THAN_ONE_RESTING"


def test_fee_is_part_of_every_cost():
    held = [(UP, 100, ".40")]
    # fee 0.02: pair 0.40 + 0.31 + 0.02 = 0.73 at DOWN 0.31 (UP ask 0.69)
    want, tr = ask(held, book=(".68", ".69"), hist=FLAT_HIST, fee=D("0.02"), fill_t={UP: 5})
    assert legs(want) == [(DOWN, "0.31", "100.00", MM.K_LOCK)]
    assert pay(tr["sides"][DOWN]["payoff_after_fill"]) == {UP: D("27"), DOWN: D("27")}   # 100 - 40 - 31 - 2
    want, _ = ask(held, book=(".67", ".68"), hist=FLAT_HIST, fee=D("0.02"), fill_t={UP: 5})
    assert want == []


@pytest.mark.parametrize("seed", range(12))
def test_random_states_never_breach_downside_or_gross(seed):
    import random
    rnd = random.Random(seed)
    fills = []
    for _ in range(rnd.randint(0, 3)):
        fills.append((rnd.choice((UP, DOWN)), rnd.randint(1, 60), "0.%02d" % rnd.randint(10, 80)))
    b = rnd.randint(5, 94)
    book = ("0.%02d" % b, "0.%02d" % (b + 1))
    hist = [(0, "0.%02d" % max(1, b - 5), "0.%02d" % max(2, b - 4)), (10, book[0], book[1])]
    conf = cfg(downside_usd=rnd.choice((20, 40, 80)), gross_usd=rnd.choice((30, 60, 120)), reverse="ON",
               cover="DYNAMIC", dyn_time_relief="0.2", pair_ceiling_max="1.10", pair_ceiling="0.9")
    want, tr = ask(fills, book=book, hist=hist, t=rnd.randint(5, 260), conf=conf, fill_t={UP: 1, DOWN: 1})
    shape_ok(want)
    qty, cost, _ = inventory(fills)
    standing = min(qty[UP], qty[DOWN]) - cost[UP] - cost[DOWN]
    if want:
        assert worst_floor(fills, want) >= min(-conf["downside_usd"], standing)
        assert cost[UP] + cost[DOWN] + sum(w["qty"] * w["price"] for w in want) <= conf["gross_usd"]
