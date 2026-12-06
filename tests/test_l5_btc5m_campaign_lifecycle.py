"""BTC5m campaign lifecycle: health in every branch, readiness ledger,
auto-start gate, restart, expiry, offline validation."""
import datetime as dt
import inspect
import json
import os
import sys
from decimal import Decimal as D

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src import l5_btc5m_lifecycle as LC          # noqa: E402
from src import l5_btc5m_runner as RUN            # noqa: E402
from src import l5_btc5m_execution as X           # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "analysis", "l5", "btc5m"))
import validate_campaign as VC                    # noqa: E402

UTC = dt.timezone.utc
START = dt.datetime(2026, 12, 7, 0, 0, tzinfo=UTC)     # crosses midnight
END = START + dt.timedelta(minutes=60)
OK = {"ok": True, "integrity_ok": True, "reason": None}
ONE = {"ok": False, "integrity_ok": True, "reason": "ONE_SIDED"}


def slug(t):
    return "%s%s-%sz" % (X.MARKET_PREFIX, t.strftime("%Y-%m-%d"),
                         t.strftime("%H%M"))


def doc(**kw):
    d = {"campaign_id": "c1", "start_utc": "2026-12-07T00:00:00Z",
         "end_utc": "2026-12-07T01:00:00Z", "required_passing_windows": 2,
         "allow_late_start": False}
    d.update(kw)
    return LC.parse_doc(json.dumps(d))


def fill_window(led, ws, samples):
    """samples: list of (t_in_window, readiness)"""
    for t, r in samples:
        led.observe(slug(dt.datetime.fromtimestamp(ws, UTC)), ws, ws + t, r)


def passing_ledger(n, last_end):
    led = LC.ReadinessLedger()
    for i in range(n, 0, -1):
        ws = last_end.timestamp() - i * 300
        fill_window(led, ws, [(t, OK) for t in range(20, 300, 20)])
    led.close_due(last_end.timestamp())
    led.observe(slug(last_end), last_end.timestamp(),
                last_end.timestamp() + 1, OK)
    return led


ALL_OK = {k: {"ok": True} for k in
          ("watchdog", "registry", "risk", "loss_halt", "exception")}
LISTED = [slug(START + dt.timedelta(minutes=5 * i)) for i in range(12)]


def decide(parsed, at, led, marker=None, checks=ALL_OK, now=None):
    return LC.decide(parsed=parsed, market=slug(at), window_start=at,
                     now=now or at + dt.timedelta(seconds=2), listed=LISTED,
                     ledger=led, marker=marker or {}, checks=checks)


# ---------------------------------------------------------------- ledger

def test_one_sided_near_settlement_passes_but_locked_crossed_stale_fail():
    led = LC.ReadinessLedger()
    ws = START.timestamp()
    fill_window(led, ws, [(t, OK) for t in range(20, 240, 10)]
                + [(t, ONE) for t in range(240, 300, 10)])
    (row,) = led.close_due(ws + 300)
    assert row["passed"] and row["one_sided"] == 6
    for bad in ("LOCKED_OR_CROSSED", "STALE", "UNPARSEABLE"):
        led = LC.ReadinessLedger()
        fill_window(led, ws, [(t, OK) for t in range(20, 290, 10)]
                    + [(150, {"ok": False, "integrity_ok": False,
                              "reason": bad})])
        (row,) = led.close_due(ws + 300)
        assert not row["passed"]
        assert row["fail_reason"] == "INTEGRITY_FAILURE_AFTER_GRACE"


def test_integrity_failure_inside_grace_does_not_fail():
    led = LC.ReadinessLedger()
    ws = START.timestamp()
    fill_window(led, ws, [(3, {"ok": False, "integrity_ok": False,
                               "reason": "NO_BOOK_YET"})]
                + [(t, OK) for t in range(20, 300, 20)])
    assert led.close_due(ws + 300)[0]["passed"]


