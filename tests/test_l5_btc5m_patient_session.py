"""Offline production Session in one window of the three-window fixture.
Prices and initial inventory are scripted. Only the simulated book decides
if the Session's orders fill. The zero-dwell control can win or lose.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.test_l5_btc5m_three_window_recovery_review import lane


def _initial_position(sim):
    # Populate the venue and ledger with acknowledged makers, then let the
    # executor book their fills. Preserve the .19 lot apart from the .54 lot.
    for i, (side, qty, price) in enumerate([
            ("UP", ".50", ".35"), ("DOWN", ".50", ".54"), ("DOWN", ".10", ".19")]):
        cid, oid = X.COID_PREFIX + "seed" + str(i), "seed" + str(i)
        intent = dict(client_order_id=cid, market=F.M0, side=side, qty=qty,
                      price=price, mode="MAKER", post_only=True, action="BUY", reason=WW.REASON)
        sim.venue.by_oid[oid] = intent
        sim.venue.cum[oid] = "0"
        sim.ex._ledger["orders"][cid] = dict(
            intent, venue_order_id=oid, state=X.LIVE, filled_qty="0", filled_cost="0",
            created_at=F.T0.isoformat(), slot=0, klass="OPEN", strategy="ACCUMULATE")
        sim.venue.fill(oid)
        result = sim.ex.poll()
        assert not result["error"] and not result["uncertain"]
        fill, = result["fills"]
        assert fill["venue_order_id"] == oid and fill["qty"] == D(qty)


def _run(tmp_path, env, bid_at_17, bid_at_19):
    snapshots = {}

    def book(t):
        bid = D(".68" if t < 9 else ".77" if t < 17 else bid_at_17 if t < 19 else bid_at_19)
        return dict(bid=bid, ask=bid + D(".01"), age_s=.1, bid_shares=100, ask_shares=100)

    def prepare(sim):
        _initial_position(sim)
        step = sim.ex.step

        def observe(**kwargs):
            report = step(**kwargs)
            t = kwargs["t_in_window_s"]
            if t <= 20:
                snapshots[t] = (report, A._reconcile(sim.ex, F.M0))
            return report
        sim.ex.step = observe

    def inspect(sim, out):
        assert not sim.ex.live_orders() and not sim.venue.open_orders()
        assert sim.ex.sync_reservation()["ok"]
        assert D(X.RESV.aggregate()["usd"]) == 0

    result = A.run_scenario(env, "patient", book, conservative=D(".7604"),
                            venue=D("20.70"), workdir=str(tmp_path),
                            prepare=prepare, inspect=inspect)
    assert result["preflight"] == "PASSED" and result["transport_armed"]
    assert not result["blocked"] and not result["refusals"]
    assert all(o["post_only"] for o in result["orders"])
    assert result["reconcile"]["qty_match"]
    return snapshots, result


def _payoffs(state):
    return D(state["payoff_if_up_usd"]), D(state["payoff_if_down_usd"])


@pytest.mark.parametrize("bid17,bid19", [(".67", ".67"), (".70", ".70"), (".70", ".82")])
def test_full_session_conditional_cost_of_patience(tmp_path, lane, bid17, bid19):
    patient, held = _run(tmp_path, lane, bid17, bid19)
    quick, chased = _run(tmp_path, dict(lane, L5_BTC5M_AC_MIN_DWELL_S="0"), bid17, bid19)
    for steps in (patient, quick):
        first, = steps[0][0]["placed"]
        assert first["side"] == "UP" and D(first["price"]) == D(".68") and D(first["qty"]) == D(".10")
    initial = patient[0][0]["placed"][0]["client_order_id"]
    for t in (10, 15):
        assert patient[t][0]["winwin"]["kept"] == [initial]
        assert not patient[t][0]["cancelled"] and not patient[t][0]["placed"]
    assert quick[10][0]["cancelled"][0]["terminal"]
    replacement, = quick[15][0]["placed"]
    assert replacement["side"] == "UP" and D(replacement["price"]) == D(".77")

    # At second 17 the immediate reprice has filled on every path. An unfilled
    # resting order triggers no extra decision, so use the latest observation.
    assert _payoffs(quick[17][1]) == (D(".059"),) * 2
    if bid17 == ".67":
        assert _payoffs(patient[17][1]) == _payoffs(held["reconcile"]) == (D(".068"),) * 2
    else:
        assert 17 not in patient
        assert _payoffs(patient[20][1]) == _payoffs(held["reconcile"]) == (D(".036"), D(".136"))
        assert patient[20][0]["cancelled"][0]["terminal"]
        assert [(o["t"], D(o["price"])) for o in held["orders"] if o["side"] == "UP"] == [
            (0, D(".68")), (25, D(".81" if bid19 == ".82" else ".70"))]
    if bid19 == ".82":
        # The next swing fills two further DOWN rungs in the quick arm.
        assert D(chased["reconcile"]["rows_qty"]["DOWN"]) == D(".70")
        assert _payoffs(chased["reconcile"]) == (D(".0325"), D(".1325"))
    else:
        assert _payoffs(chased["reconcile"]) == (D(".059"),) * 2
