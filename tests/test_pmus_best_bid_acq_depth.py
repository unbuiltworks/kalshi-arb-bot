"""PMUS_BEST_BID_ACQ_DEPTH / PMUS_BEST_BID_ACQ_HEDGE_DEPTH (default 0 = off):
below-touch candidates for the favorite acquisition policy. A favoured
touch that fails the EV admission (or only the intl guard) rests the highest
admissible bid below it; an unfavoured touch too dear to pair held
inventory rests the hedge at the highest price that pairs inside the pair
cap. Every cap, the $1 joint worst case, final_gate, pauses, halts and the
lock still apply. Also: PMUS netting / average-cost accounting (pure).
No network, no orders, no money."""
from decimal import Decimal as D

import pytest

from src import pmus_pilot_pnl as PP
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, _fill, bb  # noqa: F401
from tests.test_pmus_best_bid_acquisition import _committed, _mode
from tests.test_pmus_best_bid_pair_admit import \
    test_one_dollar_residual_cap_holds_under_stress as _cap_stress
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)

FAV_YES = dict(PROB, p=D("0.55"), lo=D("0.54"), hi=D("0.56"))
# live 1 Dec shape: NO favoured, conservative NO fair 1 - hi = 0.515
LIVE_NO = dict(PROB, p=D("0.45"), lo=D("0.415"), hi=D("0.485"))


def _depth(monkeypatch, fav=True, hedge=False, ticks=10):
    monkeypatch.setattr(M, "BEST_BID_ACQ_DEPTH", fav)
    monkeypatch.setattr(M, "BEST_BID_ACQ_HEDGE_DEPTH", hedge)
    monkeypatch.setattr(M, "BEST_BID_ACQ_DEPTH_MAX_TICKS", ticks)


class _Guard:
    """intl guard stand-in: not cheap above `limit` (per side)."""

    def __init__(self, limit):
        self.limit, self.stats = limit, {"blocked": 0, "ok": 0}

    def verdict(self, slug, prices, tick):
        bad = {s: str(p) for s, p in prices.items()
               if D(str(p)) > self.limit.get(s, D(1))}
        return {"ok": not bad, "why": "intl_says_not_cheap" if bad else
                "intl_confirms"}


def test_defaults_off():
    import os
    if os.getenv("PMUS_BEST_BID_ACQ_DEPTH") is None:
        assert M.BEST_BID_ACQ_DEPTH is False
    if os.getenv("PMUS_BEST_BID_ACQ_HEDGE_DEPTH") is None:
        assert M.BEST_BID_ACQ_HEDGE_DEPTH is False
    if os.getenv("PMUS_BEST_BID_ACQ_DEPTH_MAX_TICKS") is None:
        assert M.BEST_BID_ACQ_DEPTH_MAX_TICKS == 10


def test_flags_off_never_reach_depth_and_refuse_as_before(bb, monkeypatch,
                                                          capsys):
    e, v, box = bb
    _mode(monkeypatch, "favorite")

    def boom(*a, **k):
        raise AssertionError("depth reached with the flags off")
    monkeypatch.setattr(e, "_bb_acq_depth", boom)
    v.bid, v.ask = D("0.53"), D("0.55")
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == []
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["why"]["YES"] == "bb_negative_edge"
    assert "depth" not in q["acq"]


def test_favoured_touch_fails_edge_rests_below(bb, monkeypatch, capsys):
    """Touch 0.53: 0.54 - 0.53 - 0.01 < 0.01. One tick below (0.52) nets
    exactly the 0.01 minimum: it rests there, 1-contract clip."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _depth(monkeypatch)
    v.bid, v.ask = D("0.53"), D("0.55")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.52", "1")]
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["admission"]["YES"]["ok"] is True
    assert q["admission"]["YES"]["depth_from"] == "0.53"
    assert q["acq"]["depth"] == {"YES": "0.52"}
    assert q["why"]["NO"] == "acq_favorite:not_favored"


def test_live_pattern_no_favoured(bb, monkeypatch):
    """NO favoured, conservative fair 0.515, NO touch 0.54 (YES 0.45/0.46):
    the touch nets -0.035; the highest admissible bid is 0.49 (5 ticks)."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _depth(monkeypatch)
    box["prob"] = dict(LIVE_NO)
    v.bid, v.ask = D("0.45"), D("0.46")
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.49", "1")]
    a = M.Engine.best_bid_admit(LIVE_NO, "NO", D("0.49"))
    assert a["ok"] and not M.Engine.best_bid_admit(LIVE_NO, "NO",
                                                   D("0.50"))["ok"]


