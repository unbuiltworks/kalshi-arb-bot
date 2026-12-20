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


# =================================================== race and failure matrix
import threading  # noqa: E402

NA = NOW + dt.timedelta(seconds=300)
CL = {"jti_prefix": "abcd", "not_after": NA.isoformat()}


def ceremony(env, *, b=None, gen=None, events=None, writes=None,
             now=lambda: NOW, read_state=None, enter_armed=None,
             readiness=None, watchdog=None, headroom=None, halted=None):
    events = [] if events is None else events
    writes = [] if writes is None else writes
    kw = {}
    if b is not None:
        kw.update(disarmed=lambda: b.disarmed_since(gen), lock=b.lock)
    if halted is not None:
        kw["halted"] = halted
    return R.run_ceremony(
        claims=CL, now=now, env=env, emit=lambda k, d: events.append((k, d)),
        read_state=read_state or (lambda: {"ok": True, "state": "MONITOR"}),
        write_monitor=lambda why: writes.append(why) or {"ok": True},
        stop_requested=lambda: None,
        watchdog_gate=watchdog or (lambda w: {"verdict": "ARM_OK"}),
        headroom_on=lambda: True,
        headroom_gate=headroom or (lambda: {"verdict": "ARM_OK"}),
        enter_armed=enter_armed or (lambda: {"ok": True, "already": False}),
        readiness=readiness or (lambda: {"ready": True}),
        watchdog_wait_s=60.0, **kw)


def standby_broker(tmp_path, env, ev=None):
    b = mk_broker(tmp_path, env, [] if ev is None else ev)
    b.standby = True
    return b


# ---- 1. token replay (incl. after restart)
def test_s1_replay_refused_by_new_broker_after_restart(tmp_path):
    e = base_env()
    tok = R.mint(KEY, claims(e))
    assert standby_broker(tmp_path, e).request_arm(tok)["accepted"]
    b2 = standby_broker(tmp_path, e)               # "restarted" process
    r = b2.request_arm(tok)
    assert r == {"accepted": False, "reason": "TOKEN_REPLAYED"}
    assert b2.take() is None and not b2.used


def test_s1_replay_after_refused_ceremony_still_refused(tmp_path):
    e = base_env()
    tok = R.mint(KEY, claims(e))
    b = standby_broker(tmp_path, e)
    assert b.request_arm(tok)["accepted"]
    req = b.take()
    assert ceremony(e, b=b, gen=req["gen"],
                    readiness=lambda: {"ready": False})["armed"] is False
    assert standby_broker(tmp_path, e).request_arm(tok)["reason"] == \
        "TOKEN_REPLAYED"


# ---- 2. concurrent arm requests
@pytest.mark.parametrize("mix", ["same", "distinct", "mixed"])
def test_s2_concurrent_arm_exactly_one_accepted(tmp_path, mix):
    e, ev = base_env(), []
    b = standby_broker(tmp_path, e, ev)
    n = 12
    one = R.mint(KEY, claims(e))
    toks = [one if mix == "same" or (mix == "mixed" and i % 2) else
            R.mint(KEY, claims(e)) for i in range(n)]
    bar, out = threading.Barrier(n), [None] * n

    def go(i):
        bar.wait()
        out[i] = R.http_post(b, "/runtime_arm",
                             json.dumps({"token": toks[i]}).encode(),
                             wait_s=0.0)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    codes = [o[0] for o in out]
    assert codes.count(202) == 1 and codes.count(403) == n - 1
    reasons = {o[1]["reason"] for o in out if o[0] == 403}
    assert reasons <= {"RUNTIME_ARM_ALREADY_USED_THIS_BOOT",
                       "TOKEN_REPLAYED"}
    # exactly one ceremony can be taken
    assert b.take() is not None and b.take() is None
    # ledger intact: every line parses, exactly one jti burned
    lines = (tmp_path / "l.jsonl").read_text().splitlines()
    assert len(lines) == 1 and all(json.loads(x)["jti"] for x in lines)


