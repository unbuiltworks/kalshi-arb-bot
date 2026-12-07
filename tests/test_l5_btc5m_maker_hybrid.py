"""Pure post-only maker hybrid behind the existing Btc5mExecutor (default OFF).

Offline, against the same scripted venue the executor's own suite uses: the real
executor, the real `_place` (caps, guards, arming chain), and the real transport
calls (submit / cancel / order / open_orders / positions) on a simulated venue.
Proves mechanism only, not economics.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, Rig, armed, clean_env, rig)


@pytest.fixture(autouse=True)
def mh_env_clean(monkeypatch):
    for k in (MH.ENABLE_ENV, MH.TAKER_ENV, MH.CLIP_ENV):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def hybrid(monkeypatch):
    monkeypatch.setenv(MH.ENABLE_ENV, "YES")

    def boom(**_kw):
        raise AssertionError("straddle C.decide called while the maker hybrid is on")
    monkeypatch.setattr(C, "decide", boom)


def _sent(rig):
    return [(s["side"], D(s["price"]), D(s["qty"]), s["post_only"], s["mode"],
             s["reason"]) for s in rig.venue.sent]


UP_EDGE = dict(bid="0.60", ask="0.62", p_up="0.99")     # fair_up 0.6262 > 0.60 + 0.0233


class TestDefaultOff:
    def test_unset_flag_never_calls_the_hybrid(self, rig, armed, monkeypatch):
        def boom(**_kw):
            raise AssertionError("hybrid called while off")
        monkeypatch.setattr(MH, "decide", boom)
        rep = rig.step()
        assert "maker_hybrid" not in rep
        assert rep["action"] != "CONTROLLER_ERROR"

    @pytest.mark.parametrize("v", ["", "yes", "ON", "1", "TRUE"])
    def test_only_exact_yes_enables(self, monkeypatch, v):
        monkeypatch.setenv(MH.ENABLE_ENV, v)
        assert MH.enabled() is False

    def test_controller_switch_still_required(self, rig, hybrid, monkeypatch):
        rep = rig.step(**UP_EDGE)
        assert rep["action"] == C.DISABLED and rig.venue.sent == []


class TestPurePostOnly:
    def test_open_is_one_post_only_maker_at_the_side_bid(self, rig, armed, hybrid):
        rep = rig.step(**UP_EDGE)
        assert rep["maker_hybrid"] is True and rep["refused"] == []
        assert _sent(rig) == [("UP", D("0.60"), D("0.05"), True, "MAKER",
                               MH.REASON_LEG)]
        (intent,) = rig.venue.sent
        assert intent["action"] == "BUY"

    def test_no_edge_places_nothing(self, rig, armed, hybrid):
        rep = rig.step(bid="0.60", ask="0.62", p_up="0.61")
        assert rep["action"] == C.HOLD_OR_SKIP and rig.venue.sent == []

    def test_resting_order_is_preserved_not_churned(self, rig, armed, hybrid):
        rig.step(**UP_EDGE)
        rep = rig.tick().step(**UP_EDGE)
        assert rep["cancelled"] == [] and len(rig.venue.sent) == 1
        # the bid moves: cancel by exact id, then repost at the new bid
        rep = rig.tick().step(bid="0.61", ask="0.63", p_up="0.99")
        assert rig.venue.cancelled_ids() == ["v1"]
        assert rep["cancelled"]
        assert _sent(rig)[-1][:3] == ("UP", D("0.61"), D("0.05"))
        assert len(rig.venue.sent) == 2

    def test_completion_is_maker_and_fee_free(self, rig, armed, hybrid):
        rig.step(**UP_EDGE)
        rig.venue.fill("v1")
        rep = rig.tick().step(bid="0.64", ask="0.66", p_up=None)
        assert ("DOWN", D("0.34"), D("0.05"), True, "MAKER",
                MH.REASON_COMPLETION) in _sent(rig)
        assert all(s["post_only"] is True and s["mode"] == "MAKER"
                   for s in rig.venue.sent)

    def test_no_new_orders_after_cutoff_and_cancels_resting(self, rig, armed, hybrid):
        rig.step(**UP_EDGE)
        rep = rig.tick().step(t=275.0, **UP_EDGE)
        assert rep["why"] == "ENTRY_WINDOW_CLOSED"
        assert rig.venue.cancelled_ids() == ["v1"] and len(rig.venue.sent) == 1

    def test_heavy_side_is_not_extended(self):
        inv = {"UP": {"qty": "0.10", "cost": "0.06"}}
        d = MH.decide(book={"bid": "0.60", "ask": "0.62", "age_s": 0.1},
                      t_in_window_s=30, inventory=inv, resting=[], p_up="0.99")
        assert all(o["side"] != "UP" for o in d["orders"] if o["op"] == "PLACE")


class TestTakerHardOff:
    def test_taker_flag_fails_closed(self, rig, armed, hybrid, monkeypatch):
        rig.step(**UP_EDGE)
        monkeypatch.setenv(MH.TAKER_ENV, "YES")
        rep = rig.tick().step(**UP_EDGE)
        assert rep["why"] == "MAKER_HYBRID_TAKER_NOT_IMPLEMENTED"
        assert rig.venue.cancelled_ids() == ["v1"] and len(rig.venue.sent) == 1

    def test_every_emitted_place_is_post_only(self):
        for inv in ({}, {"UP": {"qty": "0.05", "cost": "0.03"}},
                    {"DOWN": {"qty": "0.05", "cost": "0.02"}}):
            for p in ("0.01", "0.5", "0.99", None):
                with pytest.MonkeyPatch.context() as mp:
                    mp.setenv(C.CONTROLLER_ENV, "ON")
                    d = MH.decide(book={"bid": "0.40", "ask": "0.42", "age_s": 0.1},
                                  t_in_window_s=60, inventory=inv, resting=[], p_up=p)
                for o in d["orders"]:
                    if o["op"] == "PLACE":
                        assert o["post_only"] is True and o["intent"] == "BUY"

    def test_bad_clip_holds(self, monkeypatch):
        monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
        monkeypatch.setenv(MH.CLIP_ENV, "5")
        d = MH.decide(book={"bid": "0.40", "ask": "0.42", "age_s": 0.1},
                      t_in_window_s=60, inventory={}, resting=[], p_up="0.9")
        assert d["why"] == "PARAMS_UNREADABLE" and d["orders"] == []


class TestDisarmed:
    def test_disarmed_sends_nothing(self, rig, hybrid, monkeypatch):
        monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
        rep = rig.step(**UP_EDGE)
        assert rig.venue.sent == []
        assert rep["would_submit"] or rep["refused"] or rep["arming_refusal"]


def test_strategy_attribution():
    assert X._strategy_of({"reason": MH.REASON_LEG}) == "MAKER_HYBRID"
    assert X._strategy_of({"reason": MH.REASON_COMPLETION}) == "MAKER_HYBRID"
