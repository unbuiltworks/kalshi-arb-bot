"""BTC5m HARD CAMPAIGN EXPIRY (incident 2026-12-11: owner end 01:00Z, lane
traded 0100z and 0105z because every deployed deadline said 01:25Z and the
stop relied on an agent-scheduled redeploy).

Covers: the effective expiry is the MIN of every source; submit refused
after it; no order for a window ending after it; resting orders cancelled by
exact id; the durable state leaves ARMED; a restart stays disarmed and
`enter_armed` refuses; inconsistent packages are refused; the independent
watchdog acts; nothing changes before the expiry.
"""
from __future__ import annotations

import datetime as dt
import json
import os

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_hard_expiry as HX
from src import l5_halt_gate as HG
from src import l5_persistent_mode as P
from src import l5_watchdog as W
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    FIRST, MARKET, T0, armed, clean_env, opened, rig)

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def _no_stray_expiry(monkeypatch):
    for k in (HX.HARD_EXPIRY_ENV, "L5_LIVE_AUTH_NOT_AFTER",
              "L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M",
              "L5_BTC5M_CAMPAIGN_LOSS_HALT",
              "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", P.STATE_PATH_ENV):
        monkeypatch.delenv(k, raising=False)


# ----------------------------------------------------------------- module
def test_effective_is_the_min_of_every_source():
    env = {"L5_BTC5M_NOT_AFTER": "2026-12-11T01:25:00Z",
           "L5_LIVE_AUTH_NOT_AFTER": "2026-12-11T01:25:00Z",
           HX.HARD_EXPIRY_ENV: "2026-12-11T01:00:00Z",
           "L5_PERSISTENT_ENVELOPE": json.dumps(
               {"expires_utc": "2026-12-11T01:25:00Z"}),
           "L5_CAMPAIGN_APPROVAL_BTC5M": json.dumps(
               {"expires_utc": "2026-12-11T01:25:00Z",
                "last_open_utc": "2026-12-11T01:20:00Z"})}
    e = HX.effective(env)
    assert e["ok"] and e["expiry"] == dt.datetime(2026, 12, 11, 1, 0,
                                                   tzinfo=UTC)
    assert e["binding"] == HX.HARD_EXPIRY_ENV
    # the window count alone (last window end) also binds
    env2 = dict(env)
    del env2[HX.HARD_EXPIRY_ENV]
    env2["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"] = json.dumps(
        {"markets": ["cpc-btc-updown-5m-2026-12-11-0050z"]})
    assert HX.effective(env2)["expiry"] == dt.datetime(2026, 12, 11, 0, 55,
                                                       tzinfo=UTC)


@pytest.mark.parametrize("env", [
    {HX.HARD_EXPIRY_ENV: "soon"},
    {HX.HARD_EXPIRY_ENV: "2026-12-11T01:00:00"},            # naive
    {"L5_PERSISTENT_ENVELOPE": "{not json"},
    {"L5_CAMPAIGN_APPROVAL_BTC5M": json.dumps({"expires_utc": "x"})},
])
def test_an_unreadable_source_fails_closed(env):
    now = dt.datetime(2020, 1, 1, tzinfo=UTC)
    assert HX.effective(env)["ok"] is False
    assert HX.refusal(MARKET, now, env) == HX.UNREADABLE
    assert HX.passed(now, env) == HX.UNREADABLE


# ---------------------------------------------------------------- executor
def test_incident_replay_submit_refused_after_hard_expiry(
        rig, armed, monkeypatch):
    """NOT_AFTER (from the regenerated package) is still open; the owner's
    hard expiry has passed. Nothing is submitted."""
    monkeypatch.setenv(HX.HARD_EXPIRY_ENV, "2026-11-11T12:00:20Z")
    assert rig.ex.arming_refusal(MARKET, T0) == HX.EXPIRED
    rep = rig.step()
    assert rig.venue.sent == [] and rep["placed"] == []
    assert [w["blocked_by"] for w in rep["would_submit"]] == [HX.EXPIRED]
    assert rep["hard_expiry"]["can_submit"] is False


def test_no_order_for_a_window_that_ends_after_the_hard_expiry(
        rig, armed, monkeypatch):
    monkeypatch.setenv(HX.HARD_EXPIRY_ENV, "2026-11-11T12:04:00Z")
    assert rig.ex.arming_refusal(MARKET, T0) == HX.WINDOW_AFTER
    rep = rig.step()
    assert rig.venue.sent == []
    assert [w["blocked_by"] for w in rep["would_submit"]] == [HX.WINDOW_AFTER]
    assert "hard_expiry" not in rep          # not yet expired: no unwind


def test_nothing_changes_before_the_hard_expiry(rig, armed, monkeypatch):
    monkeypatch.setenv(HX.HARD_EXPIRY_ENV, "2026-11-11T12:05:00Z")
    rep = opened(rig)
    assert rep["arming_refusal"] is None and "hard_expiry" not in rep
    assert rig.venue.cancelled == []


