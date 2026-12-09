"""Owner-approved A/B/C restart (2026-12-09): each hybrid execution mode is
REACHABLE end to end under the block profile -- campaign document with
max_window_loss_usd = block cap, lane window-loss ceiling lowered to match --
through the real executor, probe hook and strict venue double. Nothing live.

Also pins the 21:00Z block A defect: lane ceiling 0.20 > document 0.0807
refuses the EV waiver and the lane sends nothing.
"""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as P
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X

from tests.test_l5_btc5m_execution import MARKET, armed, clean_env  # noqa: F401
from tests.test_l5_btc5m_continuous_participation import Rig6
from tests.test_l5_btc5m_probe_completion_e2e import (
    PRODUCTION, RATES, NEXT, halt, potential_worst)

CAP = D("0.0807")


def block_env(monkeypatch, mode, lane_ceiling=CAP):
    for k in RATES + (P.DOC_ENV,):
        monkeypatch.delenv(k, raising=False)
    env = dict(PRODUCTION)
    env[X.STRADDLE_MAX_WINDOW_LOSS_USD_ENV] = str(lane_ceiling)
    if mode == "A":
        env[X.TAKER_COMPLETION_ENV] = "NO"
    else:
        env.update({X.TAKER_COMPLETION_ENV: "YES",
                    X.TAKER_COMPLETION_MAX_USD_ENV: "0.05",
                    X.TAKER_MIN_MARGIN_ENV: "0.02",
                    X.TAKER_SLIPPAGE_TICKS_ENV: "1",
                    "L5_BTC5M_HYBRID_TAKER_POLICY": "LOCK"})
    env["L5_BTC5M_HYBRID_EXEC"] = mode
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(P.LOSS_HALT_ENV, json.dumps(dict(halt(), max_loss_usd=str(CAP))))
    doc = {"class": P.CAMPAIGN_CLASS,
           "acknowledgement": P.CAMPAIGN_ACKNOWLEDGEMENT,
           "entry_ev": "UNPROVEN", "markets": [MARKET, NEXT],
           "issued_utc": "2026-11-11T11:30:00Z",
           "expires_utc": "2026-11-11T12:10:00Z",
           "max_window_loss_usd": str(CAP),
           "max_campaign_loss_usd": str(CAP),
           "nonce": "blk-reach-00000001",
           "completion": P.COMPLETION_PAYOFF_AWARE}
    monkeypatch.setenv(P.CAMPAIGN_DOC_ENV, json.dumps(doc))


def go(rig, t, **kw):
    """As the runner calls it: with the account loss room it read."""
    return rig.ex.step(market=MARKET, book=rig.book(**kw), t_in_window_s=t,
                       p_up="0.50", p_source="TEST",
                       loss_room_usd=str(CAP), p_age_s=0.5)


@pytest.fixture
def rig(tmp_path):
    return Rig6(tmp_path, max_live_orders=X.live_order_bound(),
                ev_waiver_fn=P.evaluate)


def test_live_defect_lane_ceiling_looser_than_document_sends_nothing(
        rig, armed, monkeypatch):
    block_env(monkeypatch, "A", lane_ceiling=D("0.20"))
    rep = go(rig, t=2.0, bid="0.45", ask="0.46")
    assert rig.venue.sent == []
    assert rep["behaviour_probe"]["reason"] == \
        "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"


@pytest.mark.parametrize("mode", ["A", "B", "C"])
def test_each_mode_constructs_orders(rig, armed, monkeypatch, mode):
    block_env(monkeypatch, mode)
    rep = go(rig, t=2.0, bid="0.45", ask="0.46")
    assert rep["behaviour_probe"]["ok"] is True, rep["behaviour_probe"]
    sent = rig.venue.sent
    assert sent, (mode, rep["why"], {k: rep.get(k) for k in ("entry", "refused", "placed", "sizing", "hybrid_exec", "cancelled")})
    assert all(s["action"] == "BUY" for s in sent)
    assert all(s["post_only"] for s in sent)      # entries are maker
    assert potential_worst(rig) <= CAP + D("0.0001")
    print(mode, [(s["side"], s["price"], s["qty"], s["reason"]) for s in sent],
          rep.get("hybrid_exec"))


