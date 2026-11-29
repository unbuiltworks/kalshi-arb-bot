"""PMUS_RN1_ADAPTIVE_EDGE with PMUS_RN1_LADDER_LEVELS > 1: every resting
level must pass the adaptive need at its own price with the levels in
front of it filled (edge ladder); kept bids are re-judged after a fill;
same-side additions are priced by the inventory term; crypto never takes
a sports slot."""
from decimal import Decimal as D

import pytest

from src import pmus_directional_alloc as DA
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)

FAIR = DA.probability(D("0.52"), D("0.52"), D("0.52"), source="intl")


@pytest.fixture
def ae(eng, monkeypatch):
    e, v = eng
    e.guard = None
    monkeypatch.setattr(M, "RN1_LADDER_LEVELS", 3)
    monkeypatch.setattr(M, "RN1_LADDER_STEP_TICKS", 2)
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_BASE_USD", D("0"))
    monkeypatch.setattr(M, "RN1_AE_UNC_K", D("0"))
    monkeypatch.setattr(M, "RN1_AE_VOL_K", D("0"))
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: FAIR)
    e.b.m(SLUG)
    return e, v


def _yes(v):
    return [r for r in resting(v) if r[0] == "YES"]


def test_low_inventory_term_rests_every_level(ae, monkeypatch):
    e, v = ae
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0.004"))
    e.step_market(SLUG)
    assert len(_yes(v)) == 3          # no one-level cap


def test_each_deeper_level_needs_its_own_edge(ae, monkeypatch):
    """INV .008: needs .032/.064/.096 for 4/8/12 unpaired against edges
    .05/.07/.09 at 0.47/0.45/0.43 -> the deepest is refused."""
    e, v = ae
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0.008"))
    e.step_market(SLUG)
    assert [r[1] for r in _yes(v)] == ["0.45", "0.47"]
    ref = e.b.m(SLUG).get("_tf_last", {}).get("YES")
    assert ref is not None


def test_high_inventory_term_one_level_only_by_economics(ae, monkeypatch):
    e, v = ae
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0.012"))
    e.step_market(SLUG)
    assert [r[1] for r in _yes(v)] == ["0.47"]


def test_kept_levels_are_rejudged_after_a_fill(ae, monkeypatch):
    """Ladder rests with a light inventory term; a fill on the front YES
    level starts the refill cooldown. The deeper bids kept through the
    cooldown are re-judged with the new inventory: a heavier term now
    refuses them and they are cancelled."""
    e, v = ae
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0.004"))
    e.step_market(SLUG)
    assert len(_yes(v)) == 3
    mk = e.b.m(SLUG)
    import time
    mk["pos"]["YES"] = "4"
    mk["cost"]["YES"] = "1.88"
    mk.setdefault("last_fill_t", {})["YES"] = time.time()
    for oid, o in list(v.orders.items()):
        if o["open"] and o["side"] == "YES" and str(o["px"]) == "0.47":
            o["open"] = False
            mk["orders"][oid]["open"] = False
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0.008"))
    e.step_market(SLUG)
    # 0.45 with 4 held + 4 ahead... = 8 unp: need .064 < .07 kept;
    # 0.43 with 12 unp: need .096 > .09 cancelled
    assert [r[1] for r in _yes(v)] == ["0.45"]


def test_adaptive_prices_additions_by_need_not_avg_cost(ae, monkeypatch):
    """Flag on, the replica's average-cost chase ceiling is replaced by the
    adaptive gate (adds_priced_externally); flag off it is not set."""
    e, v = ae
    seen = {}
    real = M.RN1.quotes

    def spy(**kw):
        seen["c"] = dict(kw["c"])
        return real(**kw)
    monkeypatch.setattr(M.RN1, "quotes", spy)
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0.004"))
    e.step_market(SLUG)
    assert seen["c"].get("adds_priced_externally") is True
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    e.step_market(SLUG)
    assert not seen["c"].get("adds_priced_externally")


def test_crypto_market_never_takes_a_sports_slot(eng, monkeypatch):
    e, _v = eng
    monkeypatch.setattr(M, "MAX_MARKETS", 8)
    for i in range(3):
        mk = e.b.m("cpcbtc-updown-1d-2026-11-%02d-2200z" % (i + 1))
        mk["lane"] = M.CR.LANE
    for i in range(8):
        e.b.m("aec-sport-%d" % i)
    assert len(e.sports_active()) == 8
    assert e.slots_used() == 8 and e.full()
    assert all(not M.CR.is_crypto_market(s) for s in e.slot_claimants())
    assert len(e.slot_claimants()) == 8
