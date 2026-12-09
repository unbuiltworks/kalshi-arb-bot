"""Resident arming: signed, single-use, lock-subordinate, default OFF."""
import datetime as dt
import json

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization

from src import l5_btc5m_resident_arming as RA
from src import l5_btc5m_runner as R
from src import l5_mandate_signature as MS
from src import l5_persistent_mode as PMODE

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
DEP = "dep-test"


def _key():
    sk = ed25519.Ed25519PrivateKey.generate()
    pub = sk.public_key().public_bytes(serialization.Encoding.Raw,
                                       serialization.PublicFormat.Raw).hex()
    return sk, {"k1": pub}


def _payload(**over):
    p = {"schema": RA.SCHEMA, "nonce": "n" * 20, "deployment": DEP,
         "issued_utc": NOW.isoformat(),
         "first_window_utc": (NOW + dt.timedelta(minutes=5)).isoformat(),
         "not_after_utc": (NOW + dt.timedelta(hours=1)).isoformat(),
         "envelope": {"e": 1}, "campaign_approval": {"approved": True},
         "campaign_loss_halt": {"max_loss_usd": "1"}}
    p.update(over)
    return p


def _doc(sk, p, kid="k1"):
    return json.dumps({"key_id": kid, "payload": p,
                       "sig": sk.sign(MS.canonical_bytes(p)).hex()})


@pytest.fixture
def setup(tmp_path, monkeypatch):
    sk, keys = _key()
    state = tmp_path / "state.json"
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, str(state))
    env = {RA.FLAG_ENV: "ON", RA.FILE_ENV: str(tmp_path / "camp.json"),
           PMODE.DEPLOYMENT_ENV: DEP, "L5_SHADOW_ONLY": "0"}
    calls = []

    def fake_arm(**kw):
        calls.append(kw)
        return {"ok": True, "digest": "D"}
    ra = RA.ResidentArming(env=env, keys=keys, state_path=str(state),
                           enter_armed=fake_arm)
    return sk, keys, env, ra, calls, tmp_path


def _write(env, text):
    with open(env[RA.FILE_ENV], "w") as fh:
        fh.write(text)


OK = lambda: {"ok": True}                                     # noqa: E731


def test_default_off(setup):
    sk, _, env, ra, calls, _ = setup
    env.pop(RA.FLAG_ENV)
    _write(env, _doc(sk, _payload()))
    assert ra.poll(now=NOW, halt=OK) is None and not calls


def test_shipped_registry_is_empty():
    assert RA.RESIDENT_PUBKEYS == {}
    assert RA.verify("{}", now=NOW, deployment=DEP)["reason"] == \
        "NO_TRUSTED_KEY"


def test_accepts_signed_and_sets_only_whitelisted_env(setup):
    sk, _, env, ra, calls, _ = setup
    _write(env, _doc(sk, _payload()))
    rep = ra.poll(now=NOW, halt=OK)
    assert rep["armed"] is True and len(calls) == 1
    assert json.loads(env["L5_PERSISTENT_ENVELOPE"]) == {"e": 1}
    assert env["L5_BTC5M_NOT_AFTER"].startswith("2026-12-08T13:00")
    assert env["L5_SHADOW_ONLY"] == "0" and "L5_SUBMIT_PAUSE" not in env


def test_bad_signature_and_unknown_key_refused(setup):
    sk, _, env, ra, calls, _ = setup
    other, _ = _key()
    _write(env, _doc(other, _payload()))
    assert ra.poll(now=NOW, halt=OK)["reason"] == "VERIFY:BAD_SIGNATURE"
    _write(env, _doc(sk, _payload(), kid="zz"))
    assert ra.poll(now=NOW, halt=OK)["reason"] == "VERIFY:UNKNOWN_KEY_ID"
    assert not calls


def test_tampered_payload_refused(setup):
    sk, _, env, ra, calls, _ = setup
    d = json.loads(_doc(sk, _payload()))
    d["payload"]["campaign_loss_halt"] = {"max_loss_usd": "999"}
    _write(env, json.dumps(d))
    assert ra.poll(now=NOW, halt=OK)["reason"] == "VERIFY:BAD_SIGNATURE"


def test_extra_field_cannot_set_a_lock_or_limit(setup):
    sk, _, env, ra, calls, _ = setup
    _write(env, _doc(sk, _payload(L5_SUBMIT_PAUSE="0")))
    assert ra.poll(now=NOW, halt=OK)["reason"] == "VERIFY:PAYLOAD_FIELDS"


