"""Regression: one fill may complete inventory AND create new excess.

Evaluation only. No controller decisions, order submission or venue access.
"""
from decimal import Decimal as D

import pytest

from src import l5_action_value as AV


@pytest.mark.parametrize("completion_edge,opening_edge", [
    ("0.02", "-0.03"), ("-0.024", "0.01"), ("0.02", "0.02"),
])
def test_mixed_order_is_valued_by_inventory_role(completion_edge, opening_edge):
    held = {AV.UP: (D("0.05"), D("0.025")),
            AV.DOWN: (D("0"), D("0"))}
    result = AV.evaluate(
        inv=held, book={"bid": "0.48", "ask": "0.50",
                       "bid_shares": "50", "ask_shares": "50"},
        working=[], t=30.0, limits={},
        model={"qty_grid": ["0.02", "0.05", "0.10"],
               "maker_depths": [0], "fill_prob": {0: "0.5"},
               "maker_edge": {0: opening_edge},
               "completion_edge": completion_edge,
               "continuation": {"0:mid": {"p_complete": "0.5",
                                          "edge": "0.01"}}}, top=100)
    candidates = [c for c in result["top"] if c["kind"] == "MAKER"
                  and c["side"] == AV.DOWN and D(c["price"]) == D("0.50")]
    assert len(candidates) == 3
    for c in candidates:
        q = D(c["qty"])
        completed = min(q, D("0.05"))
        excess = q - completed
        v = c["value"]
        assert D(v["completed_qty"]) == completed
        assert D(v["new_excess_qty"]) == excess
        assert D(v["ev_trading"]) == D("0.5") * (
            completed * D(completion_edge) + excess * D(opening_edge))
        assert D(v["ev_continuation"]) == (
            D("0.5") * excess * D("0.5") * D("0.01"))
        assert D(v["ev_total"]) == D(v["ev_trading"]) + D(v["ev_continuation"])


def test_positive_completion_edge_does_not_subsidize_an_unprofitable_flip():
    held = {AV.UP: (D("0.05"), D("0.025")),
            AV.DOWN: (D("0"), D("0"))}
    result = AV.evaluate(
        inv=held, book={"bid": "0.48", "ask": "0.50",
                       "bid_shares": "50", "ask_shares": "50"},
        working=[], t=30.0, limits={},
        model={"qty_grid": ["0.05", "0.10"], "maker_depths": [0],
               "fill_prob": {0: "0.5"}, "maker_edge": {0: "-0.03"},
               "completion_edge": "0.02"}, top=100)
    makers = [c for c in result["top"] if c["kind"] == "MAKER"
              and c["side"] == AV.DOWN and D(c["price"]) == D("0.50")]
    by_qty = {D(c["qty"]): D(c["ev"]) for c in makers}
    assert by_qty[D("0.05")] == D("0.0005")
    assert by_qty[D("0.10")] == D("-0.00025")
