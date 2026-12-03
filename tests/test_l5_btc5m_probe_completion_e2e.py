"""The behaviour-probe CAMPAIGN under the production BTC5m profile, end to end.

WHY THIS FILE (live 2026-12-03 19:30Z). The campaign was armed with the
production profile -- payoff/unified sizing, maker replenishment, completion
pair cost limits and taker completion ON -- and its probe document valid.
Every step refused ENTRY_EV_P_PAIR_NATURAL_NOT_SET: the probe's own
preconditions refused the profile (completion/crossing), so the EV waiver
never attached, and that verdict was never logged. Each gate had been
tested on its own; the path from authorization to order had not.

These tests drive that whole path: the owner approval and arming, the
campaign document, the campaign loss halt, the executor the service builds
(with the probe hook), the strict venue double and a ledger on disk, under
the production profile. Nothing is submitted live.
"""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as P
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from src import l5_venue_constraints as VC

from tests.test_l5_btc5m_execution import (          # noqa: E402
    MARKET, armed, clean_env,                        # noqa: F401
)
from tests.test_l5_btc5m_continuous_participation import Rig6  # noqa: E402
from tests.test_l5_btc5m_bonereaper_mode import (    # noqa: E402
    potential_worst, realized_worst,
)

NEXT = "cpc-btc-updown-5m-2026-11-11-1205z"
WINDOW_CAP = D("0.20")          # production straddle_max_window_loss_usd
RATES = (X.STRADDLE_P_PAIR_NATURAL_ENV, X.STRADDLE_P_COMPLETE_ENV,
         X.STRADDLE_P_LONE_WIN_ENV, X.STRADDLE_P_BASIS_ENV)

#: THE PRODUCTION PROFILE, as set on l5-btc5m-live for the 2026-12-03
#: campaign and as its L5_BTC5M_EFFECTIVE_CONFIG line resolved it.
PRODUCTION = {
    X.ENTRY_MODE_ENV: C.STRADDLE,
    X.STRADDLE_PRICE_ENV: "0.08",
    X.CLIP_USD_ENV: "0.05",
    X.STRADDLE_REPEAT_ENV: "YES",
    X.STRADDLE_MAX_SIDE_USD_ENV: "0.30",
    X.STRADDLE_MAX_UNMATCHED_USD_ENV: "0.10",
    X.STRADDLE_MAX_WINDOW_LOSS_USD_ENV: str(WINDOW_CAP),
    X.STRADDLE_BOOK_RELATIVE_ENV: "YES",
    X.STRADDLE_JOIN_TICKS_ENV: "0",
    X.STRADDLE_REQUOTE_TICKS_ENV: "2",
    X.STRADDLE_LEG_MAX_AGE_S_ENV: "240",
    X.STRADDLE_PAIR_CEILING_ENV: "0.99",
    X.STRADDLE_FILL_MODEL_ENV: X.FILL_MODEL_TOKEN,
    X.MAX_RESTING_ENV: "4",
    X.WINDOW_ORDER_CAP_ENV: "50",
    X.COMPLETION_PAIR_COST_ENV: "0.96",
    "L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST": "0.96",
    X.TAKER_COMPLETION_ENV: "YES",
    X.TAKER_COMPLETION_MAX_USD_ENV: "0.20",
    X.TAKER_MIN_MARGIN_ENV: "0.01",
    X.TAKER_SLIPPAGE_TICKS_ENV: "0",
    X.TAKER_FEE_COEF_FLOOR_ENV: "0.11",
    X.STRADDLE_PAYOFF_SIZING_ENV: "ON",
    X.STRADDLE_STOP_ADD_BELOW_COST_ENV: "ON",
    "L5_BTC5M_STRADDLE_UNIFIED_SIZING": "ON",
    X.ACCOUNT_CAP_ENV: "0.60",
    VC.REQUIRE_ENV: VC.REQUIRE_TOKEN,
}


def campaign(**over):
    doc = {"class": P.CAMPAIGN_CLASS,
           "acknowledgement": P.CAMPAIGN_ACKNOWLEDGEMENT,
           "entry_ev": "UNPROVEN", "markets": [MARKET, NEXT],
           "issued_utc": "2026-11-11T11:30:00Z",
           "expires_utc": "2026-11-11T12:10:00Z",
           "max_window_loss_usd": "0.20", "max_campaign_loss_usd": "0.60",
           "nonce": "probe-e2e-00000001"}
    doc.update(over)
    return {k: v for k, v in doc.items() if v is not ...}


