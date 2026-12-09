"""Regression (#251 19:22Z): resting orders count toward exposure but NEVER
as owned inventory or as a settlement-floor/hedge credit."""
import dataclasses
from decimal import Decimal as D

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_sizing as DS
from src import pmus_l5_payoff as PO

FLAT = {"UP": (D(0), D(0)), "DOWN": (D(0), D(0))}
DOWN_002 = [{"id": "a", "side": "DOWN", "price": D("0.02"), "qty": D("5"),
             "age_s": 1}]


def _ds(inv, rest, qty="5"):
    res = {"orders": [{"op": "PLACE", "side": "UP", "price": "0.40",
                       "qty": qty, "post_only": True, "intent": "BUY",
                       "reason": "X"}]}
    return DS.apply(res, book={"bid": "0.40", "ask": "0.42",
                               "bid_shares": "1000", "ask_shares": "1000"},
                    t_in_window_s=100, inventory=inv, resting=rest,
                    p_up="0.40", p_age_s=1, loss_room_usd="10")


def test_payoff_quantity_down_002_resting_gives_no_up_clip():
    """The case found earlier: DOWN 0.02 resting made a negative-edge UP
    order a 'hedge' that locked both outcomes, sized at the full clip."""
    p = dataclasses.replace(C.Params(), straddle_payoff_risk=D("1"))
    a = C.payoff_quantity("UP", D("0.42"), FLAT, D("0.44"), D("0.46"), p,
                          D("5"), resting=[])
    b = C.payoff_quantity("UP", D("0.42"), FLAT, D("0.44"), D("0.46"), p,
                          D("5"), resting=DOWN_002)
    assert a["qty"] is None and b["qty"] is None
    assert b["why"] == a["why"]


def test_buy_plan_ignores_opposite_side_ahead():
    cfg = {"risk": D("1"), "open_risk": D(0), "keep": D(1),
           "hedge_max_cost": D("0.02"), "min_gain": D(0)}
    pos, cost = {"YES": D(0), "NO": D(0)}, {"YES": D(0), "NO": D(0)}
    r0 = PO.buy_plan(pos, cost, "YES", D("0.42"), D("5"), D("-0.02"), cfg)
    r1 = PO.buy_plan(pos, cost, "YES", D("0.42"), D("5"), D("-0.02"), cfg,
                     ahead=[("NO", D("0.02"), D("5"))])
    assert r1["qty"] == r0["qty"]
    assert r1["why"] == r0["why"] == "negative_edge_not_a_hedge"


def test_buy_plan_same_side_ahead_still_charged():
    cfg = {"risk": D("1"), "open_risk": D(0), "keep": D(1),
           "hedge_max_cost": D("0.02"), "min_gain": D(0)}
    pos, cost = {"YES": D(0), "NO": D(0)}, {"YES": D(0), "NO": D(0)}
    r = PO.buy_plan(pos, cost, "YES", D("0.40"), D("5"), D("0.05"), cfg,
                    ahead=[("YES", D("0.40"), D("5"))])
    assert r["before"]["held"]["YES"] == D("5")


def test_dynamic_sizing_no_hedge_credit_from_resting():
    big = [dict(DOWN_002[0], qty=D("500"))]
    out = _ds({}, big)
    tr = out["dynamic_sizing"]["orders"][0]
    assert D(tr["hedge_per_ct"]) <= 0
    assert tr["qty"] == "0"                  # negative edge, no clip
    assert not [o for o in out["orders"] if o.get("op") == "PLACE"]


def test_dynamic_sizing_held_completion_still_credited():
    out = _ds({"DOWN": {"qty": "5", "cost": "2.5"}}, [])
    tr = out["dynamic_sizing"]["orders"][0]
    assert D(tr["hedge_per_ct"]) > 0 and D(tr["qty"]) == D("5")


def test_resting_only_adds_to_worst_case():
    inv = {"UP": (D("5"), D("2")), "DOWN": (D(0), D(0))}
    base = C.worst_case_loss_usd(inv, [])
    for s in ("UP", "DOWN"):
        assert C.worst_case_loss_usd(inv, [(s, D("0.02"), D("5"))]) >= base
    exp = C.exposure({"UP": {"qty": "5", "cost": "2"}},
                     [{"id": "a", "side": "DOWN", "price": "0.5", "qty": "5",
                       "age_s": 1}])
    assert exp["worst_case_settlement_loss_usd"] == D("2")
    assert exp["worst_case_if_resting_fill_usd"] == D("4.5")
