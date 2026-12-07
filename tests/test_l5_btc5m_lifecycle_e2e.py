"""END-TO-END BTC5m campaign lifecycle against the real runner/lifecycle code.

Driven exactly as the service loop drives it: every tick runs the real
`LC.health_tick` (auth-book readiness sample -> readiness ledger, with the
persisted ledger of dev/l5-btc5m-ledger-persist attached) and then the real
`RUN.lifecycle_step` -> `RUN.lifecycle_checks` -> `RUN.account_risk` /
`ceiling_allowance` / `X.campaign_loss_verdict` -> `LC.decide` ->
`LC.record` / `LC.expire`. Only the outside world is simulated:

  * SimVenue  -- per-window market open time and first authenticated
                 two-sided book (the auth book's `readiness()`), resting
                 orders, cancels, settled results;
  * the account-risk publisher (l5-pmus-live), fetched FRESH on every call
                 and counted, with the live 2026-12-07 figures;
  * the watchdog's shared halt record.

Order submission stands in for `one_window` (the per-window Session is
covered by its own suites): when, and only when, the step returns run True
the driver submits through the SimVenue, so "no order after a refusal" is
asserted on the venue itself.

Campaign c202612070300-3f22db timing: start 03:00Z, end 04:00Z, 6 passing
windows required, late start refused, ceiling exception and loss halt both
issued 03:00Z.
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
from src import l5_live_authorization as AUTH     # noqa: E402

UTC = dt.timezone.utc
CID = "c202612070300-3f22db"
START = dt.datetime(2026, 12, 7, 3, 0, tzinfo=UTC)
END = START + dt.timedelta(hours=1)
W = 300
URL = "http://l5-pmus-live.internal/risk"
LIFECYCLE_DOC = {"campaign_id": CID, "start_utc": "2026-12-07T03:00:00Z",
                 "end_utc": "2026-12-07T04:00:00Z",
                 "required_passing_windows": 6, "allow_late_start": False}


def slug(t):
    if not isinstance(t, dt.datetime):
        t = dt.datetime.fromtimestamp(t, UTC)
    return "%s%s-%sz" % (X.MARKET_PREFIX, t.strftime("%Y-%m-%d"),
                         t.strftime("%H%M"))


def at(s):
    """seconds relative to the campaign start -> datetime"""
    return START + dt.timedelta(seconds=s)


# =========================================================== the world

class SimVenue:
    def __init__(self, first_book_delay_s=0.4):
        self.delay = {}                     # window_start -> first-book delay
        self.default_delay = first_book_delay_s
        self.orders = {}                    # id -> row
        self.submitted = []                 # (t, market)
        self.cancelled = []
        self.history = {}                   # market -> {"pnl", "at"}
        self.watchdog_halt = False

    # --- the authenticated book (what `readiness()` reads) -------------
    def readiness(self, market, max_age_s, now):
        ws = int(now // W) * W
        if market != slug(ws):
            return {"ok": False, "integrity_ok": False,
                    "reason": "NOT_SUBSCRIBED"}
        if now - ws < self.delay.get(ws, self.default_delay):
            return {"ok": False, "integrity_ok": False,
                    "reason": "NO_BOOK_YET"}
        return {"ok": True, "integrity_ok": True, "reason": None}

    # --- orders ---------------------------------------------------------
    def submit(self, now, market):
        oid = "v%d" % (len(self.orders) + 1)
        self.orders[oid] = {"market": market, "t": now}
        self.submitted.append((now, market))
        return oid

    def live_orders(self):
        return dict(self.orders)

    def end_of_window(self, market):
        gone = [k for k, r in self.orders.items() if r["market"] == market]
        for k in gone:
            self.orders.pop(k)
            self.cancelled.append(k)
        return {"cancelled": [{"venue_order_id": k} for k in gone]}


class SimEx:
    """The executor surface the lifecycle and risk paths read."""
    PRE = {slug(dt.datetime(2026, 12, 5, 12, 0, tzinfo=UTC)): {
        "pnl": D("-3.04"),
        "at": dt.datetime(2026, 12, 5, 12, 6, tzinfo=UTC)}}

    def __init__(self, venue):
        self.v = venue
        self.synced = 0

    def settled_history(self):
        return dict(self.PRE, **self.v.history)

    def day_settled_by_market(self, now):
        day = now.strftime("%Y-%m-%d")
        return {m: r["pnl"] for m, r in self.v.history.items()
                if r["at"].strftime("%Y-%m-%d") == day}

    def day_settled_pnl(self, now):
        return sum(self.day_settled_by_market(now).values(), D(0))

    def pending_settlement(self):
        return frozenset()

    def live_orders(self):
        return self.v.live_orders()

    def end_of_window(self, m):
        return self.v.end_of_window(m)

    def sync_reservation(self):
        self.synced += 1
        return {"released": []}


class Publisher:
    """l5-pmus-live's account-risk document, served at the instant asked."""
    def __init__(self, venue):
        self.v = venue
        self.fetches = []
        self.lag_s = 1.0                    # as_of trails the fetch
        self.frozen_as_of = None            # simulate a stale publisher

    def __call__(self, url, now):
        as_of = self.frozen_as_of or now - dt.timedelta(seconds=self.lag_s)
        self.fetches.append((now, as_of))
        day = now.strftime("%Y-%m-%d")
        booked = {m: str(r["pnl"]) for m, r in self.v.history.items()}
        return {"as_of_utc": as_of.isoformat(), "account_risk": {
            "readable": True, "operator_halt": False, "utc_day": day,
            "utc_day_realized_usd": str(sum(
                (r["pnl"] for r in self.v.history.values()), D(0))),
            "daily_halt_usd": "50",
            "lifetime_realized_usd": "-79.43510000",
            "cumulative_loss_ceiling_usd": "75",
            "lifetime_basis": {"reconciled": True, "complete": True,
                               "lifetime_realized_usd": "-79.43510000",
                               "cash_read_utc": "2026-11-16T00:11:52+00:00",
                               "results_since_rebase": {}},
            "retired_results_utc_day": {"utc_day": day, "results": booked},
            "venue_basis": {"state": "REPORT", "summary": {
                "downward_adjustment_usd": "-8.06560000"}},
            "portfolio_drawdown": {"state": "ON", "room_usd": "6.0539",
                                   "refusal": None},
            "equity_baseline": {"state": "ON", "room_usd": "0.3891",
                                "refusal": None}}}


