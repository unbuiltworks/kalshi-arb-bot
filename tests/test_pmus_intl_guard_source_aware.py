"""PMUS_INTL_GUARD_SOURCE_AWARE (default off): the intl guard may accept a
fresh, independently matched Kalshi fair when its own intl book is missing
or stale. Negative controls: stale Kalshi, unmapped/mismatched Kalshi,
conflicting fresh intl and no fair anywhere all reject. Completions never
consult the guard. Also PMUS_RN1_AE_EXEC_REGATE: the executable px/qty is
judged by rn1_tf_need after RN1_DIRECTIONAL may change it."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_sports_live_fair as LF
from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as X
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)

T = D("0.01")


class _Kalshi:
    """KalshiRef stand-in: reading() is None unless the market mapped."""
    def __init__(self, rd, mapped=True):
        self.rd, self.mapped = rd, mapped

    def note(self, slug, pm=None):
        pass

    def reading(self, slug):
        return self.rd if self.mapped else None


def _guard(intl_mid=None, intl_age=0.0, kalshi=None, on=True,
           slug="aec-x"):
    t = [1000.0]
    g = X.IntlGuard(lambda p: {}, lambda p: [], require=True)
    g.intl = X.IntlBook(clock=lambda: t[0])
    g.resolved[slug] = "TOK"
    if intl_mid is not None:
        g.intl.ingest({"event_type": "book", "asset_id": "TOK",
                       "bids": [{"price": str(round(intl_mid - 0.005, 3)),
                                 "size": "5"}],
                       "asks": [{"price": str(round(intl_mid + 0.005, 3)),
                                 "size": "5"}]})
    t[0] += intl_age
    if on:
        lf = LF.LiveFair(g, kalshi)
        g.alt_fair = lambda s: LF.combine(lf.readings(s))
    return g


@pytest.fixture(autouse=True)
def _lf_env(monkeypatch):
    monkeypatch.setenv("PMUS_LIVE_FAIR", "1")
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl,kalshi")
    monkeypatch.setenv("PMUS_LIVE_FAIR_MAX_AGE_S", "15")


FRESH_K = {"bid": 0.49, "ask": 0.51, "age_s": 1.0}      # mid 0.50


@pytest.mark.parametrize("intl", [None, "stale"])
def test_fresh_kalshi_accepts_when_intl_missing_or_stale(intl):
    g = _guard(intl_mid=0.50 if intl else None,
               intl_age=60.0 if intl else 0.0, kalshi=_Kalshi(FRESH_K))
    v = g.verdict("aec-x", {"YES": D("0.47")}, T)
    assert v["ok"] and v["why"] == "kalshi_confirms_no_intl"
    assert v["fair_source"] == "live:kalshi"


def test_kalshi_says_not_cheap_rejects():
    g = _guard(kalshi=_Kalshi(FRESH_K))
    v = g.verdict("aec-x", {"YES": D("0.50")}, T)
    assert not v["ok"] and v["why"] == "kalshi_says_not_cheap"
    v = g.verdict("aec-x", {"NO": D("0.50")}, T)
    assert not v["ok"] and v["why"] == "kalshi_says_not_cheap"


@pytest.mark.parametrize("rd,mapped", [
    ({"bid": 0.49, "ask": 0.51, "age_s": 30.0}, True),    # stale Kalshi
    ({"bid": 0.40, "ask": 0.50, "age_s": 1.0}, True),     # too wide
    (FRESH_K, False),                                     # not mapped
    (None, True),                                         # no quote
])
def test_negative_controls_reject(rd, mapped):
    g = _guard(kalshi=_Kalshi(rd, mapped))
    v = g.verdict("aec-x", {"YES": D("0.40")}, T)
    assert not v["ok"] and v["why"] == "no_fresh_intl"


def test_no_fair_anywhere_rejects():
    g = _guard(kalshi=None)
    v = g.verdict("aec-x", {"YES": D("0.10")}, T)
    assert not v["ok"] and v["why"] == "no_fresh_intl"


def test_conflicting_fresh_intl_still_rejects():
    # intl fresh at 0.40 says a 0.45 YES bid is not cheap; Kalshi at 0.50
    # would accept it but is never consulted while intl is fresh
    g = _guard(intl_mid=0.40, kalshi=_Kalshi(FRESH_K))
    v = g.verdict("aec-x", {"YES": D("0.45")}, T)
    assert not v["ok"] and v["why"] == "intl_says_not_cheap"


def test_disagreeing_recent_intl_and_kalshi_rejects():
    # intl past the guard's 20 s but inside a widened live-fair age, and
    # disagreeing with Kalshi by more than the limit: combine refuses
    import os
    os.environ["PMUS_LIVE_FAIR_MAX_AGE_S"] = "60"
    try:
        g = _guard(intl_mid=0.40, intl_age=30.0, kalshi=_Kalshi(FRESH_K))
        v = g.verdict("aec-x", {"YES": D("0.30")}, T)
        assert not v["ok"] and v["why"] == "no_fresh_intl"
    finally:
        os.environ["PMUS_LIVE_FAIR_MAX_AGE_S"] = "15"


def test_flag_off_unchanged():
    g = _guard(kalshi=_Kalshi(FRESH_K), on=False)
    v = g.verdict("aec-x", {"YES": D("0.40")}, T)
    assert not v["ok"] and v["why"] == "no_fresh_intl"


def test_alt_error_fails_closed():
    g = _guard(on=False)
    g.alt_fair = lambda s: 1 / 0
    assert not g.verdict("aec-x", {"YES": D("0.40")}, T)["ok"]


# ------------------------------------------------------------ engine level
@pytest.fixture
def eng_sa(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    for k in ("RN1_AE_BASE_USD", "RN1_AE_INV_USD", "RN1_AE_UNC_K",
              "RN1_AE_VOL_K"):
        monkeypatch.setattr(M, k, D("0"))
    monkeypatch.setattr(M, "LIVE_FAIR", True)
    g = X.IntlGuard(lambda p: {}, lambda p: [], require=True)
    g.resolved[SLUG] = None             # intl cannot price this market
    e.guard = g
    kr = _Kalshi({"bid": 0.51, "ask": 0.53, "age_s": 1.0})
    e._live_fair = LF.LiveFair(g, kr)
    e.b.m(SLUG)
    return e, v, kr


def test_engine_flag_off_guard_blocks_opening(eng_sa):
    e, v, _kr = eng_sa
    e.step_market(SLUG)
    assert not any(s == "YES" for s, _p, _q in resting(v))


def test_engine_source_aware_quotes_on_kalshi(eng_sa):
    e, v, _kr = eng_sa
    e.guard.alt_fair = e._guard_alt_fair
    e.step_market(SLUG)
    assert any(s == "YES" for s, _p, _q in resting(v))


def test_engine_source_aware_stale_kalshi_blocks(eng_sa):
    e, v, kr = eng_sa
    kr.rd = {"bid": 0.51, "ask": 0.53, "age_s": 99.0}
    e.guard.alt_fair = e._guard_alt_fair
    e.step_market(SLUG)
    assert not any(s == "YES" for s, _p, _q in resting(v))


def test_engine_completion_unaffected(eng_sa):
    e, v, kr = eng_sa
    kr.rd = None                        # no fair anywhere: openings blocked
    e.guard.alt_fair = e._guard_alt_fair
    mk = e.b.m(SLUG)
    mk["pos"]["YES"] = D("4")
    mk["cost"]["YES"] = D("1.80")
    mk.setdefault("last_fill_t", {})["YES"] = time.time()
    e.step_market(SLUG)
    stages = {o.get("stage") for o in mk["orders"].values()
              if o.get("open") and o["side"] == "NO"}
    assert any(M.is_completion_stage(s) for s in stages), stages


# --------------------------------------------- executable-price re-gate
@pytest.mark.parametrize("regate", [False, True])
def test_exec_regate_judges_resized_bid(eng_sa, monkeypatch, regate):
    e, v, _kr = eng_sa
    e.guard = None
    monkeypatch.setattr(M, "RN1_DIRECTIONAL", True)
    monkeypatch.setattr(M, "RN1_AE_EXEC_REGATE", regate)
    # inventory term: each unpaired contract needs 0.5c of edge
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0.005"))

    def bump(self, slug, mk, q, want, bbo, tick, mq, prob, priced=False):
        for sd in ("YES", "NO"):
            if want.get(sd) and want[sd]["role"] != "complete":
                want[sd] = dict(want[sd], qty=D("20"))
        return prob
    monkeypatch.setattr(M.Engine, "rn1_directional", bump)
    e.step_market(SLUG)
    import json
    key = json.loads(e.b.m(SLUG)["rn1_logged"])
    yes = key["YES"]
    if regate:
        assert yes is None and key["why"]["YES"].endswith(":exec")
    else:
        assert yes is not None and yes[1] == "20"   # the old bypass
