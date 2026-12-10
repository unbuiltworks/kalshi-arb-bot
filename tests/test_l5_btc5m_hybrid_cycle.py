"""HYBRID CYCLE (L5_BTC5M_DACC_PASSIVE_TICKS, L5_BTC5M_DACC_HYBRID_CYCLE).
Default off. Synthetic FIXED valuations prove mechanics only, not economics."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_accum as DA
from tests import fixtures_btc5m_accum_golden_gen as G

REC = {"ok": True, "gate": "ON", "age_s": 2.0}
ARM = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True, "recorder": REC}
ROOMY = C.Params(**dict(G.STRADDLE, clip_usd=D("0.50"),
                        straddle_max_side_usd=D("3.00"),
                        straddle_max_unmatched_usd=D("2.00"),
                        straddle_max_window_loss_usd=D("2.00"),
                        max_exposure_usd=D("5.00")))
TIGHT = C.Params(**dict(G.STRADDLE, max_exposure_usd=D("0.60")))
CYC2 = DA.IntegConfig(passive_ticks=2, cycle=True)
UPV = DA.FixedValuation({"UP": "0.70", "DOWN": "0.30"})
NOEDGE = DA.FixedValuation({"UP": "0.50", "DOWN": "0.30"})


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in (DA.VALUATION_ENV, DA.GROSS_ENV, DA.CLIP_ENV, DA.PASSIVE_TICKS_ENV,
              DA.CYCLE_ENV, DA.PAYOFF_ENV, DA.SETTLE_ENV, DA.ACTION_EVAL_ENV,
              DA.POLICY_ENV, DA.MARGINAL_ENV, DA.SELECTIVE_ENV,
              DA.MARGINAL_P_ENV, DA.EDGE_ENV, DA.EDGE_SHADOW_ENV,
              DA.SHRINK_ENV, DA.ADVERSE_TICKS_ENV, DA.ADVERSE_WINDOW_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DA.ENV, "ON")
    yield


def run(inv=None, rest=(), bid="0.60", ask="0.62", val=UPV, t=60.0,
        room="5.00", params=ROOMY, integ=CYC2):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [],
           "evaluation": {}}
    return DA.accumulate(res, book={"bid": bid, "ask": ask, "age_s": 0.1},
                         t_in_window_s=t, inventory=dict(inv or {}),
                         resting=list(rest), params=params, p_up="0.6",
                         p_age_s=1.0, loss_room_usd=room, accumulation=ARM,
                         valuation=val, integ=integ, guard=DA.GuardConfig())


def places(r):
    return [o for o in r["orders"] if o["op"] == "PLACE"]


def tr(r):
    return r["evaluation"]["accumulation"]


# ---------------------------------------------------------------- config

def test_env_parsing_and_fail_closed():
    assert DA.integ_from_env({}) == DA.IntegConfig()
    got = DA.integ_from_env({DA.PASSIVE_TICKS_ENV: "2", DA.CYCLE_ENV: "ON"})
    assert got.passive_ticks == 2 and got.cycle
    for bad in ({DA.PASSIVE_TICKS_ENV: "4"}, {DA.PASSIVE_TICKS_ENV: "-1"},
                {DA.PASSIVE_TICKS_ENV: "0"}, {DA.CYCLE_ENV: "on"}):
        with pytest.raises(ValueError):
            DA.integ_from_env(bad)


def test_invalid_env_withdraws(monkeypatch):
    monkeypatch.setenv(DA.PASSIVE_TICKS_ENV, "9")
    r = run(integ=None, rest=[{"id": "a1", "side": "UP", "price": "0.58",
                               "qty": "0.1", "reason": C.ACCUM_REASON, "age_s": 1}])
    assert tr(r)["why"] == "DACC_INTEG_CONFIG_INVALID"
    assert [o["id"] for o in r["orders"] if o["op"] == "CANCEL"] == ["a1"]


STATES = [({}, ()), ({"UP": {"qty": "0.5", "cost": "0.30"}}, ()),
          ({"UP": {"qty": "0.5", "cost": "0.30"},
            "DOWN": {"qty": "0.2", "cost": "0.07"}}, ()),
          ({}, ({"id": "x", "side": "UP", "price": "0.60", "qty": "0.5",
                 "reason": C.ACCUM_REASON, "age_s": 1},))]


@pytest.mark.parametrize("inv,rest", STATES)
@pytest.mark.parametrize("val", [UPV, NOEDGE, DA.FillEvValuation()])
def test_flags_off_parity(monkeypatch, inv, rest, val):
    """Unset flags == explicit default IntegConfig == today's step."""
    a = run(inv=inv, rest=rest, val=val, integ=None)
    b = run(inv=inv, rest=rest, val=val, integ=DA.IntegConfig())
    assert a == b
    assert "ledger" not in tr(a) and "passive_ticks" not in tr(a)


