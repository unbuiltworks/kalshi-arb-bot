"""PMUS_BEST_BID_PAIR_ADMIT (default off): in best-bid mode ONE bid on the
side a market does not hold, for no more than the unpaired contracts, is
admitted on pair economics when only the fair value refuses it. New
exposure stays behind the fair-value checks. No network, no orders."""
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, _fill, bb  # noqa: F401
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)


def test_default_off():
    import os
    if os.getenv("PMUS_BEST_BID_PAIR_ADMIT") is None:
        assert M.BEST_BID_PAIR_ADMIT is False


def _held_yes(e, v):
    """YES 2 @ 0.48 filled; then the book moves so NO's touch is 0.47
    (pair cost 0.95) while the fair still says NO is not cheap."""
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]
    _fill(v, "YES")
    v.bid, v.ask = D("0.51"), D("0.53")


def test_flag_off_opposite_side_refused(bb):
    e, v, box = bb
    _held_yes(e, v)
    box["prob"] = dict(PROB, p=D("0.60"), lo=D("0.59"), hi=D("0.61"))
    for _ in range(3):
        e.step_market(SLUG)
    assert all(s != "NO" for s, _p, _q in resting(v))


def test_pairing_bid_admitted_on_pair_cost(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    _held_yes(e, v)
    # fair NO 0.39..0.41: a NO bid at 0.47 fails the admission inequality
    box["prob"] = dict(PROB, p=D("0.60"), lo=D("0.59"), hi=D("0.61"))
    for _ in range(3):
        e.step_market(SLUG)
    no = [(s, p, q) for s, p, q in resting(v) if s == "NO"]
    assert no == [("NO", "0.47", "2")]          # ONE bid, unpaired qty
    mk = e.b.m(SLUG)
    assert D("0.47") + D(str(mk["cost"]["YES"])) / D(str(
        mk["pos"]["YES"])) <= R.PAIR_CAP


def test_pairing_bid_admitted_without_fair(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    _held_yes(e, v)
    box["prob"] = None
    for _ in range(3):
        e.step_market(SLUG)
    # the held side gets nothing new without a fair; the pairing bid rests
    assert resting(v) == [("NO", "0.47", "2")]


def test_over_pair_cap_still_refused(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    e.step_market(SLUG)
    _fill(v, "YES")                              # book stays 0.48 / 0.50
    box["prob"] = dict(PROB, p=D("0.60"), lo=D("0.59"), hi=D("0.61"))
    for _ in range(3):
        e.step_market(SLUG)
    # NO touch 0.50 + 0.48 = 0.98 > 0.97
    assert all(s != "NO" for s, _p, _q in resting(v))


def test_flat_market_unchanged(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]  # NO still refused on fair


def test_held_side_adds_nothing_above_the_pair_cap(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    _held_yes(e, v)
    box["prob"] = dict(PROB, p=D("0.60"), lo=D("0.59"), hi=D("0.61"))
    for _ in range(3):
        e.step_market(SLUG)
    # YES at 0.51 would pass the fair, but 0.51 + 0.47 > 0.97
    assert resting(v) == [("NO", "0.47", "2")]


def test_pairing_fill_completes_and_stops(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    _held_yes(e, v)
    box["prob"] = dict(PROB, p=D("0.60"), lo=D("0.59"), hi=D("0.61"))
    e.step_market(SLUG)
    _fill(v, "NO")
    for _ in range(3):
        e.step_market(SLUG)
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["YES"])) == D(str(mk["pos"]["NO"])) == 2
    # paired: NO is new exposure again and the fair refuses it
    assert all(s != "NO" for s, _p, _q in resting(v))


def test_ladder_one_pairing_bid_only(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1, 2, 3))
    e.step_market(SLUG)
    _fill(v, "YES")                               # the touch level, 2 @ 0.48
    v.bid, v.ask = D("0.51"), D("0.53")
    box["prob"] = dict(PROB, p=D("0.60"), lo=D("0.59"), hi=D("0.61"))
    for _ in range(4):
        e.step_market(SLUG)
    no = [(s, p, q) for s, p, q in resting(v) if s == "NO"]
    assert no == [("NO", "0.47", "2")]


# ------------------------------------------- $1 residual cap, real engine
@pytest.mark.parametrize("levels,pair,seed", [
    ((0,), False, 3), ((0,), True, 3), ((1,), True, 7),
    ((0, 1, 2, 3), False, 5), ((0, 1, 2, 3), True, 5), ((0,), True, 19)])
def test_one_dollar_residual_cap_holds_under_stress(bb, monkeypatch, levels,
                                                    pair, seed):
    """PMUS_RN1_RESIDUAL_CAP_USD=1.00. EXACT invariant, after every step:
    the unpaired cost of what is FILLED, plus every bid that is resting,
    reserved or uncertain filling on its side (RN1.committed), is <= $1.00.
    No clip tolerance: a 2-contract bid is sent only when it fits, i.e. at
    a price <= 0.50 from flat; above that the engine sizes down to 1.
    World: every open order of BOTH sides fills in the same tick (and
    partial fills), touch and fair moves, replenishment, a lost answer
    (uncertain submission) and a crash in the middle of a send."""
    import random
    from tests.test_pmus_durable_reservations import Died
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", levels)
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", pair)
    monkeypatch.setattr(M, "RN1_JOINT_EXPOSURE", True)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("3"))
    cap_s, cap_u = D("12"), D("1.00")
    monkeypatch.setattr(R, "PER_MARKET_USD", cap_s)
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", cap_u)
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    e.since = 0
    rnd = random.Random(seed)
    placed, crashed, lost, both, peak = 0, False, False, 0, D(0)
    for i in range(160):
        r = rnd.random()
        op = [o for o in v.orders.values() if o["open"]]
        if r < 0.30 and op:
            if rnd.random() < 0.5:
                # simultaneous: everything resting fills in one tick
                if len({o["side"] for o in op}) == 2:
                    both += 1
                for o in op:
                    o["filled"], o["open"] = o["qty"], False
            else:
                o = rnd.choice(op)
                if rnd.random() < 0.6:
                    o["filled"], o["open"] = o["qty"], False
                elif D(str(o["qty"])) > 1:
                    o["filled"] = D(1)
        elif r < 0.55:
            b = D(rnd.choice(["0.30", "0.44", "0.47", "0.48", "0.50",
                              "0.53", "0.62"]))
            v.bid, v.ask = b, b + D(rnd.choice(["0.01", "0.02", "0.03"]))
        elif r < 0.75:
            lo_ = D(rnd.choice(["0.30", "0.38", "0.43", "0.47", "0.50",
                                "0.54", "0.58", "0.66"]))
            box["prob"] = dict(PROB, p=lo_ + D("0.01"), lo=lo_,
                               hi=lo_ + D("0.02"))
        real = v.place
        if i == 70:
            def die(*a, _real=real, **k):
                v.place = _real
                raise Died()
            v.place = die
        elif i == 110:
            def lose(*a, _real=real, **k):
                oid = _real(*a, **k)
                v.place = _real
                raise TimeoutError("answer lost after the venue accepted")
            v.place = lose
        n0 = v.n
        try:
            e.step_market(SLUG)
        except Died:
            crashed = True
        except TimeoutError:
            lost = True
        if v.place is not real and i in (70, 110):
            # the fault was armed in a pass that sent nothing: disarm it,
            # so a later pass never wraps the wrapper (harness fix)
            v.place = real
        placed += v.n - n0
        mk = e.b.m(SLUG)
        legs = [(o["side"], D(str(o["px"])),
                 D(str(o["qty"])) - D(str(o.get("filled") or 0)))
                for o in mk["orders"].values() if o.get("open")]
        legs += [(x["side"], D(str(x["px"])), D(str(x["qty"])))
                 for x in e.reserved_orders(SLUG)]
        c = R.committed(mk["pos"], mk["cost"], [l + (False,) for l in legs])
        un = R.unmatched_usd(mk["pos"], mk["cost"])
        peak = max(peak, un)
        assert un <= cap_u + D("0.0000001"), (i, un, mk["pos"])
        assert c["unmatched"] <= cap_u + D("0.0000001"), (i, c, legs)
        assert c["spend"] <= cap_s + D("0.0001"), (i, c)
        assert D(e.risk_report()["campaign_loss_capacity_usd"]) >= 0, i
        for o in mk["orders"].values():
            assert D(str(o["qty"])) <= 2
    assert placed >= 8, placed
    assert peak > 0                      # the cap was actually exercised


@pytest.mark.parametrize("mode,value,levels,seed", [
    ("observe", None, (0,), 3), ("act", None, (0,), 3),
    ("act", "-0.32", (0,), 19), ("act", "0.10", (0,), 7),
    ("act", None, (0, 1, 2, 3), 5), ("act", "-0.32", (0, 1, 2, 3), 5)])
def test_one_dollar_residual_cap_holds_with_the_brain(bb, monkeypatch, mode,
                                                      value, levels, seed):
    """The same stress with the brain observing and ACTING (no value of an
    unpaired contract = pairing pass-through; an operator value = COMPLETE /
    HOLD / ADD evaluated): the brain is below the cap, never above it."""
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    monkeypatch.setattr(M, "L5_BRAIN_ACT", mode == "act")
    monkeypatch.setattr(M, "L5_BRAIN_ALLOC", mode == "act")
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD",
                        None if value is None else D(value))
    test_one_dollar_residual_cap_holds_under_stress(
        bb, monkeypatch, levels, True, seed)


