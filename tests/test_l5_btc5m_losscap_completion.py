"""BOUNDED LOSS-CAP COMPLETION (default OFF; 2026-12-13, C4 13:25Z) on the REAL
executor (`_winwin_step` -> `_winwin_set_step`, real `WW.propose_set`, `_place`,
`_cancel`, durable ledger, shared reservation) plus the pure pricing rule. Only
the VENUE is a double. Offline; a quoted price is not a fill."""
from __future__ import annotations

import itertools
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from src import l5_shared_reservation as RESV
from tests import test_l5_btc5m_completion_reprice as CR
from tests.test_l5_btc5m_execution import armed, clean_env, rig  # noqa: F401

UP, DN = WW.UP, WW.DOWN
CFG = CR.CFG
step, held, opened_and_down_filled = CR.step, CR.held, CR.opened_and_down_filled


@pytest.fixture
def ww(monkeypatch, armed):                                  # noqa: F811
    monkeypatch.setenv(WW.ENV, "ON")
    monkeypatch.setenv(WW.PARAMS_ENV, CR.TWO)


def lc_on(monkeypatch, mode="BREAKEVEN", **params):
    monkeypatch.setenv(WW.LOSSCAP_ENV, mode)
    if params:
        monkeypatch.setenv(WW.LOSSCAP_PARAMS_ENV, json.dumps(params))


def run_moved_away(rig, p_up="0.45"):                        # noqa: F811
    """DN 0.5 @0.64 filled; UP then runs away from the 0.26 partner (bid 0.40)."""
    opened_and_down_filled(rig)
    rig.ex._step_p = (p_up, 1.0)
    out = [step(rig, "0.40", "0.42", t) for t in (60.0, 62.0, 64.0)]
    return out


# ---------------------------------------------------------------- config
def test_config_default_off_and_invalid():
    assert WW.losscap_config({}) is None
    assert WW.losscap_config({WW.LOSSCAP_ENV: "OFF"}) is None
    assert WW.losscap_config({WW.LOSSCAP_ENV: "TAKER"}) == WW.INVALID
    assert WW.losscap_config({WW.LOSSCAP_ENV: "EV",
                              WW.LOSSCAP_PARAMS_ENV: '{"cap": 1.05}'}) == WW.INVALID
    c = WW.losscap_config({WW.LOSSCAP_ENV: "ev"})
    assert c["mode"] == "EV" and c["cap"] == D("1.00")


# ---------------------------------------------------------------- pure rule
def _lc(mode, **kw):
    return dict(WW.LOSSCAP_DEFAULTS, mode=mode, **kw)


def test_rule_never_above_bid_never_above_cap():
    for mode, ha, bid, base, p, fee, cap in itertools.product(
            ("BREAKEVEN", "EV"), ("0.10", "0.25", "0.64", "0.79"),
            ("0.05", "0.30", "0.75", "0.98"), ("0.01", "0.20", "0.66"),
            ("0", "0.3", "0.5", "0.9", "1"), ("0", "0.01"), ("0.95", "1.00")):
        px, tr = WW.losscap_price(side=DN, heavy_avg=D(ha), fee=D(fee), bid=D(bid),
                                  base_px=D(base), p_up=p, p_age_s=1,
                                  lc=_lc(mode, cap=D(cap)))
        if px is not None:
            assert px <= D(bid) and px > D(base)
            assert D(ha) + px + D(fee) <= D(cap)
            if mode == "EV":
                assert px + D(fee) <= (1 - D(p)) + D("0.01")


def test_rule_refuses_unreadable_or_stale_p_and_not_moved_away():
    kw = dict(side=UP, heavy_avg=D("0.64"), fee=D(0), bid=D("0.40"), base_px=D("0.28"))
    assert WW.losscap_price(p_up=None, p_age_s=1, lc=_lc("EV"), **kw)[1]["why"] == "P_UNREADABLE"
    assert WW.losscap_price(p_up="0.5", p_age_s=99, lc=_lc("EV"), **kw)[1]["why"] == "P_STALE"
    kw["base_px"] = D("0.40")
    assert WW.losscap_price(p_up="0.5", p_age_s=1, lc=_lc("EV"), **kw)[1]["why"] == "NOT_MOVED_AWAY"


def test_ev_variant_holds_when_completion_is_overpriced():
    kw = dict(side=UP, heavy_avg=D("0.64"), fee=D(0), bid=D("0.40"), base_px=D("0.28"), p_age_s=1)
    px, tr = WW.losscap_price(p_up="0.30", lc=_lc("EV"), **kw)
    assert px is None and tr["why"] == "HOLD_PREFERRED"
    px, tr = WW.losscap_price(p_up="0.30", lc=_lc("BREAKEVEN"), **kw)
    assert px == D("0.36")


def test_propose_set_flag_off_identical_grid():
    q = {UP: D("0"), DN: D("0.5")}
    c = {UP: D("0"), DN: D("0.32")}
    for bid, ask in (("0.20", "0.21"), ("0.40", "0.42"), ("0.70", "0.72")):
        for t in (10, 60, 150, 200, 250):
            for own in ([], [(UP, "0.5", "0.15")]):
                a = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book={"bid": bid, "ask": ask},
                                   cfg=CFG, t_in_window_s=t, own=own)
                b = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book={"bid": bid, "ask": ask},
                                   cfg=CFG, t_in_window_s=t, own=own, losscap=None, p_up="0.9",
                                   p_age_s=1)
                assert a == b


