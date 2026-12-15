"""Maker-hybrid PAIR-ECONOMIC OPENING ADMISSION (`L5_BTC5M_MH_OPEN_ADMISSION`, exact PAIR_ECON; DEFAULT OFF).

Off: the open_band mid test is exactly as before (OUTSIDE_OPEN_BAND). On: the band is not consulted; an opening is
admitted only when the unshaded all-in pair <= pair_ceiling, the touch sellers on both sides cover the quantity
(absent size refuses) and the executor's unchanged risk_fn (every leg filling alone) admits it.
Offline; mechanism only, not venue evidence."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_maker_hybrid as H

UP, DN = "UP", "DOWN"
ON = {MH.ENV: "YES", MH.OPEN_ADMISSION_ENV: "PAIR_ECON"}
SKEW = {"bid": "0.71", "ask": "0.72", "bid_shares": "500", "ask_shares": "500"}      # UP mid 0.715


def _risk(limits=None):
    """The executor's window check on a flat window: every subset of the legs (each leg alone included)."""
    def fn(legs):
        rk = WW.subset_risk({UP: D(0), DN: D(0)}, {UP: D(0), DN: D(0)},
                            [(l_["side"], l_["qty"], l_["price"], D(0)) for l_ in legs], limits or {})
        return rk["ok"], D(rk["worst"]["loss"]), rk["breach"] or None
    return fn


def test_switch_is_exact_and_needs_m():
    assert not MH.open_admission_pair_econ({})
    assert not MH.open_admission_pair_econ({MH.OPEN_ADMISSION_ENV: "PAIR_ECON"})          # M off
    for bad in ("pair_econ", "PAIR_ECON ", "YES", "ON", "", "BAND"):
        assert not MH.open_admission_pair_econ({MH.ENV: "YES", MH.OPEN_ADMISSION_ENV: bad}), bad
        assert "open_admission" not in MH.config({MH.ENV: "YES", MH.OPEN_ADMISSION_ENV: bad})
    assert MH.open_admission_pair_econ(ON)
    # off: the config dict is exactly the release before it (no new key); on: one key, one label suffix
    assert MH.config({MH.ENV: "YES"}) == dict(MH.DEFAULTS)
    c = MH.config(ON)
    assert c["open_admission"] == "PAIR_ECON" and dict(c, open_admission=None) != dict(MH.DEFAULTS)
    assert MH.mode_label(c, ON).endswith("+OPEN_PAIR_ECON")
    assert "PAIR_ECON" not in MH.mode_label(MH.config({MH.ENV: "YES"}), {MH.ENV: "YES"})
    # INVALID params stay INVALID with the switch on
    assert MH.config(dict(ON, **{MH.PARAMS_ENV: "{"})) == MH.INVALID


def test_off_band_refuses_on_admits_outside_band_same_prices_rule():
    off = MH.config({MH.ENV: "YES"})
    assert MH.opening_prices(off, SKEW)[1]["why"] == "OUTSIDE_OPEN_BAND"
    on = MH.config(ON)
    # the band function is untouched even with the key present; the switch routes `opening` to the PAIR_ECON one
    assert MH.opening_prices(on, SKEW)[1]["why"] == "OUTSIDE_OPEN_BAND"
    px, tr = MH.opening_prices_pair_econ(on, SKEW)
    # one-tick spread: each side's best bid - 2 ticks; UP 0.69, DOWN (bid 0.28) 0.26; pair 0.95 <= 0.96
    assert px == {UP: D("0.69"), DN: D("0.26")}
    assert tr["admission"] == "PAIR_ECON" and tr["band_would_refuse"] is True and tr["pair_cost_all_in"] == "0.95"
    # inside the band PAIR_ECON gives the band's own prices
    for book in ({"bid": "0.49", "ask": "0.51"}, {"bid": "0.50", "ask": "0.51"}, {"bid": "0.46", "ask": "0.52"}):
        assert MH.opening_prices_pair_econ(on, book)[0] == MH.opening_prices(off, book)[0]