def test_missing_health_evidence_is_not_ready():
    led = LC.ReadinessLedger()
    ws = START.timestamp() - 600
    led.note_gap(slug(START - dt.timedelta(minutes=10)), ws)
    (row,) = led.close_due(ws + 300)
    assert row["fail_reason"] == "NO_EVIDENCE"
    v = decide(doc(), START, led)
    assert not v["run"] and v["reason"].startswith("READINESS_NOT_PROVEN")
    # and a book object with no readiness feeds no evidence
    led2 = LC.ReadinessLedger()
    LC.health_tick(None, ws + 30, ledger=led2, emit=lambda *a: None,
                   emit_health=lambda *a: None, slug_for=RUN.slug_for_start,
                   max_age_s=10)
    assert led2.open[RUN.slug_for_start(int(ws))]["checks"] == 0


def test_ledger_line_emitted_at_window_close():
    out = []
    led = LC.ReadinessLedger()

    class B:
        def readiness(self, s, a, now=None):
            return OK
    ws = START.timestamp()
    for t in (20, 100, 200, 301):
        LC.health_tick(B(), ws + t, ledger=led,
                       emit=lambda k, d: out.append((k, d)),
                       emit_health=lambda *a: None,
                       slug_for=RUN.slug_for_start, max_age_s=10)
    rows = [d for k, d in out if k == "L5_BTC5M_READINESS_LEDGER"]
    assert len(rows) == 1 and rows[0]["passed"]
    assert rows[0]["consecutive_passing"] == 1


# ------------------------------------------------------ health every branch

def test_health_emitted_in_blocked_trade_loop():
    ticks, logs = [], []
    orig = RUN.loop_health_tick
    RUN.loop_health_tick = lambda book, now=None: ticks.append(now)
    clock = [START.timestamp()]

    class Ex:
        def end_of_window(self, m):
            return {"cancelled": []}

    class S:
        market = slug(START)
        ex = Ex()
        t = type("T", (), {})()

        def clock(self):
            return clock[0]

        def sleep(self, s):
            clock[0] += max(s, 5.0)

        def settle_earlier_windows(self, now):
            return None

        def gates(self):
            return {"ok": False, "reason": "ACCOUNT_RISK_REFUSED"}

        def _log(self, k, d):
            logs.append(k)
    try:
        RUN.Session.trade(S())
    finally:
        RUN.loop_health_tick = orig
    assert ticks and len(ticks) == logs.count("L5_BTC5M_BLOCKED")


def test_health_tick_precedes_every_branch_in_both_loops():
    src = inspect.getsource(RUN.Session.trade)
    assert src.index("loop_health_tick(") < src.index("g = self.gates()")
    assert "maybe_emit_auth_health(" not in src   # one place only
    m = inspect.getsource(RUN.main)
    i = m.index("loop_health_tick(auth_book, now_.timestamp())")
    assert i < m.index("gate = persistent_gate(now=now_)")      # paused,
    assert i < m.index('emit("L5_BTC5M_RESIDENT_DISARMED"')     # disarmed,
    assert i < m.index("one_window(nxt[\"market\"], 1")          # trading
    assert "loop_health_tick(auth_book)" in m                   # idle/hold


# ----------------------------------------------------------- start gate

def test_starts_at_first_window_only_when_ledger_and_gates_pass():
    led = passing_ledger(2, START)
    v = decide(doc(), START, led)
    assert v["run"] and v["action"] == "START" and v["state"] == LC.AUTHORIZED
    v = decide(doc(required_passing_windows=3), START, led)
    assert not v["run"] and v["action"] == "FORFEIT"


def test_before_start_is_prepared_or_ready_never_runs():
    led = passing_ledger(2, START - dt.timedelta(minutes=5))
    at = START - dt.timedelta(minutes=5)
    v = decide(doc(), at, led)
    assert not v["run"] and v["state"] == LC.READY
    v = decide(doc(), START - dt.timedelta(hours=2), LC.ReadinessLedger())
    assert not v["run"] and v["state"] == LC.PREPARED


def test_late_start_refused_unless_explicitly_allowed():
    later = START + dt.timedelta(minutes=10)
    led = passing_ledger(2, later)
    v = decide(doc(), later, led)
    assert not v["run"] and v["reason"] == "LATE_START_REFUSED"
    v = decide(doc(allow_late_start=True), later, led)
    assert v["run"] and v["action"] == "START"
    # never a window the approval does not list
    v = LC.decide(parsed=doc(allow_late_start=True), market=slug(later),
                  window_start=later, now=later, listed=[], ledger=led,
                  marker={}, checks=ALL_OK)
    assert not v["run"] and v["reason"] == "WINDOW_NOT_LISTED"


