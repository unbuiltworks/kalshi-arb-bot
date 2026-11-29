"""PMUS_RN1_TF_PREGAME_KALSHI_FAIR (default off): before the LIVE phase, a
market with no settled international band may take its trading-first
probability from a fresh, independently matched Kalshi fair (the live-fair
reading). Negative controls: flag off, stale/wide/unmapped Kalshi, a
conflicting fresh intl, a conflicting fresh sportsbook fair, LIVE phase
untouched, and the conservative EV test still applied."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_sports_live_fair as LF
from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as X
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)
from tests.test_pmus_intl_guard_source_aware import _Kalshi, _guard

K = {"bid": 0.49, "ask": 0.51, "age_s": 1.0}


@pytest.fixture(autouse=True)
def _lf_env(monkeypatch):
    monkeypatch.setenv("PMUS_LIVE_FAIR", "1")
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl,kalshi")
    monkeypatch.setenv("PMUS_LIVE_FAIR_MAX_AGE_S", "15")
    monkeypatch.setenv("PMUS_LIVE_FAIR_MAX_SPREAD", "0.06")
    monkeypatch.setenv("PMUS_LIVE_FAIR_MAX_DISAGREE", "0.04")


@pytest.fixture
def e_pk(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "LIVE_FAIR", True)
    monkeypatch.setattr(M, "RN1_TF_PREGAME_KALSHI_FAIR", True)
    monkeypatch.setattr(M, "RN1_DIR_SHARP", False)
    g = X.IntlGuard(lambda p: {}, lambda p: [], require=True)
    g.resolved[SLUG] = None
    e.guard = g
    kr = _Kalshi(dict(K))
    e._live_fair = LF.LiveFair(g, kr)
    e.b.m(SLUG)
    return e, kr


def test_flag_off_no_fair(e_pk, monkeypatch):
    e, _kr = e_pk
    monkeypatch.setattr(M, "RN1_TF_PREGAME_KALSHI_FAIR", False)
    assert e.rn1_directional_prob(SLUG) is None


def test_fresh_kalshi_gives_conservative_band(e_pk):
    e, _kr = e_pk
    pr = e.rn1_directional_prob(SLUG)
    assert pr is not None and pr["source"].startswith("pregame:live:kalshi")
    assert D(str(pr["lo"])) < D("0.50") < D(str(pr["hi"]))


@pytest.mark.parametrize("rd,mapped", [
    ({"bid": 0.49, "ask": 0.51, "age_s": 99.0}, True),      # stale
    ({"bid": 0.40, "ask": 0.60, "age_s": 1.0}, True),       # wide
    (dict(K), False),                                        # unmapped
    (None, True)])
def test_negative_controls(e_pk, rd, mapped):
    e, kr = e_pk
    kr.rd, kr.mapped = rd, mapped
    assert e.rn1_directional_prob(SLUG) is None


def test_conflicting_fresh_intl_rejects(e_pk, monkeypatch):
    e, kr = e_pk
    monkeypatch.setattr(M, "RN1_FAIR_STABLE_S", 1e9)   # intl fresh, unsettled
    g = _guard(intl_mid=0.60, slug=SLUG, on=False)
    e.guard = g
    e._live_fair = LF.LiveFair(g, kr)
    assert e.rn1_directional_prob(SLUG) is None


def test_agreeing_fresh_intl_widens(e_pk, monkeypatch):
    e, kr = e_pk
    monkeypatch.setattr(M, "RN1_FAIR_STABLE_S", 1e9)   # intl fresh, unsettled
    g = _guard(intl_mid=0.52, slug=SLUG, on=False)
    e.guard = g
    e._live_fair = LF.LiveFair(g, kr)
    pr = e.rn1_directional_prob(SLUG)
    assert pr is not None and "intl" in pr["confirmed_by"]


def test_conflicting_sportsbook_rejects(e_pk):
    e, _kr = e_pk
    e.b.d["sharp_shadow"] = {SLUG: {"fair_yes": "0.60", "t": time.time()}}
    assert e.rn1_directional_prob(SLUG) is None
    e.b.d["sharp_shadow"] = {SLUG: {"fair_yes": "0.51", "t": time.time()}}
    assert e.rn1_directional_prob(SLUG) is not None


def test_live_phase_untouched(e_pk, monkeypatch):
    e, _kr = e_pk
    e.__dict__.setdefault("_lf_phase", {})[SLUG] = M.PH.LIVE
    called = []
    monkeypatch.setattr(M.Engine, "rn1_pregame_kalshi_fair",
                        lambda self, s: called.append(s))
    e.rn1_directional_prob(SLUG)
    assert called == []


def test_conservative_ev_still_applies(e_pk, monkeypatch):
    e, _kr = e_pk
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    pr = e.rn1_directional_prob(SLUG)
    mk = e.b.m(SLUG)
    # fair 0.50 conservative < 0.50: a bid at 0.49 cannot clear 2c of edge
    assert e.rn1_trading_first_why(SLUG, mk, "YES", D("0.49"), D("0.01"),
                                   pr) == "tf_negative_ev"
    assert e.rn1_trading_first_why(SLUG, mk, "YES", D("0.40"), D("0.01"),
                                   pr) is None


def test_error_fails_closed(e_pk, monkeypatch):
    e, _kr = e_pk
    monkeypatch.setattr(LF, "combine", lambda *a, **k: 1 / 0)
    assert e.rn1_pregame_kalshi_fair(SLUG) is None
