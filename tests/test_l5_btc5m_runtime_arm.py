"""Runtime arming (L5_BTC5M_RUNTIME_ARM=ON): refusal paths first."""
import datetime as dt
import json
import os
import secrets
import urllib.error
import urllib.request

import pytest

from src import l5_btc5m_runtime_arm as R
from src import l5_btc5m_runner as RUN
from src import l5_persistent_mode as PMODE

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 20, 5, 50, tzinfo=UTC)
KEY = bytes(range(32))
SHA = "2e76f9333b5333f6b2f7bcc92b030aad2125e6dd"
NONCE = "b5m-" + "a" * 24


def base_env(**kw):
    e = {
        R.FLAG_ENV: "ON", R.KEY_ENV: KEY.hex(),
        R.RUNNING_SHA_ENV: SHA, R.DEPLOYMENT_ENV: "btc5m-campaign-c",
        R.APPROVAL_ENV: json.dumps({"approved": True, "nonce": NONCE,
                                    "release_sha": SHA}),
        R.PMUS_SID_ENV: "sess-1", R.LIVE_ENV: "", R.SHADOW_ENV: "1",
        R.PAUSE_ENV: "1", R.PMUS_ARM_ENV: "",
        "L5_BTC5M_STRADDLE_CLIP": "1",
    }
    e.update(kw)
    return e


def claims(env, **kw):
    c = {"v": 1, "campaign_nonce": NONCE, "release_sha": SHA,
         "deployment": env[R.DEPLOYMENT_ENV],
         "settings_digest": R.settings_digest(env),
         "issued_at": (NOW - dt.timedelta(seconds=10)).isoformat(),
         "not_after": (NOW + dt.timedelta(seconds=300)).isoformat(),
         "jti": secrets.token_hex(16)}
    c.update(kw)
    return c


@pytest.fixture
def ledger(tmp_path):
    return R.UsedLedger(str(tmp_path / R.LEDGER_NAME))


def v(env, tok, ledger, now=NOW):
    return R.verify(tok, now=now, ledger=ledger, env=env)


# ------------------------------------------------------------- token checks
def test_valid_token_accepted_then_replay_refused(ledger):
    e = base_env()
    tok = R.mint(KEY, claims(e))
    assert v(e, tok, ledger)["ok"] is True
    r = v(e, tok, ledger)
    assert r["ok"] is False and r["reason"] == "TOKEN_REPLAYED"


def test_flag_off_refuses(ledger):
    e = base_env(**{R.FLAG_ENV: ""})
    assert not R.enabled(e)
    assert v(e, R.mint(KEY, claims(e)), ledger)["reason"] == \
        "RUNTIME_ARM_DISABLED"


@pytest.mark.parametrize("key", ["", "00" * 16, "zz-not-a-key"])
def test_key_missing_or_short(ledger, key):
    e = base_env(**{R.KEY_ENV: key})
    assert v(e, R.mint(KEY, claims(e)), ledger)["reason"] == \
        "ARM_KEY_UNAVAILABLE"


@pytest.mark.parametrize("tok", [None, "", "abc", "a.b.c", 123, "x" * 5000])
def test_malformed(ledger, tok):
    assert v(base_env(), tok, ledger)["ok"] is False


def test_bad_signature_and_tamper(ledger):
    e = base_env()
    assert v(e, R.mint(b"k" * 32, claims(e)), ledger)["reason"] == \
        "TOKEN_SIGNATURE_INVALID"
    good = R.mint(KEY, claims(e))
    body, mac = good.split(".")
    c = json.loads(R._unb64(body))
    c["campaign_nonce"] = "other-nonce-123"
    forged = R._b64(json.dumps(c).encode()) + "." + mac
    assert v(e, forged, ledger)["reason"] == "TOKEN_SIGNATURE_INVALID"
    # an unauthenticated token never touches the ledger
    assert not os.path.exists(ledger.path)


def test_extra_claim_refused(ledger):
    e = base_env()
    c = claims(e)
    tok = R.mint(KEY, c)
    body, mac = tok.split(".")
    d = json.loads(R._unb64(body))
    d["extra"] = 1
    assert v(e, R._b64(json.dumps(d).encode()) + "." + mac,
             ledger)["reason"] == "TOKEN_CLAIMS_INVALID"


