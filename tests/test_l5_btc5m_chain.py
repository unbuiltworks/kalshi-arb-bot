"""Pre-approved successor handoff (L5_BTC5M_CHAIN_SUCCESSOR, default OFF).

Lane: src/l5_btc5m_chain.py + runner `chain_handoff`. Watchdog:
L5_WATCHDOG_BTC5M_SUCCESSOR. Tool: scripts/l5_btc5m_successor.py --chain.
Offline; nothing here can reach a venue.
"""
from __future__ import annotations

import ast
import datetime as dt
import inspect
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "scripts"))

import l5_btc5m_arming_package as A                     # noqa: E402
import l5_btc5m_successor as S                          # noqa: E402
from src import l5_btc5m_chain as CH                    # noqa: E402
from src import l5_btc5m_execution as X                 # noqa: E402
from src import l5_btc5m_hard_expiry as HX              # noqa: E402
from src import l5_btc5m_runner as R                    # noqa: E402
from src import l5_halt_gate as HG                      # noqa: E402
from src import l5_persistent_mode as P                 # noqa: E402
from src import l5_watchdog as W                        # noqa: E402

UTC = dt.timezone.utc
P_T0 = dt.datetime(2026, 12, 11, 21, 10, tzinfo=UTC)
P_ISS = dt.datetime(2026, 12, 11, 20, 50, tzinfo=UTC)
E1 = dt.datetime(2026, 12, 11, 23, 10, tzinfo=UTC)       # predecessor end
T0 = E1 + dt.timedelta(minutes=5)                         # successor start
ISS = dt.datetime(2026, 12, 11, 21, 15, tzinfo=UTC)      # = E2 - 4h (cap)
CID = "btc5m-integ24-20261211-2315z"
E2 = T0 + 24 * A.WINDOW

DOC_KEYS = (CH.ENVELOPE, CH.APPROVAL, CH.CHILD_APPROVAL, CH.PROBE,
            CH.LOSS_HALT, CH.DOC_SHA, CH.HARD_EXPIRY, "L5_BTC5M_NOT_AFTER",
            "L5_LIVE_AUTH_NOT_AFTER", CH.FLAG_ENV, CH.BUNDLE_ENV,
            P.STATE_PATH_ENV, W.BTC5M_HARD_EXPIRY_ENV, W.BTC5M_SUCCESSOR_ENV)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in DOC_KEYS:
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(scope="module")
def prev():
    pkg = A.build(P_T0, "btc5m-integ24-20261211-2110z", "dep-x", P_ISS,
                  n=24, accumulation=True, accumulation_all=True,
                  loss_usd="2.00", window_loss_usd="0.50",
                  exposure_usd="2.00", daily_loss_usd="5.00",
                  unmatched_usd="0.40", orders_per_window="40",
                  max_submissions="960", max_replace="960", stop_k="3",
                  stop_usd="0.15", hard_expiry=E1)
    return {"L5_BTC5M_CAMPAIGN": "ON", **pkg}


@pytest.fixture(scope="module")
def out(prev):
    return S.make(prev, t0=T0, prev_expiry=E1, issued=ISS, campaign_id=CID,
                  day_realized_usd="-0.50", chain=True)


def armed_env(prev, out):
    """The predecessor's deployed environment with the chain staged."""
    return {**prev, **S.ARMING_DELTA,
            **out["chain"]["predecessor_lane_delta"],
            CH.CHILD_APPROVAL: prev[CH.APPROVAL]}


def bundle_of(out):
    return json.loads(out["chain"]["predecessor_lane_delta"][CH.BUNDLE_ENV])


def with_bundle(prev, out, **changes):
    b = dict(bundle_of(out), **changes)
    e = armed_env(prev, out)
    e[CH.BUNDLE_ENV] = json.dumps(b)
    return e


def handoff(env, now=E1 + dt.timedelta(seconds=5), armed=True, end=E1):
    return CH.plan_handoff(env, now=now, armed_this_boot=armed,
                           predecessor_end=end)


def ceremony(env, monkeypatch, tmp_path, now):
    for k in DOC_KEYS:
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return P.enter_armed(
        raw_campaign=env[CH.CHILD_APPROVAL], first_window_utc=T0,
        not_after_utc=env.get("L5_BTC5M_NOT_AFTER", ""), now=now,
        raw_envelope=env[CH.ENVELOPE], deployment="dep-x",
        path=str(tmp_path / "state.json"))


