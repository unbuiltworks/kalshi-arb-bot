"""L5_BTC5M_OPEN_AFTER_REJECT_GUARD_S and L5_BTC5M_STEP_LOG_COMPLETION.

Both default OFF. The guard drops ONE kind of order: a post-only opening
leg, in a window flat on both sides, on a side where one of our own
post-only bids was REJECTED by the venue within the guard's seconds at a
strictly HIGHER price (the 16:40Z 2026-12-08 sequence: UP 0.42 rejected,
UP 0.35 sent 5.6 s later into a sell sweep). It never touches a window
that holds inventory, so it can never delay a completion.

The completion verdict is reporting only.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (   # noqa: F401
    MARKET, Rig, T0, Venue, armed, clean_env, scripted)

GUARD = X.OPEN_AFTER_REJECT_GUARD_ENV


class RejectingVenue(Venue):
    """A venue that can answer an order read with ORDER_STATE_REJECTED."""

    def __init__(self):
        super().__init__()
        self.rejected = set()

    def order(self, oid):
        if oid in self.rejected:
            self.reads[oid] += 1
            qty = D(str(self.by_oid[oid]["qty"]))
            return {"id": oid, "state": "ORDER_STATE_REJECTED",
                    "quantity": str(qty), "cumQuantity": "0",
                    "leavesQuantity": "0"}
        return super().order(oid)

    def open_orders(self):
        return [r for r in super().open_orders()
                if r["id"] not in self.rejected]


@pytest.fixture
def rrig(tmp_path):
    return Rig(tmp_path, venue=RejectingVenue())


def leg(side="UP", price="0.42", qty="0.08", reason="STRADDLE_LEG",
        post_only=True):
    return {"op": "PLACE", "side": side, "price": D(price), "qty": D(qty),
            "post_only": post_only, "intent": "BUY", "reason": reason}


def reasons(rep):
    return [r["reason"] for r in rep["refused"]]


def rejected_then(rrig, monkeypatch, nxt, wait=5.5, first=None):
    """Place `first`, have the venue reject it, wait, then offer `nxt`."""
    scripted(monkeypatch, first or leg())
    rep = rrig.step(bid="0.42", ask="0.44")
    assert len(rrig.venue.sent) == 1, rep
    rrig.venue.rejected.add("v1")
    scripted(monkeypatch, nxt)
    return rrig.tick(wait).step(bid="0.35", ask="0.36")


# --------------------------------------------------------------- parsing

@pytest.mark.parametrize("raw,exp", [
    (None, 0.0), ("", 0.0), ("  ", 0.0), ("0", 0.0), ("-5", 0.0),
    ("abc", 0.0), ("nan", 0.0), ("inf", 0.0), ("15", 15.0), (" 15 ", 15.0),
    ("12.5", 12.5), ("60", 60.0), ("600", 60.0)])
def test_env_reader(monkeypatch, raw, exp):
    if raw is None:
        monkeypatch.delenv(GUARD, raising=False)
    else:
        monkeypatch.setenv(GUARD, raw)
    assert X.open_after_reject_guard_s() == exp


# ------------------------------------------------------- the pure verdict

NOW = dt.datetime(2026, 12, 8, 16, 40, 21, tzinfo=dt.timezone.utc)
FLAT = {"UP": {"qty": D(0), "cost": D(0)}, "DOWN": {"qty": D(0), "cost": D(0)}}


def row(side="UP", price="0.42", age=5.5, state="ORDER_STATE_REJECTED",
        filled="0"):
    return {"side": side, "price": price, "filled_qty": filled,
            "venue_state": state, "venue_order_id": "E6XEQRP015P2",
            "created_at": (NOW - dt.timedelta(seconds=age)).isoformat()}


def test_the_1640z_sequence_is_blocked():
    got = X.open_after_reject_block(leg(price="0.35"), [row()], FLAT, NOW,
                                    15.0)
    assert got == {"rejected_price": "0.42", "age_s": 5.5,
                   "rejected_order": "E6XEQRP015P2", "side": "UP",
                   "price": "0.35", "guard_s": 15.0}


@pytest.mark.parametrize("order,rows,inv,guard", [
    # the guard is off
    (leg(price="0.35"), [row()], FLAT, 0.0),
    # the other side was rejected: opening this one goes WITH the move
    (leg(side="DOWN", price="0.35"), [row()], FLAT, 15.0),
    # not lower than the rejected price: the market came back
    (leg(price="0.42"), [row()], FLAT, 15.0),
    (leg(price="0.47"), [row()], FLAT, 15.0),
    # the reject is older than the guard
    (leg(price="0.35"), [row(age=15.1)], FLAT, 15.0),
    # a cancel, a fill and a partly filled reject are not this signal
    (leg(price="0.35"), [row(state="ORDER_STATE_CANCELED")], FLAT, 15.0),
    (leg(price="0.35"), [row(state="ORDER_STATE_FILLED")], FLAT, 15.0),
    (leg(price="0.35"), [row(filled="0.01")], FLAT, 15.0),
    # A COMPLETION IS NEVER BLOCKED, by reason ...
    (leg(price="0.35", reason="STRADDLE_COMPLETION"), [row()], FLAT, 15.0),
    (leg(price="0.35", reason="STRADDLE_RECOVERY"), [row()], FLAT, 15.0),
    # ... nor a crossing order (gated elsewhere) ...
    (leg(price="0.35", post_only=False), [row()], FLAT, 15.0),
    # ... nor ANY order once the window holds inventory on either side
    (leg(price="0.35"), [row()],
     {"UP": {"qty": D("0.07"), "cost": D("0.0245")},
      "DOWN": {"qty": D(0), "cost": D(0)}}, 15.0),
    (leg(price="0.35"), [row()],
     {"UP": {"qty": D(0), "cost": D(0)},
      "DOWN": {"qty": D("0.07"), "cost": D("0.0245")}}, 15.0),
    # unreadable inputs never refuse
    (leg(price="0.35"), [row()], None, 15.0),
    (leg(price="0.35"), [dict(row(), created_at="yesterday")], FLAT, 15.0),
    (leg(price="0.35"), [dict(row(), price=None)], FLAT, 15.0),
    (leg(price="0.35"), None, FLAT, 15.0),
])
def test_everything_else_is_sent(order, rows, inv, guard):
    assert X.open_after_reject_block(order, rows, inv, NOW, guard) is None


def test_no_clock_never_refuses():
    assert X.open_after_reject_block(leg(price="0.35"), [row()], FLAT, None,
                                     15.0) is None


# ------------------------------------------------- through the executor

def test_unset_the_lower_reopen_is_sent_exactly_as_before(
        rrig, armed, monkeypatch):
    rep = rejected_then(rrig, monkeypatch, leg(price="0.35"))
    assert reasons(rep) == [] and len(rrig.venue.sent) == 2
    assert rrig.sent()[1] == ("UP", D("0.35"), D("0.08"))


def test_on_the_lower_reopen_of_the_rejected_side_is_dropped(
        rrig, armed, monkeypatch):
    monkeypatch.setenv(GUARD, "15")
    rep = rejected_then(rrig, monkeypatch, leg(price="0.35"))
    assert reasons(rep) == [X.OPEN_AFTER_REJECT_REASON]
    assert rep["placed"] == [] and len(rrig.venue.sent) == 1
    d = rep["refused"][0]["detail"]
    assert d["rejected_price"] == "0.42" and d["side"] == "UP"
    #: nothing was reserved, booked or sent for the dropped order
    assert len(rrig.ex.orders()) == 1


def test_on_it_expires_and_the_side_reopens(rrig, armed, monkeypatch):
    monkeypatch.setenv(GUARD, "15")
    rep = rejected_then(rrig, monkeypatch, leg(price="0.35"), wait=15.5)
    assert reasons(rep) == [] and len(rrig.venue.sent) == 2


def test_on_the_other_side_and_a_higher_price_are_untouched(
        rrig, armed, monkeypatch):
    monkeypatch.setenv(GUARD, "15")
    rep = rejected_then(rrig, monkeypatch, leg(side="DOWN", price="0.64"))
    assert reasons(rep) == [] and len(rrig.venue.sent) == 2
    scripted(monkeypatch, leg(price="0.43"))
    rep = rrig.tick(1.0).step(bid="0.43", ask="0.44")
    assert X.OPEN_AFTER_REJECT_REASON not in reasons(rep)


def test_on_a_completion_is_never_dropped(rrig, armed, monkeypatch):
    """Holding DOWN, the UP order is a completion whatever its reason
    says: the flat test alone lets it through."""
    monkeypatch.setenv(GUARD, "15")
    scripted(monkeypatch, leg(), leg(side="DOWN", price="0.55"))
    rrig.step(bid="0.42", ask="0.44")
    assert len(rrig.venue.sent) == 2
    rrig.venue.rejected.add("v1")
    rrig.venue.fill("v2")
    scripted(monkeypatch, leg(price="0.35"))
    rep = rrig.tick(5.5).step(bid="0.35", ask="0.36")
    assert X.OPEN_AFTER_REJECT_REASON not in reasons(rep)
    assert len(rrig.venue.sent) == 3


# ------------------------------------------------- completion verdict

COMP = {"why": "UNIFIED_MAKER_VIA_LEG", "side": "DOWN", "price": "0.55",
        "qty": "0.07", "pair_cost": "0.90", "cross": False,
        "cross_why": "OFFER_ABOVE_CEILING", "cross_ask": "0.68",
        "cross_limit": "0.55", "cross_fee_per_share": None,
        "cross_saving_per_share": None, "ranking": {"on": False},
        "cancelled_cheap_rungs": []}
PLAN = {"action": "RESTS_AT_CAP", "held_side": "UP",
        "completing_side": "DOWN", "held_avg": "0.35", "book_bid": "0.67",
        "cap": "0.96", "cap_price": D("0.61")}


def test_completion_verdict_is_compact_and_json_safe():
    import json
    got = X.completion_verdict(COMP, PLAN)
    assert got["cross_why"] == "OFFER_ABOVE_CEILING"
    assert got["cross_ask"] == "0.68" and got["cross"] is False
    assert got["maker"]["action"] == "RESTS_AT_CAP"
    assert got["maker"]["cap_price"] == "0.61"
    assert "ranking" not in got and "cancelled_cheap_rungs" not in got
    json.dumps(got)


def test_completion_verdict_of_nothing_is_none():
    assert X.completion_verdict(None) is None
    assert X.completion_verdict("x", PLAN) is None
    assert "maker" not in X.completion_verdict(COMP, {"action": None})


@pytest.mark.parametrize("raw,exp", [(None, False), ("", False),
                                     ("yes", False), ("1", False),
                                     ("YES", True)])
def test_step_log_completion_switch(monkeypatch, raw, exp):
    if raw is None:
        monkeypatch.delenv(X.STEP_LOG_COMPLETION_ENV, raising=False)
    else:
        monkeypatch.setenv(X.STEP_LOG_COMPLETION_ENV, raw)
    assert X.step_log_completion_on() is exp


def _decision_with_completion(monkeypatch):
    def decide(**_kw):
        return {"action": "SCRIPTED", "why": "SCRIPTED", "orders": [],
                "evaluation": {"completion": dict(COMP),
                               "pair_completion": dict(PLAN)},
                "exposure": None, "favorite": None, "p_up": None,
                "p_source": None}
    monkeypatch.setattr(C, "decide", decide)


def test_step_report_carries_the_verdict_only_when_switched_on(
        rrig, armed, monkeypatch):
    _decision_with_completion(monkeypatch)
    rep = rrig.step()
    assert "completion" not in (rep.get("sizing_eval") or {})
    monkeypatch.setenv(X.STEP_LOG_COMPLETION_ENV, "YES")
    rep = rrig.tick().step()
    assert rep["sizing_eval"]["completion"]["cross_why"] == \
        "OFFER_ABOVE_CEILING"
    assert rep["sizing_eval"]["completion"]["maker"]["cap_price"] == "0.61"
