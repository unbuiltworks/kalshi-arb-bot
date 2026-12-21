"""Offline controls for research.portfolio_gap (whole-position admission of one gap-reducing bid)."""
from decimal import Decimal as D

from research import portfolio_accum as PA
from research import portfolio_gap as PG
from src import l5_btc5m_winwin_seed as ww

Z = D(0)
LIM = ww.bound_limits()


def bid(s, p, q=".12", value=".50", fp=".75", fee="0"):
    return PA.Bid(s, D(q), D(p), D(fee), D(value), D(fp))


def pos():
    # equal 0.56 / 0.56 at floor -0.0414, then a charged UP add of 0.12 @ 0.27: UP heavy, floor -0.0738
    return {"UP": D(".68"), "DOWN": D(".56")}, {"UP": D(".2134"), "DOWN": D(".4204")}


def pk(qty, cost, *c, mode="A", ready=True, rest=(), pend=Z, peak=Z):
    return PG.pick(qty, cost, peak, rest, c, LIM, ready=ready, mode=mode, pending_light=pend)


def test_negative_standalone_ev_but_higher_floor_is_admitted_by_a_and_refused_by_the_selector():
    qty, cost = pos()
    b = bid("DOWN", ".73", value=".705")
    assert b.qty * (b.value - b.price) < 0
    assert PA.select(qty, cost, Z, (), (b,), LIM, ready=True, risk_left=D(".04")) == ()
    assert pk(qty, cost, b) == b
    aft = PG.after_fill(qty, cost, b)
    assert min(aft.values()) == D("-0.0414") and min(aft.values()) > min(PG.payoffs(qty, cost).values())


def test_b_needs_both_payoffs_positive_after_the_fill():
    qty, cost = pos()
    assert pk(qty, cost, bid("DOWN", ".73"), mode="B") is None
    cheap = bid("DOWN", ".13")
    assert min(PG.after_fill(qty, cost, cheap).values()) > 0
    assert pk(qty, cost, cheap, mode="B") == cheap


def test_highest_post_fill_floor_wins_then_ev():
    qty, cost = pos()
    assert pk(qty, cost, bid("DOWN", ".60"), bid("DOWN", ".55"), bid("DOWN", ".58")).price == D(".55")
    a, b = bid("DOWN", ".55", value=".50"), bid("DOWN", ".55", value=".54")
    assert pk(qty, cost, a, b) == b


def test_no_fill_changes_nothing_and_the_risk_check_still_binds():
    qty, cost = pos()
    b = bid("DOWN", ".73")
    assert PG.after_fill(qty, cost, b, filled=Z) == PG.payoffs(qty, cost)
    tight = dict(LIM, exposure_usd=D(".01"))
    assert PG.pick(qty, cost, Z, (), (b,), tight, ready=True, mode="A") is None


def test_overfill_is_impossible_quantity_is_capped_at_the_gap_net_of_pending():
    qty, cost = pos()
    got = pk(qty, cost, bid("DOWN", ".60", q=".25"))
    assert got.qty == D(".12")
    assert pk(qty, cost, bid("DOWN", ".60", q=".25"), pend=D(".05")).qty == D(".07")
    assert pk(qty, cost, bid("DOWN", ".60"), pend=D(".12")) is None
    assert pk(qty, cost, bid("UP", ".10")) is None                       # never the heavy side
    eq = {"UP": D(".56"), "DOWN": D(".56")}
    assert pk(eq, cost, bid("DOWN", ".10"), bid("UP", ".10")) is None    # nothing to reduce


def test_partial_fill_still_raises_the_floor_and_the_remainder_blocks_a_second_bid():
    qty, cost = pos()
    b = pk(qty, cost, bid("DOWN", ".60"))
    before = min(PG.payoffs(qty, cost).values())
    assert min(PG.after_fill(qty, cost, b, filled=D(".05")).values()) > before
    qty["DOWN"] += D(".05")
    cost["DOWN"] += D(".05") * b.price
    rest = b._replace(qty=D(".07"))
    assert pk(qty, cost, bid("DOWN", ".58"), rest=(rest,), pend=D(".07")) is None
    assert pk(qty, cost, bid("DOWN", ".58"), pend=D(".07")) is None      # cancel not confirmed: still pending


def test_cancellation_must_be_confirmed_before_a_fresh_bid():
    qty, cost = pos()
    assert pk(qty, cost, bid("DOWN", ".60"), ready=False) is None
    assert pk(qty, cost, bid("DOWN", ".60")).qty == D(".12")             # confirmed gone: whole gap again


def test_protected_profit_is_still_held_in_reserve():
    qty = {"UP": D(".68"), "DOWN": D(".56")}
    cost = {"UP": D(".22"), "DOWN": D(".30")}                             # payoffs +0.16 / +0.04
    b = bid("DOWN", ".60")
    assert pk(qty, cost, b, peak=D(".04")) == b                           # reserve 0.04 >= 0.02
    assert pk(qty, cost, b, peak=D(".12")) is None                        # reserve 0.04 < 0.06 with no fill


def test_a_capped_bid_keeps_the_full_fee_bound():
    qty, cost = pos()
    got = pk(qty, cost, bid("DOWN", ".60", q=".25", fee=".01"))
    assert got.qty == D(".12") and got.fee == D(".01")
