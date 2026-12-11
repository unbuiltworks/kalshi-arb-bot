"""L5_BTC5M_INVENTORY_MGMT: pair-cost guard + held-inventory decision."""
from decimal import Decimal as D

from src import l5_btc5m_controller as C
from src import l5_btc5m_inventory_mgmt as IM

P = C.Params(straddle_max_completed_pair_cost=D("0.96"))
ON, GUARD = {IM.ENV: "ON"}, {IM.ENV: "x"}
# 2340z: DOWN heavy (.09, avg .3456 after the .02@.47 DACC add), UP .07
INV_2340 = {"UP": {"qty": "0.07", "cost": "0.045486"},
            "DOWN": {"qty": "0.09", "cost": "0.031104"}}
BOOK = {"bid": "0.53", "ask": "0.55"}


def _res(*orders):
    return {"action": "QUOTE", "orders": list(orders), "evaluation": {}}


def _px(out, side):
    return [D(str(o["price"])) for o in out["orders"]
            if o.get("op") == "PLACE" and o["side"] == side]


def test_off_is_identity():
    r = _res(C._place("UP", D("0.54"), D("0.02"), "STRADDLE"))
    assert IM.apply(r, book=BOOK, inventory=INV_2340, resting=[], params=P,
                    env={}) is r


def test_2340z_blended_cap_completion_is_lowered_to_inventory_cap():
    # core cap .96 - .3456 = .61 let UP .54 through: marginal .47+.54=1.01
    r = _res(C._place("UP", D("0.54"), D("0.02"), "STRADDLE"))
    for env in (ON, GUARD):
        out = IM.apply(r, book=BOOK, inventory=INV_2340, resting=[],
                       params=P, p_up="0.5", env=env)
        assert _px(out, "UP") == [D("0.49")]
        inv = C._read_inventory(INV_2340)
        cost = inv["UP"][1] + inv["DOWN"][1] + D("0.49") * D("0.02")
        assert cost / D("0.09") <= D("0.96")


def test_0000z_new_leg_against_resting_opposite_is_capped():
    flat = {"UP": {"qty": "0.03", "cost": "0.0141"},
            "DOWN": {"qty": "0.03", "cost": "0.0141"}}
    rest = [{"id": "d1", "side": "DOWN", "price": "0.63", "qty": "0.03",
             "age_s": 3}]
    r = _res(C._place("UP", D("0.47"), D("0.03"), "STRADDLE"))
    out = IM.apply(r, book=BOOK, inventory=flat, resting=rest, params=P,
                   p_up="0.5", env=GUARD)
    assert _px(out, "UP") == [D("0.33")]


def test_resting_light_leg_above_inventory_cap_is_cancelled():
    rest = [{"id": "u1", "side": "UP", "price": "0.54", "qty": "0.02",
             "age_s": 3}]
    out = IM.apply(_res(), book=BOOK, inventory=INV_2340, resting=rest,
                   params=P, p_up="0.5", env=GUARD)
    assert {"op": "CANCEL", "id": "u1"} in out["orders"]


def test_guard_drops_when_no_price_fits():
    inv = {"UP": {"qty": "0.01", "cost": "0.0095"},
           "DOWN": {"qty": "0.02", "cost": "0.0190"}}
    out = IM.apply(_res(C._place("UP", D("0.20"), D("0.01"), "S")),
                   book=BOOK, inventory=inv, resting=[], params=P, env=GUARD)
    assert _px(out, "UP") == []


def test_on_reprice_posts_completion_at_bid_within_cap():
    inv = {"UP": {"qty": "0.02", "cost": "0.0080"},
           "DOWN": {"qty": "0", "cost": "0"}}
    out = IM.apply(_res(), book={"bid": "0.60", "ask": "0.62"}, inventory=inv,
                   resting=[], params=P, p_up="0.6", env=ON)
    assert _px(out, "DOWN") == [D("0.38")]
    assert out["evaluation"]["inventory_mgmt"]["decision"] == "REPRICE"


def test_on_accept_loss_refused_with_zero_budget_default():
    inv = {"UP": {"qty": "0.02", "cost": "0.0130"},
           "DOWN": {"qty": "0", "cost": "0"}}
    out = IM.apply(_res(), book={"bid": "0.60", "ask": "0.62"}, inventory=inv,
                   resting=[], params=P, p_up="0.5", env=ON)
    assert _px(out, "DOWN") == []
    assert out["evaluation"]["inventory_mgmt"]["decision"] == "HOLD"


def test_on_stops_heavy_add_above_fair():
    out = IM.apply(_res(C._place("DOWN", D("0.50"), D("0.01"), "DACC")),
                   book=BOOK, inventory=INV_2340, resting=[], params=P,
                   p_up="0.5", env=ON)
    assert _px(out, "DOWN") == []


def test_unreadable_state_drops_places():
    out = IM.apply(_res(C._place("UP", D("0.4"), D("1"), "S")), book=BOOK,
                   inventory="bad", resting=[], params=P, env=GUARD)
    assert out["orders"] == []


def test_decide_unset_does_not_call_layer(monkeypatch):
    monkeypatch.delenv(IM.ENV, raising=False)
    called = []
    monkeypatch.setattr(IM, "apply", lambda *a, **k: called.append(1))
    C.decide(book={"bid": "0.47", "ask": "0.49"}, t_in_window_s=30,
             inventory={}, resting=[])
    assert not called
