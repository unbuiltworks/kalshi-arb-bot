"""Verification of L5_BTC5M_WHOLE_POSITION_REBALANCE (default off):
the 1410z state, sizing, partial fills, reversals, limits, fees, depth,
outstanding / cancel-pending orders."""
import dataclasses
from decimal import Decimal as D

import pytest

from src import l5_btc5m_adaptive_completion as AC
from src import l5_btc5m_controller as C

ENV = AC.WPR_ENV
RES = {"action": C.HOLD_OR_SKIP, "why": "STRADDLE_RESTING", "orders": [],
       "evaluation": {"pair_completion": {}}}
INV = {"UP": {"qty": "1.3", "cost": "1.1"}, "DOWN": {"qty": "2.2", "cost": "0.386"}}


def P(**kw):
    base = dict(adaptive_completion=True, straddle_max_window_loss_usd=D("0.50"),
                max_exposure_usd=D("8.00"))
    base.update(kw)
    return dataclasses.replace(C.Params(), **base)


def run(inv=INV, rest=(), bid="0.88", ask="0.89", room="2.00", p="0.90",
        orders=(), **kw):
    res = dict(RES, orders=list(orders))
    return AC.apply(res, book={"bid": bid, "ask": ask, "bid_shares": "20",
                               "ask_shares": "20"},
                    t_in_window_s=160, inventory=inv, resting=list(rest),
                    p_up=p, loss_room_usd=room, params=P(**kw))


def places(out):
    return [o for o in out["orders"] if o.get("op") == "PLACE"]


def wc_after(inv, side, px, q):
    i = {k: (D(v["qty"]), D(v["cost"])) for k, v in inv.items()}
    i[side] = (i[side][0] + q, i[side][1] + px * q)
    return -C.worst_case_loss_usd(i, [])


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(ENV, "ON")


def test_1410_flag_on_places_up_at_touch_worst_case_improves(on):
    out = run()
    pl = places(out)
    assert len(pl) == 1 and pl[0]["side"] == "UP"
    assert D(str(pl[0]["price"])) == D("0.88")
    assert D(str(pl[0]["qty"])) == D("0.9")
    assert wc_after(INV, "UP", D("0.88"), D("0")) == D("-0.186")
    assert wc_after(INV, "UP", D("0.88"), D("0.9")) == D("-0.078")