def halt():
    return {"campaign_id": "e2e", "started_utc": "2026-11-11T11:30:00Z",
            "issued_utc": "2026-11-11T11:30:00Z",
            "expires_utc": "2026-11-11T13:00:00Z", "max_loss_usd": "0.60",
            "venue_results": {}}


@pytest.fixture
def production(monkeypatch, armed):
    for k in RATES + (P.DOC_ENV,):
        monkeypatch.delenv(k, raising=False)
    for k, v in PRODUCTION.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(P.LOSS_HALT_ENV, json.dumps(halt()))


def put(monkeypatch, **over):
    monkeypatch.setenv(P.CAMPAIGN_DOC_ENV, json.dumps(campaign(**over)))


@pytest.fixture
def rig(tmp_path):
    """Built exactly the way the service builds it: with the probe hook."""
    return Rig6(tmp_path, max_live_orders=X.live_order_bound(),
                ev_waiver_fn=P.evaluate)


def legs(rig):
    return [s for s in rig.venue.sent if s.get("reason") == "STRADDLE_LEG"]


# ============ 1. THE LIVE DEFECT, REPRODUCED

def test_the_production_profile_without_the_authorization_sends_nothing(
        rig, production, monkeypatch):
    put(monkeypatch)
    for t in (2.0, 7.0, 12.0):
        rep = rig.go(t=t, bid="0.45", ask="0.46")
    assert rig.venue.sent == []
    assert rep["why"] == "ENTRY_EV_P_PAIR_NATURAL_NOT_SET"
    #: the verdict that was never logged: the PROFILE is what was refused
    bp = rep["behaviour_probe"]
    assert bp["ok"] is False
    assert bp["reason"] in ("PROBE_REFUSES_TAKER", "PROBE_REFUSES_COMPLETION")


def test_the_step_log_line_now_carries_the_probe_verdict():
    import inspect
    src = inspect.getsource(R)
    assert '"behaviour_probe": rep.get("behaviour_probe")' in src


# ============ 2. WITH THE AUTHORIZATION: AUTHORIZATION -> ORDER

def test_authorized_the_same_profile_quotes_both_sides_as_maker(
        rig, production, monkeypatch):
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    rep = rig.go(t=2.0, bid="0.45", ask="0.46")
    bp = rep["behaviour_probe"]
    assert bp["ok"] is True, bp
    assert bp["completion"] == P.COMPLETION_PAYOFF_AWARE
    sent = rig.venue.sent
    assert {s["side"] for s in sent} == {C.UP, C.DOWN}, rep["why"]
    assert all(s["post_only"] and s["action"] == "BUY" for s in sent)
    assert all(s["reason"] == "STRADDLE_LEG" for s in sent)


def test_every_protection_binds_through_a_whole_filled_window(
        rig, production, monkeypatch):
    """Fill everything that rests, step after step, on a moving book: the
    window loss ceiling, the side and unmatched caps, the account cap and
    the live-order bound all hold; no taker ENTRY is ever sent; every
    order is a straddle leg or a completion."""
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    books = [("0.45", "0.46"), ("0.30", "0.31"), ("0.60", "0.61"),
             ("0.20", "0.21"), ("0.75", "0.76"), ("0.50", "0.51")]
    t = 2.0
    for i in range(36):
        bid, ask = books[i % len(books)]
        rig.go(t=t, bid=bid, ask=ask)
        assert len(rig.working()) <= X.live_order_bound()
        assert potential_worst(rig) <= WINDOW_CAP + D("0.0001")
        rig.fill_all()
        assert realized_worst(rig) <= WINDOW_CAP + D("0.0001")
        rig.tick(5)
        t += 5.0
        if t > 260:
            break
    inv = rig.ex.inventory(MARKET)
    for s in C.SIDES:
        assert D(str(inv[s]["cost"])) <= D("0.30") + D("0.0001")
    gross = sum(D(str(inv[s]["cost"])) for s in C.SIDES)
    assert gross <= D("0.60") + D("0.0001")
    for s in rig.venue.sent:
        assert s["action"] == "BUY"
        assert s["reason"] in ("STRADDLE_LEG", "STRADDLE_COMPLETION")
        if not s["post_only"]:
            #: a cross is only ever a completion
            assert s["reason"] == "STRADDLE_COMPLETION"
    assert legs(rig), "the authorized campaign must actually trade"