@pytest.mark.parametrize("lock", [("L5_SUBMIT_PAUSE", "1"),
                                  ("L5_SHADOW_ONLY", "1")])
def test_locks_override_and_do_not_spend(setup, lock):
    sk, _, env, ra, calls, tmp = setup
    env[lock[0]] = lock[1]
    _write(env, _doc(sk, _payload()))
    assert ra.poll(now=NOW, halt=OK)["reason"].startswith("LOCK_")
    assert not calls and not (tmp / RA.SPENT_NAME).exists()
    env.pop(lock[0])
    env["L5_SHADOW_ONLY"] = "0"
    assert ra.poll(now=NOW, halt=OK)["armed"] is True


def test_watchdog_halt_refuses(setup):
    sk, _, env, ra, calls, tmp = setup
    _write(env, _doc(sk, _payload()))
    r = ra.poll(now=NOW, halt=lambda: {"ok": False, "reason": "HALT:x"})
    assert r["reason"] == "WATCHDOG:HALT:x" and not calls
    assert not (tmp / RA.SPENT_NAME).exists()


def test_nonce_single_use_even_across_processes(setup):
    sk, keys, env, ra, calls, tmp = setup
    _write(env, _doc(sk, _payload()))
    assert ra.poll(now=NOW, halt=OK)["armed"] is True
    assert ra.poll(now=NOW, halt=OK) is None          # same bytes: quiet
    ra2 = RA.ResidentArming(env=env, keys=keys, state_path=ra.state_path,
                            enter_armed=lambda **k: {"ok": True})
    assert ra2.poll(now=NOW, halt=OK)["reason"] == "REPLAY"
    # same campaign under a new nonce is also a replay (digest)
    _write(env, _doc(sk, _payload(nonce="m" * 20)))
    assert ra2.poll(now=NOW, halt=OK)["reason"] == "REPLAY"


def test_failed_arm_spends_nonce_and_restores_env(setup):
    sk, keys, env, _, _, tmp = setup
    ra = RA.ResidentArming(env=env, keys=keys,
                           state_path=str(tmp / "state.json"),
                           enter_armed=lambda **k: {"ok": False,
                                                    "reason": "X"})
    _write(env, _doc(sk, _payload()))
    assert ra.poll(now=NOW, halt=OK)["reason"] == "ARM:X"
    assert "L5_PERSISTENT_ENVELOPE" not in env
    assert (tmp / RA.SPENT_NAME).exists()


def test_latched_state_refuses(setup):
    sk, _, env, ra, calls, tmp = setup
    PMODE.write_state(PMODE.HALTED, why="t", now=NOW,
                      path=str(tmp / "state.json"))
    _write(env, _doc(sk, _payload()))
    assert ra.poll(now=NOW, halt=OK)["reason"] == "STATE_NOT_MONITOR:HALTED"
    assert not calls


@pytest.mark.parametrize("over,why", [
    ({"deployment": "other"}, "OTHER_DEPLOYMENT"),
    ({"nonce": "short"}, "NONCE_TOO_SHORT"),
    ({"issued_utc": (NOW - dt.timedelta(hours=7)).isoformat()},
     "DOC_TOO_OLD"),
    ({"not_after_utc": (NOW - dt.timedelta(minutes=1)).isoformat(),
      "first_window_utc": (NOW - dt.timedelta(minutes=9)).isoformat()},
     "CAMPAIGN_EXPIRED"),
    ({"not_after_utc": (NOW + dt.timedelta(hours=20)).isoformat()},
     "CAMPAIGN_SPAN_INVALID"),
    ({"schema": "x"}, "SCHEMA_UNKNOWN"),
])
def test_shape_refusals(setup, over, why):
    sk, keys, *_ = setup
    v = RA.verify(_doc(sk, _payload(**over)), now=NOW, deployment=DEP,
                  keys=keys)
    assert v["reason"] == why


def test_real_ceremony_refuses_a_bad_envelope(setup):
    """With the real enter_armed, the envelope's own checks still run."""
    sk, keys, env, _, _, tmp = setup
    ra = RA.ResidentArming(env=env, keys=keys,
                           state_path=str(tmp / "state.json"))
    _write(env, _doc(sk, _payload()))
    rep = ra.poll(now=NOW, halt=OK)
    assert rep["armed"] is False and rep["reason"].startswith("ARM:ENVELOPE")


