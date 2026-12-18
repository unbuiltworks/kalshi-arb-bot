"""L5_BTC5M_WHOLE_POSITION_REBALANCE (default off): the 1410z state."""
import dataclasses
from decimal import Decimal as D

from src import l5_btc5m_adaptive_completion as AC
from src import l5_btc5m_controller as C

ENV = "L5_BTC5M_WHOLE_POSITION_REBALANCE"
RES = {"action": C.HOLD_OR_SKIP, "why": "STRADDLE_RESTING", "orders": [],
       "evaluation": {"pair_completion": {}}}
#: 1410z after the last DOWN fill: UP 1.3, DOWN 2.2, all-in cost 1.486
INV = {"UP": {"qty": "1.3", "cost": "1.1"}, "DOWN": {"qty": "2.2", "cost": "0.386"}}
CORE = {"id": "c1", "side": "UP", "price": "0.79", "qty": "0.9", "age_s": 30,
        "reason": "STRADDLE_LEG"}


def P(**kw):
    base = dict(adaptive_completion=True, straddle_max_window_loss_usd=D("0.50"),
                max_exposure_usd=D("5.00"))
    base.update(kw)
    return dataclasses.replace(C.Params(), **base)


def run(rest=(), bid="0.88", ask="0.89", room="2.00", inv=INV, **kw):
    return AC.apply(dict(RES), book={"bid": bid, "ask": ask, "bid_shares": "20",
                                     "ask_shares": "20"},
                    t_in_window_s=160, inventory=inv, resting=list(rest),
                    p_up="0.90", loss_room_usd=room, params=P(**kw))


def cands(out):
    return {c["price"]: c for c in out["adaptive_completion"]["candidates"]}


def test_flag_off_refused_by_budget(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    out = run()
    c = cands(out)
    assert c["0.88"]["refused"] == "COMPLETION_LOSS_BUDGET"
    assert c["0.87"]["refused"] == "COMPLETION_LOSS_BUDGET"
    assert not [o for o in out["orders"] if o.get("op") == "PLACE"]


def test_flag_value_must_be_exact(monkeypatch):
    monkeypatch.setenv(ENV, "on")
    assert cands(run())["0.88"]["refused"] == "COMPLETION_LOSS_BUDGET"


def test_flag_on_admits_up_complement_at_touch(monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    out = run()
    tr = out["adaptive_completion"]
    assert cands(out)["0.88"]["refused"] is None
    pl = [o for o in out["orders"] if o.get("op") == "PLACE"]
    assert len(pl) == 1 and pl[0]["side"] == "UP"
    assert D(str(pl[0]["qty"])) == D("0.9")
    assert D(str(pl[0]["price"])) in (D("0.88"), D("0.87"))
    assert tr["action"] == "REPRICE"
    pay = cands(out)[str(pl[0]["price"])]["payoff_if_filled"]
    assert min(D(v) for v in pay.values()) > D("-0.186")


def test_flag_on_replaces_core_rested_at_cap(monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    out = run(rest=[CORE])
    assert out["adaptive_completion"]["action"] == "CANCEL_TO_REPRICE"
    assert {"op": "CANCEL", "id": "c1"} in out["orders"]


def test_worsening_purchase_still_refused(monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    inv = {"UP": (D("1.3"), D("1.1")), "DOWN": (D("2.2"), D("0.386"))}
    #: more of the heavy side (DOWN at 5c) lowers the UP outcome: refused
    assert not AC.improves_worst_case(inv, [], "DOWN", D("0.05"), D("1"))
    #: a light-side buy at $1 all-in cannot improve the worst case
    assert not AC.improves_worst_case(inv, [], "UP", D("0.99"), D("0.9"), D("0.01"))
    #: with UP heavy instead, the DOWN complement at the DOWN bid is the one
    inv2 = {"UP": {"qty": "2.2", "cost": "1.9"}, "DOWN": {"qty": "1.3", "cost": "0.2"}}
    out = run(inv=inv2, bid="0.95", ask="0.96")
    assert all(c["refused"] == "COMPLETION_LOSS_BUDGET"
               for c in out["adaptive_completion"]["candidates"]) is False
    assert not [o for o in out["orders"] if o.get("op") == "PLACE"
                and o["side"] == "UP"]


def test_limits_still_bind(monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    assert cands(run(max_exposure_usd=D("2.00")))["0.88"]["refused"] == "EXPOSURE_CAP"
    assert cands(run(room="0.05"))["0.88"]["refused"] == "CAMPAIGN_LOSS_ROOM"
    assert cands(run(straddle_max_window_loss_usd=D("0.10")))["0.88"]["refused"] \
        == "WINDOW_LOSS_CEILING"


def test_controller_cap_keeps_touch_only_when_on(monkeypatch):
    inv = {"UP": (D("1.3"), D("1.1")), "DOWN": (D("2.2"), D("0.386"))}
    monkeypatch.delenv(ENV, raising=False)
    assert not C._wpr_keeps_touch(inv, [], "UP", D("0.88"))
    monkeypatch.setenv(ENV, "ON")
    assert C._wpr_keeps_touch(inv, [], "UP", D("0.88"))
    assert not C._wpr_keeps_touch(inv, [], "DOWN", D("0.05"))
