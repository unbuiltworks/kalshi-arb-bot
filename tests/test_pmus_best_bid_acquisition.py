"""PMUS_BEST_BID_ACQ (default unset = Route B): an acquisition policy for the
single-level best-bid path. "favorite" = accumulate the side the FRESH
INDEPENDENT fair favours (hysteresis), in clips of PMUS_BEST_BID_ACQ_CLIP,
replenished after fills; the other side is bid only as a hedge (pairing bid
inside the pair cap, sized to the unpaired contracts). The policy can only
refuse or shrink; every bid still needs the EV admission, the caps (filled +
resting + reserved + uncertain), the joint worst case, the campaign stop,
pauses, halts, the submission lock and final_gate. No network, no orders,
no money."""
from decimal import Decimal as D

import pytest

from src import pmus_directional_alloc as DA
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, _fill, bb  # noqa: F401
from tests.test_pmus_best_bid_pair_admit import \
    test_one_dollar_residual_cap_holds_under_stress as _cap_stress
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)

FAV_YES = dict(PROB, p=D("0.55"), lo=D("0.54"), hi=D("0.56"))
FAV_NO = dict(PROB, p=D("0.45"), lo=D("0.44"), hi=D("0.46"))


def _wide(v):
    """YES touch 0.40, NO touch 0.40: with FAV_YES both sides pass the EV
    admission (YES 0.54-0.40-0.01, NO 0.44-0.40-0.01 >= 0.01), so Route B
    bids both and the policies differ only by acquisition."""
    v.bid, v.ask = D("0.40"), D("0.60")


def _mode(monkeypatch, mode, pair=True, cap="1.00"):
    monkeypatch.setattr(M, "BEST_BID_ACQ", mode)
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", pair)
    monkeypatch.setattr(M, "BEST_BID_ACQ_HYST", D("0.02"))
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP", 1)
    monkeypatch.setattr(M, "RN1_JOINT_EXPOSURE", True)
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D(cap))


def _committed(e):
    mk = e.b.m(SLUG)
    legs = [(o["side"], D(str(o["px"])),
             D(str(o["qty"])) - D(str(o.get("filled") or 0)), False)
            for o in mk["orders"].values() if o.get("open")]
    legs += [(x["side"], D(str(x["px"])), D(str(x["qty"])), False)
             for x in e.reserved_orders(SLUG)]
    return R.committed(mk["pos"], mk["cost"], legs)


# ---------------------------------------------------------------- default
def test_default_off_and_unknown_values_are_route_b():
    import os
    src = open(M.__file__).read()
    assert 'getenv("PMUS_BEST_BID_ACQ")' in src
    if os.getenv("PMUS_BEST_BID_ACQ") is None:
        assert M.BEST_BID_ACQ is None
    if os.getenv("PMUS_BEST_BID_ACQ_HYST") is None:
        assert M.BEST_BID_ACQ_HYST == D("0.02")
    if os.getenv("PMUS_BEST_BID_ACQ_CLIP") is None:
        assert M.BEST_BID_ACQ_CLIP == 1
    for raw in (None, "", "1", "fav", "taker"):
        assert DA.acq_mode(raw) is None
    assert DA.acq_mode(" FAVORITE ") == "favorite"
    assert DA.acquisition_why(None, "YES", {"YES": 9, "NO": 0}, None) is None


def test_flag_off_never_reaches_acquisition(bb, monkeypatch, capsys):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)

    def boom(*a, **k):
        raise AssertionError("acquisition reached with the flag off")
    monkeypatch.setattr(e, "_bb_acquisition", boom)
    _wide(v)
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.40", "2"), ("YES", "0.40", "2")]
    q = logged(capsys, "BEST_BID_QUOTE")
    assert q and all("acq" not in r for r in q)
    assert "acq_fav" not in e.b.m(SLUG)


# ------------------------------------------------------------------ pure
def test_favorite_side_hysteresis():
    F = DA.favorite_side
    p = lambda x: dict(PROB, p=D(x))                       # noqa: E731
    assert F(None, "YES", "0.02") is None
    assert F(p("0.55"), None, "0.02") == "YES"
    assert F(p("0.51"), None, "0.02") is None             # too close: none
    assert F(p("0.45"), None, "0.02") == "NO"
    assert F(p("0.49"), "YES", "0.02") == "YES"           # no flap
    assert F(p("0.479"), "YES", "0.02") == "NO"            # reversal
    assert F(p("0.51"), "NO", "0.02") == "NO"
    assert F(p("0.53"), "NO", "0.02") == "YES"