def test_after_campaign_loop_returns_rearmed(monkeypatch, tmp_path):
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, str(tmp_path / "s.json"))
    PMODE.write_state(PMODE.MONITOR, why="t", now=NOW)

    class Ex:
        transport = None

        def sync_reservation(self):
            return {"ok": True}
    rc = R.resident_after_campaign(Ex(), lambda *a: None, sleep=lambda s: 0,
                                   now=lambda: NOW, halt=OK, max_passes=3,
                                   rearm=lambda n: True)
    assert rc == R.RESIDENT_REARMED
    rc = R.resident_after_campaign(Ex(), lambda *a: None, sleep=lambda s: 0,
                                   now=lambda: NOW, halt=OK, max_passes=1,
                                   rearm=lambda n: False)
    assert rc == 0


def test_poller_is_inert_when_flag_off(monkeypatch):
    monkeypatch.delenv(RA.FLAG_ENV, raising=False)
    seen = []
    assert R.resident_arming_poller(lambda k, d: seen.append(k))(NOW) is False
    assert seen == []


# ---------------------------------------------- owner direction 2026-12-08

def test_owner_defaults_are_60_minutes():
    assert RA.MAX_DOC_AGE_S == 3600.0 and RA.MAX_CAMPAIGN_S == 3600.0


@pytest.mark.parametrize("over,why", [
    ({"issued_utc": (NOW - dt.timedelta(minutes=61)).isoformat()},
     "DOC_TOO_OLD"),
    ({"first_window_utc": NOW.isoformat(),
      "not_after_utc": (NOW + dt.timedelta(minutes=61)).isoformat()},
     "CAMPAIGN_SPAN_INVALID"),
])
def test_sixty_minute_bounds(setup, over, why):
    sk, keys, *_ = setup
    assert RA.verify(_doc(sk, _payload(**over)), now=NOW, deployment=DEP,
                     keys=keys)["reason"] == why


def test_partial_file_is_retried_not_spent(setup):
    sk, _, env, ra, calls, tmp = setup
    full = _doc(sk, _payload())
    _write(env, full[: len(full) // 2])
    r = ra.poll(now=NOW, halt=OK)
    assert r["reason"] == "FILE_INCOMPLETE_OR_UNPARSEABLE" and r["retry"]
    assert not calls and not (tmp / RA.SPENT_NAME).exists()
    _write(env, full)
    assert ra.poll(now=NOW, halt=OK)["armed"] is True


def test_boot_without_envelope_enters_resident_loop_only_when_both_on():
    base = {RA.FLAG_ENV: "ON", R.RESIDENT_WHEN_DISARMED_ENV: "YES"}
    assert R.persistent_loop_wanted(base) is True
    assert R.persistent_loop_wanted({RA.FLAG_ENV: "ON"}) is False
    assert R.persistent_loop_wanted(
        {R.RESIDENT_WHEN_DISARMED_ENV: "YES"}) is False
    assert R.persistent_loop_wanted({PMODE.ENVELOPE_ENV: "x"}) is True
    assert "ENVELOPE_ABSENT" in R.UNAUTHORISED_REASONS


def test_boot_without_envelope_gate_is_monitor_and_resident(monkeypatch,
                                                            tmp_path):
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, str(tmp_path / "s.json"))
    monkeypatch.delenv(PMODE.ENVELOPE_ENV, raising=False)
    monkeypatch.setenv(R.RESIDENT_WHEN_DISARMED_ENV, "YES")
    g = R.persistent_gate(now=NOW)
    assert g["ok"] is False and g["reason"] == "ENVELOPE_ABSENT"
    assert R.stay_resident(g) is True
    assert PMODE.read_state()["state"] == PMODE.MONITOR


class _Ex:
    transport = None

    def __init__(self):
        self.stops = []

    def stop(self, *, reason, now):
        self.stops.append(reason)
        return {"cancelled": ["exact-id-1"]}

    def sync_reservation(self):
        return {"ok": True}


def test_watchdog_halt_latches_cancels_and_survives_restart(setup,
                                                            monkeypatch):
    sk, keys, env, ra, calls, tmp = setup
    st = str(tmp / "state.json")
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, st)
    _write(env, _doc(sk, _payload()))
    assert ra.poll(now=NOW, halt=OK)["armed"] is True
    PMODE.write_state(PMODE.MONITOR, why="after campaign", now=NOW)
    ex = _Ex()
    rc = R.resident_after_campaign(
        ex, lambda *a: None, sleep=lambda s: 0, now=lambda: NOW,
        halt=lambda: {"ok": False, "reason": "HALT:asserted"},
        max_passes=3, rearm=lambda n: True)
    assert rc == 0                                # never REARMED over a halt
    assert ex.stops == ["WATCHDOG:HALT:asserted"]  # exact-owned unwind ran
    assert PMODE.read_state()["state"] == PMODE.HALTED
    # "restart": a fresh poller, a NEW document -- the latch still refuses
    ra2 = RA.ResidentArming(env=env, keys=keys, state_path=st,
                            enter_armed=lambda **k: {"ok": True})
    _write(env, _doc(sk, _payload(nonce="z" * 20,
                                  campaign_approval={"approved": True,
                                                     "v": 2})))
    assert ra2.poll(now=NOW, halt=OK)["reason"] == "STATE_NOT_MONITOR:HALTED"
    # and the old one is still a replay once the latch is owner-cleared
    PMODE.write_state(PMODE.MONITOR, why="owner reset", now=NOW)
    _write(env, _doc(sk, _payload()))
    assert ra2.poll(now=NOW, halt=OK)["reason"] == "REPLAY"


