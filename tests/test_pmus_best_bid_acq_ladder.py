"""PMUS_BEST_BID_ACQ_LADDER (default 1 = the single simple-profile bid): up to
N small maker bids on the FAVOURED side at the anchor tick and the N-1 ticks
below, topped up at the same tick after a (partial) fill, re-centred only
when the adaptive price moves more than N-1 ticks or the favourite flips;
deepest levels dropped first when a cap binds. Every safety gate unchanged.
No network, no orders, no money."""
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, _fill, bb  # noqa: F401
from tests.test_pmus_best_bid_acq_simple import WIDE_YES, _simple
from tests.test_pmus_best_bid_acq_simple import _committed
from tests.test_pmus_best_bid_pair_admit import \
    test_one_dollar_residual_cap_holds_under_stress as _cap_stress
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)


def _ladder(monkeypatch, v, n=3, clip="0.2", usd=None, edge="0", **kw):
    _simple(monkeypatch, edge=edge, clip=clip, min_qty="0.01", v=v,
            usd=usd, **kw)
    monkeypatch.setattr(M, "BEST_BID_ACQ_LADDER", n)


def _levels(v, side="YES"):
    """{price: resting quantity left} of one side."""
    out = {}
    for o in v.orders.values():
        if o["open"] and o["side"] == side:
            p = D(str(o["px"]))
            out[p] = out.get(p, D(0)) + D(str(o["qty"])) - D(str(o["filled"]))
    return out


def _fill_at(v, px, part=None):
    for o in v.orders.values():
        if o["open"] and D(str(o["px"])) == D(px):
            if part is None:
                o["filled"], o["open"] = o["qty"], False
            else:
                o["filled"] = D(part)
            return
    raise AssertionError("no resting bid at %s" % px)


def test_default_is_one_and_parsing_never_crashes():
    import os
    if os.getenv("PMUS_BEST_BID_ACQ_LADDER") is None:
        assert M.BEST_BID_ACQ_LADDER == 1
    for raw, n in ((None, 1), ("3", 3), ("0", 1), ("-2", 1), ("x", 1),
                   ("2.7", 2), ("99", 20)):
        assert M._bb_ladder_n(raw) == n, raw


def test_flag_off_never_reaches_the_ladder(bb, monkeypatch):
    e, v, box = bb

    def boom(*a, **k):
        raise AssertionError("ladder reached")
    monkeypatch.setattr(e, "_bb_ladder_plan", boom)
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", v=v)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)                        # simple, ladder 1
    assert resting(v) == [("YES", "0.55", "0.20")]
    monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", False)
    monkeypatch.setattr(M, "BEST_BID_ACQ_LADDER", 5)
    e.step_market(SLUG)                        # ladder without the profile


def test_ladder_places_n_levels_and_reposts_at_the_same_tick(bb,
                                                             monkeypatch):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert _levels(v) == {D("0.55"): D("0.20"), D("0.54"): D("0.20"),
                          D("0.53"): D("0.20")}
    # full fill of the middle level: re-posted at 0.54, not re-centred
    _fill_at(v, "0.54")
    v.bid, v.ask = D("0.56"), D("0.57")        # touch +1 tick: no re-centre
    for _ in range(2):
        e.step_market(SLUG)
    assert _levels(v) == {D("0.55"): D("0.20"), D("0.54"): D("0.20"),
                          D("0.53"): D("0.20")}
    # partial fill of the top level: topped up at the same tick
    _fill_at(v, "0.55", part="0.05")
    for _ in range(2):
        e.step_market(SLUG)
    lv = _levels(v)
    assert lv[D("0.55")] == D("0.20")
    assert sorted(str(o["qty"]) for o in v.orders.values()
                  if o["open"] and D(str(o["px"])) == D("0.55")) == \
        ["0.05", "0.20"]
    assert D(str(e.b.m(SLUG)["pos"]["YES"])) == D("0.25")
    assert _committed(e)["unmatched"] <= D("1.00")


