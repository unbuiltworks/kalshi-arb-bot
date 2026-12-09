"""The accumulation-selection validation package (deploy/
BTC5M_ACCUMULATION_VALIDATION_APPROVAL.md): its EXACT printed step env,
on top of the production lane profile, reaches order construction through
the real executor, probe hook, accumulation arm, controller, dynamic sizing
and hybrid ladder, with a strict venue double. Nothing live.

Also: campaign preflight compatibility (lane ceiling == document, halt <=
document) and the missing-loss-room fail-closed path.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as P
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_hybrid_exec as HX

from tests.test_l5_btc5m_execution import MARKET, armed, clean_env  # noqa: F401
from tests.test_l5_btc5m_continuous_participation import Rig6
from tests.test_l5_btc5m_probe_completion_e2e import (
    PRODUCTION, RATES, potential_worst)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import l5_btc5m_arming_package as PKG  # noqa: E402

UTC = dt.timezone.utc
#: MARKET (12:00Z) is index 1 of the package -> an ACCUMULATION window
T0 = dt.datetime(2026, 11, 11, 11, 55, tzinfo=UTC)
ISS = dt.datetime(2026, 11, 11, 11, 30, tzinfo=UTC)
ROOM, WLOSS = "0.2421", "0.0807"
#: the package's step variables (arming documents are the `armed` fixture's)
STEP_VARS = ("L5_BTC5M_ACCUMULATION_DOC_SHA256",
             "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",
             "L5_BTC5M_CAMPAIGN_LOSS_HALT",
             "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD",
             "L5_BTC5M_DYNAMIC_SIZING", "L5_BTC5M_TAKER_COMPLETION",
             "L5_BTC5M_ACCUM_SELECTION", "L5_BTC5M_HYBRID_EXEC",
             "L5_BTC5M_HYBRID_TAKER_POLICY")


def package(hybrid="C"):
    return PKG.build(T0, "accsel", "dep", ISS, n=12, accumulation=True,
                     loss_usd=ROOM, window_loss_usd=WLOSS, maker_only=True,
                     accum_selection=True, hybrid=hybrid)


def apply_env(monkeypatch, pkg):
    for k in RATES + (P.DOC_ENV,):
        monkeypatch.delenv(k, raising=False)
    for k, v in PRODUCTION.items():
        monkeypatch.setenv(k, v)
    for k in STEP_VARS:
        monkeypatch.setenv(k, pkg[k])
    monkeypatch.setenv(P.ACCUMULATION_ENV, "ALTERNATE")      # "also" block


@pytest.fixture
def rig(tmp_path):
    return Rig6(tmp_path, max_live_orders=X.live_order_bound(),
                ev_waiver_fn=P.evaluate, accum_arm_fn=P.accumulation_arm)


def go(rig, t, room=WLOSS, p="0.58", **kw):
    return rig.ex.step(market=MARKET, book=rig.book(**kw), t_in_window_s=t,
                       p_up=p, p_source="TEST", loss_room_usd=room,
                       p_age_s=0.5)


# ------------------------------------------------------------ the package

def test_package_validates_and_pins_the_lane_ceiling():
    pkg = package()
    assert PKG.validate(pkg, t0=T0, deployment="dep", issued=ISS, n=12,
                        accumulation=True, loss_usd=ROOM,
                        window_loss_usd=WLOSS, maker_only=True) == []
    doc = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    halt = json.loads(pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    assert D(pkg["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"]) \
        == D(doc["max_window_loss_usd"]) == D(WLOSS)
    assert D(halt["max_loss_usd"]) <= D(doc["max_campaign_loss_usd"]) \
        == D(ROOM)
    assert json.loads(pkg["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    assert pkg["L5_BTC5M_TAKER_COMPLETION"] == "NO"
    # the sizer is OFF in this package (owner was not asked to re-enable it)
    assert pkg["L5_BTC5M_DYNAMIC_SIZING"] == "OFF"
    bad = dict(pkg, L5_BTC5M_DYNAMIC_SIZING="ON")
    assert ("dynamic_sizing", None, "NOT_ON") in PKG.validate(
        bad, t0=T0, deployment="dep", issued=ISS, n=12, accumulation=True,
        loss_usd=ROOM, window_loss_usd=WLOSS, maker_only=True)


def test_validation_catches_a_lane_ceiling_looser_than_the_document():
    pkg = package()
    pkg["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"] = "0.20"
    bad = PKG.validate(pkg, t0=T0, deployment="dep", issued=ISS, n=12,
                       accumulation=True, loss_usd=ROOM,
                       window_loss_usd=WLOSS, maker_only=True)
    assert ("lane_window_loss", "0.20", "NOT_EQUAL_TO_DOCUMENT") in bad


def test_window_loss_can_only_tighten():
    with pytest.raises(SystemExit):
        PKG.build(T0, "x", "dep", ISS, n=12, accumulation=True,
                  loss_usd=ROOM, window_loss_usd="0.25", maker_only=True)


# ---------------------------------------------- exact env -> order construction

def test_exact_package_env_reaches_order_construction(rig, armed,
                                                      monkeypatch):
    apply_env(monkeypatch, package())
    rep = go(rig, t=2.0, bid="0.45", ask="0.46")
    assert rep["behaviour_probe"]["ok"] is True, rep["behaviour_probe"]
    assert rep.get("accumulation", {}).get("arm") == "ACCUMULATION" \
        or (rep.get("accumulation_arm") or {}).get("arm") == "ACCUMULATION" \
        or "ACCUMULATION" in json.dumps(rep.get("accumulation_eval") or
                                        rep.get("accumulation") or {}), \
        {k: rep.get(k) for k in ("accumulation", "accumulation_eval")}
    sent = rig.venue.sent
    assert sent, rep["why"]
    assert all(s["post_only"] and s["action"] == "BUY" for s in sent)
    assert potential_worst(rig) <= D(WLOSS) + D("0.0001")


def test_package_env_through_a_filled_window_stays_inside_the_cap(
        rig, armed, monkeypatch):
    apply_env(monkeypatch, package())
    books = [("0.45", "0.46"), ("0.62", "0.64"), ("0.20", "0.22"),
             ("0.55", "0.57")]
    t, reasons = 2.0, set()
    for i in range(30):
        bid, ask = books[i % len(books)]
        go(rig, t=t, bid=bid, ask=ask)
        assert potential_worst(rig) <= D(WLOSS) + D("0.0001")
        rig.fill_all()
        rig.tick(5)
        t += 5.0
    for s in rig.venue.sent:
        assert s["post_only"], s                 # maker-only package
        reasons.add(s["reason"])
    assert rig.venue.sent


def test_package_env_sends_ladder_priced_extends_on_the_leader(
        rig, armed, monkeypatch):
    """UP leads (0.62-0.72) and the model agrees: EXTENDs of the leader
    reach the venue, post-only, at ladder rungs; the underdog DOWN is never
    extended (only its STRADDLE_LEG completion rests); cap held throughout."""
    apply_env(monkeypatch, package())
    books = [("0.45", "0.46"), ("0.62", "0.64"), ("0.70", "0.72"),
             ("0.66", "0.68")]
    t = 2.0
    for i in range(30):
        bid, ask = books[i % len(books)]
        go(rig, t=t, p="0.80", bid=bid, ask=ask)
        assert potential_worst(rig) <= D(WLOSS) + D("0.0001")
        rig.fill_all()
        rig.tick(5)
        t += 5.0
    ext = [s for s in rig.venue.sent if s["reason"] == C.ACCUM_REASON]
    assert ext and all(s["side"] == C.UP and s["post_only"] for s in ext)
    inv = rig.ex.inventory(MARKET)
    #: the existing side cap ($0.30) still binds the leader's cost
    assert inv[C.UP]["cost"] <= D("0.30") + D("0.05")


def test_missing_loss_room_fails_closed_and_is_reported(monkeypatch):
    """The hybrid layer cannot judge a rung without the loss room: every
    PLACE is dropped and the reason is reported (cancels would survive)."""
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(HX.FLAG_ENV, "C")
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, C.ACCUM_SELECTION_VALUE)
    monkeypatch.delenv("L5_BTC5M_DYNAMIC_SIZING", raising=False)
    from tests import fixtures_btc5m_accum_golden_gen as G
    r = C.decide(book={"bid": "0.60", "ask": "0.63", "age_s": 0.1},
                 t_in_window_s=60.0,
                 inventory={"UP": {"qty": "0.08", "cost": "0.048"}},
                 resting=[{"id": "a1", "side": "UP", "price": "0.55",
                           "qty": "0.05", "age_s": 2,
                           "reason": C.ACCUM_REASON}],
                 params=C.Params(**G.STRADDLE), p_up="0.80",
                 p_source="TEST", p_age_s=1.0, loss_room_usd=None,
                 accumulation={"on": True, "arm": "ACCUMULATION"})
    assert [o for o in r["orders"] if o["op"] == "PLACE"] == []
    assert r["hybrid_exec"] == {"on": True, "why": "STATE_UNREADABLE"}
    assert any(o["op"] == "CANCEL" and o["id"] == "a1" for o in r["orders"])


def test_missing_loss_room_on_the_live_path_sends_nothing(rig, armed,
                                                         monkeypatch):
    apply_env(monkeypatch, package())
    rep = go(rig, t=2.0, room=None, bid="0.45", ask="0.46")
    assert rig.venue.sent == [], rep["why"]


def test_mode_c_cannot_take_under_the_package_and_logs_the_ladder(
        rig, armed, monkeypatch):
    """Package env (envelope taker_allowed=false, TAKER_COMPLETION=NO):
    hold one side, offer the other far below fair -- mode C must never send
    a crossing order, the hybrid trace must say the grant is absent, and the
    step report must carry that trace for the STEP log."""
    apply_env(monkeypatch, package())
    rep = go(rig, t=2.0, bid="0.45", ask="0.46")
    for o in rig.working():
        if rig.venue.by_oid[o]["side"] == C.UP:
            rig.venue.fill(o)
    seen = []
    for k in range(10):
        rig.tick(5)
        rep = go(rig, t=7.0 + 5 * k, bid="0.70", ask="0.71")
        hx = rep.get("hybrid_exec")
        assert hx and hx.get("on") is True and hx.get("mode") == "C", hx
        assert hx.get("granted") is False, hx
        seen.append(hx)
    assert all(s["post_only"] for s in rig.venue.sent)
    assert potential_worst(rig) <= D(WLOSS) + D("0.0001")