def test_s2_concurrent_ledger_consume_single_winner(tmp_path):
    """Two ledgers on one path (two brokers / handler threads): the
    in-process lock serialises each, and the same jti is burned once."""
    p = str(tmp_path / "l.jsonl")
    led = R.UsedLedger(p)
    n, bar, out = 16, threading.Barrier(16), []
    lk = threading.Lock()

    def go():
        bar.wait()
        r = led.consume("ab" * 16, NONCE, NOW)
        with lk:
            out.append(r)
    ts = [threading.Thread(target=go) for _ in range(n)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert out.count(None) == 1 and out.count("TOKEN_REPLAYED") == n - 1


def test_s2_arm_while_ceremony_running_refused(tmp_path):
    e = base_env()
    b = standby_broker(tmp_path, e)
    assert b.request_arm(R.mint(KEY, claims(e)))["accepted"]
    b.take()                                   # ceremony now running
    assert b.request_arm(R.mint(KEY, claims(e)))["reason"] == \
        "RUNTIME_ARM_ALREADY_USED_THIS_BOOT"


# ---- 3. process restart at every stage (real PMODE state file)
def _staged(monkeypatch):
    for k in R.OVERLAY_NAMES:
        monkeypatch.setenv(k, "")
    monkeypatch.setenv(R.SHADOW_ENV, "1")
    monkeypatch.setenv(R.PMUS_SID_ENV, "sess-1")


@pytest.mark.parametrize("stage", ["before_ceremony", "mid_ceremony",
                                   "after_overlay"])
def test_s3_restart_comes_up_disarmed_token_burned(state_env, tmp_path,
                                                   monkeypatch, stage):
    _staged(monkeypatch)
    monkeypatch.setattr(RUN, "emit", lambda *a: None)
    e = base_env()
    tok = R.mint(KEY, claims(e))
    PMODE.write_state(PMODE.MONITOR, why="boot", now=NOW)
    b = standby_broker(tmp_path, e)
    assert b.request_arm(tok)["accepted"]
    if stage != "before_ceremony":
        req = b.take()

        class Crash(BaseException):
            pass

        def ea():
            PMODE.write_state(PMODE.ARMED, why="t", now=NOW)
            if stage == "mid_ceremony":
                raise Crash()
            return {"ok": True, "already": False}
        menv = dict(os.environ)
        r = ceremony(menv, b=b, gen=req["gen"], enter_armed=ea)
        if stage == "mid_ceremony":
            # a kill -9 leaves ARMED on disk with no rollback written
            assert r["armed"] is False
            PMODE.write_state(PMODE.ARMED, why="t", now=NOW)
        else:
            assert r["armed"] and menv[R.LIVE_ENV] == R.ARM_VALUE
    # ---- process dies; a new one boots with the staged (disarmed) env
    assert R.env_disarmed(os.environ)
    RUN.runtime_arm_standby_reset(NOW)
    assert PMODE.read_state()["state"] == PMODE.MONITOR
    assert RUN.persistent_gate(now=NOW)["ok"] is False
    b2 = standby_broker(tmp_path, e)
    assert b2.request_arm(tok)["reason"] == "TOKEN_REPLAYED"
    assert os.environ[R.LIVE_ENV] == "" and os.environ[R.SHADOW_ENV] == "1"


def test_s3_restart_reset_never_downgrades_latch(state_env, monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a: None)
    for s in (PMODE.HALTED, PMODE.STOPPED):
        PMODE.write_state(s, why="WATCHDOG", now=NOW)
        assert RUN.runtime_arm_standby_reset(NOW)["reset"] is False
        assert PMODE.read_state()["state"] == s


# ---- 4. authorization expiry
def test_s4_expired_at_request_refused_nothing_burned(tmp_path):
    e = base_env()
    b = standby_broker(tmp_path, e)
    b.clock = lambda: NOW + dt.timedelta(seconds=300)     # == not_after
    assert b.request_arm(R.mint(KEY, claims(e)))["reason"] == "TOKEN_EXPIRED"
    assert not b.used and not (tmp_path / "l.jsonl").exists()


def test_s4_expires_before_ceremony():
    e, w = base_env(), []
    r = ceremony(e, writes=w, now=lambda: NA)
    assert r["reason"] == "TOKEN_EXPIRED_BEFORE_CEREMONY" and disarmed(e)


def test_s4_expires_during_gates_before_overlay():
    e, t = base_env(), [NOW]

    def wd(w):
        t[0] = NA + dt.timedelta(seconds=1)
        return {"verdict": "ARM_OK"}
    r = ceremony(e, now=lambda: t[0], watchdog=wd)
    assert r["reason"] == "TOKEN_EXPIRED_DURING_CEREMONY" and disarmed(e)


def test_s4_expires_during_readiness_rolls_back():
    e, t, w = base_env(), [NOW], []

    def rd():
        t[0] = NA
        return {"ready": True}
    r = ceremony(e, now=lambda: t[0], readiness=rd, writes=w)
    assert r["armed"] is False and r["stage"] == "TOKEN"
    assert disarmed(e) and w == ["RUNTIME_ARM_ROLLBACK"]


def test_s4_expires_exactly_at_commit():
    """Clock reaches not_after between the last gate and the commit."""
    e, w, calls = base_env(), [], [0]

    def now():
        calls[0] += 1
        return NA if calls[0] >= 5 else NOW

    def halted():
        calls[0] = 99                      # next clock read is the commit
        return None
    r = ceremony(e, now=now, writes=w, halted=halted)
    assert r["armed"] is False and r["reason"] in (
        "TOKEN_EXPIRED_AT_COMMIT", "TOKEN_EXPIRED_DURING_CEREMONY")
    assert disarmed(e)


# ---- 5. watchdog halt races
def test_s5_halt_between_gates_and_overlay():
    e, w, seen = base_env(), [], []
    r = ceremony(e, writes=w, halted=lambda: "HALT:halted",
                 enter_armed=lambda: seen.append(1) or {"ok": True})
    assert r["stage"] == "HALT" and r["reason"].startswith(
        "HALT_BEFORE_OVERLAY") and not seen and not w and disarmed(e)


def test_s5_halt_mid_ceremony_rolls_back():
    e, w, st = base_env(), [], {"h": None}

    def ea():
        st["h"] = "HALT:halted"            # watchdog asserts during arm
        return {"ok": True, "already": False}
    r = ceremony(e, writes=w, halted=lambda: st["h"], enter_armed=ea)
    assert r["armed"] is False and r["stage"] == "HALT"
    assert disarmed(e) and w == ["RUNTIME_ARM_ROLLBACK"]


def test_s5_halt_check_error_refuses():
    def boom():
        raise RuntimeError("net")
    e = base_env()
    r = ceremony(e, halted=boom)
    assert r["stage"] == "HALT" and "HALT_CHECK_ERROR" in r["reason"]
    assert disarmed(e)


def test_s5_halt_right_after_arm_tick_reverts(state_env, tmp_path,
                                              monkeypatch):
    _staged(monkeypatch)
    monkeypatch.setattr(RUN, "emit", lambda *a: None)
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")),
                 emit=lambda *a: None)
    PMODE.write_state(PMODE.ARMED, why="t", now=NOW)
    R.apply_overlay(os.environ)
    b.overlay_active = True
    PMODE.write_state(PMODE.HALTED, why="WATCHDOG", now=NOW)   # latch
    RUN.runtime_arm_tick(b, NOW)
    assert os.environ[R.LIVE_ENV] == "" and not b.overlay_active
    assert PMODE.read_state()["state"] == PMODE.HALTED