def test_propose_set_cap_room_respected():
    q = {UP: D("0"), DN: D("0.5")}
    c = {UP: D("0"), DN: D("0.32")}
    out, tr = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book={"bid": "0.40", "ask": "0.42"},
                             cfg=CFG, t_in_window_s=60, own=[], cap_usd=D("0.45"),
                             losscap=_lc("BREAKEVEN"), p_up="0.5", p_age_s=1)
    assert tr["losscap"]["why"] == "LOSSCAP_COMPLETE"
    assert sum(o["qty"] * o["price"] for o in out) + D("0.32") <= D("0.45")
    assert all(o["side"] == UP and o["price"] == D("0.36") for o in out)


def test_propose_set_risk_limits_respected():
    q = {UP: D("0"), DN: D("0.5")}
    c = {UP: D("0"), DN: D("0.32")}
    lims = {"exposure_usd": D("0.40"), "side_usd": D("0.40")}
    out, tr = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book={"bid": "0.40", "ask": "0.42"},
                             cfg=CFG, t_in_window_s=60, own=[], limits=lims,
                             losscap=_lc("BREAKEVEN"), p_up="0.5", p_age_s=1)
    assert tr["losscap"]["why"] == "LOSSCAP_COMPLETE"
    assert out and all(o["price"] == D("0.36") for o in out)
    assert D("0.32") + sum(o["qty"] * o["price"] for o in out) <= D("0.40")
    assert WW.subset_risk(q, c, [(o["side"], o["qty"], o["price"], ZERO_FEE) for o in out], lims)["ok"]


ZERO_FEE = D("0")


# ---------------------------------------------------------------- executor
def test_exec_flag_off_identical(rig, ww, monkeypatch):      # noqa: F811
    monkeypatch.setenv(WW.LOSSCAP_ENV, "OFF")
    out = run_moved_away(rig)
    ups = [D(s["price"]) for s in rig.venue.sent if s["side"] == UP]
    assert ups == [D("0.26"), D("0.28")]
    for _rep, tr in out:
        assert "losscap" not in tr and "losscap_config" not in tr


def test_exec_invalid_config_is_off(rig, ww, monkeypatch):   # noqa: F811
    monkeypatch.setenv(WW.LOSSCAP_ENV, "TAKER")
    out = run_moved_away(rig)
    assert [D(s["price"]) for s in rig.venue.sent if s["side"] == UP] == [D("0.26"), D("0.28")]
    assert out[0][1]["losscap_config"] == "INVALID_OFF"


@pytest.mark.parametrize("mode", ["BREAKEVEN", "EV"])
def test_exec_losscap_maker_at_cap_never_crosses(rig, ww, monkeypatch, mode):  # noqa: F811
    lc_on(monkeypatch, mode)
    out = run_moved_away(rig, p_up="0.45")
    assert out[0][1]["losscap"]["why"] == "LOSSCAP_COMPLETE"
    ups = [s for s in rig.venue.sent if s["side"] == UP]
    assert [D(s["price"]) for s in ups] == [D("0.26"), D("0.36")]
    s = ups[-1]
    assert s["post_only"] is True and D(s["price"]) <= D("0.40") < D("0.42")
    assert D(s["qty"]) == D("0.5")
    assert D(s["price"]) + D("0.64") <= D("1.00")        # cap incl. fees (0)
    assert all(not s_.get("taker") for s_ in rig.venue.sent)


def test_exec_ev_holds_when_p_low(rig, ww, monkeypatch):     # noqa: F811
    lc_on(monkeypatch, "EV")
    out = run_moved_away(rig, p_up="0.20")
    assert out[0][1]["losscap"]["why"] == "HOLD_PREFERRED"
    assert [D(s["price"]) for s in rig.venue.sent if s["side"] == UP] == [D("0.26"), D("0.28")]


def test_exec_lower_cap_respected(rig, ww, monkeypatch):     # noqa: F811
    lc_on(monkeypatch, "BREAKEVEN", cap=0.97)
    run_moved_away(rig, p_up="0.45")
    ups = [D(s["price"]) for s in rig.venue.sent if s["side"] == UP]
    assert ups[-1] == D("0.33") and ups[-1] + D("0.64") <= D("0.97")


def test_exec_shared_reservation_limit_respected(rig, ww, monkeypatch):  # noqa: F811
    lc_on(monkeypatch, "BREAKEVEN")
    opened_and_down_filled(rig)
    rig.ex._step_p = ("0.45", 1.0)
    step(rig, "0.40", "0.42", 60.0)                   # v1 cancelled
    assert RESV.reserve(lane="OTHER", key="o", usd="9.60", now=rig.now)["ok"]
    rep, tr = step(rig, "0.40", "0.42", 62.0)
    assert len(rig.venue.sent) == 2 and rep["placed"] == [], (rep, tr)


def test_exec_uncertain_cancel_kept_reserved(rig, ww, monkeypatch):  # noqa: F811
    lc_on(monkeypatch, "BREAKEVEN")
    opened_and_down_filled(rig)
    rig.ex._step_p = ("0.45", 1.0)
    rig.venue.lag["v1"] = 10
    rep, tr = step(rig, "0.40", "0.42", 60.0)
    assert tr["completion_reprice"]["cancel_state"] == "PENDING_HOLD_RESERVATION"
    h = held()
    assert h >= D("0.5") * D("0.26") + D("0.5") * D("0.64")
    rep, tr = step(rig, "0.40", "0.42", 62.0)
    assert len(rig.venue.sent) == 2 and rep["placed"] == []
    assert held() == h
