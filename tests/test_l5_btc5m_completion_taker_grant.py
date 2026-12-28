"""The COMPLETION-ONLY crossing grant in a behaviour-probe campaign.

Before: `_completion_cross` and `done()` required `Params.taker_allowed`,
which no reader ever sets and which the probe refuses outright, so a taker
completion could never fire in a campaign even with the envelope granting
taker, L5_BTC5M_TAKER_COMPLETION=YES and the PAYOFF_AWARE_BOUNDED grant.

Now: those three together attach `taker_completion_only` for the step. It
admits a crossing order ONLY when it is a STRADDLE_COMPLETION BUY, and the
adapter's `completion_taker_fault` (fee floor, 0.01 margin, freshness,
depth, notional cap, held-qty bound) and `may_submit` still decide. Taker
ENTRY, EXTEND, exit and late-favourite crossing stay refused.
"""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as P
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_persistent_mode as PM

from tests.test_l5_btc5m_execution import MARKET, T0, armed, clean_env  # noqa
from tests.test_l5_btc5m_continuous_participation import Rig6
from tests.test_l5_btc5m_probe_completion_e2e import (  # noqa: F401
    PRODUCTION, RATES, production, put)
from tests.test_l5_btc5m_probe_completion_e2e import \
    test_a_taker_entry_is_never_admitted_even_when_authorized  # noqa: F401
from tests.test_l5_btc5m_bonereaper_mode import potential_worst

DEPLOY = "completion-grant-test"
SHARES = "50"


class DepthRig(Rig6):
    """The runner's step book carries sized depth; the public record alone
    does not, so it is added here as `step_book` would."""

    def book(self, **kw):
        b = dict(super().book(**kw))
        b.setdefault("bid_shares", SHARES)
        b.setdefault("ask_shares", SHARES)
        if b.get("age_s") is None:
            b["age_s"] = 0.5
        return b


def envelope(monkeypatch, tmp_path, taker):
    monkeypatch.setenv(PM.DEPLOYMENT_ENV, DEPLOY)
    monkeypatch.setenv(PM.ENVELOPE_ENV, json.dumps({
        "approved": True, "mode": "PERSISTENT", "deployment": DEPLOY,
        "strategies": ["STRADDLE"],
        "series": [MARKET.rsplit("-", 4)[0] + "-"], "taker_allowed": taker,
        "max_aggregate_usd": "0.60", "max_per_market_usd": "0.60",
        "max_daily_loss_usd": "0.60", "nonce": "completion-grant-0001"}))
    monkeypatch.setenv(PM.STATE_PATH_ENV, str(tmp_path / "pm_state.json"))
    PM.write_state(PM.ARMED, why="test", now=T0)


@pytest.fixture
def rig(tmp_path):
    return DepthRig(tmp_path, max_live_orders=X.live_order_bound(),
                    ev_waiver_fn=P.evaluate)


def hold_up_then_offer_down(rig, down_ask, steps=8):
    """UP filled at 0.45, then DOWN offered at `down_ask`."""
    rig.go(t=2.0, bid="0.45", ask="0.46")
    for o in rig.working():
        if rig.venue.by_oid[o]["side"] == C.UP:
            rig.venue.fill(o)
    up_bid = D(1) - D(down_ask)
    reps = []
    for k in range(steps):
        rig.tick(5)
        reps.append(rig.go(t=7.0 + 5 * k, bid=str(up_bid),
                           ask=str(up_bid + D("0.01"))))
    return reps


def crossing(rig):
    return [s for s in rig.venue.sent if not s["post_only"]]


# ---------------------------------------------------------------- unit

def test_grant_spelling_matches_the_probe():
    assert X.PROBE_COMPLETION_GRANT == P.COMPLETION_PAYOFF_AWARE


@pytest.mark.parametrize("reason,intent,ok", [
    ("STRADDLE_COMPLETION", "BUY", True),
    ("STRADDLE_COMPLETION", "SELL", False),
    ("STRADDLE_LEG", "BUY", False),          # taker entry / extend
    ("ACCUMULATE", "BUY", False),
    ("LATE_FAVORITE", "BUY", False),
    ("EV_POSITIVE_EXIT", "SELL", False),
])
def test_only_a_completion_buy_crosses_under_the_grant(reason, intent, ok):
    o = {"op": "PLACE", "post_only": False, "reason": reason,
         "intent": intent}
    granted = C.with_completion_taker(C.Params())
    assert granted.taker_allowed is False
    assert C._crossing_admitted(o, granted) is ok
    assert C._crossing_admitted(o, C.Params()) is False
    assert C._crossing_admitted(dict(o, post_only=True), C.Params()) is True


def test_probe_refuses_the_grant_without_the_completion_authorization():
    class Pm:
        entry_mode = C.STRADDLE
        straddle_book_relative = True
        straddle_requote_ticks = 2
        straddle_max_window_loss_usd = D("0.20")
        straddle_leg_max_age_s = 240.0
        straddle_p_pair_natural = straddle_p_complete = None
        straddle_p_lone_win = None
        taker_allowed = False
        taker_completion_only = True
        completion_cross_enabled = True
        straddle_completion_pair_cost = D("0.90")
        straddle_max_completed_pair_cost = D("0.96")
        late_favorite_window_s = D("0")
        inventory_ranking_enabled = False
        straddle_reprice_ticks_per_clip = 0
    assert P.preconditions(Pm, {"max_window_loss_usd": "0.20"}) \
        == "PROBE_REFUSES_TAKER"
    assert P.preconditions(Pm, {"max_window_loss_usd": "0.20",
                                "completion": P.COMPLETION_PAYOFF_AWARE}) \
        is None