def test_1410_flag_off_unchanged(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    out = run()
    assert not places(out)
    assert "qty" not in out["adaptive_completion"]["candidates"][0]
    assert out["adaptive_completion"]["whole_position_rebalance"] is False


def test_loss_reducing_complement_not_independently_profitable_admitted(on):
    # pair cost of the complement vs heavy DOWN avg: 0.88 + 0.175 > 1, still
    # admitted because the window's worst case improves
    i = {"UP": (D("1.3"), D("1.1")), "DOWN": (D("2.2"), D("0.386"))}
    assert D("0.88") + D("0.386") / D("2.2") > 1
    assert AC.rebalance_qty(i, [], "UP", D("0.88"), D("0.9")) == D("0.9")


def test_qty_maximises_worst_case_not_full_imbalance():
    # buying the full imbalance at 0.95 overshoots nothing but is it best?
    i = {"UP": (D("1.0"), D("0.50")), "DOWN": (D("3.0"), D("0.60"))}
    q = AC.rebalance_qty(i, [], "UP", D("0.60"), D("2.0"))
    # balance point is 2.0 -> UP 3.0-2.3=0.7, DOWN 0.7
    assert q == D("2.0")
    # an outstanding UP-side order (other) shifts the balance point down
    could = [("UP", D("0.50"), D("1.0"))]
    q2 = AC.rebalance_qty(i, could, "UP", D("0.60"), D("2.0"))
    assert q2 is not None and q2 <= D("2.0")
    base = C.worst_case_loss_usd(i, could)
    i2 = dict(i, UP=(i["UP"][0] + q2, i["UP"][1] + D("0.60") * q2))
    best = C.worst_case_loss_usd(i2, could)
    assert best < base
    for k in range(1, 201):
        qq = D(k) / 100
        i3 = dict(i, UP=(i["UP"][0] + qq, i["UP"][1] + D("0.60") * qq))
        assert C.worst_case_loss_usd(i3, could) >= best


def test_qty_limited_by_depth_and_taker_fee_included():
    i = {"UP": (D("1.3"), D("1.1")), "DOWN": (D("2.2"), D("0.386"))}
    assert AC.rebalance_qty(i, [], "UP", D("0.88"), D("0.9"),
                            depth=D("0.4")) == D("0.4")
    # a crossing (taker) price with a fee large enough leaves no improvement
    assert AC.rebalance_qty(i, [], "UP", D("0.89"), D("0.9"),
                            fee=D("0.11")) is None
    # moderate fee: still improves but less
    q = AC.rebalance_qty(i, [], "UP", D("0.89"), D("0.9"), fee=D("0.02"))
    assert q == D("0.9")


def test_no_crossing_in_adaptive_completion(on):
    for c in run()["adaptive_completion"]["candidates"]:
        assert D(c["price"]) < D("0.89")


def test_partial_fill_then_recompute_resizes(on):
    # 0.5 of the 0.9 complement filled at 0.88: the rest is 0.4
    inv = {"UP": {"qty": "1.8", "cost": str(D("1.1") + D("0.44"))},
           "DOWN": {"qty": "2.2", "cost": "0.386"}}
    ours = {"id": "a1", "side": "UP", "price": "0.88", "qty": "0.9",
            "age_s": 5, "reason": AC.AC_REASON}
    out = run(inv=inv, rest=[ours])
    # the 0.9 order now exceeds the 0.4 unmatched: cancelled
    assert {"op": "CANCEL", "id": "a1"} in out["orders"]
    out2 = run(inv=inv)
    pl = places(out2)
    assert len(pl) == 1 and D(str(pl[0]["qty"])) == D("0.4")


def test_repeated_reversals_pivot_no_latch(on):
    # UP underweight -> UP complement
    out = run()
    assert places(out)[0]["side"] == "UP"
    # reversal: UP now heavy (bought cheap), DOWN underweight -> DOWN
    inv2 = {"UP": {"qty": "3.2", "cost": "1.30"},
            "DOWN": {"qty": "2.2", "cost": "0.80"}}
    out2 = run(inv=inv2, bid="0.40", ask="0.41", p="0.40")
    pl = places(out2)
    assert len(pl) == 1 and pl[0]["side"] == "DOWN"
    assert D(str(pl[0]["qty"])) <= D("1.0")
    # and back again: DOWN heavy -> UP, no state carried
    inv3 = {"UP": {"qty": "3.2", "cost": "1.30"},
            "DOWN": {"qty": "4.2", "cost": "1.40"}}
    out3 = run(inv=inv3, bid="0.30", ask="0.31", p="0.30")
    assert places(out3) and places(out3)[0]["side"] == "UP"


def test_balanced_after_rebalance_core_accumulation_untouched(on):
    inv = {"UP": {"qty": "2.2", "cost": "1.892"},
           "DOWN": {"qty": "2.2", "cost": "0.386"}}
    core = {"op": "PLACE", "side": "DOWN", "price": "0.05", "qty": "1",
            "reason": "STRADDLE_LEG"}
    out = run(inv=inv, orders=[core])
    assert out["adaptive_completion"]["why"] == "BALANCED"
    assert core in out["orders"]          # accumulation proposal not stopped


def test_profitable_inventory_not_pushed_below_zero(on):
    # both outcomes >= 0: UP 0.2, DOWN 0.1 profit; a purchase that worsens
    # the worst case is never "improving"
    i = {"UP": (D("2.0"), D("1.0")), "DOWN": (D("1.9"), D("0.8"))}
    assert AC.rebalance_qty(i, [], "DOWN", D("0.99"), D("0.1"),
                            fee=D("0.02")) is None
    assert AC.rebalance_qty(i, [], "UP", D("0.5"), D("0.1")) is None
    # a cheap DOWN complement keeps both outcomes >= the new worst case >= 0
    q = AC.rebalance_qty(i, [], "DOWN", D("0.40"), D("0.1"))
    assert q == D("0.1")
    i2 = dict(i, DOWN=(D("2.0"), D("0.84")))
    pay = AC.payoffs(i2)
    assert min(pay.values()) >= 0


def test_limits_still_refuse(on):
    c = {x["price"]: x for x in run(max_exposure_usd=D("2.00"))
         ["adaptive_completion"]["candidates"]}
    assert c["0.88"]["refused"] == "EXPOSURE_CAP"
    c = {x["price"]: x for x in run(room="0.05")["adaptive_completion"]
         ["candidates"]}
    assert c["0.88"]["refused"] == "CAMPAIGN_LOSS_ROOM"
    c = {x["price"]: x for x in run(straddle_max_window_loss_usd=D("0.10"))
         ["adaptive_completion"]["candidates"]}
    assert c["0.88"]["refused"] == "WINDOW_LOSS_CEILING"
    for kw in (dict(max_exposure_usd=D("2.00")), dict(room="0.05")):
        assert not places(run(**kw))


def test_outstanding_orders_counted_at_worst_fill(on):
    # a resting DOWN order (heavy side) that could fill raises the worst case
    rest = [{"id": "d1", "side": "DOWN", "price": "0.10", "qty": "3",
             "age_s": 5, "reason": "STRADDLE_LEG"}]
    c = {x["price"]: x for x in run(rest=rest, straddle_max_window_loss_usd=
                                    D("0.30"))["adaptive_completion"]
         ["candidates"]}
    # worst case after: the DOWN order fills, UP 0.9 fills: 1.486+0.792+0.3-2.2
    assert c["0.88"]["refused"] == "WINDOW_LOSS_CEILING"


def test_cancel_pending_light_side_counted(on):
    # a cancel-pending UP order for 0.9 can still fill: buying another 0.9
    # would overshoot when both fill, so the rebalance is resized/refused
    pend = {"id": "u1", "side": "UP", "price": "0.80", "qty": "0.9",
            "age_s": 5, "reason": "STRADDLE_LEG", "cancel_pending": True}
    out = run(rest=[pend])
    for c in out["adaptive_completion"]["candidates"]:
        if c["refused"] is None:
            assert D(c["qty"]) <= D("0.9")
    i = {"UP": (D("1.3"), D("1.1")), "DOWN": (D("2.2"), D("0.386"))}
    inc = [("UP", D("0.80"), D("0.9"))]
    ex = [("UP", D("0.80"), D("2.0"))]
    # controller keep-touch now counts the cancel-pending same-side order
    assert C._wpr_keeps_touch(i, [], "UP", D("0.88"))
    assert AC.rebalance_qty(i, ex, "UP", D("0.88"), D("0.9")) is None
    r = [{"id": "u1", "side": "UP", "price": D("0.80"), "qty": D("2.0"),
          "age_s": 1, "cancel_pending": True}]
    assert not C._wpr_keeps_touch(i, r, "UP", D("0.88"))
    r[0].pop("cancel_pending")
    assert C._wpr_keeps_touch(i, r, "UP", D("0.88"))
    assert inc