@pytest.mark.parametrize("kw,reason", [
    ({"campaign_nonce": "b5m-other-campaign"}, "TOKEN_WRONG_CAMPAIGN"),
    ({"release_sha": "f" * 40}, "TOKEN_WRONG_RELEASE"),
    ({"release_sha": SHA[:12]}, "TOKEN_WRONG_RELEASE"),
    ({"deployment": "btc5m-campaign-d"}, "TOKEN_WRONG_DEPLOYMENT"),
    ({"settings_digest": "0" * 64}, "TOKEN_WRONG_SETTINGS"),
    ({"not_after": (NOW - dt.timedelta(seconds=1)).isoformat(),
      "issued_at": (NOW - dt.timedelta(seconds=60)).isoformat()},
     "TOKEN_EXPIRED"),
    ({"not_after": (NOW + dt.timedelta(seconds=R.MAX_TTL_S)).isoformat()},
     "TOKEN_LIFETIME_INVALID"),
    ({"issued_at": (NOW + dt.timedelta(seconds=120)).isoformat(),
      "not_after": (NOW + dt.timedelta(seconds=300)).isoformat()},
     "TOKEN_NOT_YET_VALID"),
    ({"issued_at": "nonsense"}, "TOKEN_TIMES_UNREADABLE"),
    ({"v": 2}, "TOKEN_CLAIMS_INVALID"),
    ({"jti": "short"}, "TOKEN_CLAIMS_INVALID"),
])
def test_binding_refusals(ledger, kw, reason):
    e = base_env()
    r = v(e, R.mint(KEY, claims(e, **kw)), ledger)
    assert r["ok"] is False and r["reason"] == reason
    assert not os.path.exists(ledger.path)      # refused tokens not burned


def test_running_release_differs_from_token(ledger):
    e = base_env(**{R.RUNNING_SHA_ENV: "1" * 40})
    assert v(e, R.mint(KEY, claims(e)), ledger)["reason"] == \
        "TOKEN_WRONG_RELEASE"


def test_approval_names_other_release(ledger):
    e = base_env(**{R.APPROVAL_ENV: json.dumps(
        {"nonce": NONCE, "release_sha": "9" * 40})})
    assert v(e, R.mint(KEY, claims(e)), ledger)["reason"] == \
        "TOKEN_RELEASE_NOT_APPROVED"


def test_settings_change_after_mint_refused(ledger):
    e = base_env()
    tok = R.mint(KEY, claims(e))
    e["L5_BTC5M_STRADDLE_CLIP"] = "5"
    assert v(e, tok, ledger)["reason"] == "TOKEN_WRONG_SETTINGS"


def test_settings_digest_ignores_switches_and_secrets():
    e = base_env()
    d = R.settings_digest(e)
    e2 = dict(e, **{R.LIVE_ENV: "ARMED_BY_OWNER", R.SHADOW_ENV: "0",
                    "PMUS_Q1_SECRET": "x", R.KEY_ENV: "ff" * 32})
    assert R.settings_digest(e2) == d


def test_ledger_unreadable_refuses(tmp_path):
    p = tmp_path / "l.jsonl"
    p.write_text("{not json\n")
    e = base_env()
    r = v(e, R.mint(KEY, claims(e)), R.UsedLedger(str(p)))
    assert r["reason"] == "USED_LEDGER_UNREADABLE"
    assert v(e, R.mint(KEY, claims(e)), R.UsedLedger(None))["reason"] == \
        "USED_LEDGER_UNREADABLE"


def test_replay_survives_restart(tmp_path):
    e = base_env()
    tok = R.mint(KEY, claims(e))
    p = str(tmp_path / "l.jsonl")
    assert v(e, tok, R.UsedLedger(p))["ok"]
    assert v(e, tok, R.UsedLedger(p))["reason"] == "TOKEN_REPLAYED"


# ------------------------------------------------------------------ broker
def mk_broker(tmp_path, env, events):
    return R.Broker(ledger=R.UsedLedger(str(tmp_path / "l.jsonl")),
                    emit=lambda k, d: events.append((k, d)),
                    clock=lambda: NOW, env=env)


def test_broker_refuses_outside_standby_and_logs(tmp_path):
    e, ev = base_env(), []
    b = mk_broker(tmp_path, e, ev)
    r = b.request_arm(R.mint(KEY, claims(e)))
    assert r == {"accepted": False, "reason": "NOT_IN_RUNTIME_ARM_STANDBY"}
    assert ev[-1][0] == "L5_BTC5M_RUNTIME_ARM_REFUSED"
    assert R.KEY_ENV not in json.dumps(ev) and KEY.hex() not in json.dumps(ev)