# ------------------------------------------------------ passive / ledger

@pytest.mark.parametrize("k", [1, 2, 3])
def test_passive_ticks_only_further_from_touch(k):
    base = places(run(integ=DA.IntegConfig()))[0]
    (o,) = places(run(integ=DA.IntegConfig(passive_ticks=k)))
    assert o["price"] == D("0.60") - D("0.01") * k < base["price"]
    assert o["post_only"] is True


def test_passive_requotes_when_touch_moves_and_ledger_logged():
    rest = [{"id": "a1", "side": "UP", "price": "0.58", "qty": "0.1",
             "reason": C.ACCUM_REASON, "age_s": 1}]
    r = run(rest=rest)                         # target 0.58: keep
    assert not [o for o in r["orders"] if o["op"] == "CANCEL"]
    r = run(rest=rest, bid="0.62", ask="0.64")  # target 0.60: requote
    assert [o["id"] for o in r["orders"] if o["op"] == "CANCEL"] == ["a1"]
    led = tr(run(inv={"UP": {"qty": "1", "cost": "0.6"}}))["ledger"]
    assert led["payoff"] == {"UP": "0.4", "DOWN": "-0.6"}


# ------------------------------------------------------- pair completion

def test_pair_completion_on_cost_not_ev_and_sized_to_deficit():
    inv = {"UP": {"qty": "1.00", "cost": "0.40"}}     # long UP at 0.40 avg
    # DOWN standalone EV < 0 (value 0.30 vs px 0.36) but pair 0.40+0.36 < 1
    r = run(inv=inv, bid="0.60", ask="0.62")
    (o,) = places(r)
    assert o["side"] == "DOWN" and o["price"] == D("0.36")
    assert o["qty"] <= D("1.00") and tr(r)["role"] == "COMPLETE"


def test_no_forced_pairing_above_pair_cost():
    inv = {"UP": {"qty": "1.00", "cost": "0.70"}}     # 0.70 + 0.36 > 0.99
    r = run(inv=inv, val=DA.FixedValuation({"UP": "0.50", "DOWN": "0.30"}))
    assert not places(r)
    # without the cycle flag the same state also places nothing
    assert not places(run(inv=inv, integ=DA.IntegConfig(passive_ticks=2),
                          val=DA.FixedValuation({"UP": "0.5", "DOWN": "0.3"})))


# --------------------------------------------------- full-window replays

