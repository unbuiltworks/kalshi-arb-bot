"""POST-PAIR ACCUMULATION for the two-sided Win-Win PAIR mode
({"phased": 2, "two_sided_open": true}; default off).

Diagnosed on the production runner + executor + simulated venue (97eec329):
the executor judged the high-water reserve on the orders it was about to
REPLACE, not on the set it wanted, so every post-pair set was placed and
cancelled on the next step (RESERVE_BREACH_CANCEL), and once a residual fill
put the filled floor below the threshold every order -- including the
floor-improving COMPLETE -- was withdrawn for the rest of the window. The
proposal ladder also shrank BOTH sides (1 / 0.5 / 0.25) before trying the
light-side COMPLETE alone. Correction: the reserve is judged on the wanted
set (never placed when it breaches) with bound min(threshold, filled floor);
post-pair, the COMPLETE at the full gap is tried before shrinking and sizes
are the largest admissible on the 0.01 grid. All limits unchanged.
Offline and deterministic; not evidence about the real venue or economics."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_pairfirst as P
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DN = WW.UP, WW.DOWN
CFG = P.CFG


def test_unit_set_reserve_ok_matches_reserve_breach_above_threshold():
    fills = [(UP, D("1"), D("0.45")), (DN, D("1"), D("0.45"))]   # floor 0.10 = high water
    q, c = {UP: D("1"), DN: D("1")}, {UP: D("0.45"), DN: D("0.45")}
    for pend in ([], [(DN, D("0.05"), D("0.50"), D(0))], [(DN, D("0.5"), D("0.50"), D(0))],
                 [(UP, D("0.1"), D("0.4"), D(0)), (DN, D("0.1"), D("0.5"), D(0))]):
        assert WW.set_reserve_ok(qty=q, cost=c, pending=pend, fills=fills, cfg=CFG) is not \
            WW.reserve_breach(qty=q, cost=c, pending=pend, fills=fills, cfg=CFG)


def test_unit_below_threshold_only_floor_non_lowering_orders():
    # pair locked (high water 0.05), then a residual DOWN fill: floor -0.235 < threshold 0.025
    fills = [(DN, D("0.5"), D("0.225")), (UP, D("0.5"), D("0.225")), (DN, D("0.5"), D("0.285"))]
    q, c = {UP: D("0.5"), DN: D("1")}, {UP: D("0.225"), DN: D("0.51")}
    assert WW.reserve_breach(qty=q, cost=c, pending=[], fills=fills, cfg=CFG)   # old: everything withdrawn
    ok = lambda p: WW.set_reserve_ok(qty=q, cost=c, pending=p, fills=fills, cfg=CFG)  # noqa: E731
    assert ok([(UP, D("0.5"), D("0.40"), D(0))])            # COMPLETE of the gap: cannot lower the floor
    assert not ok([(DN, D("0.05"), D("0.40"), D(0))])       # EXTEND of the heavy side: refused
    assert not ok([(UP, D("0.5"), D("0.40"), D(0)), (DN, D("0.05"), D("0.40"), D(0))])
    assert not ok([(UP, D("1.5"), D("0.40"), D(0))])        # far past the gap: DOWN outcome below the floor


def _run(tmp_path, mp, path, px):
    log = []
    real = X.Btc5mExecutor._winwin_set_step

    def w(self, market, now, t, report, tr, mine, others, st_, cfg):
        out = real(self, market, now, t, report, tr, mine, others, st_, cfg)
        log.append((t, tr.get("why"), list(tr.get("placed_kinds") or [])))
        return out
    mp.setattr(X.Btc5mExecutor, "_winwin_set_step", w)
    return P.run(tmp_path, mp, path, px) + (log,)


@pytest.mark.parametrize("name", ["reversals", "oscillating", "chop_fast", "lock_then_trend"])
def test_reversals_complete_additional_pairs_no_reserve_churn(tmp_path, monkeypatch, name):
    path, px = P.TABLE[name]
    sim, rep, r, calls, log = _run(tmp_path, monkeypatch, path, px)
    s = P.summary(r, rep)
    increments, m_prev = 0, D(0)
    for c in calls:
        m = min(c["qty"]["UP"], c["qty"]["DOWN"])
        increments += m > m_prev
        m_prev = m
    assert increments >= 2                                    # pairs beyond the initial one
    assert s["matched"] > CFG["add_qty"]
    assert s["residual"] <= D("0.05")                         # completed, not left one-sided
    assert all(why != "RESERVE_BREACH_CANCEL" for _, why, _ in log)   # never placed then cancelled
    for c in calls:                                           # every proposal stays inside the limits
        if c["out"] and c["tr"].get("subset_risk"):
            assert c["tr"]["subset_risk"]["ok"]
    P.assert_limits(r, rep)


@pytest.mark.parametrize("name", ["one_way", "up_trend"])
def test_one_way_unchanged_bounded(tmp_path, monkeypatch, name):
    path, px = P.TABLE[name]
    sim, rep, r, calls, log = _run(tmp_path, monkeypatch, path, px)
    assert min(r["up"], r["dn"]) == 0 and max(r["up"], r["dn"]) == CFG["add_qty"]
    assert all(o["kind"] != "EXTEND" for c in calls for o in c["out"])    # no averaging down
    P.assert_limits(r, rep)
