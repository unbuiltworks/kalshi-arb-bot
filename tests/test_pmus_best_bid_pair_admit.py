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