def test_pair_econ_refuses_instead_of_shading_above_the_ceiling():
    on, off = MH.config(ON), MH.config({MH.ENV: "YES"})
    book = {"bid": "0.49", "ask": "0.50"}
    # fee 0.01/share: 0.47 + 0.48 + 0.02 = 0.97 > 0.96 -- the band rule shades, PAIR_ECON refuses
    px, tr = MH.opening_prices(off, book, D("0.01"))
    assert px is not None and "shaded_for_pair_ceiling" in tr
    px, tr = MH.opening_prices_pair_econ(on, book, D("0.01"))
    assert px is None and tr["why"] == "OPEN_PAIR_ECON_CEILING" and tr["pair_cost_all_in"] == "0.97"
    # never at or above the ask, whatever the mid
    assert MH.opening_prices_pair_econ(on, {"bid": "0.97", "ask": "0.98"})[1]["why"] == "OPEN_PRICE_INVALID"
    assert MH.opening_prices_pair_econ(on, {"bid": "x"})[1]["why"] == "BOOK_UNREADABLE"


def test_depth_unknown_refuses_and_depth_caps_quantity():
    on = MH.config(ON)
    legs, tr = MH.opening(cfg=on, book={"bid": "0.71", "ask": "0.72"}, risk_fn=_risk())
    assert legs == [] and tr["why"] == "OPEN_DEPTH_UNKNOWN"
    legs, tr = MH.opening(cfg=on, book=dict(SKEW, ask_shares=None), risk_fn=_risk())
    assert legs == [] and tr["why"] == "OPEN_DEPTH_UNKNOWN"
    legs, tr = MH.opening(cfg=on, book=dict(SKEW, ask_shares="0.004"), risk_fn=_risk())
    assert legs == [] and tr["why"] == "OPEN_DEPTH"
    # UP sellers = UP ask size; DOWN sellers = UP bid size
    legs, tr = MH.opening(cfg=on, book=dict(SKEW, bid_shares="0.20"), risk_fn=_risk())
    assert {l_["qty"] for l_ in legs} == {D("0.20")} and tr["depth_shares"] == {UP: "500", DN: "0.20"}
    # off: sizes are never read (the band decides)
    off = MH.config({MH.ENV: "YES"})
    legs, _ = MH.opening(cfg=off, book={"bid": "0.49", "ask": "0.51"}, risk_fn=_risk())
    assert [l_["qty"] for l_ in legs] == [D("0.50"), D("0.50")]


@pytest.mark.parametrize("lims", [{}, {"unmatched_usd": "0.30", "window_loss_usd": "0.30"}])
def test_single_leg_loss_is_bounded_by_the_unchanged_limits(lims):
    on = MH.config(ON)
    legs, tr = MH.opening(cfg=on, book={"bid": "0.84", "ask": "0.85", "bid_shares": "900", "ask_shares": "900"},
                          risk_fn=_risk(lims))
    cap = min(D(lims.get("unmatched_usd", "0.40")), D(lims.get("window_loss_usd", "0.50")))
    assert legs and all(D(v) <= cap for v in tr["single_leg_cost_usd"].values())
    # UP 0.82 alone: 0.50 would cost 0.41 > 0.40: the quantity is reduced, never the limit raised
    q = legs[0]["qty"]
    assert q < D("0.50") and q * D("0.82") <= cap < (q + D("0.01")) * D("0.82")


def _skew_path(t):
    """UP mid 0.715 (outside 0.40-0.60) all window; after t=20 UP dips one tick so our UP bid fills."""
    b = D("0.71") if t < 20 else D("0.68")
    return {"bid": b, "ask": b + D("0.01"), "age_s": 0.1}


def _run(tmp_path, mp, on):
    mp.delenv(MH.OPEN_ADMISSION_ENV, raising=False)
    if on:
        mp.setenv(MH.OPEN_ADMISSION_ENV, "PAIR_ECON")
    sim = H._msim(tmp_path, mp, path=_skew_path, fallback=True,
                  params=json.dumps({"ladder_mode": "CYCLE", "ld_max_adds": 1}))
    sim.session.run()
    return sim


def test_e2e_off_no_opening_outside_band_on_opens_bounded(tmp_path, monkeypatch):
    off = _run(tmp_path / "off", monkeypatch, False)
    assert H.ww(off) == [] and not [s for s in off.venue.sent if s.get("post_only") is False]
    whys = {(s.get("maker_hybrid") or {}).get("plan", {}).get("opening", {}).get("why")
            for s in off.steps() if s.get("maker_hybrid")}
    assert "OUTSIDE_OPEN_BAND" in whys
    on = _run(tmp_path / "on", monkeypatch, True)
    sent = H.ww(on)
    assert sent and {s["side"] for s in sent[:2]} == {UP, DN}
    assert all(s.get("post_only") is True for s in sent[:2])
    H.bounded(on)