def test_broker_one_arm_per_boot_and_unauth_logged(tmp_path):
    e, ev = base_env(), []
    b = mk_broker(tmp_path, e, ev)
    b.standby = True
    assert b.request_arm("garbage")["accepted"] is False
    assert ev[-1][1]["reason"] == "TOKEN_MALFORMED"
    assert b.request_arm(R.mint(KEY, claims(e)))["accepted"] is True
    assert b.request_arm(R.mint(KEY, claims(e)))["reason"] == \
        "RUNTIME_ARM_ALREADY_USED_THIS_BOOT"


def test_disarm_reverts_overlay_immediately(tmp_path):
    e, ev = base_env(), []
    b = mk_broker(tmp_path, e, ev)
    R.apply_overlay(e)
    assert e[R.LIVE_ENV] == "ARMED_BY_OWNER" and e[R.PMUS_ARM_ENV] == "sess-1"
    b.request_disarm()
    assert e[R.LIVE_ENV] == "" and e[R.SHADOW_ENV] == "1"
    assert e[R.PAUSE_ENV] == R.DISARM_PAUSE_VALUE and e[R.PMUS_ARM_ENV] == ""
    assert b.disarm_requested


def test_http_post_routes(tmp_path):
    e, ev = base_env(), []
    b = mk_broker(tmp_path, e, ev)
    assert R.http_post(b, "/nope", b"")[0] == 404
    assert R.http_post(b, "/runtime_arm", b"{")[0] == 403
    assert R.http_post(b, "/runtime_arm", b"x" * 5000)[0] == 413
    assert R.http_post(b, "/runtime_disarm", b"")[0] == 200


# ---------------------------------------------------------------- ceremony
class Harness:
    def __init__(self, env, *, state="MONITOR", wd="ARM_OK", hd="ARM_OK",
                 headroom_on=True, armed=None, ready=True, stop=None,
                 now=NOW):
        self.env, self.events, self.writes = env, [], []
        self.state, self.wd, self.hd, self.hon = state, wd, hd, headroom_on
        self.armed = armed or {"ok": True, "already": False, "digest": "d",
                               "campaign_nonce": NONCE}
        self.ready, self.stop, self.t = ready, stop, now
        self.calls = []

    def run(self, cl=None):
        cl = cl or {"jti_prefix": "abcd",
                    "not_after": (NOW + dt.timedelta(seconds=300)).isoformat()}

        def ea():
            self.calls.append("enter_armed")
            # the overlay is in place when the ceremony runs
            self.calls.append(self.env[R.LIVE_ENV])
            return dict(self.armed)
        return R.run_ceremony(
            claims=cl, now=lambda: self.t, env=self.env,
            emit=lambda k, d: self.events.append((k, d)),
            read_state=lambda: {"ok": True, "state": self.state},
            write_monitor=lambda why: (self.writes.append(why)
                                       or {"ok": True}),
            stop_requested=lambda: self.stop,
            watchdog_gate=lambda w: (self.calls.append(("wd", w))
                                     or {"verdict": self.wd,
                                         "reason": "HALT_STALE"}),
            headroom_on=lambda: self.hon,
            headroom_gate=lambda: (self.calls.append("hd")
                                   or {"verdict": self.hd,
                                       "reason": "NO_HEADROOM"}),
            enter_armed=ea,
            readiness=lambda: ({"ready": True} if self.ready else
                               {"ready": False,
                                "blockers": ["release_pin:MISMATCH"]}),
            watchdog_wait_s=120.0)


def disarmed(env):
    return (env[R.LIVE_ENV] == "" and env[R.SHADOW_ENV] == "1"
            and env[R.PMUS_ARM_ENV] == "" and env[R.PAUSE_ENV] != "")


def test_ceremony_success_sets_overlay():
    h = Harness(base_env())
    r = h.run()
    assert r["armed"] is True
    assert h.env[R.LIVE_ENV] == "ARMED_BY_OWNER"
    assert h.env[R.SHADOW_ENV] == "0" and h.env[R.PAUSE_ENV] == ""
    assert h.env[R.PMUS_ARM_ENV] == "sess-1"
    kinds = [k for k, _ in h.events]
    assert kinds == ["L5_BTC5M_PREARM_WATCHDOG", "L5_BTC5M_PREARM_HEADROOM",
                     "L5_BTC5M_ARM", "L5_BTC5M_RUNTIME_ARMED"]
    assert h.calls[0] == ("wd", 120.0)