class Lane:
    """The service: one process, its env, its /state volume."""
    def __init__(self, mp, tmp_path, venue=None, installed=True):
        self.mp, self.tmp = mp, tmp_path
        self.v = venue or SimVenue()
        self.ex = SimEx(self.v)
        self.pub = Publisher(self.v)
        self.lines = []
        self.marker = str(tmp_path / LC.MARKER_NAME)
        self.ledger_path = str(tmp_path / LC.LEDGER_FILE_NAME)
        self.env = {
            RUN.CEILING_ALLOWANCE_ENV: json.dumps({
                "campaign_id": CID, "anchor_lifetime_usd": "-90.5407",
                "allowance_usd": "0.15",
                "issued_utc": "2026-12-07T03:00:00Z",
                "expires_utc": "2026-12-07T04:00:00Z"}),
            X.CAMPAIGN_LOSS_HALT_ENV: json.dumps({
                "campaign_id": CID, "max_loss_usd": "0.15",
                "started_utc": "2026-12-07T03:00:00Z",
                "issued_utc": "2026-12-07T03:00:00Z",
                "expires_utc": "2026-12-07T04:00:00Z",
                "venue_results": {}}),
            PROBE.CAMPAIGN_DOC_ENV: '{"campaign": "set"}',
            RUN.FILLS_PORT_ENV: "8080",
            RUN.RISK_URL_ENV: URL,
            RUN.HALT_URL_ENV: "http://watchdog.internal/halt",
        }
        if installed:
            self.env[LC.LIFECYCLE_ENV] = json.dumps(LIFECYCLE_DOC)
        mp.delenv(RUN.CAMPAIGN_OVERLAP_ENV, raising=False)
        mp.delenv(AUTH.LIVE_HALT_ENV, raising=False)
        self._apply_env()
        self.now = None
        orig = RUN.account_risk
        mp.setattr(RUN, "account_risk", lambda **kw: orig(
            fetch=lambda u: self.pub(u, kw["now"]), **kw))
        mp.setattr(RUN, "shared_halt", lambda url: (
            {"ok": False, "reason": "WATCHDOG_HALT_ASSERTED"}
            if self.v.watchdog_halt else {"ok": True, "reason": None}))
        self.boot(START - dt.timedelta(hours=1))

    def _apply_env(self):
        for k, v in self.env.items():
            self.mp.setenv(k, v)

    def set_env(self, k, v):
        if v is None:
            self.env.pop(k, None)
            self.mp.delenv(k, raising=False)
        else:
            self.env[k] = v
            self.mp.setenv(k, v)

    def boot(self, now):
        """A (re)start: a new process with an empty in-memory ledger that
        reloads the persisted one, exactly as `main()` does."""
        self.ledger = LC.ReadinessLedger()
        self.ledger.attach(self.ledger_path, X.MARKET_PREFIX,
                           now.timestamp(), RUN.slug_for_start)

    def health(self, now):
        LC.health_tick(self.v, now.timestamp(), ledger=self.ledger,
                       emit=lambda k, v: self.lines.append((k, v)),
                       emit_health=lambda *a: None,
                       slug_for=RUN.slug_for_start, max_age_s=10)

    def step(self, now, expire_only=False):
        """One loop iteration: health first, then the lifecycle; on run
        True the window is called (here: one order to the venue)."""
        self.health(now)
        if not LC.configured(self.env):
            self.lines.append(("RESIDENT_NO_LIFECYCLE", {"utc": now}))
            return {"run": False, "state": LC.RESIDENT,
                    "reason": "LIFECYCLE_NOT_SET", "action": None}
        ws = int(now.timestamp() // W) * W
        rep = RUN.lifecycle_step(
            ex=self.ex, market=slug(ws), now=now, marker_path=self.marker,
            emit=lambda k, v: self.lines.append((k, v)),
            reconcile=lambda: {"settled": sorted(self.v.history)},
            listed=lambda: [slug(START + dt.timedelta(minutes=5 * i))
                            for i in range(12)],
            env=self.env, ledger=self.ledger, expire_only=expire_only)
        if rep.get("run"):
            self.v.submit(now, slug(ws))
        return rep

    def warm(self, until, every=10.0, start=None):
        """Sample health every `every` seconds over (start, until)."""
        t = (start or START - dt.timedelta(minutes=40)).timestamp()
        while t < until.timestamp():
            self.health(dt.datetime.fromtimestamp(t, UTC))
            t += every

    def run_boundary(self, until_s=20.0, poll=LC.FIRST_START_POLL_S):
        """The loop at the first boundary: reaches it 2.353 ms late, then
        re-polls every FIRST_START_POLL_S while the verdict says hold."""
        t, reps = 0.002353, []
        while t <= until_s:
            rep = self.step(at(t))
            reps.append(rep)
            if not rep.get("hold"):
                break
            t += poll
        return reps

    def lifecycle_lines(self):
        return [v for k, v in self.lines if k == "L5_BTC5M_LIFECYCLE"]

    def status(self):
        return (LC.read_marker(self.marker).get("campaigns") or {}).get(
            CID, {}).get("status")


@pytest.fixture
def lane(monkeypatch, tmp_path):
    return Lane(monkeypatch, tmp_path)


def ready(lane):
    lane.warm(START)
    assert lane.ledger.contiguous_passing() >= 6


# ===================================================== 1. install / docs

def test_install_docs_parse_and_bind_to_one_campaign(lane):
    p = LC.parse_doc(lane.env[LC.LIFECYCLE_ENV])
    assert p["ok"] and p["doc"]["campaign_id"] == CID
    c = RUN.lifecycle_checks(lane.ex, START, CID, env=lane.env)
    assert {k: v["ok"] for k, v in c.items()} == {
        "watchdog": True, "registry": True, "operator": True, "risk": True,
        "loss_halt": True, "exception": True}


def test_install_before_evidence_period_is_prepared(lane):
    rep = lane.step(START - dt.timedelta(minutes=45))
    assert rep["state"] == LC.PREPARED
    assert rep["reason"] == "BEFORE_EVIDENCE_PERIOD"
    assert not lane.v.submitted


@pytest.mark.parametrize("bad, why", [
    ("{not json", "LIFECYCLE_UNREADABLE"),
    (json.dumps(dict(LIFECYCLE_DOC, required_passing_windows=0)),
     "LIFECYCLE_REQUIRED_PASSING_OUT_OF_RANGE"),
    (json.dumps(dict(LIFECYCLE_DOC, start_utc="2026-12-07T03:01:00Z")),
     "LIFECYCLE_DATES_INCOHERENT")])
def test_malformed_lifecycle_doc_refuses(lane, bad, why):
    ready(lane)
    lane.set_env(LC.LIFECYCLE_ENV, bad)
    rep = lane.step(at(1))
    assert rep["run"] is False and rep["reason"] == why
    assert not lane.v.submitted


def test_exception_for_another_campaign_refuses_with_reason(lane):
    ready(lane)
    lane.set_env(RUN.CEILING_ALLOWANCE_ENV, json.dumps(dict(
        json.loads(lane.env[RUN.CEILING_ALLOWANCE_ENV]),
        campaign_id="other")))
    reps = lane.run_boundary()
    last = reps[-1]
    assert last["action"] == "FORFEIT"
    assert last["reason"] == "GATES_FAILED:FIRST_WINDOW_MISSED"
    cr = last["check_reasons"]
    assert cr["exception"]["reason"] == "EXCEPTION_FOR_ANOTHER_CAMPAIGN"
    assert cr["risk"]["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert cr["risk"]["ceiling_allowance"]["why"] == "NOT_THIS_CAMPAIGN"
    assert not lane.v.submitted


# =========================================== 2. readiness across restarts

def test_readiness_persists_across_restart_strict_rule(lane):
    """Strict rule (dev/l5-btc5m-ledger-persist b42a4b641): closed rows
    reload, the window in progress at a restart FAILS even inside its
    grace, and a reloaded history still needs a fresh sample of the first
    window plus every gate."""
    t = START - dt.timedelta(minutes=35) + dt.timedelta(seconds=5)
    lane.warm(t)
    before = [r["market"] for r in lane.ledger.closed]
    lane.boot(t)
    assert [r["market"] for r in lane.ledger.closed] == before
    lane.warm(START, start=t + dt.timedelta(seconds=1))
    failed = [r for r in lane.ledger.closed
              if r["market"] == slug(t)]
    assert failed and failed[0]["passed"] is False
    # 02:30-02:50 closed and passing; 02:55 closes at the boundary
    assert lane.ledger.contiguous_passing() == 5
    # reloaded passes alone do not start: no sample of the window yet
    lane.v.delay[START.timestamp()] = 2.0
    reps = lane.run_boundary()
    assert reps[0]["hold"] and reps[-1]["action"] == "START"
    assert lane.v.submitted


def test_restart_inside_the_last_windows_grace_is_not_ready(lane):
    t = START - dt.timedelta(minutes=5) + dt.timedelta(seconds=5)
    lane.warm(t)
    lane.boot(t)
    lane.warm(START, start=t + dt.timedelta(seconds=1))
    reps = lane.run_boundary()
    assert reps[0]["action"] == "FORFEIT"
    assert reps[0]["reason"] == "READINESS_NOT_PROVEN:FIRST_WINDOW_MISSED"
    assert not lane.v.submitted


def test_restart_mid_window_breaks_readiness_and_forfeits(lane):
    t = START - dt.timedelta(seconds=150)
    lane.warm(t)
    lane.boot(t)                     # post-grace: RESTARTED_MID_WINDOW
    lane.warm(START, start=t)
    reps = lane.run_boundary()
    assert lane.ledger.closed[-1]["market"] == slug(START - dt.timedelta(
        minutes=5))
    assert lane.ledger.closed[-1]["fail_reason"] == "RESTARTED_MID_WINDOW"
    assert len(reps) == 1
    assert reps[0]["action"] == "FORFEIT"
    assert reps[0]["reason"] == "READINESS_NOT_PROVEN:FIRST_WINDOW_MISSED"
    assert not lane.v.submitted


def test_downtime_gap_across_restart_is_not_bridged(lane):
    t = START - dt.timedelta(minutes=12)
    lane.warm(t)
    back = START - dt.timedelta(minutes=5) + dt.timedelta(seconds=3)
    lane.boot(back)
    assert any(r["fail_reason"] == "UNOBSERVED_DOWNTIME"
               for r in lane.ledger.closed)
    lane.warm(START, start=back)
    assert lane.run_boundary()[0]["reason"] \
        == "READINESS_NOT_PROVEN:FIRST_WINDOW_MISSED"


# ===================== 3./4. exception at issued_utc, fresh risk fetch

def test_exception_and_risk_become_true_exactly_at_issued_utc(lane):
    ready(lane)
    pre = lane.step(START - dt.timedelta(microseconds=1))
    assert pre["checks"]["exception"] is False
    assert pre["check_reasons"]["exception"]["reason"] == "NOT_YET_VALID"
    assert pre["check_reasons"]["risk"]["ceiling_allowance"]["why"] \
        == "NOT_YET_VALID"
    assert pre["action"] is None                 # not a forfeit
    first = lane.run_boundary()[0]
    assert first["checks"]["exception"] is True
    assert first["checks"]["risk"] is True


def test_activation_uses_a_fresh_risk_fetch_not_a_pre_boundary_verdict(
        lane):
    ready(lane)
    lane.step(START - dt.timedelta(seconds=1))   # refused: NOT_YET_VALID
    n = len(lane.pub.fetches)
    reps = lane.run_boundary()
    assert reps[-1]["action"] == "START"
    # one fresh fetch per evaluation, each made at that evaluation's now
    assert len(lane.pub.fetches) - n == len(reps)
    t_fetch, as_of = lane.pub.fetches[-1]
    assert t_fetch == at(0.002353 + (len(reps) - 1) * LC.FIRST_START_POLL_S)
    assert t_fetch >= START and (t_fetch - as_of).total_seconds() <= 30


def test_stale_publisher_at_activation_holds_then_forfeits(lane):
    ready(lane)
    lane.pub.frozen_as_of = START - dt.timedelta(seconds=40)
    reps = lane.run_boundary()
    assert all(r["hold"] for r in reps[:-1])
    assert reps[-1]["action"] == "FORFEIT"
    assert reps[-1]["check_reasons"]["risk"]["reason"] == \
        "ACCOUNT_RISK_STALE"


def test_publisher_recovering_inside_the_grace_starts(lane):
    ready(lane)
    lane.pub.frozen_as_of = START - dt.timedelta(seconds=40)
    reps = [lane.step(at(0.002353)), lane.step(at(1.002353))]
    assert all(r["hold"] for r in reps)
    lane.pub.frozen_as_of = None
    assert lane.step(at(2.002353))["action"] == "START"


# ============================ 5./6. delayed first book; activation

@pytest.mark.parametrize("delay, outcome", [
    (0.5, "START"), (3.0, "START"), (14.0, "START"), (16.0, "FORFEIT")])
def test_delayed_first_authenticated_book(monkeypatch, tmp_path, delay,
                                          outcome):
    lane = Lane(monkeypatch, tmp_path, SimVenue(first_book_delay_s=0.4))
    ready(lane)
    lane.v.delay[START.timestamp()] = delay
    reps = lane.run_boundary()
    last = reps[-1]
    assert all(r.get("hold") and r["action"] is None for r in reps[:-1])
    assert reps[0]["reason"] == "FIRST_BOOK_NOT_READY:FIRST_WINDOW_HOLD"
    assert reps[0]["current"] in ("NO_SAMPLE_OF_THIS_WINDOW",
                                  "CURRENT_NOT_TRADABLE:NO_BOOK_YET")
    assert last["action"] == outcome
    if outcome == "START":
        assert delay <= last["started_after_s"] < delay + 1.0001
        assert last["started_after_s"] < LC.FIRST_START_GRACE_S
        assert lane.status() == LC.TRADING
        assert [m for _, m in lane.v.submitted] == [slug(START)]
        assert abs((lane.v.submitted[0][0] - START).total_seconds()
                   - last["started_after_s"]) < 0.001
    else:
        assert last["reason"] == "FIRST_BOOK_NOT_READY:FIRST_WINDOW_MISSED"
        assert last["grace_s"] == LC.FIRST_START_GRACE_S
        assert lane.status() == "FORFEITED"
        assert not lane.v.submitted
        # the book at 16 s does not resurrect it
        assert lane.step(at(16.5))["reason"] == "CAMPAIGN_FORFEITED"
        assert not lane.v.submitted


def test_successful_activation_line_is_complete(lane):
    ready(lane)
    last = lane.run_boundary()[-1]
    line = lane.lifecycle_lines()[-1]
    assert line["action"] == "START" and line["run"] is True
    assert line["state"] == LC.AUTHORIZED
    assert line["check_reasons"] == {}
    assert line["passing"] >= 6 and line["campaign_id"] == CID
    assert last["started_after_s"] < LC.FIRST_START_GRACE_S


# =========================== 7./8. trading, submission, expiry

def _trade_through(lane, until_min=60):
    ready(lane)
    assert lane.run_boundary()[-1]["action"] == "START"
    for k in range(1, until_min // 5):
        ws = START + dt.timedelta(minutes=5 * k)
        lane.warm(ws + dt.timedelta(seconds=1),
                  start=ws - dt.timedelta(minutes=5) + dt.timedelta(
                      seconds=20))
        rep = lane.step(ws + dt.timedelta(seconds=1))
        assert rep["run"] is True and rep["state"] == LC.TRADING, rep


def test_trading_windows_submit_through_the_venue_then_expire(lane):
    _trade_through(lane)
    assert len(lane.v.submitted) == 12
    assert lane.v.orders                         # one still resting
    rep = lane.step(END, expire_only=True)
    assert rep["action"] == "EXPIRE" and rep["reason"] == "NOT_AFTER_PASSED"
    assert rep["expiry"]["clean"] is True
    assert rep["expiry"]["cancelled"] and not lane.v.orders
    assert lane.ex.synced == 1
    assert lane.status() == "DONE"
    n = len(lane.v.submitted)
    assert lane.step(END + dt.timedelta(minutes=1))["reason"] \
        == "CAMPAIGN_DONE"
    assert len(lane.v.submitted) == n


def test_campaign_end_without_expire_only_also_expires(lane):
    _trade_through(lane, until_min=10)
    rep = lane.step(END)
    assert rep["action"] == "EXPIRE" and rep["state"] == LC.RECONCILING
    assert not lane.v.orders


# ============================== 9. emergency halts at every stage

HALTS = ("watchdog", "operator", "loss_halt")


def inject(lane, which):
    if which == "watchdog":
        lane.v.watchdog_halt = True
    elif which == "operator":
        lane.set_env(AUTH.LIVE_HALT_ENV, "1")
    else:
        # a campaign window lost more than max_loss_usd (0.15)
        m = slug(START)
        lane.v.history[m] = {"pnl": D("-0.20"),
                             "at": START + dt.timedelta(seconds=301)}


def assert_named(rep, which):
    cr = rep["check_reasons"]
    assert which in cr, cr
    want = {"watchdog": "WATCHDOG_HALT_ASSERTED", "operator": "OPERATOR_HALT",
            "loss_halt": "CAMPAIGN_LOSS"}[which]
    assert str(cr[which]["reason"]).startswith(want), cr[which]


@pytest.mark.parametrize("which", HALTS)
def test_halt_at_resident(monkeypatch, tmp_path, which):
    lane = Lane(monkeypatch, tmp_path, installed=False)
    lane.warm(START)
    inject(lane, which)
    rep = lane.step(at(1))
    assert rep["state"] == LC.RESIDENT and rep["run"] is False
    assert not lane.v.submitted


@pytest.mark.parametrize("which", ("watchdog", "operator"))
def test_halt_at_prepared(lane, which):
    inject(lane, which)
    rep = lane.step(START - dt.timedelta(minutes=20))
    assert rep["state"] == LC.PREPARED and rep["run"] is False
    assert_named(rep, which)
    assert not lane.v.submitted


@pytest.mark.parametrize("which", ("watchdog", "operator"))
def test_halt_at_ready(lane, which):
    ready(lane)
    inject(lane, which)
    rep = lane.step(START - dt.timedelta(seconds=2))
    assert rep["state"] == LC.READY and rep["run"] is False
    assert_named(rep, which)
    # and it persists through the whole grace: FORFEIT, named
    reps = lane.run_boundary()
    assert reps[-1]["action"] == "FORFEIT"
    assert reps[-1]["reason"] == "GATES_FAILED:FIRST_WINDOW_MISSED"
    assert_named(reps[-1], which)
    assert not lane.v.submitted


@pytest.mark.parametrize("which", ("watchdog", "operator"))
def test_halt_inside_the_grace(lane, which):
    ready(lane)
    lane.v.delay[START.timestamp()] = 6.0
    reps = [lane.step(at(0.002353)), lane.step(at(3.0))]
    assert all(r["hold"] for r in reps)
    inject(lane, which)
    t, rep = 4.0, None
    while t <= 16:
        rep = lane.step(at(t))
        if not rep.get("hold"):
            break
        assert rep["reason"] == "GATES_FAILED:FIRST_WINDOW_HOLD"
        assert_named(rep, which)
        t += 1
    assert rep["action"] == "FORFEIT"
    assert_named(rep, which)
    assert not lane.v.submitted


def test_loss_halt_inside_the_grace(lane):
    """The campaign loss cap is spent before activation (a loss booked in
    the window): refused and named, then forfeited."""
    ready(lane)
    lane.v.delay[START.timestamp()] = 6.0
    inject(lane, "loss_halt")
    reps = lane.run_boundary()
    assert reps[0]["hold"]
    assert_named(reps[0], "loss_halt")
    assert reps[-1]["action"] == "FORFEIT"
    assert_named(reps[-1], "loss_halt")
    assert not lane.v.submitted


@pytest.mark.parametrize("which", HALTS)
def test_halt_while_trading_stops_new_windows_without_forfeit(lane, which):
    _trade_through(lane, until_min=10)
    n = len(lane.v.submitted)
    inject(lane, which)
    ws = START + dt.timedelta(minutes=10)
    lane.warm(ws + dt.timedelta(seconds=1),
              start=ws - dt.timedelta(seconds=280))
    rep = lane.step(ws + dt.timedelta(seconds=1))
    assert rep["run"] is False and rep["state"] == LC.TRADING
    assert rep["reason"] == "GATES_FAILED"
    assert_named(rep, which)
    assert len(lane.v.submitted) == n
    assert lane.status() == LC.TRADING             # not forfeited


@pytest.mark.parametrize("which", HALTS)
def test_halt_at_reconciling_still_cancels_and_reconciles(lane, which):
    _trade_through(lane, until_min=10)
    inject(lane, which)
    n = len(lane.v.submitted)
    rep = lane.step(END, expire_only=True)
    assert rep["action"] == "EXPIRE" and rep["state"] == LC.RECONCILING
    assert rep["expiry"]["clean"] and not lane.v.orders
    assert lane.status() == "DONE"
    assert len(lane.v.submitted) == n


# ============================================ the live incident itself

def test_live_incident_inputs_no_longer_forfeit_at_the_boundary(lane):
    """03:00:00.002353Z: ledger 7 passing, market CLOSED / NO_BOOK_YET,
    exception valid. Formerly FORFEIT failed=[risk]; now hold, then START
    on the first two-sided book."""
    lane.v.delay[START.timestamp()] = 2.0
    ready(lane)
    first = lane.step(at(0.002353))
    assert first["action"] is None and first["hold"] is True
    assert first["checks"]["risk"] is True
    assert first["checks"]["exception"] is True
    assert first["passing"] >= 7 - 1
    assert lane.status() is None
