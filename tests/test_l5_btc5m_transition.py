"""Durable BTC5m campaign transition (src/l5_btc5m_transition.py).

The lane adopts a staged, owner-approved next campaign at X's boundary by
re-executing itself, ONLY when X ended cleanly in this process and the
package validates like a fresh boot; otherwise it records why and changes
nothing. Default OFF. The watchdog follows a staged expiry schedule.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import pathlib

import pytest

from src import l5_btc5m_transition as TR
from src import l5_persistent_mode as PMODE
from src import l5_watchdog as WD

UTC = dt.timezone.utc
ROOT = pathlib.Path(__file__).resolve().parents[1]
SHA = "a" * 40
DEP = "dep-test-1"
X_T0 = dt.datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
X_END = X_T0 + dt.timedelta(minutes=10)            # 2 windows
Y_T0 = X_END + dt.timedelta(minutes=5)
ISSUED = X_T0 - dt.timedelta(minutes=30)


def _pkgmod():
    spec = importlib.util.spec_from_file_location(
        "arming_pkg", ROOT / "scripts" / "l5_btc5m_arming_package.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PKG = _pkgmod()


def build(t0, cid, n=2, **kw):
    p = PKG.build(t0, cid, DEP, ISSUED, n=n, loss_usd="0.50",
                  hard_expiry=t0 + dt.timedelta(minutes=5 * n), **kw)
    p["L5_CAMPAIGN_APPROVAL"] = p["L5_CAMPAIGN_APPROVAL_BTC5M"]
    return p


def nonce(p):
    return json.loads(p["L5_CAMPAIGN_APPROVAL"])["nonce"]


class Transport:
    def __init__(self, stuck=False):
        self.armed = True
        self.stuck = stuck
        self.disarms = []

    def disarm(self, why):
        self.disarms.append(why)
        if not self.stuck:
            self.armed = False


class Ex:
    def __init__(self, live=None, halted=None, transport=None):
        self._live = {} if live is None else live
        self.halted_reason = halted
        self.transport = transport if transport is not None else Transport()

    def live_orders(self):
        return self._live


@pytest.fixture
def world(tmp_path):
    x = build(X_T0, "btc5m-x")
    y = build(Y_T0, "btc5m-y", n=3)
    env = dict(x)
    env.update({"L5_DEPLOYMENT_ID": DEP, "RAILWAY_GIT_COMMIT_SHA": SHA,
                "L5_BTC5M_TRANSITION": "ON", "PMUS_Q1_ARM": "keep-me",
                "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "0.10"})
    entry = TR.stage_entry(
        {k: v for k, v in y.items() if k != "L5_CAMPAIGN_APPROVAL"},
        release_sha=SHA, deployment=DEP, after_campaign_nonce=nonce(x),
        nonce="stage-y-0001", issued_utc="2026-12-11T09:00:00Z",
        expires_utc="2026-12-11T12:00:00Z")
    env[TR.QUEUE_ENV] = json.dumps([entry])
    state = str(tmp_path / "state.json")
    PMODE.write_state(PMODE.ARMED, why="t", now=X_T0, path=state,
                      latch_digest=PMODE.arm_digest(
                          x["L5_PERSISTENT_ENVELOPE"],
                          x["L5_CAMPAIGN_APPROVAL"]))
    return {"x": x, "y": y, "env": env, "entry": entry, "state": state}


def run(w, *, ex=None, now=X_END, trigger=TR.TRIGGER_ENVELOPE_EXPIRED,
        halt=None, execv=None, **kw):
    calls = []
    out = TR.attempt(now=now, trigger=trigger, ex=ex or Ex(),
                     halt_fn=halt or (lambda: {"ok": True}),
                     env=w["env"], state_path=w["state"],
                     execv=execv or (lambda: calls.append(1)), **kw)
    return out, calls


def log(w):
    return TR.read_log(w["state"] + TR.LOG_SUFFIX)["records"]


def test_off_by_default_does_nothing(world):
    world["env"].pop("L5_BTC5M_TRANSITION")
    before = dict(world["env"])
    out, calls = run(world)
    assert out is None and not calls and world["env"] == before
    assert log(world) == []
    assert PMODE.read_state(world["state"])["state"] == PMODE.ARMED


def test_accepted_replaces_managed_keys_and_reexecs(world):
    out, calls = run(world)
    assert out["decision"] == "ACCEPTED", out
    assert calls == [1]
    e = world["env"]
    for k, v in world["y"].items():
        assert e[k] == v
    # X-only managed key removed; unmanaged keys untouched
    assert "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD" not in e
    assert e["PMUS_Q1_ARM"] == "keep-me"
    assert e["L5_DEPLOYMENT_ID"] == DEP
    assert e[TR.ADOPTED_ENV] == out["package_sha256"]
    assert PMODE.read_state(world["state"])["state"] == PMODE.MONITOR
    recs = log(world)
    assert [r["decision"] for r in recs] == ["ACCEPTED"]
    assert recs[0]["first_window_utc"] == Y_T0.isoformat()


def test_package_is_single_use(world):
    saved = dict(world["env"])
    run(world)
    world["env"].clear()
    world["env"].update(saved)
    PMODE.write_state(PMODE.ARMED, why="t", now=X_T0, path=world["state"],
                      latch_digest=PMODE.arm_digest(
                          saved["L5_PERSISTENT_ENVELOPE"],
                          saved["L5_CAMPAIGN_APPROVAL"]))
    out, calls = run(world)
    assert out["reason"] == "PACKAGE_ALREADY_ADOPTED" and not calls


def _refused(world, reason, **kw):
    before = dict(world["env"])
    st0 = PMODE.read_state(world["state"])["state"]
    out, calls = run(world, **kw)
    assert out["decision"] == "REFUSED", out
    assert out["reason"] == reason, out
    assert not calls
    assert world["env"] == before
    assert PMODE.read_state(world["state"])["state"] == st0
    assert log(world)[-1]["reason"] == reason
    return out


def test_wrong_release_sha_refused(world):
    world["env"]["RAILWAY_GIT_COMMIT_SHA"] = "b" * 40
    _refused(world, "RELEASE_SHA_MISMATCH")


def test_unknown_running_sha_refused(world):
    world["env"].pop("RAILWAY_GIT_COMMIT_SHA")
    _refused(world, "RUNNING_SHA_UNKNOWN")


def test_open_orders_refused(world):
    _refused(world, "OPEN_ORDERS_PRESENT", ex=Ex(live={"c1": {}}))


def test_unreadable_orders_refused(world):
    _refused(world, "OPEN_ORDERS_UNREADABLE", ex=Ex(live="x"))


def test_ledger_halt_refused(world):
    _refused(world, "LEDGER_HALTED", ex=Ex(halted="LOSS"))


def test_transport_still_armed_refused(world):
    _refused(world, "TRANSPORT_STILL_ARMED",
             ex=Ex(transport=Transport(stuck=True)))


def test_watchdog_halt_refused(world):
    _refused(world, "WATCHDOG_HALT:HALTED",
             halt=lambda: {"ok": False, "reason": "HALTED"})


@pytest.mark.parametrize("latch", [PMODE.HALTED, PMODE.STOPPED])
def test_latch_refused(world, latch):
    PMODE.write_state(latch, why="t", now=X_T0, path=world["state"])
    _refused(world, "STATE_%s" % latch)


def test_redeploy_into_expired_campaign_refused(world):
    """A fresh boot into an expired X finds MONITOR, never ARMED for X."""
    PMODE.write_state(PMODE.MONITOR, why="t", now=X_T0, path=world["state"])
    _refused(world, "CAMPAIGN_NOT_ENDED_ARMED")


def test_armed_for_other_campaign_refused(world):
    PMODE.write_state(PMODE.ARMED, why="t", now=X_T0, path=world["state"],
                      latch_digest="other")
    _refused(world, "CAMPAIGN_NOT_ENDED_ARMED")


def test_campaign_ended_trigger_needs_monitor(world):
    _refused(world, "STATE_NOT_MONITOR_AFTER_END",
             trigger=TR.TRIGGER_CAMPAIGN_ENDED)


def test_campaign_ended_trigger_accepts_after_monitor(world):
    PMODE.write_state(PMODE.MONITOR, why="CAMPAIGN_EXPIRED", now=X_END,
                      path=world["state"])
    out, calls = run(world, trigger=TR.TRIGGER_CAMPAIGN_ENDED)
    assert out["decision"] == "ACCEPTED" and calls == [1]


def test_unclean_lifecycle_refused(world):
    _refused(world, "LIFECYCLE_EXPIRY_NOT_CLEAN", lifecycle_clean=False)


def test_too_late_for_first_window_refused(world):
    _refused(world, "TOO_LATE_FOR_FIRST_WINDOW",
             now=Y_T0 - dt.timedelta(seconds=30))


def test_no_staged_package_refused(world):
    world["env"].pop(TR.QUEUE_ENV)
    _refused(world, "NO_NEXT_CAMPAIGN_STAGED")


def _requeue(world, entry):
    world["env"][TR.QUEUE_ENV] = json.dumps([entry])


def test_tampered_package_refused(world):
    e = json.loads(json.dumps(world["entry"]))
    e["package"]["L5_LIVE_AUTH_MAX_WINDOWS"] = "99"
    _requeue(world, e)
    _refused(world, "PACKAGE_DIGEST_MISMATCH")


def test_unmanaged_key_refused(world):
    e = json.loads(json.dumps(world["entry"]))
    e["package"]["PMUS_Q1_ARM"] = "x"
    e["approval"]["package_sha256"] = TR.package_sha256(e["package"])
    _requeue(world, e)
    _refused(world, "PACKAGE_KEY_NOT_MANAGED")


def test_wrong_predecessor_refused(world):
    e = json.loads(json.dumps(world["entry"]))
    e["approval"]["after_campaign_nonce"] = "someone-else-0001"
    _requeue(world, e)
    _refused(world, "NO_ENTRY_FOR_THIS_PREDECESSOR")


def test_expired_staging_approval_refused(world):
    e = json.loads(json.dumps(world["entry"]))
    e["approval"]["expires_utc"] = "2026-12-11T10:05:00Z"
    _requeue(world, e)
    _refused(world, "APPROVAL_NOT_IN_FORCE")


def test_missing_acknowledgement_refused(world):
    e = json.loads(json.dumps(world["entry"]))
    e["approval"]["acknowledgement"] = "ok"
    _requeue(world, e)
    _refused(world, "APPROVAL_ACKNOWLEDGEMENT_MISMATCH")


def test_inconsistent_hard_expiry_refused(world):
    e = json.loads(json.dumps(world["entry"]))
    e["package"]["L5_BTC5M_HARD_EXPIRY_UTC"] = "2026-12-11T13:00:00Z"
    e["approval"]["package_sha256"] = TR.package_sha256(e["package"])
    _requeue(world, e)
    _refused(world, "PACKAGE_HARD_EXPIRY_INCONSISTENT")


def test_envelope_for_other_deployment_refused(world):
    y = build(Y_T0, "btc5m-y2", n=3)
    env_doc = json.loads(y["L5_PERSISTENT_ENVELOPE"])
    env_doc["deployment"] = "other"
    y["L5_PERSISTENT_ENVELOPE"] = json.dumps(env_doc)
    e = TR.stage_entry(y, release_sha=SHA, deployment=DEP,
                       after_campaign_nonce=nonce(world["x"]),
                       nonce="stage-y-0002",
                       issued_utc="2026-12-11T09:00:00Z",
                       expires_utc="2026-12-11T12:00:00Z")
    _requeue(world, e)
    _refused(world, "PACKAGE_ENVELOPE:ENVELOPE_IS_FOR_ANOTHER_DEPLOYMENT")


def test_ambiguous_entries_refused(world):
    world["env"][TR.QUEUE_ENV] = json.dumps([world["entry"]] * 2)
    _refused(world, "AMBIGUOUS_ENTRIES_FOR_PREDECESSOR")


def test_unwritable_log_refused(world):
    os.makedirs(world["state"] + TR.LOG_SUFFIX)
    out, calls = run(world)
    assert out["decision"] == "REFUSED" and not calls
    assert out["reason"].startswith("TRANSITION_LOG")
    assert PMODE.read_state(world["state"])["state"] == PMODE.ARMED


def test_exec_failure_tells_caller_to_exit(world):
    def boom():
        raise OSError("no exec")
    out, _ = run(world, execv=boom)
    assert out["decision"] == "EXEC_FAILED" and out["exit"] is True
    from src import l5_btc5m_runner as R
    assert R.transition_exits(out)


def test_queue_chains_by_predecessor(world):
    """A queue of entries: only the one naming X's nonce is considered."""
    other = json.loads(json.dumps(world["entry"]))
    other["approval"]["after_campaign_nonce"] = "later-campaign-nonce"
    world["env"][TR.QUEUE_ENV] = json.dumps([other, world["entry"]])
    out, calls = run(world)
    assert out["decision"] == "ACCEPTED" and calls == [1]


