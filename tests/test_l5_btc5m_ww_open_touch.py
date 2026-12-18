"""Opening touch cap (L5_BTC5M_WW_OPEN_TOUCH_TICKS; default unset = unchanged). Offline, deterministic."""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_btc5m_winwin_seed as WW

TWO = json.dumps({"phased": 2, "two_sided_open": True})
Z = {"UP": D("0"), "DOWN": D("0")}
LIM = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"),
       "side_usd": D("1.20"), "exposure_usd": D("2.00")}
BOOK_0530 = {"bid": "0.19", "ask": "0.20"}   # 05:30Z decision book: UP 0.19/0.20, DOWN bid 0.80


def _ps(book=BOOK_0530, qty=None, cost=None, own=None, t=4.12):
    cfg = WW.config({WW.PARAMS_ENV: TWO})
    return WW.propose_set(qty=dict(qty or Z), cost=dict(cost or Z), pending=[], fills=[], book=book,
                          t_in_window_s=t, cfg=cfg, cap_usd=D("2"), limits=LIM, own=own)


def _px(out):
    return {o["side"]: o["price"] for o in out}


def test_unset_reproduces_0530_dead_leg(monkeypatch):
    monkeypatch.delenv(WW.OPEN_TOUCH_TICKS_ENV, raising=False)
    out, tr = _ps()
    assert _px(out) == {"UP": D("0.14"), "DOWN": D("0.75")}   # 5 ticks below each touch, pair 0.89
    assert "open_touch" not in tr


def test_cap_two_ticks_0530(monkeypatch):
    monkeypatch.setenv(WW.OPEN_TOUCH_TICKS_ENV, "2")
    out, tr = _ps()
    assert _px(out) == {"UP": D("0.17"), "DOWN": D("0.78")}   # pair 0.95 <= 0.96
    assert tr["subset_risk"]["ok"] and tr["open_touch"]["ticks"] == 2


def test_pair_above_max_skips_step(monkeypatch):
    monkeypatch.setenv(WW.OPEN_TOUCH_TICKS_ENV, "1")      # 0.99 - 0.02 = 0.97 > 0.96
    out, tr = _ps()
    assert out == [] and tr["why"] == "OPEN_TOUCH_PAIR_ABOVE_MAX"
    monkeypatch.setenv(WW.OPEN_TOUCH_PAIR_MAX_ENV, "0.99")  # out of range -> default 0.96
    assert _ps()[0] == []


def test_drifted_resting_leg_is_repriced(monkeypatch):
    monkeypatch.setenv(WW.OPEN_TOUCH_TICKS_ENV, "2")
    book = {"bid": "0.24", "ask": "0.26"}                  # UP moved up; resting UP 0.17 is 7 below
    out, _ = _ps(book=book, own=[("UP", D("1"), D("0.17")), ("DOWN", D("1"), D("0.78"))], t=7)
    assert _px(out)["UP"] == D("0.22")


def test_inactive_once_a_leg_filled(monkeypatch):
    q, c = {"UP": D("0"), "DOWN": D("1")}, {"UP": D("0"), "DOWN": D("0.75")}
    monkeypatch.delenv(WW.OPEN_TOUCH_TICKS_ENV, raising=False)
    base = _ps(book={"bid": "0.24", "ask": "0.26"}, qty=q, cost=c, t=8)
    monkeypatch.setenv(WW.OPEN_TOUCH_TICKS_ENV, "2")
    on = _ps(book={"bid": "0.24", "ask": "0.26"}, qty=q, cost=c, t=8)
    assert base[0] == on[0] and "open_touch" not in on[1]


def test_invalid_values_are_unset(monkeypatch):
    for v in ("0", "6", "x", "2.5"):
        monkeypatch.setenv(WW.OPEN_TOUCH_TICKS_ENV, v)
        assert WW.open_touch_ticks() is None
