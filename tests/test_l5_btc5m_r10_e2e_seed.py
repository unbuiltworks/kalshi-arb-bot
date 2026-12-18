"""R10 END-TO-END on the ACTIVE Win-Win SEED path (L5_BTC5M_WINWIN_SEED=ON is the source of truth).

The exact proposed production env -- BASE70_1600 lane variables (fixture copy, nonces neutralized) with
L5_BTC5M_OPEN_QTY=0.5, L5_BTC5M_WHOLE_POSITION_REBALANCE=ON, L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME=ON and the
size-scaled stage key (no limit raised; asserted) -- through the production runner Session, account_risk
(real code, fake record: conservative headroom 0.7604, venue headroom 20.7), session gates, executor step,
Win-Win seed + cheap ladder + lot complement, shared reservation (RESV) and `_place`, down to a fake venue
transport (acks, maker fills when the market trades through, partial fills, cancels, cancel/fill races,
venue-reported fees). Every asserted order is one that reached the fake venue POST. Mechanism only: nothing
here is venue or economic evidence."""
from __future__ import annotations

import os
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_admission_check as A

HERE = os.path.dirname(os.path.abspath(__file__))
LANE = A.load_lane(os.path.join(HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json"))
ENV = A.proposed(LANE, "0.5", scaled=True)
UP, DN = "UP", "DOWN"
_C = {}


def run(name, path=None, env=ENV, cons="0.7604", key=None, **kw):
    k = key or name
    if k not in _C:
        import tempfile
        _C[k] = A.run_scenario(env, name, path or A.SCENARIOS[name], conservative=D(cons), venue=D("20.7"),
                               workdir=tempfile.mkdtemp(prefix="r10e2e-"), **kw)
    return _C[k]


def _room_refusals(r):
    """recovery crosses refused for RISK ROOM (cost refusals -- loss above the per-contract allowance, pair
    above the all-in ceiling -- are the allowance working, not a room shortage)"""
    return {k: v for k, v in r["recovery_outcomes"].items() if "RESERVATION" in k or "ROOM" in k}


def test_env_is_the_proposal_and_raises_nothing():
    assert A.limits_not_raised(LANE, ENV) == []
    assert ENV["L5_BTC5M_WINWIN_SEED"] == "ON" and ENV["L5_BTC5M_OPEN_QTY"] == "0.5"
    assert A.campaign_cap(ENV) == D("0.70")


# ---------------------------------------------------------------- one window with two reversals (steps 1,4,5,7,8,9,10)
def test_window_sequence_open_accumulate_complement_pivot_twice_reaccumulate_reconcile():
    r = run("reversals")
    assert r["preflight"] == "PASSED" and r["transport_armed"] is True and not r.get("error")
    o = r["orders"]
    #: 1 both opening legs, maker, at the window start
    op = [x for x in o if x["inv_before"] == {UP: "0", DN: "0"}]
    assert {x["side"] for x in op} == {UP, DN} and all(x["post_only"] for x in op)
    c = r["capabilities"]
    assert c["c_falling_accumulation"] >= 1                     # 4
    assert c["d_complement"] >= 1                               # 5
    assert c["e_pivot_rebalance"] >= 1                          # 7
    assert c["e2_pivot_after_second_reversal"] >= 1             # 8
    assert c["f_reaccumulate_after_rebalance"] >= 1             # 9
    assert all(x["post_only"] for x in o if x["reason"] == "WINWIN_SEED")
    assert r["refusals"] == {} and not _room_refusals(r)
    #: 10 reconcile: durable rows (fills + fees) == ledger inventory; both settlement outcomes
    rc = r["reconcile"]
    assert rc["qty_match"] and rc["rows_cost_incl_fees"] == {k: rc["ledger_cost"][k] for k in (UP, DN)}
    tot = sum(D(v) for v in rc["rows_cost_incl_fees"].values())
    assert D(rc["payoff_if_up_usd"]) == D(rc["rows_qty"][UP]) - tot
    assert D(rc["payoff_if_down_usd"]) == D(rc["rows_qty"][DN]) - tot


def test_room_suffices_for_the_whole_window_not_only_the_opening():
    for name in ("reversals", "oscillating_fast"):
        r = run(name)
        assert r["refusals"] == {} and not _room_refusals(r)
        assert D(r["peak_worst_case_loss_usd"]) <= D("0.40")    # unmatched; window 0.50; campaign 0.70
        assert D(r["peak_reserved_gross_usd"]) <= D("2.00")     # envelope aggregate / stage exposure
        assert r["sent"] >= 12


# ---------------------------------------------------------------- 2 + 3 stranded leg, unfavorable completion, fees
def _taker_fills(sim, oid, intent):
    sim.venue.fee = "0.01"                       # venue-reported commission on every order read
    if intent.get("post_only") is False:
        sim.venue.fill(oid)


def test_stranded_leg_taker_recovery_unfavorable_completion_with_fee():
    r = run("stranded_mild", post_submit=_taker_fills, key="stranded_fee")
    tk = [x for x in r["orders"] if x["reason"] == "TAKER_OPEN_COMPLETE"]
    assert len(tk) == 1 and tk[0]["post_only"] is False and tk[0]["side"] == DN
    up_px = next(D(x["price"]) for x in r["orders"] if x["side"] == UP)
    assert up_px + D(tk[0]["price"]) > 1                        # a >1.00 pair completion, permitted
    #: within the per-contract allowance: (pair - 1) / contract <= 0.08
    assert up_px + D(tk[0]["price"]) - 1 <= D("0.08")
    rc = r["reconcile"]
    assert rc["qty_match"] and D(rc["rows_qty"][UP]) == D(rc["rows_qty"][DN]) == D("0.5")
    assert D(rc["fees_usd"]) > 0


def test_stranded_recovery_refused_on_gross_reservation_without_the_scaled_stage():
    r = run("stranded_mild", env=A.proposed(LANE, "0.5"), key="plain_stranded")
    assert not [x for x in r["orders"] if x["reason"] == "TAKER_OPEN_COMPLETE"]
    assert any("SHARED_RESERVATION_ROOM" in k for k in r["recovery_outcomes"])


# ---------------------------------------------------------------- 6 the 14:10 state through the seed
H1410 = [(0, 0.885), (300, 0.885)]                    # UP bid 0.88 / ask 0.90


@pytest.mark.parametrize("k", ["1", "0.5"])
def test_1410_improved_complement_reaches_the_venue_only_with_the_flag(k):
    k = D(k)
    prep = A.inject_position((D("1.3") * k, D("1.1") * k), (D("2.2") * k, D("0.386") * k))
    off = run("1410", H1410, env=A.proposed(LANE, "0.5", scaled=True, wpr=False), prepare=prep,
              key="1410off%s" % k)
    on = run("1410", H1410, prepare=prep, key="1410on%s" % k)
    up_off = [x for x in off["orders"] if x["side"] == UP]
    up_on = [x for x in on["orders"] if x["side"] == UP]
    assert not any(D(x["price"]) == D("0.88") for x in up_off)  # old rule: under the touch or nothing
    assert up_on and all(D(x["price"]) == D("0.88") and x["post_only"] for x in up_on)
    if k == D("0.5"):
        assert D(up_off[0]["price"]) == D("0.80")               # per-lot cap 0.98 - 0.175
        assert D(up_on[0]["qty"]) == D("0.45")                  # worst-case-maximising quantity
    else:
        #: the side cap 1.20 binds: UP cost 1.10 + 0.88 q <= 1.20 -> the largest improving fit
        assert D(up_on[0]["qty"]) == D("0.11")


# ---------------------------------------------------------------- partial fills, cancel races, lifetime
def test_partial_opening_fill_is_booked_and_resized():
    first = {}

    def half(sim, oid, intent):
        if not first:
            first[oid] = True
            sim.venue.fill(oid, D(str(intent["qty"])) / 2)
    r = run("reversals", post_submit=half, key="partial")
    assert r["reconcile"]["qty_match"] and not r.get("error")
    assert r["refusals"] == {}


def test_cancel_fill_race_is_booked():
    def race(sim, oid, intent):
        sim.venue.fill_on_cancel.add(oid)
    r = run("oscillating_fast", post_submit=race, key="race")
    rc = r["reconcile"]
    assert rc["qty_match"] and not r.get("error")


def test_conservative_headroom_governs_while_venue_headroom_is_ample():
    r = run("reversals", cons="0.20", key="cons")
    assert r["sent"] == 0
    assert set(r["refusals"]) == {"OPEN_PAIR_OR_SKIP:SET_PRECHECK:BTC5M_ROOM_WORST_LOSS"}