def test_s5_service_wires_halt_recheck(state_env, tmp_path, monkeypatch):
    """runtime_arm_service passes a halt re-check reading shared_halt."""
    _staged(monkeypatch)
    monkeypatch.setattr(RUN, "emit", lambda *a: None)
    got = {}

    def fake(**kw):
        got.update(kw)
        return {"armed": False, "stage": "X", "reason": "X"}
    monkeypatch.setattr(R, "run_ceremony", fake)
    monkeypatch.setattr(RUN, "shared_halt",
                        lambda url: {"ok": False, "reason": "HALT:halted"})
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")),
                 emit=lambda *a: None)
    b._pending = {"claims": {}, "done": threading.Event(), "result": None}
    RUN.runtime_arm_service(b, ex=None, plan={"markets": [
        "cpc-btc-updown-5m-2026-12-20-0600z"]}, wait_s=0.01)
    assert got["halted"]() == "HALT:halted"
    assert got["disarmed"]() is False and got["lock"] is b.lock
    b.request_disarm()
    assert got["disarmed"]() is True


# ---- 6. disarm during arming
def test_s6_disarm_before_overlay_wins(tmp_path):
    e = base_env()
    b = standby_broker(tmp_path, e)
    assert b.request_arm(R.mint(KEY, claims(e)))["accepted"]
    req, seen = b.take(), []

    def hd():
        b.request_disarm()
        return {"verdict": "ARM_OK"}
    r = ceremony(e, b=b, gen=req["gen"], headroom=hd,
                 enter_armed=lambda: seen.append(1) or {"ok": True})
    assert r["stage"] == "DISARM" and not seen and disarmed(e)