def test_resting_orders_cancelled_by_exact_id_and_state_leaves_armed(
        rig, armed, monkeypatch, tmp_path):
    opened(rig)                                     # v1 resting
    monkeypatch.setenv(P.STATE_PATH_ENV, str(tmp_path / "state.json"))
    assert P.write_state(P.ARMED, why="test", now=rig.now)["ok"]
    monkeypatch.setenv(HX.HARD_EXPIRY_ENV, rig.now.isoformat())
    rig.tick(1)
    sent_before = len(rig.venue.sent)
    rep = rig.step()
    assert [c[0] for c in rig.venue.cancelled] == ["v1"]
    assert len(rig.venue.sent) == sent_before            # nothing new
    assert rep["hard_expiry"]["state_before"] == P.ARMED
    assert rep["hard_expiry"]["state_written"] == P.MONITOR
    assert P.read_state()["state"] == P.MONITOR
    assert rig.ex.live_orders() == {}
    # a later step keeps polling and never submits
    rig.tick(5)
    rep2 = rig.step()
    assert rep2["placed"] == [] and len(rig.venue.sent) == sent_before


def test_restart_after_hard_expiry_stays_disarmed(rig, armed, monkeypatch,
                                                  tmp_path):
    opened(rig)
    monkeypatch.setenv(P.STATE_PATH_ENV, str(tmp_path / "state.json"))
    P.write_state(P.ARMED, why="test", now=rig.now)
    monkeypatch.setenv(HX.HARD_EXPIRY_ENV, rig.now.isoformat())
    rig.tick(1)
    rig.step()
    n = len(rig.venue.sent)
    rig.restart()
    rig.tick(1)
    rep = rig.step()
    assert len(rig.venue.sent) == n and rep["placed"] == []
    assert rig.ex.arming_refusal(MARKET, rig.now) == HX.EXPIRED
    assert P.read_state()["state"] == P.MONITOR


# ---------------------------------------------------------------- package
@pytest.fixture
def PKG():
    import scripts.l5_btc5m_arming_package as m
    return m


T0P = dt.datetime(2030, 1, 7, 15, 5, tzinfo=UTC)
ISS = dt.datetime(2030, 1, 7, 14, 35, tzinfo=UTC)


def _pkg(PKG, **kw):
    return PKG.build(T0P, "hx-test", "dep", ISS, loss_usd="0.25", **kw)


def test_package_emits_one_consistent_hard_expiry(PKG):
    pkg = _pkg(PKG)
    end = T0P + PKG.N_WINDOWS * PKG.WINDOW
    assert pkg[HX.HARD_EXPIRY_ENV] == PKG._z(end)
    assert json.loads(pkg["L5_CAMPAIGN_APPROVAL_BTC5M"])[
        "hard_expiry_utc"] == PKG._z(end)
    assert HX.package_failures(pkg) == []
    assert _pkg(PKG, hard_expiry=PKG._z(end))[HX.HARD_EXPIRY_ENV] == \
        PKG._z(end)


def test_package_refuses_an_owner_end_before_the_last_window(PKG):
    """The incident: owner end 01:00Z, package regenerated to end 01:25Z."""
    with pytest.raises(SystemExit) as e:
        _pkg(PKG, hard_expiry=PKG._z(T0P + 2 * PKG.WINDOW))
    assert "OWNER_HARD_EXPIRY_DIFFERS_FROM_PACKAGE_END" in str(e.value)


@pytest.mark.parametrize("key,mut,want", [
    ("L5_BTC5M_NOT_AFTER", "2030-01-07T23:00:00Z",
     "DEADLINE_DIFFERS_FROM_HARD_EXPIRY"),
    ("L5_LIVE_AUTH_NOT_AFTER", "2030-01-07T15:30:00Z",
     "DEADLINE_DIFFERS_FROM_HARD_EXPIRY"),
    (HX.HARD_EXPIRY_ENV, "2030-01-07T15:30:00Z", "APPROVAL_DIFFERS_FROM_ENV"),
])
def test_inconsistent_documents_are_refused(PKG, key, mut, want):
    pkg = _pkg(PKG)
    pkg[key] = mut
    assert want in [b[2] for b in HX.package_failures(pkg)]


def test_inconsistent_envelope_refused_and_missing_field_refused(PKG):
    pkg = _pkg(PKG)
    env = json.loads(pkg["L5_PERSISTENT_ENVELOPE"])
    env["expires_utc"] = "2030-01-08T00:00:00Z"
    pkg["L5_PERSISTENT_ENVELOPE"] = json.dumps(env)
    assert any(b[1] == "L5_PERSISTENT_ENVELOPE.expires_utc"
               for b in HX.package_failures(pkg))
    pkg2 = _pkg(PKG)
    del pkg2[HX.HARD_EXPIRY_ENV]
    assert HX.package_failures(pkg2)[0][2] == "OWNER_HARD_EXPIRY_MISSING"


def test_validate_reports_hard_expiry_inconsistency(PKG):
    pkg = _pkg(PKG)
    pkg["L5_LIVE_AUTH_NOT_AFTER"] = "2030-01-07T23:00:00Z"
    bad = PKG.validate(pkg, t0=T0P, deployment="dep", issued=ISS,
                       loss_usd="0.25")
    assert any(b[0] == "hard_expiry" for b in bad)