def test_watchdog_unhealthy_refuses_before_anything():
    h = Harness(base_env(), wd="REFUSE")
    r = h.run()
    assert r["armed"] is False and r["stage"] == "PREARM_WATCHDOG"
    assert "enter_armed" not in h.calls and "hd" not in h.calls
    assert disarmed(h.env) and not h.writes


def test_watchdog_halt_asserted_refuses():
    h = Harness(base_env(), wd="PASSTHROUGH")
    assert h.run()["reason"] == "PREARM_WATCHDOG_PASSTHROUGH"


def test_watchdog_wait_bounded_by_token_life():
    h = Harness(base_env())
    h.run({"jti_prefix": "x",
           "not_after": (NOW + dt.timedelta(seconds=30)).isoformat()})
    assert h.calls[0] == ("wd", 30.0)


def test_headroom_fail_refuses():
    h = Harness(base_env(), hd="REFUSE")
    r = h.run()
    assert r["stage"] == "PREARM_HEADROOM" and "NO_HEADROOM" in r["reason"]
    assert "enter_armed" not in h.calls and disarmed(h.env)


def test_headroom_disabled_mirrors_boot():
    h = Harness(base_env(), headroom_on=False)
    assert h.run()["armed"] is True
    assert ("L5_BTC5M_PREARM_HEADROOM",
            {"verdict": "DISABLED", "runtime": True}) in h.events


@pytest.mark.parametrize("reason", ["CAMPAIGN_ALREADY_STARTED",
                                    "ENVELOPE:ENVELOPE_EXPIRED",
                                    "HARD_EXPIRY_PASSED",
                                    "CAMPAIGN_NOT_APPROVED"])
def test_enter_armed_refusal_reverts(reason):
    h = Harness(base_env(), armed={"ok": False, "reason": reason})
    r = h.run()
    assert r["armed"] is False and r["reason"] == reason
    assert r["rolled_back"] and disarmed(h.env) and not h.writes
    assert h.calls[-1] == "ARMED_BY_OWNER"   # ceremony saw the overlay


def test_readiness_blocker_rolls_back_written_armed():
    h = Harness(base_env(), ready=False)
    r = h.run()
    assert r["stage"] == "READINESS" and disarmed(h.env)
    assert h.writes == ["RUNTIME_ARM_ROLLBACK"]


def test_already_armed_refused():
    h = Harness(base_env(), armed={"ok": True, "already": True})
    assert h.run()["reason"] == "ALREADY_ARMED_NOT_BY_THIS_TOKEN"
    assert disarmed(h.env) and not h.writes


@pytest.mark.parametrize("state", ["ARMED", "HALTED", "STOPPED"])
def test_state_not_monitor_refused(state):
    h = Harness(base_env(), state=state)
    r = h.run()
    assert r["stage"] == "STATE" and not h.calls


def test_boundary_stop_refused():
    h = Harness(base_env(), stop={"x": 1})
    assert h.run()["stage"] == "BOUNDARY_STOP" and not h.calls


def test_expired_before_ceremony():
    h = Harness(base_env(), now=NOW + dt.timedelta(seconds=400))
    assert h.run()["reason"] == "TOKEN_EXPIRED_BEFORE_CEREMONY"
    assert not h.calls


def test_missing_session_id_refuses():
    e = base_env()
    e.pop(R.PMUS_SID_ENV)
    h = Harness(e)
    r = h.run()
    assert r["stage"] == "OVERLAY" and disarmed(e)


def test_l5_live_halt_never_touched():
    e = base_env(L5_LIVE_HALT="owner")
    Harness(e).run()
    assert e["L5_LIVE_HALT"] == "owner"


# ------------------------------------------------- runner glue (real PMODE)
@pytest.fixture
def state_env(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, str(p))
    return p


def test_tick_disarm_writes_monitor_and_reverts(state_env, tmp_path,
                                                monkeypatch):
    for k in R.OVERLAY_NAMES:
        monkeypatch.setenv(k, "")
    monkeypatch.setenv(R.PMUS_SID_ENV, "sess-1")
    PMODE.write_state(PMODE.ARMED, why="t", now=NOW)
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")),
                 emit=lambda *a: None)
    R.apply_overlay(os.environ)
    b.overlay_active = True
    b.request_disarm()
    RUN.runtime_arm_tick(b, NOW)
    assert PMODE.read_state()["state"] == PMODE.MONITOR
    assert not b.overlay_active and os.environ[R.SHADOW_ENV] == "1"