def test_failed_live_gate_refuses_start():
    led = passing_ledger(2, START)
    for k in ALL_OK:
        bad = dict(ALL_OK, **{k: {"ok": False}})
        v = decide(doc(), START, led, checks=bad)
        assert not v["run"] and k in v["failed"]


def _exc_env(**kw):
    halt = {"campaign_id": "c1", "started_utc": "2026-12-06T23:00:00Z",
            "issued_utc": "2026-12-06T23:00:00Z",
            "expires_utc": "2026-12-07T01:30:00Z", "max_loss_usd": "0.15",
            "venue_results": {}}
    exc = {"campaign_id": "c1", "anchor_lifetime_usd": "-85.10",
           "allowance_usd": "0.30", "issued_utc": "2026-12-06T23:30:00Z",
           "expires_utc": "2026-12-07T01:10:00Z"}
    exc.update(kw)
    return {RUN.CEILING_ALLOWANCE_ENV: json.dumps(exc),
            X.CAMPAIGN_LOSS_HALT_ENV: json.dumps(halt)}, halt, exc


class FakeEx:
    def __init__(self, live=None):
        self.live = dict(live or {})
        self.ended = []
        self.synced = 0

    def settled_history(self):
        return {}

    def live_orders(self):
        return dict(self.live)

    def end_of_window(self, m):
        self.ended.append(m)
        gone = [c for c, r in self.live.items() if r["market"] == m]
        for c in gone:
            self.live.pop(c)
        return {"cancelled": [{"venue_order_id": c} for c in gone]}

    def sync_reservation(self):
        self.synced += 1
        return {"released": []}


def _checks(env, now):
    return RUN.lifecycle_checks(
        FakeEx(), now, "c1", env=dict(env, L5_BTC5M_FILLS_PORT="8080"),
        risk_fn=lambda: {"ok": True}, halt_fn=lambda: {"ok": True})


def test_expired_exception_refused():
    env, _, _ = _exc_env(expires_utc="2026-12-07T00:01:00Z")
    c = _checks(env, START + dt.timedelta(minutes=5))
    assert c["exception"]["ok"] is False
    assert c["exception"]["reason"] == "EXPIRED"
    env, _, _ = _exc_env()
    assert _checks(env, START)["exception"]["ok"] is True


def test_exception_for_another_campaign_refused():
    env, _, _ = _exc_env(campaign_id="other")
    c = _checks(env, START)
    assert c["exception"]["ok"] is False


def test_loss_halt_for_another_campaign_refused():
    env, halt, _ = _exc_env()
    env[X.CAMPAIGN_LOSS_HALT_ENV] = json.dumps(dict(halt,
                                                    campaign_id="other"))
    assert _checks(env, START)["loss_halt"]["ok"] is False


# ------------------------------------------------- restart / no extension

def test_restart_mid_campaign_resumes_without_double_start(tmp_path):
    p = str(tmp_path / "m.json")
    led = passing_ledger(2, START)
    parsed = doc()
    v = decide(parsed, START, led)
    m = LC.record(p, {}, parsed, v, slug(START), START)
    assert m["campaigns"]["c1"]["status"] == LC.TRADING
    # restart: empty ledger except a fresh current sample
    fresh = LC.ReadinessLedger()
    at = START + dt.timedelta(minutes=20)
    fresh.observe(slug(at), at.timestamp(), at.timestamp() + 1, OK)
    v2 = decide(parsed, at, fresh, marker=LC.read_marker(p))
    assert v2["run"] and v2["action"] is None and v2["state"] == LC.TRADING
    LC.record(p, LC.read_marker(p), parsed, dict(v2, action="START"),
              slug(at), at)
    assert LC.read_marker(p)["campaigns"]["c1"]["started_market"] \
        == slug(START)                                  # no double start
    # no current integrity evidence after restart => hold
    v3 = decide(parsed, at, LC.ReadinessLedger(), marker=LC.read_marker(p))
    assert not v3["run"]
    # a re-installed document with a later end is not an extension
    v4 = decide(doc(end_utc="2026-12-07T02:00:00Z"), at, fresh,
                marker=LC.read_marker(p))
    assert not v4["run"]
    assert v4["reason"] == "AUTHORIZATION_CHANGED_MID_CAMPAIGN"


