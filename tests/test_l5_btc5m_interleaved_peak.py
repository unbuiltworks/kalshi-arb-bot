"""An earlier resting order can fill on both sides of a later complement.
Offline scripted venue. The executor reads, books, saves and reloads every fill.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_execution as X
from src import l5_btc5m_profit_keep as PK
from src import l5_btc5m_winwin_seed as WW
from tests.test_l5_btc5m_execution import MARKET, Rig


def _rest(rig, side, qty, price):
    # Begin with an acknowledged, completely unfilled maker in both records.
    rig.tick()
    cid = X.COID_PREFIX + str(len(rig.venue.sent))
    intent = dict(client_order_id=cid, market=MARKET, side=side, price=price,
                  qty=qty, post_only=True, reason=WW.REASON, mode="MAKER")
    oid = rig.venue.submit(intent)["order_id"]
    rig.ex._ledger["orders"][cid] = dict(
        intent, venue_order_id=oid, state=X.LIVE, filled_qty="0",
        filled_cost="0", created_at=rig.now.isoformat())
    assert rig.ex._save_or_halt()
    return oid


def _observe(rig, oid, cumulative, delta):
    rig.tick()
    rig.venue.fill(oid, cumulative)
    result = rig.ex.poll()
    assert not result["error"] and not result["uncertain"]
    assert [(r["venue_order_id"], r["qty"]) for r in result["fills"]] == [(oid, D(delta))]
    assert not rig.ex.poll()["fills"]  # a repeated cumulative read books nothing
    st = rig.ex._profit_lock_state(MARKET)
    assert st["ok"], st
    return WW.floor(st["qty"], st["cost"])


@pytest.mark.parametrize("heavy,light", [("DOWN", "UP"), ("UP", "DOWN")])
@pytest.mark.parametrize("restart", [False, True])
def test_interleaved_partial_preserves_half_of_observed_peak(tmp_path, monkeypatch,
                                                           heavy, light, restart):
    monkeypatch.setenv("L5_BTC5M_WINWIN_SEED", "ON")
    monkeypatch.setenv("L5_BTC5M_WINWIN_SEED_PARAMS", '{"phased":2,"two_sided_open":true}')
    monkeypatch.setenv("L5_BTC5M_C6_INTEGRATED", "ON")
    monkeypatch.setenv(PK.ENV, '{"retain":0.50}')
    rig = Rig(tmp_path)
    a = _rest(rig, light, ".50", ".35")
    b = _rest(rig, heavy, ".50", ".54")
    _observe(rig, a, ".50", ".50")
    assert _observe(rig, b, ".50", ".50") == D(".055")
    rung = _rest(rig, heavy, ".12", ".20")
    assert _observe(rig, rung, ".05", ".05") == D(".045")
    comp = _rest(rig, light, ".05", ".60")
    assert _observe(rig, comp, ".05", ".05") == D(".065")
    if restart:
        assert not rig.restart().halted_reason
    assert _observe(rig, rung, ".12", ".07") == D(".051")
    if restart:
        assert not rig.restart().halted_reason
    st = rig.ex._profit_lock_state(MARKET)
    assert st["ok"] and not st["pending"]
    assert st["qty"] == {light: D(".55"), heavy: D(".62")}
    assert st["cost"] == {light: D(".205"), heavy: D(".294")}
    # Spending .0171 leaves .0339, still above .0325. Spending .0209
    # leaves .0301, above the incorrect creation-order threshold of .0275.
    cfg = WW.config()
    dcfg = DI.engine_config()
    assert cfg["retain_frac"] == dcfg["retain_frac"] == D(".5")
    for side, qty, px, allowed in [(heavy, ".09", ".19", True),
                                   (light, ".07", ".80", True),
                                   (heavy, ".11", ".19", False)]:
        cand = [(side, D(qty), D(px), D("0"))]
        for engine in (None, dcfg):
            assert rig.ex._winwin_reserve_ok(st, cand, cfg, engine, {}) is allowed
        evidence = {}
        why = rig.ex._profit_keep_refusal(MARKET, [(side, D(qty), D(px), True)], evidence)
        assert why == (None if allowed else PK.REFUSAL)
    assert D(evidence["profit_keep"]["high_water"]) == D(".065")
    # Historical fill lots remain available for pricing. Only reserve
    # protection uses the observed peak, even after a restart.
    assert WW.high_water(st["fills"]) == D(".055")
    assert st["ww_observed_peak"] == D(".065")
    assert len(st["fills"]) == 4