@pytest.mark.parametrize("mode", ["A", "B", "C"])
def test_each_mode_through_a_filled_window_stays_inside_the_cap(
        rig, armed, monkeypatch, mode):
    block_env(monkeypatch, mode)
    books = [("0.45", "0.46"), ("0.30", "0.31"), ("0.60", "0.61"),
             ("0.50", "0.51")]
    t = 2.0
    for i in range(30):
        bid, ask = books[i % len(books)]
        go(rig, t=t, bid=bid, ask=ask)
        assert potential_worst(rig) <= CAP + D("0.0001")
        rig.fill_all()
        rig.tick(5)
        t += 5.0
    for s in rig.venue.sent:
        if not s["post_only"]:
            assert mode != "A", s
            assert s["reason"] == "STRADDLE_COMPLETION"
    print(mode, "sent", len(rig.venue.sent),
          "taker", sum(1 for s in rig.venue.sent if not s["post_only"]))


def _capture(monkeypatch):
    cap, orig = [], C.decide
    monkeypatch.setattr(C, "decide", lambda **k: cap.append(orig(**k)) or cap[-1])
    return cap


@pytest.mark.parametrize("mode", ["A", "B", "C"])
def test_hybrid_layer_is_invoked_on_live_path(rig, armed, monkeypatch, mode):
    block_env(monkeypatch, mode)
    cap = _capture(monkeypatch)
    go(rig, t=2.0, bid="0.45", ask="0.47")
    hx = cap[-1].get("hybrid_exec")
    assert hx and hx.get("on") and hx.get("mode") == mode, hx
    print("HX", mode, [(o["side"], o["price"], o.get("rung"), o.get("new"))
                       for o in hx["orders"] if "rung" in o])


from tests.test_l5_btc5m_completion_taker_grant import (  # noqa: E402
    DepthRig, envelope)


@pytest.mark.parametrize("mode", ["B", "C"])
def test_taker_completion_is_granted_and_reachable(tmp_path, armed,
                                                   monkeypatch, mode):
    """All three switches as the --selective-taker package sets them:
    probe completion PAYOFF_AWARE_BOUNDED, envelope taker_allowed, and
    L5_BTC5M_TAKER_COMPLETION=YES. UP held; DOWN offered cheap."""
    block_env(monkeypatch, mode)
    envelope(monkeypatch, tmp_path, True)
    rig = DepthRig(tmp_path, max_live_orders=X.live_order_bound(),
                   ev_waiver_fn=P.evaluate)
    cap = _capture(monkeypatch)
    go(rig, t=2.0, bid="0.45", ask="0.46")
    for o in rig.working():
        if rig.venue.by_oid[o]["side"] == C.UP:
            rig.venue.fill(o)
    seen = []
    for k in range(10):
        rig.tick(5)
        go(rig, t=7.0 + 5 * k, bid="0.70", ask="0.71")
        hx = cap[-1].get("hybrid_exec") or {}
        assert hx.get("granted") is True, hx
        seen += [o for o in hx.get("orders", []) if "taker" in o]
        for o in rig.working():          # a cross fills at the venue
            if not rig.venue.by_oid[o]["post_only"]:
                rig.venue.fill(o)
    assert seen, "taker completion was never evaluated"
    crosses = [s for s in rig.venue.sent if not s["post_only"]]
    for s in crosses:
        assert s["action"] == "BUY" and s["side"] == C.DOWN
        assert D(str(s["price"])) * D(str(s["qty"])) <= D("0.05") + D("0.0001")
    assert potential_worst(rig) <= CAP + D("0.0001")
    inv = rig.ex.inventory(MARKET)
    assert len(crosses) == 1, crosses
    assert inv[C.DOWN]["qty"] == inv[C.UP]["qty"], inv
    print("TK", mode, {o.get("taker") for o in seen}, [(s["price"], s["qty"], s.get("tif") or s.get("time_in_force")) for s in crosses], rig.ex.inventory(MARKET))


def test_mode_A_never_grants_taker(tmp_path, armed, monkeypatch):
    block_env(monkeypatch, "A")
    envelope(monkeypatch, tmp_path, False)
    rig = DepthRig(tmp_path, max_live_orders=X.live_order_bound(),
                   ev_waiver_fn=P.evaluate)
    go(rig, t=2.0, bid="0.45", ask="0.46")
    for o in rig.working():
        rig.venue.fill(o) if rig.venue.by_oid[o]["side"] == C.UP else None
    for k in range(6):
        rig.tick(5)
        go(rig, t=7.0 + 5 * k, bid="0.60", ask="0.61")
    assert all(s["post_only"] for s in rig.venue.sent)