def test_finished_campaign_never_restarts(tmp_path):
    p = str(tmp_path / "m.json")
    parsed = doc()
    LC.record(p, {}, parsed, {"action": "START"}, slug(START), START)
    LC.record(p, LC.read_marker(p), parsed, {"action": "EXPIRE"}, "x", END)
    v = decide(parsed, START + dt.timedelta(minutes=30),
               passing_ledger(3, START + dt.timedelta(minutes=30)),
               marker=LC.read_marker(p))
    assert not v["run"] and v["reason"] == "CAMPAIGN_DONE"


def test_no_overlap_with_another_trading_campaign():
    marker = {"campaigns": {"c0": {"status": LC.TRADING}}}
    v = decide(doc(), START, passing_ledger(2, START), marker=marker)
    assert not v["run"] and v["reason"] == "OTHER_CAMPAIGN_TRADING"


# ------------------------------------------------------------ midnight

def test_midnight_does_not_reset_campaign_loss_or_extend_exception():
    env, halt, exc = _exc_env()
    lost = {"m1": {"at": START - dt.timedelta(minutes=2),
                   "pnl": D("-0.15")}}
    h = dict(halt, venue_results={"m1": "-0.15"})
    after = X.campaign_loss_verdict(h, lost, START + dt.timedelta(minutes=1))
    assert not after["ok"]                    # still spent after 00:00 UTC
    r = RUN.ceiling_allowance(D("-85.10"), START + dt.timedelta(minutes=71),
                              env=env)
    assert r["why"] == "EXPIRED"              # 01:10Z expiry still holds
    # the lifecycle's end is absolute too
    v = decide(doc(), END, passing_ledger(2, END))
    assert not v["run"] and v["reason"] == "AUTHORIZATION_EXPIRED"


# --------------------------------------------------------------- expiry

def test_auto_expiry_cancels_reconciles_and_reports_economics(tmp_path,
                                                              monkeypatch):
    p = str(tmp_path / "m.json")
    monkeypatch.setenv("L5_PERSISTENT_STATE", str(tmp_path / "state.json"))
    parsed_raw = json.dumps({"campaign_id": "c1",
                             "start_utc": "2026-12-07T00:00:00Z",
                             "end_utc": "2026-12-07T01:00:00Z",
                             "required_passing_windows": 2})
    LC.record(p, {}, LC.parse_doc(parsed_raw), {"action": "START"},
              slug(START), START)
    last = slug(END - dt.timedelta(minutes=5))
    ex = FakeEx(live={"o1": {"market": last}})
    LC.ECON.observe_step(last, 10, {"fills": [
        {"side": "UP", "qty": "1", "price": "0.40"}]},
        {"UP": {"qty": "1", "cost": "0.40"}, "DOWN": {"qty": 0, "cost": 0}})
    LC.ECON.observe_step(last, 60, {}, {"UP": {"qty": "1", "cost": "0.40"},
                                       "DOWN": {"qty": "1", "cost": "0.55"}})
    out, recon = [], []
    rep = RUN.lifecycle_step(
        ex=ex, market=slug(END), now=END, marker_path=p,
        emit=lambda k, d: out.append((k, d)),
        reconcile=lambda: recon.append(1) or {"settled": []},
        checks=lambda cid: ALL_OK, listed=lambda: LISTED,
        env={LC.LIFECYCLE_ENV: parsed_raw})
    assert rep["state"] == LC.RECONCILING and not rep["run"]
    assert ex.ended == [last] and recon and ex.synced == 1
    assert rep["expiry"]["clean"] and rep["expiry"]["cancelled"] == ["o1"]
    assert LC.read_marker(p)["campaigns"]["c1"]["status"] == "DONE"
    econ = [d for k, d in out if k == "L5_BTC5M_WINDOW_ECONOMICS"]
    mine = [d for d in econ if d["market"] == last][0]
    assert mine["fills"][0]["price"] == "0.40"
    assert mine["one_sided_s"] == 50.0 and mine["floor_final"] == 0.05
    # and it never comes back
    rep2 = RUN.lifecycle_step(
        ex=ex, market=slug(END), now=END + dt.timedelta(minutes=5),
        marker_path=p, emit=lambda *a: None, reconcile=lambda: None,
        checks=lambda cid: ALL_OK, listed=lambda: LISTED,
        env={LC.LIFECYCLE_ENV: parsed_raw})
    assert not rep2["run"] and rep2["reason"] == "CAMPAIGN_DONE"


