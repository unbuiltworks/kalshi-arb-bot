"""Order construction and flag-off parity for src.l5_btc5m_maker_adapt."""
import copy
from decimal import Decimal as D

from src import l5_btc5m_controller as C
from src import l5_btc5m_maker_adapt as MA

ON = {MA.FLAG_ENV: "ON"}
B0 = {"bid": "0.50", "ask": "0.52"}


def _res():
    return {"action": "X", "orders": [
        C._place("UP", D("0.50"), D("0.17"), "STRADDLE"),
        C._place("DOWN", D("0.48"), D("0.17"), "STRADDLE"),
        {"op": "CANCEL", "id": "abc"},
        C._place("UP", D("0.53"), D("0.17"), "TAKER_COMPLETION", post_only=False)]}


def test_flag_off_parity_identical_object_and_content():
    for env in ({}, {MA.FLAG_ENV: ""}, {MA.FLAG_ENV: "off"}, {MA.FLAG_ENV: "1"}):
        r = _res(); snap = copy.deepcopy(r)
        out = MA.apply(r, book={"bid": "0.40", "ask": "0.42"}, prev_book=B0,
                       p_up="0.3", prev_p_up="0.6", env=env)
        assert out is r and out == snap


def test_up_mid_fell_backs_off_up_only():
    out = MA.apply(_res(), book={"bid": "0.49", "ask": "0.51"}, prev_book=B0,
                   p_up="0.5", prev_p_up="0.5", env=ON)
    o = out["orders"]
    assert o[0]["price"] == D("0.49") and o[0]["qty"] == D("0.17")
    assert o[1]["price"] == D("0.48")          # DOWN mid rose: unchanged
    assert o[2] == {"op": "CANCEL", "id": "abc"}
    assert o[3]["price"] == D("0.53") and o[3]["post_only"] is False


def test_model_fell_backs_off_down():
    out = MA.apply(_res(), book=B0, prev_book=B0, p_up="0.55",
                   prev_p_up="0.52", env=ON)
    assert out["orders"][1]["price"] == D("0.47")
    assert out["orders"][0]["price"] == D("0.50")


def test_no_previous_state_no_change_and_never_raises_or_adds():
    out = MA.apply(_res(), book=B0, prev_book=None, p_up="0.5",
                   prev_p_up=None, env=ON)
    assert [o.get("price") for o in out["orders"]] == \
        [o.get("price") for o in _res()["orders"]]
    assert len(out["orders"]) == 4


def test_floor_at_one_tick_and_string_prices_kept_as_str():
    r = {"orders": [{"op": "PLACE", "side": "UP", "price": "0.01", "qty": "1",
                     "post_only": True, "intent": "BUY"},
                    {"op": "PLACE", "side": "UP", "price": "0.30", "qty": "1",
                     "post_only": True, "intent": "BUY"}]}
    out = MA.apply(r, book={"bid": "0.29", "ask": "0.31"}, prev_book=B0,
                   p_up="0.3", prev_p_up="0.3", env=ON)
    assert out["orders"][0]["price"] == "0.01"
    assert out["orders"][1]["price"] == "0.29"