def window(path, val, y, params=ROOMY, room="5.00", integ=CYC2):
    """Steps through (t, bid, ask); a resting buy fills when a later book's
    own-side ask trades through its price (conservative: strictly through).
    Returns (settled pnl, inventory, traces)."""
    inv = {"UP": [D(0), D(0)], "DOWN": [D(0), D(0)]}
    rest, traces, n = [], [], 0
    for t, bid, ask in path:
        b, a = D(bid), D(ask)
        for o in rest:
            own_ask = a if o["side"] == "UP" else 1 - b
            if own_ask < o["price"]:
                inv[o["side"]][0] += o["qty"]
                inv[o["side"]][1] += o["qty"] * o["price"]
                o["qty"] = D(0)
        rest = [o for o in rest if o["qty"] > 0]
        r = run(inv={s: {"qty": str(v[0]), "cost": str(v[1])}
                     for s, v in inv.items()},
                rest=[dict(o, price=str(o["price"]), qty=str(o["qty"]),
                           reason=C.ACCUM_REASON, age_s=1) for o in rest],
                bid=bid, ask=ask, val=val, t=t, room=room, params=params,
                integ=integ)
        traces.append(tr(r))
        for o in r["orders"]:
            if o["op"] == "CANCEL":
                rest = [x for x in rest if x["id"] != o["id"]]
            elif o["op"] == "PLACE":
                n += 1
                rest.append({"id": "o%d" % n, "side": o["side"],
                             "price": D(str(o["price"])), "qty": o["qty"]})
    cost = inv["UP"][1] + inv["DOWN"][1]
    return inv[y][0] - cost, inv, traces


def osc(n=40, lo=("0.55", "0.57"), hi=("0.60", "0.62")):
    return [(5.0 + 5 * i, *(lo if i % 2 else hi)) for i in range(n)]


def test_window_winning_cycle_repeats_after_completion():
    val = DA.FixedValuation({"UP": "0.66", "DOWN": "0.42"})
    pnl, inv, trs = window(osc(), val, "UP")
    roles = [x.get("role") for x in trs if x.get("action") == "PLACE"]
    assert pnl > 0 and inv["UP"][0] > 0 and inv["DOWN"][0] > 0
    i = roles.index("COMPLETE")
    assert "EXTEND" in roles[i + 1:] or "OPEN" in roles[i + 1:]


def test_window_losing_is_bounded_by_loss_room():
    val = DA.FixedValuation({"UP": "0.70", "DOWN": "0.10"})
    path = [(t, "%.3f" % (float(b) - 0.004 * i), "%.3f" % (float(a) - 0.004 * i))
            for i, (t, b, a) in enumerate(osc())]
    path = [(t, "%.2f" % float(b), "%.2f" % float(a)) for t, b, a in path]
    pnl, _inv, trs = window(path, val, "DOWN", room="0.087")
    assert D("-0.087") <= pnl < 0
    assert all(D(x["worst_after"]) <= D("0.087") for x in trs
               if x.get("action") == "PLACE")


def test_window_reversal_switches_direction():
    up = [(5.0 + 5 * i, "0.60", "0.62") for i in range(10)]
    dn = [(55.0 + 5 * i, *(("0.43", "0.45") if i % 2 else ("0.38", "0.40")))
          for i in range(20)]
    val_up = DA.FixedValuation({"UP": "0.70", "DOWN": "0.30"})
    _p, _i, trs = window(up, val_up, "UP")
    assert {x["side"] for x in trs if x.get("action") == "PLACE"} == {"UP"}

    class Flip(DA.Valuation):
        name = "FIXTURE"

        def value(self, side, price, ctx):
            up_ = ctx["mid"]["UP"] > D("0.5")
            return D("0.70") if (side == "UP") == up_ else D("0.20")
    _p, inv, trs = window(up + dn, Flip(), "DOWN")
    sides = [x["side"] for x in trs if x.get("action") == "PLACE"]
    assert sides[0] == "UP" and "DOWN" in sides
    assert inv["DOWN"][0] > 0


def test_window_no_edge_places_nothing():
    pnl, inv, trs = window(osc(), NOEDGE, "UP")
    assert pnl == 0 and not any(x.get("action") == "PLACE" for x in trs)


def test_window_cap_stop_at_live_caps():
    val = DA.FixedValuation({"UP": "0.80", "DOWN": "0.10"})
    path = osc(45)
    _p, inv, trs = window(path, val, "UP", params=TIGHT, room="0.087")
    whys = {x["why"] for x in trs}
    assert inv["UP"][1] <= D("0.30")
    assert whys & {"DACC_WINDOW_WORST_CASE", "DACC_UNMATCHED_CAP",
                   "DACC_SIDE_CAP", "DACC_EXPOSURE_CAP", "DACC_SIZE_BELOW_MIN"}