def test_runner_attempts_at_most_once(world, monkeypatch):
    from src import l5_btc5m_runner as R
    seen = []
    monkeypatch.setattr(R.TRANS, "attempt",
                        lambda **kw: seen.append(kw) or {"decision": "REFUSED"})
    monkeypatch.setenv("L5_BTC5M_TRANSITION", "ON")
    tried = [False]
    assert R.campaign_transition(Ex(), X_END, "x", tried=tried)
    assert R.campaign_transition(Ex(), X_END, "x", tried=tried) is None
    assert len(seen) == 1
    monkeypatch.delenv("L5_BTC5M_TRANSITION")
    assert R.campaign_transition(Ex(), X_END, "x", tried=[False]) is None
    assert not R.transition_exits({"decision": "REFUSED"})


def test_lane_image_ships_module():
    df = (ROOT / "deploy" / "l5_btc5m_live" / "Dockerfile").read_text()
    assert "COPY src/l5_btc5m_transition.py" in df


# ------------------------------------------------------------ watchdog

E0 = dt.datetime(2026, 12, 11, 10, 10, tzinfo=UTC)
S1 = dt.datetime(2026, 12, 11, 10, 15, tzinfo=UTC)
E1 = dt.datetime(2026, 12, 11, 10, 30, tzinfo=UTC)