def test_acquisition_why_pure():
    flat, yes2 = {"YES": 0, "NO": 0}, {"YES": 2, "NO": 0}
    W = DA.acquisition_why
    assert W("balanced", "YES", flat, None) is None
    assert W("balanced", "YES", yes2, None) == "acq_balanced:heavier_side"
    assert W("balanced", "NO", yes2, None) is None
    assert W("hold", "YES", flat, None) is None
    assert W("hold", "NO", yes2, None) == "acq_hold:after_first_leg"
    assert W("favorite", "YES", flat, FAV_YES) is None
    assert W("favorite", "NO", flat, FAV_YES) == "acq_favorite:not_favored"
    assert W("favorite", "YES", flat, None) == "acq_favorite:no_fair"
    near = dict(PROB, p=D("0.505"), lo=D("0.49"), hi=D("0.52"))
    assert W("favorite", "YES", flat, near, "0.02") == \
        "acq_favorite:no_favorite"
    assert W("favorite", "YES", flat, near, "0.02", "YES") is None
    assert W("underdog", "NO", flat, FAV_YES) is None
    assert W("underdog", "YES", flat, FAV_YES) == \
        "acq_underdog:not_underdog"


# ---------------------------------------------------------------- engine
@pytest.mark.parametrize("mode,want", [
    (None, [("NO", "0.40", "2"), ("YES", "0.40", "2")]),
    ("balanced", [("NO", "0.40", "1"), ("YES", "0.40", "1")]),
    ("hold", [("NO", "0.40", "1"), ("YES", "0.40", "1")]),
    ("favorite", [("YES", "0.40", "1")]),
    ("underdog", [("NO", "0.40", "1")])])
def test_flat_market_by_mode(bb, monkeypatch, mode, want):
    """Not symmetric Route B: favorite mode bids only the favoured side,
    in a 1-contract clip."""
    e, v, box = bb
    _mode(monkeypatch, mode, cap="20")
    _wide(v)
    e.step_market(SLUG)
    assert resting(v) == want


def test_ev_gate_refuses_the_favourite(bb, monkeypatch, capsys):
    """Favoured is not enough: at a touch of 0.53 YES's edge 0.54 - 0.53 -
    0.01 < 0.01, so nothing is bid; the underdog is refused by the policy
    (no unconditional buying either way)."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    v.bid, v.ask = D("0.53"), D("0.55")
    for _ in range(3):
        e.step_market(SLUG)
    assert resting(v) == []
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["why"]["YES"] == "bb_negative_edge"
    assert q["why"]["NO"] == "acq_favorite:not_favored"
    assert q["acq"]["favorite"] == "YES"


def test_fair_favourite_not_market_favourite(bb, monkeypatch, capsys):
    """The venue mid (0.60) makes YES the market favourite; the
    independent fair makes NO the favourite: the policy follows the fair
    (cbb-ncg-vamil-like book, favourite on the NO side)."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    v.bid, v.ask = D("0.59"), D("0.61")
    box["prob"] = dict(PROB, p=D("0.30"), lo=D("0.29"), hi=D("0.31"))
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.39", "1")]
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["acq"]["favorite"] == "NO"
    assert q["acq"]["market_favorite"] == "YES"


def test_favourite_reversal_cancels_and_switches(bb, monkeypatch, capsys):
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _wide(v)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.40", "1")]
    box["prob"] = dict(PROB, p=D("0.49"), lo=D("0.48"), hi=D("0.50"))
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == [("YES", "0.40", "1")]            # hysteresis
    box["prob"] = dict(FAV_NO)          # YES 0.44 still EV-positive at 0.40
    capsys.readouterr()
    for _ in range(3):
        e.step_market(SLUG)
    assert resting(v) == [("NO", "0.40", "1")]
    assert [r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")] == \
        ["acquisition:acq_favorite:not_favored"]
    assert e.b.m(SLUG)["acq_fav"] == "NO"


def test_replenishment_after_fills_inside_the_joint_cap(bb, monkeypatch):
    """Favoured YES at 0.40, $1.00 cap: each fill is followed by a new
    1-contract YES bid while filled + resting stays <= $1.00 (0.40 + 0.40,
    then 0.80 + 0.40 > 1.00 -> no third), and the NO hedge rests sized to
    the unpaired contracts."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _wide(v)
    e.step_market(SLUG)
    _fill(v, "YES")
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.40", "1"), ("YES", "0.40", "1")]
    _fill(v, "YES")
    for _ in range(3):
        e.step_market(SLUG)
        assert _committed(e)["unmatched"] <= D("1.00")
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["YES"])) == 2
    assert [x for x in resting(v) if x[0] == "YES"] == []  # cap: 0.80+0.40
    no = [x for x in resting(v) if x[0] == "NO"]
    assert no and sum(D(q) for _s, _p, q in no) <= 2


def test_hedge_needs_pair_economics(bb, monkeypatch, capsys):
    """Hedge = the unfavoured side only as a pairing bid: its price + the
    held average <= PMUS_RN1_PAIR_CAP (0.97), never above, and never more
    than the unpaired contracts."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    v.bid, v.ask = D("0.52"), D("0.53")     # YES 0.52 favoured (fair 0.60)
    box["prob"] = dict(PROB, p=D("0.61"), lo=D("0.60"), hi=D("0.62"))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.52", "1")]
    _fill(v, "YES")
    for _ in range(2):
        e.step_market(SLUG)
    # NO touch 0.47: 0.47 + 0.52 = 0.99 > 0.97 -> no hedge
    assert all(s != "NO" for s, _p, _q in resting(v))
    v.bid, v.ask = D("0.52"), D("0.55")     # NO touch 0.45: 0.97 -> hedge
    for _ in range(2):
        e.step_market(SLUG)
    assert [x for x in resting(v) if x[0] == "NO"] == [("NO", "0.45", "1")]
    mk = e.b.m(SLUG)
    assert D("0.45") + D(str(mk["cost"]["YES"])) / D(str(
        mk["pos"]["YES"])) <= R.PAIR_CAP


def test_simultaneous_fills_both_sides_then_favourite_again(bb,
                                                            monkeypatch):
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _wide(v)
    e.step_market(SLUG)
    _fill(v, "YES")
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.40", "1"), ("YES", "0.40", "1")]
    for o in v.orders.values():                    # both fill in one tick
        if o["open"]:
            o["filled"], o["open"] = o["qty"], False
    for _ in range(3):
        e.step_market(SLUG)
        assert _committed(e)["unmatched"] <= D("1.00")
    mk = e.b.m(SLUG)
    assert (D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))) == (2, 1)
    # 1 YES unpaired: hedge sized 1; YES replenished (0.40 + 0.40 <= 1)
    assert resting(v) == [("NO", "0.40", "1"), ("YES", "0.40", "1")]