def test_recentre_when_price_moves_beyond_the_ladder(bb, monkeypatch,
                                                     capsys):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    box["prob"] = dict(WIDE_YES, p=D("0.70"), hi=D("0.72"), lo=D("0.68"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    v.bid, v.ask = D("0.58"), D("0.59")        # +3 ticks > N-1 = 2
    capsys.readouterr()
    for _ in range(2):
        e.step_market(SLUG)
    assert set(_levels(v)) == {D("0.58"), D("0.57"), D("0.56")}
    reasons = {r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")}
    assert reasons == {"acq_ladder:off_ladder"}


def test_cap_binding_drops_the_deepest_levels(bb, monkeypatch, capsys):
    """$0.30 residual cap (stand-in for $1): 0.55 and 0.54 at 0.2 (0.218),
    0.53 only the 0.07 that fits, deeper levels dropped. After the top
    level fills its re-post goes first and the DEEPEST resting levels are
    cancelled to make room."""
    e, v, box = bb
    _ladder(monkeypatch, v, n=5)
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("0.30"))
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    lv = _levels(v)
    assert lv[D("0.55")] == D("0.20") and lv[D("0.54")] == D("0.20")
    assert set(lv) <= {D("0.55"), D("0.54"), D("0.53")}
    assert _committed(e)["unmatched"] <= D("0.30")
    _fill_at(v, "0.55")
    capsys.readouterr()
    for _ in range(2):
        e.step_market(SLUG)
        assert _committed(e)["unmatched"] <= D("0.30")
    assert D("0.55") in _levels(v)
    reasons = [r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")]
    assert "acq_ladder:cap_drop_deepest" in reasons
    assert max(_levels(v)) == D("0.55")


@pytest.mark.parametrize("px,want", [("0.30", 11), ("0.50", 11),
                                     ("0.70", 7)])
def test_how_many_point_two_levels_fit_under_one_dollar(bb, monkeypatch, px,
                                                        want):
    """Owner's live settings (min edge -1, AS 0): every level admits; the
    $1 joint residual (and at 0.30 the 0.20 price floor) bounds the ladder:
    full 0.2 levels 0.30 -> 11 (price band 0.30..0.20), 0.50 -> 11,
    0.70 -> 7, plus at most one smaller deepest level that fills the cap."""
    e, v, box = bb
    _ladder(monkeypatch, v, n=20, edge="-1", fresh=False, skip=False)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0"))
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("1.00"))
    box["prob"] = dict(PROB, p=D("0.60"), lo=D("0.59"), hi=D("0.61"))
    v.bid, v.ask = D(px), D(px) + D("0.01")
    e.step_market(SLUG)
    lv = _levels(v)
    full = [p for p, q in lv.items() if q == D("0.20")]
    part = [p for p, q in lv.items() if q != D("0.20")]
    assert len(full) == want, sorted(lv.items())
    # at most one smaller level, the deepest, sized to what still fits
    assert len(part) <= 1 and all(p < min(full) for p in part)
    assert _committed(e)["unmatched"] <= D("1.00")


def test_notional_ladder_sizes_are_exact(bb, monkeypatch):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3, usd=D("0.20"))
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert _levels(v) == {D("0.55"): D("0.36"), D("0.54"): D("0.37"),
                          D("0.53"): D("0.37")}


def test_favourite_flip_cancels_the_ladder(bb, monkeypatch, capsys):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert len(_levels(v)) == 3
    _fill_at(v, "0.55")
    capsys.readouterr()
    box["prob"] = dict(PROB, p=D("0.40"), lo=D("0.39"), hi=D("0.41"))
    for _ in range(2):
        e.step_market(SLUG)
    assert _levels(v, "YES") == {}
    # held YES, nothing held on the new favourite NO: no old-favourite bid
    # is justified as a hedge -> each cancelled with the flip reason
    reasons = {r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")}
    assert reasons == {"acq_flip:not_justified"}
    assert e.b.m(SLUG)["acq_fav"] == "NO"


@pytest.mark.parametrize("block", ["lock", "loss_stop", "halt", "no_fair"])
def test_blocks_stop_every_level(bb, monkeypatch, block):
    e, v, box = bb
    _ladder(monkeypatch, v, n=5)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    if block == "lock":
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    elif block == "loss_stop":
        monkeypatch.setattr(e, "pilot_block", lambda: "loss")
    elif block == "halt":
        monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
    else:
        box["prob"] = None
    for _ in range(2):
        e.step_market(SLUG)
    assert v.n == 0 and resting(v) == []


# (seed 7 hits a re-entrancy artifact of the shared stress harness: its
# lost-answer wrapper captures itself as `real` when no order was sent in
# the pass it was installed, then recurses -- not an engine path)
@pytest.mark.parametrize("seed", [3, 19, 23])
def test_joint_one_dollar_cap_with_ladder_five_clip_point_two(bb,
                                                              monkeypatch,
                                                              seed):
    e, v, box = bb
    _ladder(monkeypatch, v, n=5)
    _cap_stress(bb, monkeypatch, (0,), True, seed)


# ------------------------- owner's manual rule: 1 tick below the best bid
def _offset(monkeypatch, v, off=1, n=1, mode="move", cool=0.0, **kw):
    _ladder(monkeypatch, v, n=n, **kw)
    monkeypatch.setattr(M, "BEST_BID_ACQ_OFFSET_TICKS", off)
    monkeypatch.setattr(M, "BEST_BID_ACQ_RECENTRE", mode)
    monkeypatch.setattr(M, "BEST_BID_ACQ_COOLDOWN_S", cool)


def test_offset_defaults_and_parsing():
    import os
    if os.getenv("PMUS_BEST_BID_ACQ_OFFSET_TICKS") is None:
        assert M.BEST_BID_ACQ_OFFSET_TICKS == 0
    if os.getenv("PMUS_BEST_BID_ACQ_RECENTRE") is None:
        assert M.BEST_BID_ACQ_RECENTRE == "move"
    if os.getenv("PMUS_BEST_BID_ACQ_COOLDOWN_S") is None:
        assert M.BEST_BID_ACQ_COOLDOWN_S == 0


def test_one_tick_below_best_bid_reopens_after_fill_and_follows(bb,
                                                                 monkeypatch,
                                                                 capsys):
    e, v, box = bb
    _offset(monkeypatch, v, off=1, n=1, pair=False)   # no hedge partner
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert _levels(v) == {D("0.54"): D("0.20")}
    _fill_at(v, "0.54")
    e.step_market(SLUG)                  # the very next pass: re-opened
    assert _levels(v) == {D("0.54"): D("0.20")}
    capsys.readouterr()
    v.bid, v.ask = D("0.57"), D("0.58")   # best bid moves: follow it
    for _ in range(2):
        e.step_market(SLUG)
    assert _levels(v) == {D("0.56"): D("0.20")}
    assert {r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")} == \
        {"acq_ladder:off_ladder"}


def test_our_own_bid_at_the_touch_is_not_chased_down(bb, monkeypatch):
    e, v, box = bb
    _offset(monkeypatch, v, off=1, n=1)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    v.bid = D("0.54")                    # the others left: we are the touch
    for _ in range(3):
        e.step_market(SLUG)
    assert _levels(v) == {D("0.54"): D("0.20")} and v.n == 1


def test_recentre_on_fill_mode(bb, monkeypatch):
    e, v, box = bb
    _offset(monkeypatch, v, off=1, n=3, mode="fill", pair=False)
    box["prob"] = dict(WIDE_YES, p=D("0.70"), lo=D("0.68"), hi=D("0.72"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert set(_levels(v)) == {D("0.54"), D("0.53"), D("0.52")}
    v.bid, v.ask = D("0.58"), D("0.59")   # moved, no fill: kept
    e.step_market(SLUG)
    assert set(_levels(v)) == {D("0.54"), D("0.53"), D("0.52")}
    _fill_at(v, "0.53")                   # a fill: re-centre to 0.57
    for _ in range(2):
        e.step_market(SLUG)
    assert set(_levels(v)) == {D("0.57"), D("0.56"), D("0.55")}


def test_cooldown_holds_new_levels_after_a_fill(bb, monkeypatch, capsys):
    e, v, box = bb
    _offset(monkeypatch, v, off=1, n=2, cool=60.0)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    _fill_at(v, "0.54")
    capsys.readouterr()
    for _ in range(2):
        e.step_market(SLUG)
    assert _levels(v) == {D("0.53"): D("0.20")}
    assert logged(capsys, "BEST_BID_QUOTE")[-1]["why"]["YES"] == \
        "acq_ladder:cooldown"
    monkeypatch.setattr(M, "BEST_BID_ACQ_COOLDOWN_S", 0.0)
    e.step_market(SLUG)
    assert _levels(v) == {D("0.54"): D("0.20"), D("0.53"): D("0.20")}


def test_two_pinned_markets_each_ladder_inside_every_cap(bb, monkeypatch):
    """PMUS_RN1_PIN with two markets and MAX_MARKETS 2: both run the
    ladder, each inside its own $1 joint residual and $12, and together
    inside the campaign unmatched cap (lowered to $0.80: the second market
    gets only the levels that still fit, deepest dropped)."""
    e, v, box = bb
    _offset(monkeypatch, v, off=1, n=5)
    monkeypatch.setenv("PMUS_RN1_PIN", "aec-x,aec-y")
    monkeypatch.setattr(M, "MAX_MARKETS", 2)
    monkeypatch.setattr(R, "TOTAL_UNMATCHED_USD", D("0.80"))
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    for sl in ("aec-x", "aec-y", "aec-x", "aec-y"):
        e.step_market(sl)
    per = {}
    for o in v.orders.values():
        if o["open"]:
            per.setdefault(o["slug"], []).append(o)
    assert set(per) == {"aec-x", "aec-y"}
    assert len(per["aec-x"]) == 5
    tot = D(0)
    for sl in per:
        mk = e.b.m(sl)
        legs = [(o["side"], D(str(o["px"])), D(str(o["qty"])), False)
                for o in mk["orders"].values() if o.get("open")]
        c = R.committed(mk["pos"], mk["cost"], legs)
        assert c["unmatched"] <= D("1.00") and c["spend"] <= R.PER_MARKET_USD
        tot += c["unmatched"]
    assert tot <= D("0.80")
    assert len(per["aec-y"]) < 5


def test_recentre_respects_the_pair_cap_with_a_resting_hedge(bb,
                                                            monkeypatch):
    """Held YES + a resting NO hedge: the anchor never moves to a price the
    pair cost (final_gate) would refuse, so the ladder is not cancelled
    into nothing; every resting YES + NO pair <= 0.97."""
    e, v, box = bb
    _offset(monkeypatch, v, off=1, n=1)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    _fill_at(v, "0.54")
    for _ in range(2):
        e.step_market(SLUG)
    no = [D(str(o["px"])) for o in v.orders.values()
          if o["open"] and o["side"] == "NO"]
    assert no
    v.bid, v.ask = D("0.57"), D("0.58")
    for _ in range(2):
        e.step_market(SLUG)
    yes = _levels(v, "YES")
    assert yes, "ladder cancelled into nothing"
    no = [D(str(o["px"])) for o in v.orders.values()
          if o["open"] and o["side"] == "NO"]
    assert all(p + max(no) <= R.PAIR_CAP for p in yes)
