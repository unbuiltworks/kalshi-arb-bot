"""BTC5m campaign c202612070300-3f22db: FORFEIT at the first window.

Live 2026-12-07 03:00:00.002353Z the lifecycle logged action FORFEIT,
failed=[risk], current=CURRENT_INTEGRITY:NO_BOOK_YET. Two defects:

1. `lifecycle_checks` called `account_risk(own_unaccounted=D(0))`. With a
   behaviour-probe campaign document set, `campaign_reconciliation` refuses
   an input with no per-market breakdown, so the risk gate read
   CAMPAIGN_LEDGER_NOT_RECONCILED (OWN_RESULTS_HAVE_NO_BREAKDOWN) on EVERY
   call, whatever the account state.
2. `decide` forfeited the first window on its first evaluation, at the
   boundary, where the window's own book cannot exist yet.

These tests drive install -> readiness -> boundary -> start -> expiry with
the live figures (lifetime -79.4351, venue basis -8.0656, this lane's
lifetime losses -3.04, equity room 0.3891, anchor -90.5407, allowance 0.15).
"""
import datetime as dt
import json
import os
import sys
from decimal import Decimal as D

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src import l5_btc5m_lifecycle as LC          # noqa: E402
from src import l5_btc5m_runner as RUN            # noqa: E402
from src import l5_btc5m_execution as X           # noqa: E402
from src import l5_behaviour_probe as PROBE       # noqa: E402

UTC = dt.timezone.utc
CID = "c202612070300-3f22db"
START = dt.datetime(2026, 12, 7, 3, 0, tzinfo=UTC)
END = START + dt.timedelta(hours=1)
OK = {"ok": True, "integrity_ok": True, "reason": None}
NO_BOOK = {"ok": False, "integrity_ok": False, "reason": "NO_BOOK_YET"}
URL = "http://l5-pmus-live.internal/risk"


def slug(t):
    return "%s%s-%sz" % (X.MARKET_PREFIX, t.strftime("%Y-%m-%d"),
                         t.strftime("%H%M"))


LISTED = [slug(START + dt.timedelta(minutes=5 * i)) for i in range(12)]


def risk_doc(as_of):
    return {"as_of_utc": as_of.isoformat(), "account_risk": {
        "readable": True, "operator_halt": False,
        "utc_day": as_of.strftime("%Y-%m-%d"),
        "utc_day_realized_usd": "0", "daily_halt_usd": "50",
        "lifetime_realized_usd": "-79.43510000",
        "cumulative_loss_ceiling_usd": "75",
        "lifetime_basis": {"reconciled": True, "complete": True,
                           "lifetime_realized_usd": "-79.43510000",
                           "cash_read_utc": "2026-11-16T00:11:52+00:00",
                           "results_since_rebase": {}},
        "retired_results_utc_day": {"utc_day": as_of.strftime("%Y-%m-%d"),
                                    "results": {}},
        "venue_basis": {"state": "REPORT", "summary": {
            "downward_adjustment_usd": "-8.06560000"}},
        "portfolio_drawdown": {"state": "ON", "room_usd": "6.0539",
                               "refusal": None},
        "equity_baseline": {"state": "ON", "room_usd": "0.3891",
                            "refusal": None}}}


class Ex:
    """This lane's ledger: -3.04 lost on earlier days, nothing today."""
    def __init__(self):
        self.orders = []

    def day_settled_pnl(self, now):
        return D(0)

    def day_settled_by_market(self, now):
        return {}

    def settled_history(self):
        return {slug(dt.datetime(2026, 12, 5, 12, 0, tzinfo=UTC)): {
            "pnl": D("-3.04"),
            "at": dt.datetime(2026, 12, 5, 12, 6, tzinfo=UTC)}}

    def pending_settlement(self):
        return frozenset()

    def live_orders(self):
        return {}


