"""PMUS_RN1_ADAPTIVE_EDGE + PMUS_LIVE_FAIR together: a LIVE-phase market
whose only fresh in-play reference is Kalshi gets its exposure-adding bid
judged by rn1_tf_need (adaptive) against the live:kalshi band, and a
completion is never blocked by either flag (even with no live fair)."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_sports_live_fair as LF
from src import pmus_sports_phase as PH
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)


class _Kalshi:
    def __init__(self, rd):
        self.rd = rd

    def note(self, slug, pm=None):
        pass

    def reading(self, slug):
        return self.rd


@pytest.fixture
def both(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_BASE_USD", D("0"))
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0"))
    monkeypatch.setattr(M, "RN1_AE_UNC_K", D("0"))
    monkeypatch.setattr(M, "RN1_AE_VOL_K", D("0"))
    monkeypatch.setattr(M, "LIVE_FAIR", True)
    monkeypatch.setenv("PMUS_LIVE_FAIR", "1")
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl,kalshi")
    e.guard = None                      # no intl reading: Kalshi only
    kr = _Kalshi({"bid": 0.51, "ask": 0.53, "age_s": 1.0})
    e._live_fair = LF.LiveFair(None, kr)
    calls = []
    real = M.Engine.rn1_tf_need

    def spy(self, mk, side, qty, prob, slug=""):
        nd = real(self, mk, side, qty, prob, slug)
        calls.append((side, prob.get("source"), "adaptive" in nd))
        return nd
    monkeypatch.setattr(M.Engine, "rn1_tf_need", spy)
    e.b.m(SLUG)                         # no game_start -> LIVE phase
    return e, v, kr, calls


def test_live_kalshi_band_quotes_through_adaptive_need(both):
    e, v, _kr, calls = both
    e.step_market(SLUG)
    assert e._lf_phase[SLUG] == PH.LIVE
    assert e._live_fair.last[SLUG]["source"] == "live:kalshi"
    assert ("YES", "live:kalshi", True) in calls
    tl = e.b.m(SLUG)["_tf_last"]["YES"]
    assert tl["source"] == "live:kalshi" and "adaptive" in tl
    assert any(s == "YES" for s, _p, _q in resting(v))


@pytest.mark.parametrize("fresh", [True, False])
def test_completion_never_blocked_by_either_flag(both, fresh):
    e, v, kr, _calls = both
    if not fresh:
        kr.rd = None                    # live fair refuses: prob None
    mk = e.b.m(SLUG)
    mk["pos"]["YES"] = D("4")
    mk["cost"]["YES"] = D("1.80")
    mk.setdefault("last_fill_t", {})["YES"] = time.time()
    e.step_market(SLUG)
    if not fresh:
        assert e.rn1_directional_prob(SLUG) is None
    no = [r for r in resting(v) if r[0] == "NO"]
    assert no, resting(v)
    roles = {o.get("stage") for o in mk["orders"].values()
             if o.get("open") and o["side"] == "NO"}
    assert any(M.is_completion_stage(s) for s in roles), roles