# ------------------------------------------------------------ the tool
def test_tool_chain_package_gap_is_one_window(out):
    assert out["validation"]["ok"], out["validation"]
    c = out["chain"]
    assert c["gap_s"] == 300
    assert out["earliest_feasible_t0_utc"] == A._z(T0)
    assert set(bundle_of(out)) <= CH.ALLOWED
    assert json.loads(c["watchdog_delta"][W.BTC5M_SUCCESSOR_ENV]) == {
        "start_utc": A._z(T0), "hard_expiry_utc": A._z(E2)}
    # separate loss halt: starts (and is valid) only from T0
    h = json.loads(bundle_of(out)[CH.LOSS_HALT])
    assert h["started_utc"] == h["issued_utc"] == A._z(T0)
    assert h["campaign_id"] == CID


def test_tool_chain_refuses_t0_equal_to_expiry_or_off_boundary(prev):
    for t0 in (E1, E1 + dt.timedelta(minutes=2)):
        with pytest.raises(S.Refusal):
            S.make(prev, t0=t0, prev_expiry=E1, issued=ISS, campaign_id=CID,
                   day_realized_usd="-0.50", chain=True)


def test_tool_chain_refuses_successor_outliving_approval_cap(prev):
    with pytest.raises(S.Refusal, match="approval cap"):
        S.make(prev, t0=T0, prev_expiry=E1, issued=ISS - A.WINDOW,
               campaign_id=CID, day_realized_usd="-0.50", chain=True)


def test_tool_default_unchanged_still_refuses_tight_gap(prev):
    with pytest.raises(S.Refusal):
        S.make(prev, t0=T0, prev_expiry=E1, issued=ISS, campaign_id=CID,
               day_realized_usd="-0.50")


def test_successor_loss_halt_ignores_predecessor_windows(out):
    """Predecessor windows settled before T0 never count; the successor's
    own losses do."""
    doc = json.loads(bundle_of(out)[CH.LOSS_HALT])
    hist = {"cpc-btc-updown-5m-2026-12-11-2305z":
            {"at": E1 + dt.timedelta(seconds=120), "pnl": X.D("-1.90")}}
    v = X.campaign_loss_verdict(doc, hist, T0 + dt.timedelta(seconds=1))
    assert v["ok"] and X.D(v["room_usd"]) == X.D("2.00")
    hist["cpc-btc-updown-5m-2026-12-11-2315z"] = {
        "at": T0 + dt.timedelta(seconds=400), "pnl": X.D("-0.30")}
    v = X.campaign_loss_verdict(doc, hist, T0 + dt.timedelta(seconds=500))
    assert v["ok"] and X.D(v["room_usd"]) == X.D("1.70")


# ------------------------------------------------- back-to-back start
def test_back_to_back_handoff_then_ceremony_arms_successor(
        prev, out, monkeypatch, tmp_path):
    v = handoff(armed_env(prev, out))
    assert v["go"], v
    env = v["env"]
    assert CH.FLAG_ENV not in env and CH.BUNDLE_ENV not in env  # one link
    assert env[CH.CHILD_APPROVAL] == env[CH.APPROVAL] \
        == bundle_of(out)[CH.APPROVAL]
    # the successor's hard expiry, not the predecessor's
    monkeypatch.setenv(HX.HARD_EXPIRY_ENV, env[HX.HARD_EXPIRY_ENV])
    r = ceremony(env, monkeypatch, tmp_path, E1 + dt.timedelta(seconds=20))
    assert r["ok"] is True, r
    assert P.read_state(str(tmp_path / "state.json"))["state"] == P.ARMED


def test_predecessor_documents_never_arm_the_successor_window(
        prev, out, monkeypatch, tmp_path):
    r = ceremony(armed_env(prev, out), monkeypatch, tmp_path,
                 E1 + dt.timedelta(seconds=20))
    assert r["ok"] is False


# ------------------------------------------- predecessor window not cut
def test_no_handoff_before_predecessor_expiry(prev, out):
    for now in (E1 - dt.timedelta(seconds=1), E1 - dt.timedelta(minutes=3)):
        assert handoff(armed_env(prev, out), now=now)["reason"] == \
            "PREDECESSOR_NOT_EXPIRED"
    assert handoff(armed_env(prev, out), end=None)["go"] is False