def test_s6_disarm_mid_ceremony_wins_and_rolls_back(tmp_path):
    e, w = base_env(), []
    b = standby_broker(tmp_path, e)
    assert b.request_arm(R.mint(KEY, claims(e)))["accepted"]
    req = b.take()

    def ea():
        b.request_disarm()
        return {"ok": True, "already": False}
    r = ceremony(e, b=b, gen=req["gen"], enter_armed=ea, writes=w)
    assert r["armed"] is False and r["stage"] == "DISARM"
    assert disarmed(e) and w == ["RUNTIME_ARM_ROLLBACK"]


def test_s6_disarm_from_other_thread_blocks_on_lock(tmp_path):
    """A disarm arriving while the ceremony holds the lock waits for it,
    then the commit check (or the disarm itself) leaves the env disarmed."""
    e = base_env()
    b = standby_broker(tmp_path, e)
    assert b.request_arm(R.mint(KEY, claims(e)))["accepted"]
    req = b.take()
    started = threading.Event()
    th = []

    def rd():
        t = threading.Thread(target=lambda: (started.set(),
                                             b.request_disarm()))
        th.append(t)
        t.start()
        started.wait(5)
        t.join(0.2)
        return {"ready": True}
    r = ceremony(e, b=b, gen=req["gen"], readiness=rd)
    th[0].join(5)
    assert r["armed"] is False and disarmed(e)


def test_s6_disarm_pending_request_cancelled(tmp_path):
    e = base_env()
    b = standby_broker(tmp_path, e)
    assert b.request_arm(R.mint(KEY, claims(e)))["accepted"]
    b.request_disarm()
    assert b.take() is None
    assert b.request_arm(R.mint(KEY, claims(e)))["accepted"] is False


def test_s6_disarm_after_commit_before_flag_set(state_env, tmp_path,
                                                monkeypatch):
    _staged(monkeypatch)
    monkeypatch.setattr(RUN, "emit", lambda *a: None)
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")),
                 emit=lambda *a: None)

    def fake(**kw):
        PMODE.write_state(PMODE.ARMED, why="t", now=NOW)
        R.apply_overlay(os.environ)
        b.request_disarm()                  # lands after the commit
        return {"armed": True}
    monkeypatch.setattr(R, "run_ceremony", fake)
    b._pending = {"claims": {}, "done": threading.Event(), "result": None}
    RUN.runtime_arm_service(b, ex=None, plan={"markets": [
        "cpc-btc-updown-5m-2026-12-20-0600z"]}, wait_s=0.01)
    assert os.environ[R.LIVE_ENV] == ""
    RUN.runtime_arm_tick(b, NOW)
    assert PMODE.read_state()["state"] == PMODE.MONITOR
    assert not b.overlay_active and os.environ[R.SHADOW_ENV] == "1"


# ======================================== release review: single-process ownership (2026-12-20)
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_HOLDER = r"""
import sys, time
from src import l5_btc5m_runtime_arm as R
b = R.Broker(ledger=R.UsedLedger(sys.argv[1]), emit=lambda k, d: None)
print("OWNS" if b.owns_process_lock else "REFUSED", flush=True)
time.sleep(float(sys.argv[2]))
"""


def _spawn(ledger_path, hold_s):
    return subprocess.Popen([sys.executable, "-c", _HOLDER, ledger_path, str(hold_s)], cwd=_REPO,
                            stdout=subprocess.PIPE, text=True)


def test_two_real_processes_only_one_owns_the_volume(tmp_path):
    p = str(tmp_path / R.LEDGER_NAME)
    a = _spawn(p, 30)
    try:
        assert a.stdout.readline().strip() == "OWNS"
        b = _spawn(p, 0)
        assert b.stdout.readline().strip() == "REFUSED"
        b.wait(30)
    finally:
        a.kill()
        a.wait(30)
    # the kernel releases the lock when the owner dies (crash included): a restart owns it again
    c = _spawn(p, 0)
    assert c.stdout.readline().strip() == "OWNS"
    c.wait(30)