def test_uncertain_and_reserved_orders_are_counted(bb, monkeypatch):
    """An answer lost after the venue accepted the YES bid: it stays
    reserved; no second YES bid is sent while it is unresolved, and the
    reserved bid counts in the $1.00 joint residual."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _wide(v)
    real = v.place

    def lose(*a, **k):
        real(*a, **k)
        v.place = real
        raise TimeoutError("answer lost after the venue accepted")
    v.place = lose
    try:
        e.step_market(SLUG)
    except TimeoutError:
        pass
    n = v.n
    assert e.reserved_orders(SLUG)
    for _ in range(3):
        e.step_market(SLUG)
        c = _committed(e)
        assert c["unmatched"] <= D("1.00")
    yes_sent = [o for o in v.orders.values() if o["side"] == "YES"]
    assert len(yes_sent) == 1 and v.n == n


@pytest.mark.parametrize("gate", ["lock", "halt", "loss_stop", "pause"])
def test_halts_and_stops_block_everything_new(bb, monkeypatch, gate):
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _wide(v)
    e.step_market(SLUG)
    _fill(v, "YES")                     # held YES: favourite + hedge wanted
    n = v.n
    if gate == "lock":
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    elif gate == "halt":
        monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
    elif gate == "loss_stop":
        monkeypatch.setattr(e, "pilot_block", lambda: "campaign_loss_stop")
    else:
        real = e._rn1_best_bid             # a vol/jump pause, as passed

        def paused(*a, **k):
            k["pause"] = "test_pause"
            return real(*a, **k)
        monkeypatch.setattr(e, "_rn1_best_bid", paused)
    for _ in range(3):
        e.step_market(SLUG)
    assert v.n == n                      # nothing new on either side


def test_no_taker_orders_in_any_mode(bb, monkeypatch):
    import random
    e, v, box = bb
    rnd = random.Random(11)
    for mode in DA.ACQ_MODES:
        _mode(monkeypatch, mode)
        for i in range(40):
            b = D(rnd.choice(["0.30", "0.40", "0.48", "0.55", "0.62"]))
            v.bid, v.ask = b, b + D(rnd.choice(["0.01", "0.02", "0.05"]))
            lo_ = D(rnd.choice(["0.30", "0.44", "0.54", "0.66"]))
            box["prob"] = dict(PROB, p=lo_ + D("0.01"), lo=lo_,
                               hi=lo_ + D("0.02"))
            seen = set(v.orders)
            e.step_market(SLUG)
            for oid, o in v.orders.items():
                if oid not in seen:            # sent this pass: below cross
                    cross = v.ask if o["side"] == "YES" else D(1) - v.bid
                    assert D(str(o["px"])) < cross
            if i % 4 == 3:
                op = [o for o in v.orders.values() if o["open"]]
                if op:
                    o = rnd.choice(op)
                    o["filled"], o["open"] = o["qty"], False
    assert not getattr(v, "taker", [])


@pytest.mark.parametrize("mode,seed", [
    ("favorite", 3), ("favorite", 5), ("favorite", 7), ("favorite", 11),
    ("favorite", 19), ("favorite", 23), ("balanced", 7)])
def test_joint_one_dollar_cap_holds(bb, monkeypatch, mode, seed):
    """The Route B $1.00 joint residual stress (filled + resting + reserved
    + uncertain after every step, simultaneous fills on both sides,
    partials, a lost answer, a crash mid-send, $12 per market, campaign
    loss capacity >= 0) with the acquisition policy on."""
    monkeypatch.setattr(M, "BEST_BID_ACQ", mode)
    _cap_stress(bb, monkeypatch, (0,), True, seed)