def test_restart_keeps_the_cap(bb, monkeypatch):
    """Crash/restart: a new Engine on the durable book still counts the
    filled position and the resting bids against the $1.00 cap."""
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("1.00"))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]      # 0.96 <= 1.00
    _fill(v, "YES")
    e.step_market(SLUG)
    e2 = M.Engine(v, M.Book(e.b.path))
    monkeypatch.setattr(e2, "rn1_directional_prob", lambda slug: box["prob"])
    e2.guard = None
    for _ in range(3):
        e2.step_market(SLUG)
    mk = e2.b.m(SLUG)
    legs = [(o["side"], D(str(o["px"])),
             D(str(o["qty"])) - D(str(o.get("filled") or 0)), False)
            for o in mk["orders"].values() if o.get("open")]
    assert R.committed(mk["pos"], mk["cost"], legs)["unmatched"] <= D("1")
    # nothing more on the held side: 2 x 0.48 already uses the cap
    assert all(s != "YES" for s, _p, _q in resting(v))


def test_two_contract_clip_above_half_is_sized_down(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("1.00"))
    v.bid, v.ask = D("0.62"), D("0.64")
    box["prob"] = dict(PROB, p=D("0.70"), lo=D("0.69"), hi=D("0.71"))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.62", "1")]      # 2 x 0.62 > 1.00