def test_max_ticks_bounds_the_depth(bb, monkeypatch):
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _depth(monkeypatch, ticks=4)                 # 0.49 is 5 ticks below
    box["prob"] = dict(LIVE_NO)
    v.bid, v.ask = D("0.45"), D("0.46")
    e.step_market(SLUG)
    assert resting(v) == []


def test_deteriorating_fair_cancels_and_reprices_lower(bb, monkeypatch,
                                                      capsys):
    """Not mechanical buying into a falling probability: the resting depth
    bid is cancelled when it stops passing the admission, and the next bid
    is the (lower) admissible price; no bid once nothing within the tick
    limit is admissible."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _depth(monkeypatch, ticks=3)
    v.bid, v.ask = D("0.53"), D("0.55")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.52", "1")]
    box["prob"] = dict(FAV_YES, lo=D("0.53"), p=D("0.54"))
    capsys.readouterr()
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == [("YES", "0.51", "1")]
    assert [r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")] == \
        ["acq_depth:above_admissible"]          # 0.52 no longer admits
    box["prob"] = dict(FAV_YES, lo=D("0.45"), p=D("0.56"), hi=D("0.57"))
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == []                     # 0.43 needed: > 3 ticks
    assert [r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")] == \
        ["economic:admission_fails"]


def test_guard_only_refusal_rests_where_the_guard_passes(bb, monkeypatch,
                                                         capsys):
    """Live 22:00Z: the touch passed the admission (+1.5c) and the intl
    guard refused it (intl_says_not_cheap). With the flag the guard is
    re-checked at each lower price; a resting bid above that price is
    cancelled (acq_depth:above_admissible)."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    _depth(monkeypatch)
    v.bid, v.ask = D("0.48"), D("0.50")         # YES 0.54-0.48-0.01 = 0.05
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "1")]
    e.guard = _Guard({"YES": D("0.46")})
    capsys.readouterr()
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == [("YES", "0.46", "1")]
    assert [r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")] == \
        ["acq_depth:above_admissible"]
    _depth(monkeypatch, fav=False)              # flag off: guard refuses
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == []


def test_depth_replenishes_after_fills_inside_the_joint_cap(bb,
                                                            monkeypatch):
    """At 0.49 the $1.00 joint residual allows two unpaired contracts
    (0.98); the third is refused. Every step the joint worst case is
    <= $1.00 (filled + resting + reserved)."""
    e, v, box = bb
    _mode(monkeypatch, "favorite", pair=False)
    _depth(monkeypatch)
    box["prob"] = dict(LIVE_NO)
    v.bid, v.ask = D("0.45"), D("0.46")
    e.step_market(SLUG)
    for _ in range(3):
        if any(o["open"] and o["side"] == "NO" for o in v.orders.values()):
            _fill(v, "NO")
        for _ in range(2):
            e.step_market(SLUG)
            assert _committed(e)["unmatched"] <= D("1.00")
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["NO"])) == 2
    assert D(str(mk["cost"]["NO"])) == D("0.98")
    assert resting(v) == []


