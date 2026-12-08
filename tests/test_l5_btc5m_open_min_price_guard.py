"""L5_BTC5M_OPEN_MIN_PRICE: default-OFF opening min-price guard.

In a window flat on both sides, a post-only opening leg priced strictly
below the floor is not sent. It never touches a window that holds
inventory, so it can never delay a completion.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (   # noqa: F401
    MARKET, Rig, T0, Venue, armed, clean_env, scripted)

ENV = X.OPEN_MIN_PRICE_ENV
FLAT = {C.UP: {"qty": D("0")}, C.DOWN: {"qty": D("0")}}


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def leg(side="UP", price="0.35", qty="0.08", reason="STRADDLE_LEG",
        post_only=True, intent="BUY"):
    return {"op": "PLACE", "side": side, "price": D(price), "qty": D(qty),
            "post_only": post_only, "intent": intent, "reason": reason}


def reasons(rep):
    return [r["reason"] for r in rep["refused"]]


@pytest.mark.parametrize("raw,exp", [
    (None, None), ("", None), ("  ", None), ("abc", None), ("nan", None),
    ("inf", None), ("0", None), ("0.005", None), ("0.51", None),
    ("1", None), ("-0.4", None), ("0.40", D("0.40")), (" 0.4 ", D("0.4")),
    ("0.01", D("0.01")), ("0.50", D("0.50"))])
def test_env_reader(monkeypatch, raw, exp):
    if raw is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, raw)
    assert X.open_min_price() == exp


def test_cheap_flat_opening_is_blocked():
    d = X.open_min_price_block(leg(price="0.35"), FLAT, D("0.40"))
    assert d == {"side": "UP", "price": "0.35", "min_price": "0.40"}


@pytest.mark.parametrize("order,inv,floor", [
    (leg(price="0.35"), FLAT, None),                       # off
    (leg(price="0.40"), FLAT, D("0.40")),                  # at the floor
    (leg(price="0.61"), FLAT, D("0.40")),                  # above
    (leg(price="0.35", post_only=False), FLAT, D("0.40")), # not maker
    (leg(price="0.35", intent="SELL"), FLAT, D("0.40")),
    (leg(price="0.35", reason="LATE_FAVORITE"), FLAT, D("0.40")),
    (leg(price="0.35"), {C.UP: {"qty": D("0")}, C.DOWN: {"qty": D("0.08")}},
     D("0.40")),                                           # completion
    (leg(price="0.35"), {C.UP: {"qty": D("0.08")}, C.DOWN: {"qty": D("0")}},
     D("0.40")),                                           # extend
    (leg(price="0.35"), None, D("0.40")),                  # unreadable
    (leg(price="0.35"), {C.UP: {}}, D("0.40")),
    ({"op": "CANCEL", "id": "x"}, FLAT, D("0.40")),
    (leg(side="X"), FLAT, D("0.40")),
])
def test_everything_else_is_sent(order, inv, floor):
    assert X.open_min_price_block(order, inv, floor) is None


def test_unset_is_sent_exactly_as_before(rig, armed, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    scripted(monkeypatch, leg(price="0.35"))
    rep = rig.step(bid="0.35", ask="0.36")
    assert reasons(rep) == [] and len(rig.venue.sent) == 1
    assert rig.sent()[0] == ("UP", D("0.35"), D("0.08"))


def test_on_the_cheap_opening_is_dropped(rig, armed, monkeypatch):
    monkeypatch.setenv(ENV, "0.40")
    scripted(monkeypatch, leg(price="0.35"))
    rep = rig.step(bid="0.35", ask="0.36")
    assert reasons(rep) == [X.OPEN_MIN_PRICE_REASON]
    assert rep["placed"] == [] and len(rig.venue.sent) == 0
    assert rep["refused"][0]["detail"]["min_price"] == "0.40"
    assert len(rig.ex.orders()) == 0


def test_on_the_favorite_opening_is_sent(rig, armed, monkeypatch):
    monkeypatch.setenv(ENV, "0.40")
    scripted(monkeypatch, leg(side="DOWN", price="0.63"))
    rep = rig.step(bid="0.35", ask="0.36")
    assert reasons(rep) == [] and len(rig.venue.sent) == 1


def test_on_a_cheap_completion_is_never_dropped(rig, armed, monkeypatch):
    monkeypatch.setenv(ENV, "0.40")
    scripted(monkeypatch, leg(side="DOWN", price="0.63"))
    rig.step(bid="0.35", ask="0.36")
    rig.venue.fill("v1")
    scripted(monkeypatch, leg(price="0.33"))
    rep = rig.tick(5.0).step(bid="0.32", ask="0.33")
    assert X.OPEN_MIN_PRICE_REASON not in reasons(rep)
    assert len(rig.venue.sent) == 2