def sched(*pairs):
    return json.dumps([{"start_utc": s.isoformat(),
                        "hard_expiry_utc": e.isoformat()} for s, e in pairs])


def test_watchdog_schedule_unset_is_unchanged():
    assert WD.btc5m_next_schedule_from_env(E0, raw="") is None
    assert WD.effective_btc5m_hard_expiry(E0, None, S1) == E0


def test_watchdog_switches_at_next_start_only():
    s = WD.btc5m_next_schedule_from_env(E0, raw=sched((S1, E1)))
    # before X's end and in the gap, X's expiry binds
    assert WD.effective_btc5m_hard_expiry(E0, s, E0 - dt.timedelta(
        minutes=1)) == E0
    assert WD.effective_btc5m_hard_expiry(
        E0, s, S1 - dt.timedelta(seconds=1)) == E0
    assert WD.effective_btc5m_hard_expiry(E0, s, S1) == E1


@pytest.mark.parametrize("raw", [
    "not json", "[]", sched((E1, S1)),
    sched((E0 - dt.timedelta(minutes=1), E1)),   # starts before X's end
    sched((S1, E1), (S1, E1)),                    # overlapping
    json.dumps([{"start_utc": "2026-12-11T10:15:00", "hard_expiry_utc":
                 "2026-12-11T10:30:00Z"}]),       # naive
])
def test_watchdog_bad_schedule_reads_as_passed(raw):
    s = WD.btc5m_next_schedule_from_env(E0, raw=raw)
    assert WD.effective_btc5m_hard_expiry(E0, s, S1) \
        == WD.HARD_EXPIRY_UNREADABLE


class _Asserter:
    def __init__(self):
        self.calls = []

    def assert_halt(self, **kw):
        self.calls.append(kw)
        return True


def test_watchdog_sweep_uses_schedule_expiry():
    w = WD.Watchdog(None, _Asserter(), btc5m_hard_expiry=E0,
                    btc5m_next_schedule=[(S1, E1)])
    out = {}
    assert w._hard_expiry([], S1 + dt.timedelta(minutes=1), out) is False
    assert out["btc5m_hard_expiry"]["expiry_utc"] == E1.isoformat()
    assert out["btc5m_hard_expiry"]["passed"] is False
    out = {}
    w._hard_expiry([], S1 - dt.timedelta(minutes=1), out)
    assert out["btc5m_hard_expiry"]["passed"] is True