def test_enter_armed_refuses_past_or_inside_the_hard_expiry(
        PKG, monkeypatch, tmp_path):
    pkg = _pkg(PKG)

    def arm():
        return P.enter_armed(
            raw_campaign=pkg["L5_CAMPAIGN_APPROVAL_BTC5M"],
            first_window_utc=T0P, not_after_utc=pkg["L5_BTC5M_NOT_AFTER"],
            now=ISS, raw_envelope=pkg["L5_PERSISTENT_ENVELOPE"],
            deployment="dep", path=str(tmp_path / "s.json"))
    monkeypatch.setenv(HX.HARD_EXPIRY_ENV, PKG._z(ISS - PKG.WINDOW))
    assert arm()["reason"] == HX.EXPIRED
    monkeypatch.setenv(HX.HARD_EXPIRY_ENV, PKG._z(T0P + PKG.WINDOW))
    assert arm()["reason"] == "CAMPAIGN_OUTLIVES_HARD_EXPIRY"


# ---------------------------------------------------------------- watchdog
WNOW = dt.datetime(2026, 12, 11, 1, 0, 40, tzinfo=UTC)
WEXP = dt.datetime(2026, 12, 11, 1, 0, 0, tzinfo=UTC)
B5 = "cpc-btc-updown-5m-2026-12-11-0100z"
SPORTS = "aec-nba-xyz"


def _row(oid, slug, created):
    return {"id": oid, "marketSlug": slug, "state": "ORDER_STATE_OPEN",
            "leavesQuantity": "1.00", "cumQuantity": "0",
            "createTime": created}


class _Venue:
    def __init__(self, rows):
        self.rows = {r["id"]: dict(r) for r in rows}
        self.cancelled = []

    def open_orders(self):
        return [dict(r) for r in self.rows.values()]

    def order(self, oid):
        r = self.rows[oid]
        return dict(r, manualOrderIndicator=W.AUTOMATIC)

    def cancel(self, oid, market_slug=None):
        self.cancelled.append((oid, market_slug))
        self.rows[oid].update(state="ORDER_STATE_CANCELED",
                              leavesQuantity="0")


class _Oracle:
    def __init__(self, rows):
        self.rows = rows

    def claimed(self):
        return dict(self.rows)


def _wd(tmp_path, venue, **kw):
    kw.setdefault("cancel_enabled", True)
    return W.Watchdog(venue, HG.HaltAsserter(HG.FileStore(str(tmp_path)),
                                             who="t"),
                      max_order_age_s=300,
                      oracle=_Oracle({"V1": {"market": B5},
                                      "S1": {"market": SPORTS}}),
                      btc5m_hard_expiry=WEXP, **kw)


def _permitted(tmp_path):
    return HG.HaltGate(HG.FileStore(str(tmp_path))).submissions_permitted()


def test_watchdog_cancels_btc5m_resting_past_expiry_by_exact_id(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T00:59:50Z"),
                _row("S1", SPORTS, "2026-12-11T00:59:50Z")])
    out = _wd(tmp_path, v).sweep(now=WNOW)
    assert v.cancelled == [("V1", B5)]                  # sports untouched
    assert out["btc5m_hard_expiry"]["targets"] == 1
    assert out["btc5m_hard_expiry"]["remaining"] == []
    assert out["halted"] is None                         # cancelled cleanly


def test_watchdog_halts_on_a_submission_after_expiry(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T01:00:10Z")])
    out = _wd(tmp_path, v).sweep(now=WNOW)
    assert out["btc5m_hard_expiry"]["submitted_after_expiry"] == ["V1"]
    assert v.cancelled == [("V1", B5)]
    assert out["halted"] is not None
    assert _permitted(tmp_path) is False


def test_watchdog_without_cancel_power_halts(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T00:59:50Z")])
    out = _wd(tmp_path, v, cancel_enabled=False).sweep(now=WNOW)
    assert v.cancelled == [] and out["halted"] is not None
    assert _permitted(tmp_path) is False


def test_watchdog_does_nothing_before_expiry(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T00:59:50Z")])
    out = _wd(tmp_path, v).sweep(now=WEXP - dt.timedelta(seconds=5))
    assert v.cancelled == [] and out["btc5m_hard_expiry"]["passed"] is False
    assert out["halted"] is None


def test_watchdog_env(monkeypatch):
    monkeypatch.delenv(W.BTC5M_HARD_EXPIRY_ENV, raising=False)
    assert W.btc5m_hard_expiry_from_env() is None
    monkeypatch.setenv(W.BTC5M_HARD_EXPIRY_ENV, "2026-12-11T01:00:00Z")
    assert W.btc5m_hard_expiry_from_env() == WEXP
    for bad in ("soon", "2026-12-11T01:00:00"):
        monkeypatch.setenv(W.BTC5M_HARD_EXPIRY_ENV, bad)
        assert W.btc5m_hard_expiry_from_env() == W.HARD_EXPIRY_UNREADABLE
