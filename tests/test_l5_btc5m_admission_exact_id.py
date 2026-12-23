"""#251 (7998419494): a canceled quote must not decide another order's role."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as execution
from tests import l5_btc5m_admission_check as admission
from tests import test_l5_btc5m_winwin_live_fix2 as fixture


@pytest.mark.parametrize("side", ["UP", "DOWN"])
@pytest.mark.parametrize("filled_is_complement", [False, True], ids=["filled-add", "filled-complement"])
def test_reaccumulation_uses_exact_filled_order(tmp_path, monkeypatch, side, filled_is_complement):
    # Script only the order history. Keep run_scenario's send hook, step wrapper
    # and capability classifier intact so the actual join is under test.
    monkeypatch.setattr(execution.Btc5mExecutor, "step", lambda self, **kwargs: {})

    def prepare(sim):
        def send(cid, price):
            order = dict(client_order_id=cid, market=fixture.M0, side=side,
                         price=price, qty="0.25", reason="WINWIN_SEED", post_only=True)
            sim.venue.before_submit(order)
            return order

        def run():
            for cid, light in (("canceled", not filled_is_complement), ("filled", filled_is_complement)):
                # Independent send-time snapshots, same side and price, opposite roles.
                small, large = ("0.25", "0.125"), ("0.50", "0.25")
                up, down = (small, large) if light == (side == "UP") else (large, small)
                admission.inject_position(up, down)(sim)
                order = send(cid, "0.40")
                if cid == "canceled":
                    order.update(state="CANCELED", filled_qty="0", filled_cost="0")
                else:
                    order.update(state="FILLED", filled_qty="0.25", filled_cost="0.10")
                    held = sim.ex._ledger["inventory"][fixture.M0][side]
                    held.update(qty=str(D(held["qty"]) + D("0.25")), cost=str(D(held["cost"]) + D("0.10")))
                sim.ex._ledger["orders"][cid] = order
                sim.ex.step()
            send("next", "0.35")

        sim.session.run = run

    result = admission.run_scenario(
        {"L5_BTC5M_CAMPAIGN_LOSS_HALT": "{}"}, "exact-id", [(0, 0.5), (300, 0.5)],
        conservative=D("0.7604"), venue=D("20.70"), workdir=str(tmp_path), prepare=prepare)
    assert "error" not in result, result.get("error")
    assert result["sent"] == 3
    assert result["reconcile"]["qty_match"]
    assert result["capabilities"]["d_complement"] == 1
    assert result["capabilities"]["f_reaccumulate_after_rebalance"] == int(filled_is_complement)
