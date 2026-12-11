"""L5_BTC5M_MAKER_IMPROVE (default off): bid + 1 tick only when the own
spread is >= 2 ticks and the improved price still clears EV; never crosses.
Synthetic valuations: mechanics only, no economics."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_accum as DA
from src import l5_btc5m_maker_exec as MX
from tests.test_l5_btc5m_dynamic_accum import (  # noqa: F401
    BOOK, NEG, UPV, _env, places, run, tr)


@pytest.fixture(autouse=True)
def _mx(monkeypatch):
    monkeypatch.delenv(MX.FLAG_ENV, raising=False)
    yield


def test_off_is_join():
    (o,) = places(run())
    assert o["price"] == D("0.60")


def test_on_improves_one_tick_when_spread_two_ticks(monkeypatch):
    monkeypatch.setenv(MX.FLAG_ENV, "ON")
    (o,) = places(run())
    assert o["price"] == D("0.61") and o["post_only"] is True
    assert o["price"] < D(BOOK["ask"])


def test_on_one_tick_spread_unchanged(monkeypatch):
    monkeypatch.setenv(MX.FLAG_ENV, "ON")
    (o,) = places(run(book={"bid": "0.60", "ask": "0.61", "age_s": 0.1}))
    assert o["price"] == D("0.60")


def test_improve_refused_when_ev_negative_at_improved():
    v = DA.FixedValuation({"UP": "0.605", "DOWN": "0.30"})
    kw = dict(side=C.UP, own_bid=D("0.60"), own_ask=D("0.62"),
              touch=D("0.60"), tick=D("0.01"), px_hi=D("0.99"),
              valuation=v, vctx={})
    assert MX.improved_price(fee=D("0"), **kw) is None
    v2 = DA.FixedValuation({"UP": "0.62", "DOWN": "0.30"})
    kw["valuation"] = v2
    assert MX.improved_price(fee=D("0"), **kw) == D("0.61")
    assert MX.improved_price(fee=D("0.02"), **kw) is None


def test_on_negative_edge_still_refused(monkeypatch):
    monkeypatch.setenv(MX.FLAG_ENV, "ON")
    assert places(run(val=NEG)) == []


def test_invalid_flag_fails_closed(monkeypatch):
    monkeypatch.setenv(MX.FLAG_ENV, "on")
    r = run()
    assert places(r) == []
    assert tr(r)["why"] == "DACC_MAKER_IMPROVE_CONFIG_INVALID"


def test_helper_never_crosses():
    v = DA.FixedValuation({"UP": "0.99", "DOWN": "0.99"})
    assert MX.improved_price(side=C.UP, own_bid=D("0.60"), own_ask=D("0.61"),
                             touch=D("0.60"), tick=D("0.01"), fee=D("0"),
                             px_hi=D("0.99"), valuation=v, vctx={}) is None
    assert MX.improved_price(side=C.UP, own_bid=D("0.59"), own_ask=D("0.62"),
                             touch=D("0.60"), tick=D("0.01"), fee=D("0"),
                             px_hi=D("0.99"), valuation=v, vctx={}) is None