def test_tick_expiry_monitor_reverts_overlay(state_env, tmp_path,
                                             monkeypatch):
    for k in R.OVERLAY_NAMES:
        monkeypatch.setenv(k, "")
    monkeypatch.setenv(R.PMUS_SID_ENV, "sess-1")
    PMODE.write_state(PMODE.MONITOR, why="NOT_AFTER", now=NOW)
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")),
                 emit=lambda *a: None)
    R.apply_overlay(os.environ)
    b.overlay_active = True
    RUN.runtime_arm_tick(b, NOW)
    assert os.environ[R.LIVE_ENV] == "" and not b.overlay_active


def test_tick_never_downgrades_latch(state_env, tmp_path, monkeypatch):
    for k in R.OVERLAY_NAMES:
        monkeypatch.setenv(k, "")
    PMODE.write_state(PMODE.HALTED, why="WATCHDOG", now=NOW)
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")),
                 emit=lambda *a: None)
    b.request_disarm()
    RUN.runtime_arm_tick(b, NOW)
    assert PMODE.read_state()["state"] == PMODE.HALTED


def test_service_runs_runner_gates(state_env, tmp_path, monkeypatch):
    """The glue wires the runner's OWN gate functions; a watchdog refusal
    there refuses the arm and leaves nothing written."""
    for k in R.OVERLAY_NAMES:
        monkeypatch.setenv(k, "")
    monkeypatch.setattr(RUN, "prearm_watchdog_gate",
                        lambda fn, wait_s: {"verdict": "REFUSE",
                                            "reason": "HALT_STALE"})
    ev = []
    monkeypatch.setattr(RUN, "emit", lambda k, d: ev.append((k, d)))
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")),
                 emit=lambda *a: None)
    req = {"claims": {"jti_prefix": "x", "not_after": (
        dt.datetime.now(UTC) + dt.timedelta(seconds=120)).isoformat()},
        "done": __import__("threading").Event(), "result": None}
    b._pending = req
    res = RUN.runtime_arm_service(
        b, ex=None, plan={"markets": ["cpc-btc-updown-5m-2026-12-20-0600z"]},
        wait_s=0.01)
    assert res["armed"] is False and res["stage"] == "PREARM_WATCHDOG"
    assert req["done"].is_set() and not b.overlay_active
    assert PMODE.read_state()["state"] == PMODE.MONITOR   # never written


# ------------------------------------------------------- flag off unchanged
def _post(port, path, body=b"{}"):
    rq = urllib.request.Request("http://127.0.0.1:%d/%s" % (port, path),
                                data=body, method="POST")
    try:
        with urllib.request.urlopen(rq, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return exc.code, None


class _Ex:
    transport = None


def test_registry_without_broker_has_no_post():
    httpd = RUN.serve_fills(_Ex(), 0)
    try:
        assert not hasattr(httpd.RequestHandlerClass, "do_POST")
        code, _ = _post(httpd.server_address[1], "runtime_arm")
        assert code == 501
    finally:
        httpd.shutdown()


def test_registry_with_broker_refuses_unauthenticated(tmp_path):
    ev = []
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")),
                 emit=lambda k, d: ev.append((k, d)), env=base_env())
    b.standby = True
    httpd = RUN.serve_fills(_Ex(), 0, runtime_arm=b)
    try:
        code, doc = _post(httpd.server_address[1], "runtime_arm",
                          json.dumps({"token": "x.y"}).encode())
        assert code == 403
        assert ev[-1][0] == "L5_BTC5M_RUNTIME_ARM_REFUSED"
    finally:
        httpd.shutdown()


def test_flag_off_no_broker_and_env_untouched(monkeypatch):
    monkeypatch.delenv(R.FLAG_ENV, raising=False)
    assert R.enabled() is False
    snap = dict(os.environ)
    R.settings_digest()
    assert dict(os.environ) == snap


def test_main_wiring_is_flag_gated():
    import inspect
    src = inspect.getsource(RUN.main)
    assert "if RTARM.enabled() else None" in src
    assert "if _rt is None:\n                    time.sleep(15.0)" in src
    assert "serve_fills(ex, int(port))\n" in src
