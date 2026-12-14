"""DYNAMIC COMPLETION (default OFF): pure pricing, verified taker fee (counterfactual only) and adaptive
completion integration. Offline; a quoted price is not a fill."""
from __future__ import annotations

from decimal import Decimal as D

from src import l5_btc5m_be_completion as BE
from src import l5_btc5m_dyn_completion as DYN
from tests import test_l5_btc5m_adaptive_completion as TAC

INV_0340 = {"UP": (D("0"), D("0")), "DOWN": (D("0.5"), D("0.065"))}   # DOWN 0.50 @ 0.13, BE 0.87


def test_flag_default_off():
    assert DYN.on({}) is False and DYN.on({DYN.ENV: "on"}) is False and DYN.on({DYN.ENV: "ON"}) is True


def test_taker_fee_verified_coefficient_and_rounding():
    assert DYN.TAKER_FEE_THETA == D("0.11")
    assert DYN.taker_fee(D("0.50"), D("100")) == D("2.75")          # 0.11*100*.25
    assert DYN.taker_fee(D("0.82"), D("0.5")) == D("0.01")          # 0.008118 -> 0.01
    assert DYN.taker_fee(D("0.98"), D("0.12")) == D("0.00")


def test_be_cap_whole_inventory():
    assert DYN.be_cap(INV_0340, "UP", D("0.5")) == D("0.87")


def test_price_never_crosses_never_above_cap_and_taker_not_placed():
    for bid, ask in (("0.85", "0.86"), ("0.86", "0.87"), ("0.90", "0.91"), ("0.78", "0.82")):
        px, tr = DYN.price(inv=INV_0340, light="UP", U=D("0.5"), book={"bid": bid, "ask": ask},
                           base_px=D("0.78"), time_left_s=200)
        assert tr["taker_counterfactual"]["placed"] is False
        if px is not None:
            assert px < D(ask) and px <= D("0.87")


def test_hold_when_no_positive_ev():
    px, tr = DYN.price(inv=INV_0340, light="UP", U=D("0.5"), book={"bid": "0.80", "ask": "0.82"},
                       p_up="0.60", base_px=D("0.75"), time_left_s=200)
    assert px is None and tr["why"] == "HOLD_EV"


def test_less_time_moves_toward_the_touch():
    kw = dict(inv=INV_0340, light="UP", U=D("0.5"), book={"bid": "0.84", "ask": "0.86"}, base_px=D("0.79"),
              sigma=0.004)
    early, _ = DYN.price(time_left_s=280, **kw)
    late, _ = DYN.price(time_left_s=22, **kw)
    assert late >= early


def test_adaptive_off_identical(monkeypatch):
    monkeypatch.delenv(DYN.ENV, raising=False)
    monkeypatch.delenv(BE.ENV, raising=False)
    off = TAC.run(TAC.DOWN_HELD, [], "0.40", "0.43", 0.50, ac_loss_budget_usd=D("0.05"))
    assert "dyn_completion" not in off["adaptive_completion"]


def test_adaptive_on_prices_within_cap(monkeypatch):
    monkeypatch.delenv(BE.ENV, raising=False)
    monkeypatch.setenv(DYN.ENV, "ON")
    on = TAC.run(TAC.DOWN_HELD, [], "0.40", "0.43", 0.50, ac_loss_budget_usd=D("0.05"))
    tr = on["adaptive_completion"]
    assert "dyn_completion" in tr
    for o in on["orders"]:
        if o.get("op") == "PLACE" and o.get("side") == "UP":
            assert D(str(o["price"])) < D("0.43") and o.get("post_only", True) is not False


def test_adaptive_be_takes_precedence(monkeypatch):
    monkeypatch.setenv(BE.ENV, "ON")
    monkeypatch.setenv(DYN.ENV, "ON")
    on = TAC.run(TAC.DOWN_HELD, [], "0.40", "0.43", 0.30, ac_loss_budget_usd=D("0.05"))
    assert on["adaptive_completion"]["price"] == "0.42" and "dyn_completion" not in on["adaptive_completion"]