@pytest.fixture
def live_env(monkeypatch, tmp_path):
    env = {
        LC.LIFECYCLE_ENV: json.dumps({
            "campaign_id": CID, "start_utc": "2026-12-07T03:00:00Z",
            "end_utc": "2026-12-07T04:00:00Z",
            "required_passing_windows": 6, "allow_late_start": False}),
        RUN.CEILING_ALLOWANCE_ENV: json.dumps({
            "campaign_id": CID, "anchor_lifetime_usd": "-90.5407",
            "allowance_usd": "0.15", "issued_utc": "2026-12-07T03:00:00Z",
            "expires_utc": "2026-12-07T04:00:00Z"}),
        X.CAMPAIGN_LOSS_HALT_ENV: json.dumps({"campaign_id": CID,
                                              "max_loss_usd": "0.15"}),
        PROBE.CAMPAIGN_DOC_ENV: '{"set": true}',
        RUN.FILLS_PORT_ENV: "8080",
        RUN.RISK_URL_ENV: URL,
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv(RUN.CAMPAIGN_OVERLAP_ENV, raising=False)
    # the publisher's document, fetched at the instant of the call
    clock = {"as_of": START}
    orig = RUN.account_risk
    monkeypatch.setattr(RUN, "account_risk", lambda **kw: orig(
        fetch=lambda u: risk_doc(clock["as_of"]), **kw))
    monkeypatch.setattr(RUN, "shared_halt", lambda url: {"ok": True})
    monkeypatch.setattr(X, "campaign_loss_verdict", lambda d, h, now: {
        "ok": True, "campaign_id": CID, "reason": None})
    return {"env": dict(os.environ), "clock": clock,
            "marker": str(tmp_path / "lc.json")}


def ready_ledger():
    """Seven passing windows up to 02:55, as the 03:00:00 ledger line."""
    led = LC.ReadinessLedger()
    for i in range(7, 0, -1):
        ws = START.timestamp() - i * 300
        for t in range(20, 300, 15):
            led.observe(slug(dt.datetime.fromtimestamp(ws, UTC)), ws,
                        ws + t, OK)
    led.close_due(START.timestamp())
    return led


def step(live_env, led, now, sample=None, checks=None):
    if sample is not None:
        led.observe(slug(START), START.timestamp(), now.timestamp(), sample)
    live_env["clock"]["as_of"] = now - dt.timedelta(seconds=1)
    lines = []
    rep = RUN.lifecycle_step(
        ex=Ex(), market=slug(START), now=now,
        marker_path=live_env["marker"], emit=lambda k, v: lines.append(
            (k, v)), reconcile=lambda: {}, listed=lambda: LISTED,
        env=live_env["env"], ledger=led, checks=checks)
    assert lines and lines[-1][0] == "L5_BTC5M_LIFECYCLE"
    return rep


# ------------------------------------------------------- the root cause

def test_repro_bare_zero_own_input_refuses_risk_whatever_the_account(
        live_env):
    """The input the gate used to pass: refused, deterministically, with
    every figure healthy and the allowance valid."""
    now = START + dt.timedelta(microseconds=2353)
    r = RUN.account_risk(url=URL, now=now, own_unaccounted=D(0))
    assert r["ok"] is False
    assert r["reason"] == "CAMPAIGN_LEDGER_NOT_RECONCILED"
    assert r["campaign_reconciliation"]["why"] \
        == "OWN_RESULTS_HAVE_NO_BREAKDOWN"
    # the same instant with the lane's real results is ok, and the
    # allowance is what admits it: room exactly 0.15 below the anchor
    real = RUN.account_risk(url=URL, now=now,
                            own_unaccounted=RUN.own_settled_for_risk(
                                Ex(), now))
    assert real["ok"] is True, real
    assert real["lifetime_realized_usd"] == "-90.54070000"
    assert real["ceiling_allowance"]["room_usd"] == "0.15000000"
    assert real["loss_room_usd"] == "0.15000000"


def test_lifecycle_risk_gate_uses_the_sessions_inputs(live_env):
    now = START + dt.timedelta(microseconds=2353)
    c = RUN.lifecycle_checks(Ex(), now, CID, env=live_env["env"])
    assert c["risk"]["ok"] is True, c["risk"]
    assert c["exception"]["ok"] is True


def test_allowance_true_only_from_issued_utc(live_env):
    before = START - dt.timedelta(microseconds=1)
    c = RUN.lifecycle_checks(Ex(), before, CID, env=live_env["env"])
    assert c["exception"]["reason"] == "NOT_YET_VALID"
    assert c["risk"]["ok"] is False
    assert c["risk"]["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert c["risk"]["ceiling_allowance"]["why"] == "NOT_YET_VALID"
    at = RUN.lifecycle_checks(Ex(), START, CID, env=live_env["env"])
    assert at["exception"]["ok"] and at["risk"]["ok"]


def test_failed_gate_reasons_are_on_the_lifecycle_line(live_env):
    led = ready_ledger()
    at = START + dt.timedelta(seconds=16)
    live_env["clock"]["as_of"] = at
    bad = lambda cid: {"risk": RUN.account_risk(            # noqa: E731
        url=URL, now=at, own_unaccounted=D(0)),
        "exception": {"ok": True}}
    rep = step(live_env, led, at, OK, checks=bad)
    assert rep["action"] == "FORFEIT"
    assert rep["reason"] == "GATES_FAILED:FIRST_WINDOW_MISSED"
    cr = rep["check_reasons"]["risk"]
    assert cr["reason"] == "CAMPAIGN_LEDGER_NOT_RECONCILED"
    assert cr["campaign_reconciliation"]["why"] \
        == "OWN_RESULTS_HAVE_NO_BREAKDOWN"
    assert "exception" not in rep["check_reasons"]


# ------------------------------------------- the full path, end to end

def test_install_readiness_boundary_first_book_late_start_expiry(live_env):
    led = ready_ledger()
    # before the boundary: readiness proven, exception not yet valid
    pre = step(live_env, led, START - dt.timedelta(seconds=5))
    assert pre["run"] is False and pre["action"] is None
    assert pre["state"] == LC.READY
    # 03:00:00.002: the new market is still CLOSED, no book: HOLD
    t0 = START + dt.timedelta(microseconds=2353)
    v = step(live_env, led, t0, NO_BOOK)
    assert v["run"] is False and v["action"] is None and v["hold"] is True
    assert v["reason"] == "FIRST_BOOK_NOT_READY:FIRST_WINDOW_HOLD"
    assert v["checks"] == {"exception": True, "loss_halt": True,
                           "operator": True, "registry": True,
                           "risk": True, "watchdog": True}
    assert LC.read_marker(live_env["marker"]) == {}       # nothing recorded
    # a one-sided first frame is integrity-ok but not tradable: still hold
    v = step(live_env, led, START + dt.timedelta(seconds=1.5),
             {"ok": False, "integrity_ok": True, "reason": "ONE_SIDED"})
    assert v["hold"] and v["current"].startswith("CURRENT_NOT_TRADABLE")
    # first two-sided authenticated book at +2.4s: START
    v = step(live_env, led, START + dt.timedelta(seconds=2.4), OK)
    assert v["run"] is True and v["action"] == "START"
    assert v["started_after_s"] == 2.4
    m = LC.read_marker(live_env["marker"])["campaigns"][CID]
    assert m["status"] == LC.TRADING and m["started_market"] == slug(START)
    # the next window runs as a TRADING continuation
    w2 = START + dt.timedelta(minutes=5)
    led.observe(slug(w2), w2.timestamp(), w2.timestamp() + 1, OK)
    v = LC.decide(parsed=LC.parse_doc(live_env["env"][LC.LIFECYCLE_ENV]),
                  market=slug(w2), window_start=w2,
                  now=w2 + dt.timedelta(seconds=1), listed=LISTED,
                  ledger=led, marker=LC.read_marker(live_env["marker"]),
                  checks={k: {"ok": True} for k in ("risk", "exception")})
    assert v["run"] is True and v["action"] is None
    # end_utc: EXPIRE, marker DONE
    v = LC.decide(parsed=LC.parse_doc(live_env["env"][LC.LIFECYCLE_ENV]),
                  market=slug(END), window_start=END, now=END,
                  listed=LISTED, ledger=led,
                  marker=LC.read_marker(live_env["marker"]), checks={})
    assert v["action"] == "EXPIRE"


def test_first_book_never_arrives_forfeits_after_the_bounded_grace(
        live_env):
    led = ready_ledger()
    for s in (0.002, 5, 10, 14.9):
        v = step(live_env, led, START + dt.timedelta(seconds=s), NO_BOOK)
        assert v["hold"] and v["action"] is None
    v = step(live_env, led, START + dt.timedelta(seconds=15), NO_BOOK)
    assert v["action"] == "FORFEIT" and not v.get("hold")
    assert v["reason"] == "FIRST_BOOK_NOT_READY:FIRST_WINDOW_MISSED"
    assert LC.read_marker(live_env["marker"])["campaigns"][CID]["status"] \
        == "FORFEITED"
    # a book arriving after the forfeit never starts anything
    v = step(live_env, led, START + dt.timedelta(seconds=16), OK)
    assert v["run"] is False and v["reason"] == "CAMPAIGN_FORFEITED"


def test_book_after_grace_is_not_a_retroactive_start(live_env):
    led = ready_ledger()
    v = step(live_env, led, START + dt.timedelta(seconds=15.5), OK)
    assert v["run"] is False and v["action"] == "FORFEIT"
    assert v["reason"] == "FIRST_START_GRACE:FIRST_WINDOW_MISSED"


def test_previous_windows_sample_does_not_count_as_first_book(live_env):
    led = ready_ledger()
    # last sample is 02:59:59 of the 02:55 window, two-sided
    prev = START - dt.timedelta(minutes=5)
    led.observe(slug(prev), prev.timestamp(), START.timestamp() - 1, OK)
    v = step(live_env, led, START + dt.timedelta(seconds=0.5))
    assert v["hold"] and v["current"] == "NO_SAMPLE_OF_THIS_WINDOW"


def test_gate_failing_through_the_grace_forfeits(live_env):
    led = ready_ledger()
    no_risk = lambda cid: {"risk": {"ok": False,          # noqa: E731
                                    "reason": "ACCOUNT_RISK_STALE"}}
    v = step(live_env, led, START + dt.timedelta(seconds=3), OK,
             checks=no_risk)
    assert v["hold"] and v["reason"] == "GATES_FAILED:FIRST_WINDOW_HOLD"
    assert v["check_reasons"]["risk"]["reason"] == "ACCOUNT_RISK_STALE"
    v = step(live_env, led, START + dt.timedelta(seconds=15), OK,
             checks=no_risk)
    assert v["action"] == "FORFEIT"
    assert v["reason"] == "GATES_FAILED:FIRST_WINDOW_MISSED"


def test_unproven_history_still_forfeits_immediately(live_env):
    v = step(live_env, LC.ReadinessLedger(),
             START + dt.timedelta(seconds=1), OK)
    assert v["action"] == "FORFEIT"
    assert v["reason"] == "READINESS_NOT_PROVEN:FIRST_WINDOW_MISSED"


def test_grace_is_bounded_by_the_integrity_grace():
    assert 0 < LC.FIRST_START_GRACE_S <= LC.INTEGRITY_GRACE_S <= 15.0
