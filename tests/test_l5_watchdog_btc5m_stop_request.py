"""The watchdog as CARRIER of the BTC5m stop-after-window request.

Offline. What is proved: unconfigured, nothing changes (record bytes, server
verbs, log lines); configured, the request rides ONLY the positive "no halt"
record, is invisible to every existing reader of that record (the gate the
Sports runner and the lane both use), survives a watchdog restart, and can
never touch, clear, delay or stand in for a HALT. The POST route is absent
unless switched on with a secret, authenticates, and refuses replays.
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.error
import urllib.request

import pytest

from src import l5_btc5m_stop_channel as SC
from src import l5_btc5m_stop_channel as HW_SC
from src import l5_btc5m_stop_protocol as SP
from src import l5_halt_gate as HG
from src import l5_halt_server as SRV
from src import l5_watchdog as W

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 16, 19, 0, 0, tzinfo=UTC)
SECRET = "test-secret-0123456789abcdef"
#: the three variables the POST needs (the port is replaced by 0 in tests)
POST_ENV = {"L5_WATCHDOG_BTC5M_STOP_POST": "ON",
            "L5_WATCHDOG_BTC5M_STOP_SECRET": SECRET,
            "L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT": "8081"}
CAMPAIGN = "btc5m-campaign-test-A"


def req(nonce="nonce-0001", campaign=CAMPAIGN, issued=NOW, secret=SECRET,
        **kw):
    r = {"action": SP.ACTION_STOP, "campaign_id": campaign, "nonce": nonce,
         "issued_utc": issued.isoformat(), "reason": "operator stop"}
    r.update(kw)
    r["hmac"] = SP.sign(r, secret)
    return r


class _Venue:
    def open_orders(self):
        return []


class _Oracle:
    def claimed(self):
        return {}


def wd_for(store):
    return W.Watchdog(_Venue(), HG.HaltAsserter(store, who="t"),
                      max_order_age_s=300, oracle=_Oracle(),
                      cancel_enabled=False)


def record(store):
    return json.loads(store.get(HG.HALT_KEY))


# --------------------------------------------------------- the pinned vector
def test_the_protocol_vector_is_pinned():
    """The SAME assertion is in the lane's suite: the two copies of
    l5_btc5m_stop_protocol.py may not drift."""
    r = {"action": "STOP_AFTER_WINDOW", "campaign_id": "camp-1",
         "nonce": "n-00000001", "issued_utc": "2026-12-16T19:00:00+00:00",
         "reason": "why"}
    assert SP.canonical(r) == (
        b'{"action":"STOP_AFTER_WINDOW","campaign_id":"camp-1",'
        b'"issued_utc":"2026-12-16T19:00:00+00:00","nonce":"n-00000001",'
        b'"reason":"why"}')
    assert SP.digest(r) == (
        "f90a22003e42e4a801e2d63597fca46dd4044a47f461d7cf3d7bda69ad4cdeef")
    assert SP.sign(r, "0123456789abcdef") == (
        "9001e62706e4147e4eee866def47744b703d6f33291af6fe308733257a90cfe3")
    assert SP.resume_token(SP.digest(r), "camp-2", "0123456789abcdef") == (
        "7282c471b9a11ebc090a96273fd0708e248efcc582a339524980773ec915c663")


# ------------------------------------------------------------- unconfigured
def test_unconfigured_there_is_no_channel_and_the_record_is_unchanged(
        tmp_path):
    store = HG.FileStore(str(tmp_path))
    assert SC.from_env(store, {}) is None
    a = HG.HaltAsserter(store, who="t")
    assert not hasattr(a, "no_halt_extra")
    rec = a.heartbeat_no_halt()
    assert sorted(rec) == ["halt", "t", "who"]
    assert store.get(HG.HALT_KEY) == json.dumps(rec, sort_keys=True).encode()
    assert sorted(p.name for p in (tmp_path / "l5").iterdir()) == [
        "halt.json"]


@pytest.mark.parametrize("value", ["", "on", "1", "YES", "true"])
def test_only_the_exact_token_and_a_secret_enable_the_post(tmp_path, value):
    store = HG.FileStore(str(tmp_path))
    assert SC.from_env(store, {SC.POST_ENV: value,
                               SC.SECRET_ENV: SECRET}) is None
    ch = SC.from_env(store, {SC.POST_ENV: "ON",           # no secret
                             SC.PRIVATE_PORT_ENV: "8081"})
    assert ch is not None and ch.post_enabled() is False
    ch = SC.from_env(store, {SC.POST_ENV: "ON",           # no private port
                             SC.SECRET_ENV: SECRET})
    assert ch is not None and ch.post_enabled() is False
    assert ch.config_report()["post_private_port_reason"] == \
        "PRIVATE_PORT_NOT_SET"
    assert SC.serve_private(ch) is None
    ch = SC.from_env(store, {SC.POST_ENV: "ON", SC.SECRET_ENV: "short"})
    assert ch.post_enabled() is False


def test_the_server_has_no_write_verb_by_default(tmp_path):
    store = HG.FileStore(str(tmp_path))
    HG.HaltAsserter(store, who="t").heartbeat_no_halt()
    httpd = SRV.serve(store, port=0)
    base = "http://127.0.0.1:%d" % httpd.server_address[1]
    try:
        assert not hasattr(SRV.make_handler(store), "do_POST")
        for path in (HG.HALT_KEY, SC.POST_PATH):
            for method in ("POST", "PUT", "DELETE", "PATCH"):
                r = urllib.request.Request(
                    "%s/%s" % (base, path), method=method,
                    data=json.dumps(req()).encode())
                with pytest.raises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(r, timeout=5)
                assert e.value.code in (405, 501)
        assert store.get(SC.STORE_KEY) is None
        assert HG.HaltGate(HG.HttpHaltStore(base)
                           ).submissions_permitted() is True
    finally:
        httpd.shutdown()


# ------------------------------------------------------ the variable route
def test_the_variable_request_rides_the_no_halt_record(tmp_path):
    store = HG.FileStore(str(tmp_path))
    r = req()
    ch = SC.from_env(store, {SC.REQUEST_ENV: json.dumps(r)})
    wd = wd_for(store)
    wd.asserter.no_halt_extra = ch.extra
    out = wd.sweep(now=NOW)
    assert out["heartbeat"]["halt"] is False
    rec = record(store)
    assert rec[SP.FIELD] == r
    assert rec["halt"] is False and rec["who"] == "t"
    rep = ch.config_report()
    assert rep["published"]["digest"] == SP.digest(r)
    assert rep["published_via"] == "VARIABLE"
    assert SECRET not in json.dumps(rep) and r["hmac"] not in json.dumps(rep)


def test_every_existing_reader_of_the_record_is_unaffected(tmp_path):
    """`HaltGate` is the one parser the lane AND the Sports runner use
    (src/l5_halt_gate.py is the same file on both lines). With the extra
    key its answer is what it is without it."""
    plain, extra = (HG.FileStore(str(tmp_path / "a")),
                    HG.FileStore(str(tmp_path / "b")))
    HG.HaltAsserter(plain, who="t").heartbeat_no_halt()
    a = HG.HaltAsserter(extra, who="t")
    a.no_halt_extra = SC.from_env(
        extra, {SC.REQUEST_ENV: json.dumps(req())}).extra
    a.heartbeat_no_halt()
    sa, sb = HG.HaltGate(plain).state(), HG.HaltGate(extra).state()
    assert (sa["permitted"], sa["why"]) == (sb["permitted"], sb["why"]) \
        == (True, None)
    assert {k: v for k, v in sb["record"].items() if k != SP.FIELD}.keys() \
        == sa["record"].keys()
    httpd = SRV.serve(extra, port=0)
    try:
        g = HG.HaltGate(HG.HttpHaltStore(
            "http://127.0.0.1:%d" % httpd.server_address[1]))
        assert g.submissions_permitted() is True
        assert g.refuse_reason() is None
    finally:
        httpd.shutdown()


@pytest.mark.parametrize("raw,reason", [
    ("{not json", "STOP_REQUEST_MALFORMED"),
    ('["a"]', "STOP_REQUEST_MALFORMED"),
    (json.dumps(dict(req(), action="RESUME")), "STOP_REQUEST_WRONG_ACTION"),
    (json.dumps(dict(req(), arm="YES")), "STOP_REQUEST_UNKNOWN_FIELD"),
    (json.dumps(dict(req(), nonce="x")), "STOP_REQUEST_BAD_NONCE"),
    (json.dumps(dict(req(), issued_utc="2026-12-16T19:00:00")),
     "STOP_REQUEST_BAD_ISSUED_UTC"),
    ("x" * 5000, "STOP_REQUEST_TOO_LARGE"),
])
def test_a_malformed_variable_publishes_nothing_and_is_named(
        tmp_path, raw, reason):
    store = HG.FileStore(str(tmp_path))
    ch = SC.from_env(store, {SC.REQUEST_ENV: raw})
    assert ch.extra() == {} and ch.env_reason == reason
    a = HG.HaltAsserter(store, who="t")
    a.no_halt_extra = ch.extra
    assert sorted(a.heartbeat_no_halt()) == ["halt", "t", "who"]
    assert ch.config_report()["variable_reason"] == reason


def test_with_its_own_secret_the_watchdog_names_a_bad_authenticator(
        tmp_path):
    store = HG.FileStore(str(tmp_path))
    bad = dict(req(), hmac="0" * 64)
    ch = SC.from_env(store, {SC.REQUEST_ENV: json.dumps(bad),
                             SC.SECRET_ENV: SECRET})
    assert ch.extra() == {}
    assert ch.env_reason == "STOP_REQUEST_BAD_AUTHENTICATOR"
    # without a secret it is only the carrier: the lane is the judge
    ch = SC.from_env(store, {SC.REQUEST_ENV: json.dumps(bad)})
    assert ch.extra() == {SP.FIELD: bad}


def test_a_watchdog_restart_with_the_variable_set_republishes_it(tmp_path):
    r = req()
    env = {SC.REQUEST_ENV: json.dumps(r)}
    for _boot in range(2):                  # two separate processes' worth
        store = HG.FileStore(str(tmp_path))
        wd = wd_for(store)
        wd.asserter.no_halt_extra = SC.from_env(store, env).extra
        wd.sweep(now=NOW)
        assert record(store)[SP.FIELD] == r
    # the variable removed: the next boot publishes the plain record again
    store = HG.FileStore(str(tmp_path))
    assert SC.from_env(store, {}) is None
    wd_for(store).sweep(now=NOW)
    assert SP.FIELD not in record(store)


# ------------------------------------------------------- halt precedence
def test_a_latched_halt_is_never_touched_by_the_channel(tmp_path):
    store = HG.FileStore(str(tmp_path))
    a = HG.HaltAsserter(store, who="t")
    a.no_halt_extra = SC.from_env(
        store, {SC.REQUEST_ENV: json.dumps(req())}).extra
    latched = a.assert_halt(reason="UNMANAGED", evidence={"orders": ["X"]})
    raw = store.get(HG.HALT_KEY)
    assert SP.FIELD not in latched and SP.FIELD not in json.loads(raw)
    with pytest.raises(PermissionError):
        a.heartbeat_no_halt()
    assert store.get(HG.HALT_KEY) == raw
    assert HG.HaltGate(store).refuse_reason() == "halt_asserted"


def test_the_hook_cannot_change_what_the_record_means(tmp_path):
    store = HG.FileStore(str(tmp_path))
    a = HG.HaltAsserter(store, who="t")
    a.no_halt_extra = lambda: {"halt": True, "t": "1970", "who": "x",
                               "extra": 1}
    rec = a.heartbeat_no_halt()
    assert rec["halt"] is False and rec["who"] == "t" and rec["extra"] == 1
    assert rec["t"] != "1970"

    def boom():
        raise RuntimeError("x")
    for hook in (boom, lambda: {"k": object()}, lambda: "nope", lambda: None):
        a.no_halt_extra = hook
        assert sorted(a.heartbeat_no_halt()) == ["halt", "t", "who"]
    assert HG.HaltGate(store).submissions_permitted() is True


def test_a_withheld_attestation_carries_nothing(tmp_path):
    store = HG.FileStore(str(tmp_path))
    wd = wd_for(store)
    wd.asserter.no_halt_extra = SC.from_env(
        store, {SC.REQUEST_ENV: json.dumps(req())}).extra
    wd.attestation_hold = True
    out = wd.sweep(now=NOW)
    assert out["heartbeat"] is None and store.get(HG.HALT_KEY) is None


# ------------------------------------------------------------ the POST
def post(base, body, path=SC.POST_PATH):
    r = urllib.request.Request("%s/%s" % (base, path), data=body,
                               method="POST")
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture
def served(tmp_path):
    store = HG.FileStore(str(tmp_path))
    log = []
    clock = {"now": NOW}
    ch = SC.StopChannel(store, dict(POST_ENV),
                        clock=lambda: clock["now"],
                        emit=lambda k, d: log.append((k, d)))
    httpd = SC.serve_private(ch, port=0, bind="127.0.0.1")
    base = "http://127.0.0.1:%d" % httpd.server_address[1]
    try:
        yield store, ch, base, log, clock, tmp_path
    finally:
        httpd.shutdown()


def test_an_authenticated_post_is_stored_and_published(served):
    store, ch, base, log, _clock, _ = served
    r = req()
    code, doc = post(base, json.dumps(r).encode())
    assert code == 200 and doc["accepted"] is True and doc["durable"] is True
    assert doc["digest"] == SP.digest(r)
    assert json.loads(store.get(SC.STORE_KEY)) == r
    wd = wd_for(store)
    wd.asserter.no_halt_extra = ch.extra
    wd.sweep(now=NOW)
    assert record(store)[SP.FIELD] == r
    assert SECRET not in json.dumps(log) and r["hmac"] not in json.dumps(log)
    # the private listener serves NO GET: neither the halt record nor the
    # stored request can be read from it
    for key in (HG.HALT_KEY, SC.STORE_KEY, SC.NONCE_KEY, "health"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen("%s/%s" % (base, key), timeout=5)
        assert e.value.code in (404, 405, 501)
    assert HG.HaltGate(HG.HttpHaltStore(base)).submissions_permitted() \
        is False, "nothing on this port can say 'no halt'"


def test_a_replayed_nonce_is_refused(served):
    store, _ch, base, _log, _clock, _ = served
    r = req()
    assert post(base, json.dumps(r).encode())[0] == 200
    code, doc = post(base, json.dumps(r).encode())
    assert code == 409 and doc["reason"] == "STOP_REQUEST_REPLAYED"
    # same nonce, different (validly signed) content: still a replay
    other = req(campaign="another")
    code, doc = post(base, json.dumps(other).encode())
    assert code == 409
    assert json.loads(store.get(SC.STORE_KEY)) == r


def test_a_bad_authenticator_a_wrong_secret_and_garbage_are_refused(served):
    store, _ch, base, _log, _clock, _ = served
    for body, code, reason in [
            (json.dumps(dict(req(), hmac="0" * 64)).encode(), 403,
             "STOP_REQUEST_BAD_AUTHENTICATOR"),
            (json.dumps(req(secret="another-secret-0123456789")).encode(),
             403, "STOP_REQUEST_BAD_AUTHENTICATOR"),
            (json.dumps(dict(req(), reason="edited")).encode(), 403,
             "STOP_REQUEST_BAD_AUTHENTICATOR"),
            (b"{nope", 400, "STOP_REQUEST_MALFORMED"),
            (json.dumps(dict(req(), action="CLEAR_HALT")).encode(), 400,
             "STOP_REQUEST_WRONG_ACTION")]:
        got, doc = post(base, body)
        assert (got, doc["reason"]) == (code, reason)
    assert store.get(SC.STORE_KEY) is None
    assert store.get(SC.NONCE_KEY) is None      # nothing unauthenticated
    assert post(base, json.dumps(req()).encode(), path=HG.HALT_KEY)[0] == 404


def test_a_post_outside_the_time_window_is_refused(served):
    store, _ch, base, _log, clock, _ = served
    for delta in (-SC.POST_MAX_SKEW_S - 1, SC.POST_MAX_SKEW_S + 1):
        r = req(nonce="nonce-%d" % abs(int(delta)) + ("a" if delta < 0
                                                      else "b"),
                issued=NOW + dt.timedelta(seconds=delta))
        code, doc = post(base, json.dumps(r).encode())
        assert code == 403
        assert doc["reason"] == "STOP_REQUEST_OUTSIDE_TIME_WINDOW"
    assert store.get(SC.STORE_KEY) is None


def test_a_watchdog_restart_re_serves_the_posted_request(served):
    store, _ch, base, _log, _clock, tmp_path = served
    r = req()
    assert post(base, json.dumps(r).encode())[0] == 200
    # a new process on the same volume, POST still enabled
    store2 = HG.FileStore(str(tmp_path))
    assert SC.from_env(store2, {SC.POST_ENV: "ON",
                                SC.SECRET_ENV: SECRET}) is not None
    ch2 = SC.StopChannel(store2, dict(POST_ENV),
                         clock=lambda: NOW)
    assert ch2.extra() == {SP.FIELD: r}
    assert ch2.accept_post(json.dumps(r).encode())[0] == 409    # still spent
    # and with every switch removed it is still not silently withdrawn
    ch3 = SC.from_env(HG.FileStore(str(tmp_path)), {})
    assert ch3 is not None and ch3.extra() == {SP.FIELD: r}
    assert ch3.post_enabled() is False


def test_a_volume_that_cannot_store_holds_the_request_in_memory(tmp_path):
    class Flaky(HG.FileStore):
        def put(self, key, body):
            if key == SC.STORE_KEY:
                raise OSError("disk")
            return super().put(key, body)
    store = Flaky(str(tmp_path))
    ch = SC.StopChannel(store, dict(POST_ENV),
                        clock=lambda: NOW)
    r = req()
    code, doc = ch.accept_post(json.dumps(r).encode())
    assert code == 200 and doc["durable"] is False
    assert ch.extra() == {SP.FIELD: r}


def test_an_unreadable_nonce_store_accepts_nothing(tmp_path):
    store = HG.FileStore(str(tmp_path))
    store.put(SC.NONCE_KEY, b"{torn")
    ch = SC.StopChannel(store, dict(POST_ENV),
                        clock=lambda: NOW)
    code, doc = ch.accept_post(json.dumps(req()).encode())
    assert code == 503 and doc["accepted"] is False
    assert ch.extra() == {}


def test_the_post_cannot_reach_the_latch(served):
    """Nothing the POST route does reads or writes the halt record."""
    store, _ch, base, _log, _clock, _ = served
    HG.HaltAsserter(store, who="t").assert_halt(
        reason="UNMANAGED", evidence={"orders": ["X"]})
    raw = store.get(HG.HALT_KEY)
    assert post(base, json.dumps(req()).encode())[0] == 200
    assert store.get(HG.HALT_KEY) == raw
    main = SRV.serve(store, port=0)
    try:
        assert HG.HaltGate(HG.HttpHaltStore(
            "http://127.0.0.1:%d" % main.server_address[1])
            ).refuse_reason() == "halt_asserted"
    finally:
        main.shutdown()


# ------------------------------------------------------------- the image
def test_the_image_carries_the_channel_and_not_the_signer():
    text = open("deploy/l5_halt_watchdog/Dockerfile").read()
    copied = {ln.split()[1] for ln in text.splitlines()
              if ln.strip().upper().startswith("COPY ")
              and len(ln.split()) >= 3}
    assert "src/l5_btc5m_stop_protocol.py" in copied
    assert "src/l5_btc5m_stop_channel.py" in copied
    assert not any("stop_sign" in c for c in copied)
    for mod in ("src/l5_btc5m_stop_protocol.py",
                "src/l5_btc5m_stop_channel.py"):
        src = open(mod).read()
        for forbidden in ("assert_halt", "heartbeat_no_halt", "urlopen",
                          "/v1/order", "pmus_auth", "HALT_KEY"):
            assert forbidden not in src.split('"""', 2)[2], (mod, forbidden)