def test_restart_demotes_a_resident_armed_that_env_does_not_carry(
        monkeypatch, tmp_path):
    """Crash while resident-ARMED: the restarted process has no injected
    documents, so the stored ARMED is demoted and nothing resumes."""
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, str(tmp_path / "s.json"))
    for k in RA.PAYLOAD_TO_ENV.values():
        monkeypatch.delenv(k, raising=False)
    PMODE.write_state(PMODE.ARMED, why="resident", now=NOW,
                      latch_digest="abc")
    out = R.demote_stale_armed(None, NOW)
    assert out["demoted"] is True
    assert PMODE.read_state()["state"] == PMODE.MONITOR


def test_owner_signing_tool_roundtrip(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    seed = os.urandom(32)
    kp = tmp_path / "k.key"
    kp.write_bytes(seed)
    kp.chmod(0o600)
    p = _payload(issued_utc=dt.datetime.now(UTC).isoformat(),
                 first_window_utc=(dt.datetime.now(UTC)
                                   + dt.timedelta(minutes=5)).isoformat(),
                 not_after_utc=(dt.datetime.now(UTC)
                                + dt.timedelta(minutes=50)).isoformat())
    (tmp_path / "p.json").write_text(json.dumps(p))
    out = tmp_path / "signed.json"
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable,
                        os.path.join(root, "tools",
                                     "owner_sign_resident_campaign.py"),
                        "--key", str(kp), "--key-id", "k1",
                        "--payload", str(tmp_path / "p.json"),
                        "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "signed.json.tmp").exists()
    pub = ed25519.Ed25519PrivateKey.from_private_bytes(seed).public_key() \
        .public_bytes(serialization.Encoding.Raw,
                      serialization.PublicFormat.Raw).hex()
    assert RA.verify(out.read_text(), now=dt.datetime.now(UTC),
                     deployment=DEP, keys={"k1": pub})["ok"] is True
    assert seed.hex() not in r.stdout


def test_rc_empty_registry_fails_closed_never_arms(tmp_path):
    """RC combined: with the shipped (empty) RESIDENT_PUBKEYS, even a fully
    enabled resident path with a present file must not arm."""
    import datetime as _dt
    assert RA.RESIDENT_PUBKEYS == {}
    f = tmp_path / "c.json"
    f.write_text('{"key_id": "owner", "payload": {}, "sig": "00"}')
    called = []
    env = {RA.FLAG_ENV: "ON", RA.FILE_ENV: str(f), "L5_SUBMIT_PAUSE": "0",
           "L5_SHADOW_ONLY": "0"}
    r = RA.ResidentArming(env=env, state_path=str(tmp_path / "state.json"),
                          enter_armed=lambda **k: called.append(k) or {})
    rep = r.poll(now=_dt.datetime(2030, 1, 1, tzinfo=_dt.timezone.utc),
                 halt=lambda: {"ok": True})
    assert called == []
    assert rep is not None and rep["armed"] is False
    assert "NO_TRUSTED_KEY" in str(rep)
    assert RA.verify(f.read_text(), now=_dt.datetime(2030, 1, 1,
                     tzinfo=_dt.timezone.utc), deployment="d")["reason"] == "NO_TRUSTED_KEY"