def test_handoff_called_only_from_the_campaign_ended_path():
    src = inspect.getsource(R.main)
    calls = [n for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.Call) and getattr(n.func, "id", "")
             == "chain_handoff"]
    assert len(calls) == 1
    i = src.index("chain_handoff(")
    before = src[:i]
    # after the expiry test, the MONITOR write and CAMPAIGN_ENDED
    assert before.rindex("if now_ >= _end:") < before.rindex(
        'why="CAMPAIGN_EXPIRED:%s"') < before.rindex("L5_BTC5M_CAMPAIGN_ENDED")


# ------------------------------------- successor refused when invalid
def _doc_with(out, key, **f):
    d = json.loads(bundle_of(out)[key])
    d.update(f)
    return json.dumps(d)


@pytest.mark.parametrize("mut,reason", [
    (lambda p, o: {CH.APPROVAL: _doc_with(o, CH.APPROVAL, approved=False)},
     "SUCCESSOR_NOT_APPROVED"),
    (lambda p, o: {CH.APPROVAL: _doc_with(
        o, CH.APPROVAL, nonce=json.loads(p[CH.APPROVAL])["nonce"])},
     "SUCCESSOR_NONCE_NOT_FRESH"),
    (lambda p, o: {CH.ENVELOPE: _doc_with(
        o, CH.ENVELOPE, nonce=json.loads(p[CH.ENVELOPE])["nonce"])},
     "SUCCESSOR_NONCE_NOT_FRESH"),
    (lambda p, o: {CH.APPROVAL: _doc_with(o, CH.APPROVAL, nonce="short")},
     "SUCCESSOR_NONCE_NOT_FRESH"),
    (lambda p, o: {CH.LOSS_HALT: p[CH.LOSS_HALT]},
     "SUCCESSOR_CAMPAIGN_ID_NOT_FRESH"),
    (lambda p, o: {"L5_BTC5M_LIVE": "ARMED_BY_OWNER"},
     "SUCCESSOR_BUNDLE_KEY_NOT_ALLOWED"),
    (lambda p, o: {"L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "9"},
     "SUCCESSOR_BUNDLE_KEY_NOT_ALLOWED"),
    (lambda p, o: {CH.BUNDLE_ENV: "{}"}, "SUCCESSOR_BUNDLE_KEY_NOT_ALLOWED"),
    (lambda p, o: {CH.HARD_EXPIRY: A._z(E1)},
     "SUCCESSOR_HARD_EXPIRY_NOT_AHEAD"),
    (lambda p, o: {CH.HARD_EXPIRY: "soon"},
     "SUCCESSOR_HARD_EXPIRY_UNREADABLE"),
])
def test_successor_refused_when_approval_or_nonce_invalid(prev, out, mut,
                                                          reason):
    v = handoff(with_bundle(prev, out, **mut(prev, out)))
    assert v["go"] is False and v["reason"] == reason


def test_missing_or_unreadable_bundle_refused(prev, out):
    e = armed_env(prev, out)
    e[CH.BUNDLE_ENV] = "not json"
    assert handoff(e)["reason"] == "SUCCESSOR_BUNDLE_UNREADABLE"
    b = bundle_of(out)
    b.pop(CH.LOSS_HALT)
    e[CH.BUNDLE_ENV] = json.dumps(b)
    assert handoff(e)["reason"] == "SUCCESSOR_BUNDLE_MISSING"


def test_lane_ceremony_still_refuses_a_tampered_successor(
        prev, out, monkeypatch, tmp_path):
    """Even a bundle the handoff accepted goes through enter_armed: an
    envelope that does not match the deployment is refused there."""
    v = handoff(armed_env(prev, out))
    env = dict(v["env"])
    r = P.enter_armed(raw_campaign=env[CH.CHILD_APPROVAL], first_window_utc=T0,
                      not_after_utc="", now=E1 + dt.timedelta(seconds=20),
                      raw_envelope=env[CH.ENVELOPE], deployment="other-dep",
                      path=str(tmp_path / "s.json"))
    assert r["ok"] is False


def test_flag_off_is_inert(prev, out):
    e = armed_env(prev, out)
    e.pop(CH.FLAG_ENV)
    assert handoff(e)["reason"] == "CHAIN_DISABLED"
    e[CH.FLAG_ENV] = "1"
    assert handoff(e)["reason"] == "CHAIN_DISABLED"


# ---------------------- crash between campaigns: no arm without ceremony
class _Ex:
    transport = None


def test_restart_after_crash_never_hands_over(prev, out):
    assert handoff(armed_env(prev, out), armed=False)["reason"] == \
        "PREDECESSOR_NOT_ARMED_THIS_BOOT"


def test_chain_handoff_execs_only_with_monitor_and_armed_this_boot(
        prev, out, monkeypatch, tmp_path):
    monkeypatch.setenv(P.STATE_PATH_ENV, str(tmp_path / "st.json"))
    env = armed_env(prev, out)
    calls, logs = [], []

    def go(armed):
        return R.chain_handoff(
            armed=armed, predecessor_end=E1, ex=_Ex(),
            emit=lambda k, d: logs.append((k, d)),
            now=E1 + dt.timedelta(seconds=5), env=env,
            execve=lambda *a: calls.append(a))
    # crash-restart: this boot's ceremony refused (already started)
    P.write_state(P.MONITOR, why="t", now=E1)
    assert go({"ok": False, "reason": "CAMPAIGN_ALREADY_STARTED"})[
        "go"] is False
    # a latch is never handed over
    P.write_state(P.HALTED, why="t", now=E1)
    assert go({"ok": True})["reason"].startswith("STATE_NOT_MONITOR")
    assert calls == []
    # clean completion: exec into the runner with the successor env
    p2 = str(tmp_path / "st2.json")
    monkeypatch.setenv(P.STATE_PATH_ENV, p2)
    env[P.STATE_PATH_ENV] = p2
    P.write_state(P.MONITOR, why="CAMPAIGN_EXPIRED", now=E1)
    go({"ok": True})
    assert len(calls) == 1
    exe, argv, new_env = calls[0]
    assert argv[-2:] == ["-m", "src.l5_btc5m_runner"]
    assert CH.BUNDLE_ENV not in new_env and CH.FLAG_ENV not in new_env
    # exec does not write ARMED: the new image must earn it
    assert P.read_state()["state"] == P.MONITOR
    assert [k for k, _ in logs].count("L5_BTC5M_CHAIN_HANDOFF") == 3


def test_successor_boot_runs_every_prearm_gate_before_arming():
    """The exec target is the unchanged boot: pre-arm watchdog, then the
    lifetime-headroom gate, then enter_armed -- re-evaluated at the
    successor's start, never carried over."""
    src = inspect.getsource(R.main)
    a = src.index("_pre = prearm_watchdog_gate(")
    b = src.index("_hd = prearm_headroom_gate(")
    c = src.index("_armed = PMODE.enter_armed(")
    assert a < b < c


# ------------------------------------------------------------ watchdog
B5_P = "cpc-btc-updown-5m-2026-12-11-2305z"
B5_S = "cpc-btc-updown-5m-2026-12-11-2315z"


def _row(oid, slug, created):
    return {"id": oid, "marketSlug": slug, "state": "ORDER_STATE_OPEN",
            "leavesQuantity": "1.00", "cumQuantity": "0",
            "createTime": A._z(created) if isinstance(created, dt.datetime)
            else created}


class _Venue:
    def __init__(self, rows):
        self.rows = {r["id"]: dict(r) for r in rows}
        self.cancelled = []

    def open_orders(self):
        return [dict(r) for r in self.rows.values()]

    def order(self, oid):
        return dict(self.rows[oid], manualOrderIndicator=W.AUTOMATIC)

    def cancel(self, oid, market_slug=None):
        self.cancelled.append(oid)
        self.rows[oid].update(state="ORDER_STATE_CANCELED",
                              leavesQuantity="0")


class _Oracle:
    def __init__(self, ids):
        self.ids = ids

    def claimed(self):
        return {i: {"market": m} for i, m in self.ids.items()}


def _wd(tmp_path, venue, ids):
    return W.Watchdog(venue, HG.HaltAsserter(HG.FileStore(str(tmp_path)),
                                             who="t"),
                      max_order_age_s=3600, cancel_enabled=True,
                      oracle=_Oracle(ids), btc5m_hard_expiry=E1,
                      btc5m_successor=(T0, E2))


def _halted(tmp_path):
    return not HG.HaltGate(HG.FileStore(str(tmp_path))) \
        .submissions_permitted()


def test_watchdog_successor_order_allowed_while_successor_active(tmp_path):
    v = _Venue([_row("S1", B5_S, T0 + dt.timedelta(seconds=30))])
    out = _wd(tmp_path, v, {"S1": B5_S}).sweep(
        now=T0 + dt.timedelta(seconds=90))
    assert out["btc5m_hard_expiry"]["phase"] == "SUCCESSOR_ACTIVE"
    assert v.cancelled == [] and out.get("halted") is None


def test_watchdog_enforces_predecessor_expiry_between_campaigns(tmp_path):
    v = _Venue([_row("G1", B5_S, E1 + dt.timedelta(seconds=60))])
    out = _wd(tmp_path, v, {"G1": B5_S}).sweep(
        now=E1 + dt.timedelta(seconds=90))
    assert out["btc5m_hard_expiry"]["phase"] == "BETWEEN_CAMPAIGNS"
    assert v.cancelled == ["G1"] and out["halted"] is not None
    assert _halted(tmp_path)


def test_watchdog_predecessor_carryover_breach_during_successor(tmp_path):
    v = _Venue([_row("P1", B5_P, E1 - dt.timedelta(seconds=60)),
                _row("S1", B5_S, T0 + dt.timedelta(seconds=30))])
    out = _wd(tmp_path, v, {"P1": B5_P, "S1": B5_S}).sweep(
        now=T0 + dt.timedelta(seconds=60))
    assert v.cancelled == ["P1"]                    # successor's untouched
    # same rule as the existing E1 enforcement: cancelled cleanly -> no halt
    assert out["btc5m_hard_expiry"]["targets"] == 1
    assert out["btc5m_hard_expiry"]["remaining"] == []


def test_watchdog_enforces_successor_expiry(tmp_path):
    v = _Venue([_row("S1", B5_S, E2 - dt.timedelta(seconds=60))])
    out = _wd(tmp_path, v, {"S1": B5_S}).sweep(
        now=E2 + dt.timedelta(seconds=5))
    info = out["btc5m_hard_expiry"]
    assert info["phase"] == "SUCCESSOR_EXPIRED"
    assert info["expiry_utc"] == E2.isoformat()
    assert v.cancelled == ["S1"]
    v2 = _Venue([_row("S2", B5_S, E2 + dt.timedelta(seconds=2))])
    out = _wd(tmp_path / "b", v2, {"S2": B5_S}).sweep(
        now=E2 + dt.timedelta(seconds=5))
    assert out["halted"] is not None                # submitted after E2


def test_watchdog_before_predecessor_expiry_unchanged(tmp_path):
    v = _Venue([_row("P1", B5_P, E1 - dt.timedelta(seconds=60))])
    out = _wd(tmp_path, v, {"P1": B5_P}).sweep(
        now=E1 - dt.timedelta(seconds=10))
    assert out["btc5m_hard_expiry"]["passed"] is False
    assert v.cancelled == [] and out.get("halted") is None


def test_watchdog_successor_env_fail_closed(monkeypatch):
    monkeypatch.setenv(W.BTC5M_HARD_EXPIRY_ENV, A._z(E1))
    assert W.btc5m_successor_from_env() is None
    good = json.dumps({"start_utc": A._z(T0), "hard_expiry_utc": A._z(E2)})
    monkeypatch.setenv(W.BTC5M_SUCCESSOR_ENV, good)
    assert W.btc5m_successor_from_env() == (T0, E2)
    for bad in ("x", json.dumps({"start_utc": A._z(E1 - A.WINDOW),
                                 "hard_expiry_utc": A._z(E2)}),
                json.dumps({"start_utc": A._z(T0),
                            "hard_expiry_utc": A._z(T0)}),
                json.dumps({"start_utc": "2026-12-11T23:15:00",
                            "hard_expiry_utc": A._z(E2)})):
        monkeypatch.setenv(W.BTC5M_SUCCESSOR_ENV, bad)
        assert W.btc5m_successor_from_env() is None
    # no predecessor expiry: no successor window either
    monkeypatch.setenv(W.BTC5M_SUCCESSOR_ENV, good)
    monkeypatch.delenv(W.BTC5M_HARD_EXPIRY_ENV)
    assert W.btc5m_successor_from_env() is None
    monkeypatch.setenv(W.BTC5M_HARD_EXPIRY_ENV, "soon")
    assert W.btc5m_successor_from_env() is None
