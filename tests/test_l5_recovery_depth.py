"""Offline sensitivity to displayed depth at arrival. Never grants admission."""
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_r10_admission import LANE
from tests.test_l5_btc5m_winwin_live_fix2 import T0


def arrival_case(env, workdir, depth, slip="0"):
    """One synthetic DOWN ask level. Ledger charges limit price conservatively."""
    remaining = D(depth)
    events = []

    def on_arrival(sim, oid, intent):
        nonlocal remaining
        if intent.get("post_only") is not False or intent.get("reason") != "TAKER_OPEN_COMPLETE":
            return
        assert intent["side"] == "DOWN"
        assert oid in sim.venue.by_oid and oid not in sim.venue.retired
        book = sim.path(sim.clock() - T0.timestamp())
        ask = 1 - D(str(book["bid"])) + D(slip)
        limit = D(str(intent["price"]))
        qty = min(remaining, D(str(intent["qty"]))) if ask <= limit else D(0)
        events.append((ask, limit, qty))
        if qty > 0:
            sim.venue.fill(oid, qty)
            remaining -= qty

    result = A.run_scenario(env, "stranded_mild", A.SCENARIOS["stranded_mild"],
                            conservative=D("0.7604"), venue=D("20.7"),
                            workdir=str(workdir), post_submit=on_arrival)
    return result, events


@pytest.mark.parametrize("depth,slip,filled", [
    ("0", "0", "0"), ("0.25", "0", "0.25"), ("0.50", "0", "0.50"),
    ("0.50", "0.01", "0.50"), ("0.50", "0.02", "0")])
def test_recovery_at_arrival(tmp_path, depth, slip, filled):
    result, events = arrival_case(A.proposed(LANE, "0.5", scaled=True), tmp_path, depth, slip)
    assert events == [(D(".56") + D(slip), D(".57"), D(filled))]
    rec = result["reconcile"]
    assert rec["qty_match"]
    assert D(rec["ledger_qty"]["UP"]) == D(".50")
    assert D(rec["ledger_qty"]["DOWN"]) == D(filled)
    assert result["recovery_check"]["ok"] is (D(filled) == D(".50"))
    assert D(rec["payoff_if_down_usd"]) <= 0