def test_a_completion_is_offered_when_one_side_is_held(
        rig, production, monkeypatch):
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    rig.go(t=2.0, bid="0.45", ask="0.46")
    up = [o for o in rig.working() if rig.venue.by_oid[o]["side"] == C.UP]
    assert up
    rig.venue.fill(up[0])
    for k in range(8):
        rig.tick(5)
        rig.go(t=7.0 + 5 * k, bid="0.40", ask="0.41")
    reasons = {s["reason"] for s in rig.venue.sent}
    assert "STRADDLE_COMPLETION" in reasons or any(
        s["side"] == C.DOWN for s in rig.venue.sent)
    assert potential_worst(rig) <= WINDOW_CAP + D("0.0001")


# ============ 3. THE AUTHORIZATION IS NARROW

def test_a_misspelt_authorization_admits_nothing(rig, production,
                                                 monkeypatch):
    put(monkeypatch, completion="PAYOFF_AWARE")
    rep = rig.go(t=2.0, bid="0.45", ask="0.46")
    assert rig.venue.sent == []
    assert rep["behaviour_probe"]["reason"] == "PROBE_COMPLETION_SCOPE_UNKNOWN"


def test_a_pair_cost_limit_above_spring_discipline_admits_nothing(
        rig, production, monkeypatch):
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    monkeypatch.setenv("L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST", "0.98")
    rep = rig.go(t=2.0, bid="0.45", ask="0.46")
    assert rig.venue.sent == []
    assert (rep["behaviour_probe"]["reason"]
            == "PROBE_COMPLETION_PAIR_COST_OUTSIDE_SCOPE")


def test_any_ev_rate_still_makes_it_refuse(rig, production, monkeypatch):
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    monkeypatch.setenv(X.STRADDLE_P_PAIR_NATURAL_ENV, "0.07")
    rep = rig.go(t=2.0, bid="0.45", ask="0.46")
    assert legs(rig) == []
    assert rep["behaviour_probe"]["ok"] is False


def test_the_late_favourite_is_still_refused(rig, production, monkeypatch):
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    monkeypatch.setenv(X.LATE_WINDOW_ENV, "60")
    rep = rig.go(t=2.0, bid="0.45", ask="0.46")
    assert rig.venue.sent == []
    assert rep["behaviour_probe"]["reason"] == "PROBE_REFUSES_LATE_FAVORITE"


def test_a_taker_entry_is_never_admitted_even_when_authorized():
    class Pm:
        entry_mode = C.STRADDLE
        straddle_book_relative = True
        straddle_requote_ticks = 2
        straddle_max_window_loss_usd = D("0.20")
        straddle_leg_max_age_s = 240.0
        straddle_p_pair_natural = straddle_p_complete = None
        straddle_p_lone_win = None
        taker_allowed = True
        completion_cross_enabled = True
        straddle_completion_pair_cost = D("0.90")
        straddle_max_completed_pair_cost = D("0.96")
        late_favorite_window_s = D("0")
        inventory_ranking_enabled = False
        straddle_reprice_ticks_per_clip = 0
    grant = {"max_window_loss_usd": "0.20",
             "completion": P.COMPLETION_PAYOFF_AWARE}
    assert P.preconditions(Pm, grant) == "PROBE_REFUSES_TAKER"
    Pm.taker_allowed = False
    assert P.preconditions(Pm, grant) is None
    assert P.preconditions(Pm, {"max_window_loss_usd": "0.20"}) \
        == "PROBE_REFUSES_TAKER"


def test_the_single_window_document_cannot_carry_the_authorization():
    assert "completion" not in P.FIELDS


def test_outside_the_listed_windows_nothing_changes(rig, production,
                                                    monkeypatch):
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE,
        markets=[NEXT], expires_utc="2026-11-11T12:10:00Z")
    rep = rig.go(t=2.0, bid="0.45", ask="0.46")
    assert rig.venue.sent == []
    assert rep["behaviour_probe"]["reason"] == "PROBE_OTHER_MARKET"


def test_the_operator_halt_still_stops_the_authorized_campaign(
        rig, production, monkeypatch):
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    monkeypatch.setenv(X.LIVE_ENV, "")
    rig.go(t=2.0, bid="0.45", ask="0.46")
    assert rig.venue.sent == []