def test_second_process_refuses_to_runtime_arm(tmp_path):
    """This test process is the SECOND process: a child holds the lock; our broker must refuse a
    valid token without burning it, and the refusal is logged."""
    p = str(tmp_path / R.LEDGER_NAME)
    a = _spawn(p, 30)
    try:
        assert a.stdout.readline().strip() == "OWNS"
        e, ev = base_env(), []
        b = R.Broker(ledger=R.UsedLedger(p), emit=lambda k, d: ev.append((k, d)),
                     clock=lambda: NOW, env=e)
        b.standby = True
        assert b.owns_process_lock is False
        assert any(k == "L5_BTC5M_RUNTIME_ARM_LOCK_REFUSED" for k, _ in ev)
        r = b.request_arm(R.mint(KEY, claims(e)))
        assert r == {"accepted": False, "reason": "SINGLE_PROCESS_LOCK_NOT_HELD"}
        assert b.used is False and not os.path.exists(p)          # token not burned
        assert e[R.LIVE_ENV] == ""                                # never armed
    finally:
        a.kill()
        a.wait(30)


def test_no_ledger_path_means_no_ownership_and_refusal():
    b = R.Broker(ledger=R.UsedLedger(None), emit=lambda k, d: None, clock=lambda: NOW, env=base_env())
    b.standby = True
    assert b.owns_process_lock is False
    assert b.request_arm("x")["reason"] == "SINGLE_PROCESS_LOCK_NOT_HELD"


# ======================================== release review: independent watchdog authority
def test_overlay_never_touches_hard_expiry_or_watchdog_settings():
    from src import l5_btc5m_hard_expiry as HE
    e = base_env(L5_BTC5M_HARD_EXPIRY_UTC=(NOW + dt.timedelta(seconds=60)).isoformat(),
                 L5_WATCHDOG_MAX_ORDER_AGE_S="300", L5_LIVE_HALT="owner")
    before = {k: v for k, v in e.items() if k not in R.OVERLAY_NAMES}
    later = NOW + dt.timedelta(seconds=120)
    assert HE.passed(later, e) == HE.EXPIRED
    R.apply_overlay(e)
    assert {k: v for k, v in e.items() if k not in R.OVERLAY_NAMES} == before
    assert HE.passed(later, e) == HE.EXPIRED                       # hard expiry still binds when armed
    R.disarm_overlay(e)
    assert {k: v for k, v in e.items() if k not in R.OVERLAY_NAMES} == before
    assert not set(R.OVERLAY_NAMES) & (set(HE._PLAIN) | set(HE._DOCS))
    assert all(not n.startswith("L5_WATCHDOG") and "HALT" not in n for n in R.OVERLAY_NAMES)


def test_runtime_arm_module_has_no_authority_over_watchdog_or_cancels():
    import inspect
    src = inspect.getsource(R)
    for forbidden in ("l5_watchdog", "cancel_all", "emergency", "HALT_URL", "clear_halt",
                      "write_state(PMODE.ARMED"):
        assert forbidden not in src, forbidden


@pytest.mark.parametrize("latched", ["HALTED", "STOPPED", "MONITOR"])
def test_any_latched_state_reverts_a_live_runtime_arm(state_env, tmp_path, monkeypatch, latched):
    e = base_env()
    monkeypatch.setattr(os, "environ", e)
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")), emit=lambda k, d: None, clock=lambda: NOW, env=e)
    R.apply_overlay(e)
    b.overlay_active = True
    monkeypatch.setattr(PMODE, "read_state", lambda: {"ok": True, "state": getattr(PMODE, latched)})
    RUN.runtime_arm_tick(b, NOW)
    assert b.overlay_active is False and e[R.LIVE_ENV] == "" and e[R.SHADOW_ENV] == "1"


def test_unreadable_state_reverts_a_live_runtime_arm(tmp_path, monkeypatch):
    e = base_env()
    monkeypatch.setattr(os, "environ", e)
    b = R.Broker(ledger=R.UsedLedger(str(tmp_path / "l")), emit=lambda k, d: None, clock=lambda: NOW, env=e)
    R.apply_overlay(e)
    b.overlay_active = True
    monkeypatch.setattr(PMODE, "read_state", lambda: {"ok": False, "reason": "UNREADABLE"})
    RUN.runtime_arm_tick(b, NOW)
    assert b.overlay_active is False and e[R.LIVE_ENV] == ""