def test_expire_only_never_starts(tmp_path):
    p = str(tmp_path / "m.json")
    raw = json.dumps({"campaign_id": "c1",
                      "start_utc": "2026-12-07T00:00:00Z",
                      "end_utc": "2026-12-07T01:00:00Z",
                      "required_passing_windows": 2})
    rep = RUN.lifecycle_step(
        ex=FakeEx(), market=slug(START), now=START, marker_path=p,
        emit=lambda *a: None, reconcile=lambda: None,
        checks=lambda cid: ALL_OK, listed=lambda: LISTED,
        env={LC.LIFECYCLE_ENV: raw}, ledger=passing_ledger(2, START),
        expire_only=True)
    assert not rep["run"] and LC.read_marker(p) == {}


def test_unset_document_changes_nothing():
    assert not LC.configured({})
    assert LC.parse_doc(None)["reason"] == "NOT_SET"
    assert LC.parse_doc('{"campaign_id":"c","start_utc":"2026-12-07T00:01:00Z"'
                        ',"end_utc":"2026-12-07T01:00:00Z"}')["ok"] is False
    assert doc(allow_late_start="yes")["ok"] is False


# ---------------------------------------------------- offline validator

def _builder(first=START, n=12):
    starts = [first + dt.timedelta(minutes=5 * i) for i in range(n)]
    end = starts[-1] + dt.timedelta(minutes=5)
    iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")          # noqa: E731
    _, halt, exc = _exc_env()
    env = {"approved": True, "mode": "PERSISTENT", "deployment": "d1",
           "strategies": ["STRADDLE"], "series": [X.MARKET_PREFIX],
           "taker_allowed": True, "max_aggregate_usd": "0.60",
           "max_per_market_usd": "0.60", "max_daily_loss_usd": "0.15",
           "expires_utc": iso(end + dt.timedelta(minutes=1)),
           "nonce": "env-0123456789abcdef"}
    appr = {"approved": True, "series": X.MARKET_PREFIX,
            "issued_utc": "2026-12-06T23:00:00Z",
            "expires_utc": iso(end + dt.timedelta(minutes=5)),
            "max_windows": n, "window_starts": [iso(t) for t in starts]}
    v = {"L5_DEPLOYMENT_ID": "d1", "L5_BTC5M_NOT_AFTER": iso(end),
         "L5_PERSISTENT_ENVELOPE": json.dumps(env),
         "L5_CAMPAIGN_APPROVAL_BTC5M": json.dumps(appr),
         "L5_BTC5M_CAMPAIGN_LOSS_HALT": json.dumps(halt),
         LC.LIFECYCLE_ENV: json.dumps({
             "campaign_id": "c1", "start_utc": iso(first),
             "end_utc": iso(end), "required_passing_windows": 6})}
    return {"phase1_set_paused": v}, exc


NOW = dt.datetime(2026, 12, 6, 23, 40, tzinfo=UTC)


def test_validator_accepts_coherent_campaign():
    b, exc = _builder()
    out = VC.validate(b, exc, NOW)
    assert out["ok"], out["checks"]
    assert out["checks"]["loss_halt_no_midnight_reset"] is True


def test_validator_refuses_bad_exception_and_overlap():
    b, exc = _builder()
    assert not VC.validate(b, dict(exc, campaign_id="x"), NOW)["ok"]
    out = VC.validate(b, dict(exc, expires_utc="2026-12-07T00:30:00Z"), NOW)
    assert not out["ok"]
    assert out["checks"]["exception_covers_campaign"] is not True
    running = {"campaign_id": "c0", "start_utc": "2026-12-06T23:30:00Z",
               "end_utc": "2026-12-07T00:30:00Z"}
    out = VC.validate(b, exc, NOW, running=running)
    assert out["checks"]["no_overlap_with_running"] \
        == "OVERLAPS_RUNNING_CAMPAIGN"
    # late: first window already started
    assert not VC.validate(b, exc, START + dt.timedelta(minutes=1))["ok"]