# ------------------------------------------------------- the entrypoint
def _boot_once(tmp_path, monkeypatch, capsys, extra_env):
    """Run the real entrypoint through its first sweep, then stop it."""
    from scripts import l5_halt_watchdog as HW
    for k in list(__import__("os").environ):
        if k.startswith(("L5_", "PMUS_", "RAILWAY_")):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("L5_WATCHDOG_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("PORT", "0")
    for k, v in extra_env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(HW, "A", None)
    served = {}
    real_serve = SRV.serve

    def serve(store, **kw):
        served["httpd"] = real_serve(store, **dict(kw, port=0))
        served["kw"] = dict(kw)
        return served["httpd"]
    monkeypatch.setattr(HW.SRV, "serve", serve)
    served["private"] = []
    real_private = SC.serve_private

    def serve_private(ch, **kw):
        h = real_private(ch, port=0, bind="127.0.0.1")
        served["private"].append(h)
        return h
    monkeypatch.setattr(HW_SC, "serve_private", serve_private)
    made = {}
    real_from_env = W.from_env

    def from_env(**kw):
        made["wd"] = real_from_env(**kw)
        return made["wd"]
    monkeypatch.setattr(HW.W, "from_env", from_env)

    def stop(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(HW.W, "wait_refreshing_claims", stop)
    try:
        with pytest.raises(KeyboardInterrupt):
            HW.main()
    finally:
        served["httpd"].shutdown()
        for h in served["private"]:
            if h is not None:
                h.shutdown()
    assert set(served["kw"]) == {"port"}, "the halt server takes no hook"
    assert not hasattr(served["httpd"].RequestHandlerClass, "do_POST")
    lines = [ln.split(" ", 1)[0] for ln in capsys.readouterr().out.splitlines()]
    return lines, served, made["wd"]


def test_the_entrypoint_unconfigured_is_exactly_the_old_one(
        tmp_path, monkeypatch, capsys):
    lines, served, wd = _boot_once(tmp_path, monkeypatch, capsys, {})
    assert served["private"] == []
    assert not hasattr(wd.asserter, "no_halt_extra")
    assert not any("STOP" in ln for ln in lines)
    assert "L5_WATCHDOG_BOOT" in lines and "L5_WATCHDOG_SWEEP" in lines


def test_the_entrypoint_wires_the_variable_and_keeps_the_server_get_only(
        tmp_path, monkeypatch, capsys):
    r = req()
    lines, served, wd = _boot_once(tmp_path, monkeypatch, capsys,
                                   {SC.REQUEST_ENV: json.dumps(r)})
    assert served["private"] == [], "the variable route adds no POST"
    assert wd.asserter.no_halt_extra() == {SP.FIELD: r}
    assert lines.count("L5_WATCHDOG_BTC5M_STOP_CHANNEL") == 1


def test_the_entrypoint_adds_the_post_only_when_switched_on(
        tmp_path, monkeypatch, capsys):
    _lines, served, _wd = _boot_once(
        tmp_path, monkeypatch, capsys,
        dict(POST_ENV))
    assert len(served["private"]) == 1 and served["private"][0] is not None
    for missing in (SC.SECRET_ENV, SC.PRIVATE_PORT_ENV, SC.POST_ENV):
        env = {k: v for k, v in POST_ENV.items() if k != missing}
        _lines, served, _wd = _boot_once(tmp_path, monkeypatch, capsys, env)
        assert served["private"] == [], "no %s, no POST route" % missing


# ------------------------------------------- PRIVATE ACCESS ONLY (owner)
def test_the_pinned_variable_names():
    assert (SC.POST_ENV, SC.SECRET_ENV, SC.PRIVATE_PORT_ENV,
            SC.REQUEST_ENV) == (
        "L5_WATCHDOG_BTC5M_STOP_POST", "L5_WATCHDOG_BTC5M_STOP_SECRET",
        "L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT",
        "L5_WATCHDOG_BTC5M_STOP_REQUEST")
    assert SC.POST_PATH == "l5/btc5m_stop_request"


def test_the_halt_server_has_no_hook_and_no_write_verb_in_any_configuration(
        tmp_path):
    """The main port is the one a public domain would target. Nothing in
    the halt server, and nothing the channel exports, can add a verb to
    it."""
    import inspect
    assert list(inspect.signature(SRV.serve).parameters) == [
        "store", "port", "background"]
    assert not hasattr(SC, "wrap_handler")
    src = open(SRV.__file__).read()
    for verb in ("do_POST", "do_PUT", "do_DELETE", "do_PATCH"):
        assert verb not in src.split('"""', 2)[2]
    entry = open("scripts/l5_halt_watchdog.py").read()
    assert "SRV.serve(store, port=port)" in entry and "wrap" not in entry
    store = HG.FileStore(str(tmp_path))
    HG.HaltAsserter(store, who="t").heartbeat_no_halt()
    ch = SC.StopChannel(store, dict(POST_ENV), clock=lambda: NOW)
    assert ch.post_enabled() is True
    main = SRV.serve(store, port=0)
    try:
        base = "http://127.0.0.1:%d" % main.server_address[1]
        r = urllib.request.Request(
            "%s/%s" % (base, SC.POST_PATH), method="POST",
            data=json.dumps(req()).encode())
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(r, timeout=5)
        assert e.value.code in (405, 501)
        assert store.get(SC.STORE_KEY) is None
    finally:
        main.shutdown()


@pytest.mark.parametrize("env,reason", [
    ({}, "PRIVATE_PORT_NOT_SET"),
    ({"L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT": "abc"}, "PRIVATE_PORT_INVALID"),
    ({"L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT": "80"}, "PRIVATE_PORT_INVALID"),
    ({"L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT": "70000"},
     "PRIVATE_PORT_INVALID"),
    ({"L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT": "8080"},
     "PRIVATE_PORT_IS_THE_MAIN_PORT"),
    ({"L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT": "9000", "PORT": "9000"},
     "PRIVATE_PORT_IS_THE_MAIN_PORT"),
])
def test_the_private_port_is_never_the_main_port(tmp_path, env, reason):
    assert SC.private_port(env) == (None, reason)
    ch = SC.StopChannel(HG.FileStore(str(tmp_path)), dict(
        POST_ENV, **env) if env else {
        k: v for k, v in POST_ENV.items() if k != SC.PRIVATE_PORT_ENV})
    assert ch.post_enabled() is False and SC.serve_private(ch) is None
    assert ch.accept_post(json.dumps(req()).encode())[0] == 404


def raw_post(base, body, headers):
    import http.client
    host, port = base.split("//")[1].split(":")
    c = http.client.HTTPConnection(host, int(port), timeout=5)
    try:
        c.putrequest("POST", "/" + SC.POST_PATH, skip_host=True)
        for k, v in headers.items():
            c.putheader(k, v)
        c.putheader("Content-Length", str(len(body)))
        c.endheaders()
        c.send(body)
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")
    finally:
        c.close()


@pytest.mark.parametrize("headers,why", [
    ({"Host": "l5-halt-watchdog-production.up.railway.app"},
     "HOST_NOT_PRIVATE"),
    ({"Host": "example.com"}, "HOST_NOT_PRIVATE"),
    ({"Host": ".railway.internal"}, "HOST_NOT_PRIVATE"),
    ({"Host": "railway.internal.example.com"}, "HOST_NOT_PRIVATE"),
    ({}, "HOST_MISSING"),
    ({"Host": "l5-halt-watchdog.railway.internal:8081",
      "X-Forwarded-For": "203.0.113.9"}, "FORWARDED_HEADER"),
    ({"Host": "127.0.0.1", "X-Real-IP": "203.0.113.9"}, "FORWARDED_HEADER"),
    ({"Host": "127.0.0.1", "X-Railway-Edge": "x"}, "FORWARDED_HEADER"),
    ({"Host": "127.0.0.1", "X-Forwarded-Proto": "https"},
     "FORWARDED_HEADER"),
    ({"Host": "127.0.0.1", "Forwarded": "for=203.0.113.9"},
     "FORWARDED_HEADER"),
    ({"Host": "127.0.0.1", "Via": "1.1 edge"}, "FORWARDED_HEADER"),
])
def test_a_correctly_signed_request_that_is_not_private_is_refused(
        served, headers, why):
    """Every body here is VALIDLY signed, fresh and unused."""
    store, _ch, base, log, _clock, _ = served
    code, doc = raw_post(base, json.dumps(req()).encode(), headers)
    assert code == 403 and doc == {
        "accepted": False, "reason": "STOP_POST_NOT_PRIVATE:%s" % why}
    assert store.get(SC.STORE_KEY) is None
    assert store.get(SC.NONCE_KEY) is None, "the nonce was not even spent"
    assert log[-1][1]["reason"] == "STOP_POST_NOT_PRIVATE:%s" % why


@pytest.mark.parametrize("host", [
    "l5-halt-watchdog.railway.internal:8081",
    "L5-Halt-Watchdog.Railway.Internal", "127.0.0.1:8081", "localhost",
    "[::1]:8081"])
def test_a_private_host_on_a_private_peer_is_accepted(served, host):
    store, _ch, base, _log, _clock, _ = served
    r = req()
    code, doc = raw_post(base, json.dumps(r).encode(), {"Host": host})
    assert code == 200 and doc["accepted"] is True
    assert json.loads(store.get(SC.STORE_KEY)) == r


@pytest.mark.parametrize("peer,ok", [
    ("127.0.0.1", True), ("::1", True), ("10.250.1.7", True),
    ("192.168.3.4", True), ("172.16.0.9", True),
    ("fd12:3456:789a:1::5", True), ("::ffff:10.0.0.5", True),
    ("203.0.113.9", False), ("8.8.8.8", False), ("100.64.0.3", False),
    ("2001:4860:4860::8888", False), ("::ffff:8.8.8.8", False),
    ("0.0.0.0", False), ("169.254.1.1", False), ("fe80::1", False),
    ("172.32.0.1", False), ("not-an-address", False), ("", False),
])
def test_the_peer_must_be_loopback_or_private(peer, ok):
    got = SC.private_origin({"Host": "x.railway.internal"}, peer)
    assert got[0] is ok
    if not ok:
        assert got[1] in ("PEER_NOT_PRIVATE", "ORIGIN_UNREADABLE")


def test_the_private_domain_variable_is_an_exact_match_only():
    h = {"Host": "wd.internal.example:8081"}
    assert SC.private_origin(h, "10.0.0.1")[0] is False
    assert SC.private_origin(h, "10.0.0.1", "wd.internal.example")[0] is True
    assert SC.private_origin({"Host": "evil-wd.internal.example"},
                             "10.0.0.1", "wd.internal.example")[0] is False


# ------------------------- it cannot arm, clear a halt or change anything
EVIL = [
    {"action": "ARM"}, {"action": "CLEAR_HALT"}, {"action": "UNPAUSE"},
    {"action": "RESUME_AFTER_STOP"}, {"action": "HALT"},
    {"action": SP.ACTION_STOP, "halt": False},
    {"action": SP.ACTION_STOP, "arm": True},
    {"action": SP.ACTION_STOP, "L5_WATCHDOG_CANCEL": "YES"},
    {"action": SP.ACTION_STOP, "max_usd": "1000"},
]


@pytest.mark.parametrize("latched", [False, True])
def test_no_post_can_arm_clear_a_halt_or_write_anything_else(served, latched):
    """Every body carries a VALID MAC. With and without a latched HALT."""
    store, ch, base, _log, _clock, tmp_path = served
    a = HG.HaltAsserter(store, who="t")
    if latched:
        a.assert_halt(reason="UNMANAGED", evidence={"orders": ["X"]})
    else:
        a.heartbeat_no_halt()
    raw = store.get(HG.HALT_KEY)
    for n, extra in enumerate(EVIL):
        r = {"action": SP.ACTION_STOP, "campaign_id": CAMPAIGN,
             "nonce": "nonce-%04d" % n, "issued_utc": NOW.isoformat(),
             "reason": "x"}
        r.update(extra)
        r["hmac"] = SP.sign(r, SECRET)
        code, doc = post(base, json.dumps(r).encode())
        assert code == 400 and doc["accepted"] is False, extra
        assert doc["reason"] in ("STOP_REQUEST_WRONG_ACTION",
                                 "STOP_REQUEST_UNKNOWN_FIELD")
    assert store.get(SC.STORE_KEY) is None and ch.extra() == {}
    # a resume token is not a request, in the body or as the MAC
    tok = SP.resume_token(SP.digest(req()), "camp-2", SECRET)
    for body in (dict(req(), hmac=tok),
                 {"action": SP.ACTION_RESUME, "campaign_id": "camp-2",
                  "stop_digest": SP.digest(req()), "hmac": tok}):
        assert post(base, json.dumps(body).encode())[0] in (400, 403)
    # a genuine stop is accepted -- and the halt record is byte-identical
    assert post(base, json.dumps(req()).encode())[0] == 200
    assert store.get(HG.HALT_KEY) == raw
    files = sorted(p.name for p in (tmp_path / "l5").iterdir())
    assert files == sorted(["halt.json", "btc5m_stop_request.json",
                            "btc5m_stop_nonces.json"])
    # the accepted request rides ONLY a no-halt record, never a latch
    wd = wd_for(store)
    wd.asserter.no_halt_extra = ch.extra
    if latched:
        assert SP.FIELD not in record(store)
        assert record(store)["halt"] is True
    else:
        wd.sweep(now=NOW)
        rec = record(store)
        assert rec["halt"] is False and sorted(rec) == sorted(
            ["halt", "t", "who", SP.FIELD])


def test_a_stored_request_survives_every_variable_being_changed(served):
    """Stored stops survive configuration changes: secret rotated, switch
    off, private port removed. It is still published; nothing withdraws it."""
    store, _ch, base, _log, _clock, tmp_path = served
    r = req()
    assert post(base, json.dumps(r).encode())[0] == 200
    for env in ({}, {SC.POST_ENV: "OFF"},
                {SC.POST_ENV: "ON", SC.SECRET_ENV: "rotated-secret-00000001",
                 SC.PRIVATE_PORT_ENV: "8081"},
                {SC.SECRET_ENV: SECRET}):
        ch = SC.from_env(HG.FileStore(str(tmp_path)), env)
        assert ch is not None and ch.extra() == {SP.FIELD: r}


def test_the_in_container_sender_posts_over_loopback_and_holds_no_secret(
        served, monkeypatch, capsys):
    store, _ch, base, _log, _clock, _ = served
    port = int(base.rsplit(":", 1)[1])
    monkeypatch.setenv(SC.PRIVATE_PORT_ENV, str(port))
    monkeypatch.setenv("PORT", "8080")
    monkeypatch.delenv(SC.SECRET_ENV, raising=False)
    r = req()
    assert SC.main([json.dumps(r)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["http_status"] == 200 and out["answer"]["accepted"] is True
    assert json.loads(store.get(SC.STORE_KEY)) == r
    assert SC.main([json.dumps(r)]) == 1                 # replay: refused
    assert json.loads(capsys.readouterr().out)["answer"]["reason"] == \
        "STOP_REQUEST_REPLAYED"
    monkeypatch.delenv(SC.PRIVATE_PORT_ENV)
    assert SC.main([json.dumps(r)]) == 2
    code = open(SC.__file__).read().split('"""', 2)[2]
    assert "SP.sign(" not in code and "resume_token" not in code