def test_hedge_depth_rests_below_touch_inside_pair_cap(bb, monkeypatch,
                                                       capsys):
    """Held YES 1 @0.52, NO touch 0.47: 0.99 > 0.97, so without the flag no
    hedge rests. With it the hedge rests at 0.45 (0.45 + 0.52 = 0.97),
    sized to the 1 unpaired contract; the joint worst case stays <= $1."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")
    v.bid, v.ask = D("0.52"), D("0.53")
    box["prob"] = dict(PROB, p=D("0.61"), lo=D("0.60"), hi=D("0.62"))
    e.step_market(SLUG)
    _fill(v, "YES")
    for _ in range(2):
        e.step_market(SLUG)
    assert all(s != "NO" for s, _p, _q in resting(v))
    _depth(monkeypatch, fav=False, hedge=True)
    capsys.readouterr()
    for _ in range(2):
        e.step_market(SLUG)
        assert _committed(e)["unmatched"] <= D("1.00")
    assert [x for x in resting(v) if x[0] == "NO"] == [("NO", "0.45", "1")]
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["admission"]["NO"]["why"] == "bb_pairing_depth"
    assert q["acq"]["depth"]["NO"] == "0.45"
    # the hedge fills: a pair at 0.97, nothing unpaired
    _fill(v, "NO")
    e.step_market(SLUG)
    mk = e.b.m(SLUG)
    assert (D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))) == (1, 1)
    assert D(str(mk["cost"]["YES"])) + D(str(mk["cost"]["NO"])) == D("0.97")


def test_hedge_depth_needs_pair_admit_and_held_inventory(bb, monkeypatch):
    e, v, box = bb
    _mode(monkeypatch, "favorite", pair=False)
    _depth(monkeypatch, fav=False, hedge=True)
    v.bid, v.ask = D("0.52"), D("0.53")
    box["prob"] = dict(PROB, p=D("0.61"), lo=D("0.60"), hi=D("0.62"))
    e.step_market(SLUG)                          # flat: no hedge at all
    assert resting(v) == [("YES", "0.52", "1")]
    _fill(v, "YES")
    for _ in range(2):
        e.step_market(SLUG)
    assert all(s != "NO" for s, _p, _q in resting(v))   # pair admit off


def test_hedge_depth_counts_the_resting_favourite_bid(bb, monkeypatch):
    """A resting favoured bid is a pairing partner too (final_gate pair
    cost): the hedge prices against max(held average, that bid)."""
    e, v, box = bb
    _mode(monkeypatch, "favorite", cap="2.00")
    _depth(monkeypatch, fav=False, hedge=True)
    v.bid, v.ask = D("0.50"), D("0.53")
    box["prob"] = dict(PROB, p=D("0.61"), lo=D("0.60"), hi=D("0.62"))
    e.step_market(SLUG)
    _fill(v, "YES")                     # held YES 1 @0.50
    for _ in range(3):
        e.step_market(SLUG)
    yes = [x for x in resting(v) if x[0] == "YES"]
    no = [x for x in resting(v) if x[0] == "NO"]
    assert no, resting(v)
    ref = max([D("0.50")] + [D(p) for _s, p, _q in yes])
    assert all(D(p) + ref <= R.PAIR_CAP for _s, p, _q in no)


@pytest.mark.parametrize("seed", [3, 5, 7, 11, 19])
def test_joint_one_dollar_cap_holds_with_depth(bb, monkeypatch, seed):
    """The Route B $1.00 joint residual stress (simultaneous fills,
    partials, a lost answer, a crash mid-send) with favorite + both depth
    flags on."""
    monkeypatch.setattr(M, "BEST_BID_ACQ", "favorite")
    _depth(monkeypatch, fav=True, hedge=True)
    _cap_stress(bb, monkeypatch, (0,), True, seed)


# ------------------------------------------------- netting / average cost
def test_pair_cash_is_realized_at_pairing_on_average_cost():
    """PMUS nets a YES+NO pair when the second leg fills. The book keeps
    gross per-side quantity and cost; realized pair cash = matched * (1 -
    avg YES - avg NO) - fees, the residual carries its side's AVERAGE cost.
    A later fill restates the split (not the total)."""
    mk = {"pos": {"YES": "1", "NO": "1"}, "cost": {"YES": "0.55",
                                                   "NO": "0.40"},
          "orders": {"a": {"filled": "1"}, "b": {"filled": "1"}}}
    v = {"qty": D(2), "trades": 2, "qty_unreadable": 0, "charged": D(0),
         "credited": D(0), "resolved": False}
    r = PP.market_result(mk, v, venue_net=D(0), check_position=True)
    assert r["status"] == "paired_flat"
    assert D(r["realized_pair_cash"]) == D("0.05")
    # a second YES at 0.45 (dip): avg YES 0.50, venue holds +1 YES
    mk["pos"]["YES"], mk["cost"]["YES"] = "2", "1.00"
    mk["orders"]["c"] = {"filled": "1"}
    v["qty"] = D(3)
    r2 = PP.market_result(mk, v, venue_net=D(1), check_position=True)
    assert D(r2["realized_pair_cash"]) == D("0.10")      # restated
    assert D(r2["residual_cost"]) == D("0.50")           # average, not 0.45
    assert D(r2["realized_pair_cash"]) - D(r2["residual_cost"]) == \
        D("0.05") - D("0.45")                            # total unchanged
    # the venue must hold |YES - NO|; otherwise the netting is unproven
    assert PP.market_result(mk, v, venue_net=D(2),
                            check_position=True)["status"] == \
        "position_unconfirmed"