def test_granted_needs_all_three_switches(monkeypatch, tmp_path):
    ok = {"ok": True, "completion": P.COMPLETION_PAYOFF_AWARE}
    envelope(monkeypatch, tmp_path, True)
    monkeypatch.setenv(X.TAKER_COMPLETION_ENV, "YES")
    assert X.completion_taker_granted(ok, T0) is True
    assert X.completion_taker_granted(dict(ok, completion=None), T0) is False
    assert X.completion_taker_granted(dict(ok, ok=False), T0) is False
    monkeypatch.setenv(X.TAKER_COMPLETION_ENV, "")
    assert X.completion_taker_granted(ok, T0) is False
    monkeypatch.setenv(X.TAKER_COMPLETION_ENV, "YES")
    envelope(monkeypatch, tmp_path, False)
    assert X.completion_taker_granted(ok, T0) is False
    monkeypatch.delenv(PM.ENVELOPE_ENV)
    assert X.completion_taker_granted(ok, T0) is False


def test_completion_book_reads_the_completing_side():
    b = {"bid": "0.60", "ask": "0.62", "bid_shares": "7",
         "ask_shares": "9", "age_s": 0.4}
    assert X.completion_book(C.UP, b) == {"ask": D("0.62"),
                                          "ask_shares": "9", "age_s": 0.4}
    assert X.completion_book(C.DOWN, b) == {"ask": D("0.40"),
                                            "ask_shares": "7", "age_s": 0.4}
    assert X.completion_book(C.UP, None) is None


# ---------------------------------------------------------- end to end

def test_economic_completion_crosses_under_the_grant(
        rig, production, monkeypatch, tmp_path):
    envelope(monkeypatch, tmp_path, True)
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    reps = hold_up_then_offer_down(rig, "0.40")
    assert any((r.get("behaviour_probe") or {}).get("taker_completion_only")
               for r in reps)
    cx = crossing(rig)
    assert cx, [r.get("why") for r in reps]
    for s in cx:
        assert s["reason"] == "STRADDLE_COMPLETION" and s["side"] == C.DOWN
        assert s["action"] == "BUY"
        px = D(str(s["price"]))
        fee = D("0.11") * px * (1 - px)
        #: fee-safe with the 0.01 margin, and inside the 0.90 pair target
        assert D("0.45") + px + fee <= D("0.99")
        assert D("0.45") + px + fee <= X.COMPLETION_PAIR_COST_MAX
        #: never more than the unmatched quantity held
        assert D(str(s["qty"])) <= D(str(
            rig.ex.inventory(MARKET)[C.UP]["qty"]))
    assert potential_worst(rig) <= D("0.20") + D("0.0001")


@pytest.mark.parametrize("down_ask", ["0.44", "0.46", "0.50", "0.56"])
def test_uneconomic_completion_never_crosses(
        rig, production, monkeypatch, tmp_path, down_ask):
    """0.45 held: at 0.44+ the all-in pair (fee 0.11) exceeds 0.90."""
    envelope(monkeypatch, tmp_path, True)
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    hold_up_then_offer_down(rig, down_ask)
    assert crossing(rig) == []


def test_envelope_taker_false_nothing_crosses(
        rig, production, monkeypatch, tmp_path):
    envelope(monkeypatch, tmp_path, False)
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    reps = hold_up_then_offer_down(rig, "0.40")
    assert crossing(rig) == []
    assert not any((r.get("behaviour_probe") or {})
                   .get("taker_completion_only") for r in reps)


def test_taker_completion_switch_off_nothing_crosses(
        rig, production, monkeypatch, tmp_path):
    envelope(monkeypatch, tmp_path, True)
    monkeypatch.setenv(X.TAKER_COMPLETION_ENV, "")
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    hold_up_then_offer_down(rig, "0.40")
    assert crossing(rig) == []


def test_entry_and_extend_never_cross_under_the_grant(
        rig, production, monkeypatch, tmp_path):
    """A whole moving, filled window under the grant: every crossing order
    is a completion BUY, and no entry/extend leg ever crosses."""
    envelope(monkeypatch, tmp_path, True)
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    books = [("0.45", "0.46"), ("0.30", "0.31"), ("0.60", "0.61"),
             ("0.20", "0.21"), ("0.75", "0.76"), ("0.50", "0.51")]
    t = 2.0
    for i in range(30):
        bid, ask = books[i % len(books)]
        rig.go(t=t, bid=bid, ask=ask)
        rig.fill_all()
        assert potential_worst(rig) <= D("0.20") + D("0.0001")
        rig.tick(5)
        t += 5.0
    for s in rig.venue.sent:
        assert s["action"] == "BUY"
        if not s["post_only"]:
            assert s["reason"] == "STRADDLE_COMPLETION"
        else:
            assert s["reason"] in ("STRADDLE_LEG", "STRADDLE_COMPLETION")


def test_scripted_taker_entry_is_refused_by_the_adapter_under_the_grant(
        rig, production, monkeypatch, tmp_path):
    envelope(monkeypatch, tmp_path, True)
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    real = C.decide

    def decide(**kw):
        assert kw["params"].taker_completion_only is True
        out = real(**kw)
        out["orders"] = [{"op": "PLACE", "side": C.UP, "price": D("0.46"),
                          "qty": D("0.10"), "post_only": False,
                          "intent": "BUY", "reason": "STRADDLE_LEG",
                          "slot": 0}]
        return out
    monkeypatch.setattr(C, "decide", decide)
    rep = rig.go(t=2.0, bid="0.45", ask="0.46")
    assert crossing(rig) == []
    assert "TAKER_NEVER_SENT" in [r["reason"] for r in rep["refused"]]
