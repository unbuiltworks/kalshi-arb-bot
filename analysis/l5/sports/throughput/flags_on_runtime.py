"""FLAGS-ON RUNTIME-PATH harness for the sports controller (29 Nov 2026).

Why: the reward-allocation advisory shipped with ``self.total_unmatched_all()``
on the Engine (the method lives on the Book). Its unit tests passed because
they never ran the engine's own loop. This harness builds the REAL Engine
from the production-like environment (set BEFORE import, so every
module-level flag/constant is derived exactly as in production) and drives
the REAL ``Engine.run()`` main loop: account read, safety check, select()
(reward rank -> reward-share rank -> allocation advisory), step_market ->
_rn1_step -> place() -> batched create flush, fills, completions,
reconcile_orders_now, audit_round, report. Only the outside world is fake:
venue (orders, batch transport, status reads, incentives GET), the intl
guard feed and the Kalshi reference feed. The single seam inside the engine
is ``_sleep`` (the loop's wait), which advances the fake world one tick and
stops the loop after AB_STEPS iterations.

It FAILS (exit 1, reasons printed) on:
  * any log kind ending in ``_error`` / ``_ERROR`` (and loop/market errors);
  * any AttributeError / TypeError / NameError / UnboundLocalError raised in
    src/ code during the run, INCLUDING ones a broad ``except`` swallowed
    (observed with sys.monitoring RAISE events, so a silently-caught bug in
    a fail-closed path still fails the run);
  * an exception escaping run().
Theoretical: no venue, no orders, no money.

    AB_STEPS=400 python3 analysis/l5/sports/throughput/flags_on_runtime.py
    AB_FLAGS=0 ... (production base only, every flag of today off)
"""
import io, json, os, re, sys, tempfile, contextlib, threading, traceback
from decimal import Decimal as D
from types import SimpleNamespace
sys.path.insert(0, os.getcwd())

for _k in [k for k in os.environ if k.startswith(("PMUS_", "RAILWAY_GIT"))]:
    os.environ.pop(_k)
# Effective production configuration (analysis/l5/sports packets:
# SIXTEEN_MARKET_READINESS / SCALING / BEHAVIORAL_RESTORATION /
# ACTIVATION_LADDER, 29 Nov 2026). No credential, no URL.
PROD = {
    "PMUS_TWO_SIDED_ENABLED": "YES",
    "PMUS_TWO_SIDED_RN1": "1",
    "PMUS_RN1_TRADING_FIRST": "1", "PMUS_RN1_DIRECTIONAL": "1",
    "PMUS_RN1_REWARD_RANK": "1", "PMUS_TWO_SIDED_REWARDS": "1",
    "PMUS_TWO_SIDED_INTL_GUARD": "1", "PMUS_TWO_SIDED_INTL_GUARD_REQUIRE": "1",
    "PMUS_RN1_SCALE": "1",
    "PMUS_TWO_SIDED_MAX_MARKETS": "16", "PMUS_TWO_SIDED_MAX_TRACKED": "32",
    "PMUS_RN1_QTY": "2", "PMUS_RN1_PAIR_CAP": "0.97",
    "PMUS_RN1_PER_MARKET_USD": "12", "PMUS_RN1_TOTAL_SPEND_USD": "60",
    "PMUS_RN1_TF_EDGE_USD": "0.02", "PMUS_RN1_TF_HEDGE_GIVE_USD": "0.01",
    "PMUS_RN1_TF_WEAKEN_USD": "0.02", "PMUS_RN1_TF_INSIDE": "1",
    "PMUS_RN1_TF_CONC_USD": "0.005", "PMUS_RN1_RESELECT": "1",
    "PMUS_RN1_PAIR_REOPEN": "1", "PMUS_RN1_SLOT_ROTATE": "1",
    "PMUS_RN1_OPEN_PACE_PER_MIN": "3", "PMUS_RN1_PAUSE_DEPTH": "1",
    "PMUS_RN1_LOSS_STOP_EXACT": "1", "PMUS_RN1_LOSS_STOP_COUNTS_RESTING": "1",
    "PMUS_RN1_SLOTS_COUNT_INVENTORY": "0", "PMUS_RN1_SELECT_NO_CHURN": "1",
    "PMUS_RN1_RELEASE_BALANCED": "1",
    "PMUS_TWO_SIDED_BATCH": "1", "PMUS_TWO_SIDED_BATCH_CANCEL": "1",
    "PMUS_TWO_SIDED_SLATE": os.getenv("AB_SLATE", "both"),
    "PMUS_TWO_SIDED_PREGAME": "1", "PMUS_TWO_SIDED_STRICT_SPORTS": "1",
    "PMUS_REWARD_UNKNOWN_TERMS": "fail_closed",
    "PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS": "nba,nhl,cbb,cfb,nfl",
    "PMUS_TWO_SIDED_VOL_PAUSE_USD": "0.03",  # a pause occurs (29 Nov: every opening paused)
    "PMUS_TWO_SIDED_TOTAL_USD": "200", "PMUS_TWO_SIDED_PER_MARKET_USD": "12",
}
FLAGS = {
    "PMUS_RN1_ADAPTIVE_EDGE": "1", "PMUS_RN1_LADDER_LEVELS": "2",
    "PMUS_LIVE_FAIR": "1", "PMUS_INTL_GUARD_SOURCE_AWARE": "1",
    "PMUS_RN1_AE_EXEC_REGATE": "1", "PMUS_RN1_REWARD_ALLOC_ADVISORY": "1",
    "PMUS_RN1_TF_PREGAME_KALSHI_FAIR": "1", "PMUS_RN1_ADAPTIVE_SIZE": "1",
    "PMUS_RN1_NO_DOUBLE_DISCOUNT": "1",
}
# Reward-led lane (dev/l5-reward-discovery + league order), table tennis
# first. AB_RL=0 leaves it out (the pre-merge flag set).
RL_FLAGS = {
    "PMUS_RN1_REWARD_LED": "1", "PMUS_RN1_REWARD_LED_FAIR": "1",
    "PMUS_RN1_REWARD_LED_LEAGUE_ORDER": "1",
    "PMUS_RN1_REWARD_LED_LEAGUES": "setkamecz,itfwo,itfme,atpdb",
    "PMUS_RN1_REWARD_LED_MARKETS": "2", "PMUS_RN1_REWARD_LED_RESERVE": "2",
    "PMUS_RN1_REWARD_LED_QTY": "5",
}
# AB_STRESS_SAME=1 (implies AB_STRESS_LOTS=1): ONE market with YES and NO in
# flight at once -- both accepted and resting, both uncertain (answers lost),
# partial fills on both, an adverse settlement, reservation accounting for
# both sides, completion sizing with the opposite side resting/reserved, and
# a CRASH mid-flight (a create POST the venue accepted, the process dies)
# followed by a fresh Engine on the same state dir: restored reservations,
# orphan adoption, reconciliation, no duplicate order.
# AB_STRESS_LADDER=1 (implies AB_STRESS_SAME): best-bid config D -- a
# 2-contract persistent ladder at 0,1,2,3 ticks on BOTH sides of a market
# (PMUS_BEST_BID_MODE=1, MAX_QTY=2, LEVELS=0,1,2,3, joint exposure on), 3
# markets. It asserts: all four levels resting on both sides at once; all 8
# filling in ONE tick; uncertain submissions on several levels and both
# sides; crash mid-send + restart (durable book, venue reconcile, no
# duplicate, reservations restored); partial fills of 2-lots; replenished
# levels; and every tick filled + resting + reserved/uncertain inside the
# per-market, unpaired and campaign caps with loss capacity >= 0.
# AB_LIMITS=expanded: stop 15, campaign spend 150, total unpaired 20
# (default "current": stop 6.50, spend 60, unpaired 10); per-market 12.
LADDER = os.getenv("AB_STRESS_LADDER") == "1"
#: AB_STRESS_LADDER: every SIGNED request the engine makes in the fake
#: world, (fake time, method, route, budget class), for a replay through
#: src.pmus_request_scheduler.PriorityBudget (see ladder_request_report)
REQ_TRACE: list = []
SAME = os.getenv("AB_STRESS_SAME") == "1" or LADDER
LOTS = os.getenv("AB_STRESS_LOTS") == "1" or SAME   # implies AB_STRESS=1
STRESS = os.getenv("AB_STRESS") == "1" or LOTS
os.environ.update(PROD)
if os.getenv("AB_FLAGS", "1") != "0":
    os.environ.update(FLAGS)
    if os.getenv("AB_RL", "1") != "0":
        os.environ.update(RL_FLAGS)
        # the owner's strict scope must list table tennis explicitly
        os.environ["PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS"] += ",setkamecz"
if os.getenv("AB_RETAIN") == "1":            # PMUS_RN1_RETAIN (#251)
    os.environ["PMUS_RN1_RETAIN"] = "1"
JITTER = os.getenv("AB_JITTER") == "1"       # small quote jitter only
if os.getenv("AB_ADAPTIVE_SIZE") == "0":
    os.environ.pop("PMUS_RN1_ADAPTIVE_SIZE", None)
if STRESS:
    # AB_STRESS=1: campaign stop $6.50 counting resting bids, $10 unpaired,
    # $10 daily; every resting bid fills each tick and the price then moves
    # against the filled side. Meter age unbounded so the binding refusal is
    # the at-risk stop, not a stale meter.
    os.environ.update({
        "PMUS_RN1_PILOT_LOSS_USD": "6.50",
        "PMUS_RN1_LOSS_STOP_COUNTS_RESTING": "1",
        "PMUS_RN1_TOTAL_UNMATCHED_USD": "10",
        "PMUS_TWO_SIDED_DAILY_LOSS_USD": "10",
        "PMUS_RN1_PILOT_METER_MAX_AGE_S": "1e12",
        "PMUS_RN1_PER_MARKET_USD": "12"})
if LOTS:
    # the final-gate / latch clip authorizes up to 5 (PMUS_RN1_QTY=2 refused
    # every 3-5 lot at submission); the size itself is the adaptive choice
    os.environ["PMUS_RN1_QTY"] = os.getenv("AB_LOTS_CLIP", "5")
    # the account audit (pilot meter) every minute of fake time
    os.environ["PMUS_TWO_SIDED_REWARD_CHECK_S"] = "60"
if LADDER:
    EXP = os.getenv("AB_LIMITS", "current") == "expanded"
    os.environ.update({
        "PMUS_BEST_BID_MODE": "1", "PMUS_BEST_BID_MAX_QTY": "2",
        "PMUS_BEST_BID_LEVELS": "0,1,2,3", "PMUS_BEST_BID_PROGRESSIVE": "0",
        "PMUS_RN1_JOINT_EXPOSURE": "1", "PMUS_RN1_QTY": "2",
        "PMUS_TWO_SIDED_MAX_MARKETS": "3",
        "PMUS_RN1_PER_MARKET_USD": "12",
        "PMUS_RN1_RESIDUAL_CAP_USD": os.getenv("AB_RESIDUAL", "10"),
        "PMUS_RN1_PILOT_LOSS_USD": "15" if EXP else "6.50",
        "PMUS_RN1_TOTAL_SPEND_USD": "150" if EXP else "60",
        "PMUS_RN1_TOTAL_UNMATCHED_USD": "20" if EXP else "10"})
    for _k in RL_FLAGS:                      # trading-led ladder only
        os.environ.pop(_k, None)
    if os.getenv("AB_PACE"):
        os.environ["PMUS_RN1_OPEN_PACE_PER_MIN"] = os.environ["AB_PACE"]
if STRESS and os.getenv("AB_STRESS_MARKETS"):
    # AB_STRESS_MARKETS=4 with the reward-led lane: 2 reserved TT slots
    # + 2 trading-led, so 5-contract reward-led bids and trading-led
    # bids rest TOGETHER under the one $6.50 stop (with 16 slots the
    # trading-led resting bids alone reach it before a TT fair settles)
    os.environ["PMUS_TWO_SIDED_MAX_MARKETS"] = os.environ[
        "AB_STRESS_MARKETS"]
# AB_ENV_JSON='{"PMUS_...": "..."}': an exact packet configuration applied
# LAST (after every AB_* preset), so a proposed deployment env is run as-is.
if os.getenv("AB_ENV_JSON"):
    os.environ.update({str(k): str(v) for k, v in
                       json.loads(os.environ["AB_ENV_JSON"]).items()})
STEPS = int(os.getenv("AB_STEPS", "400"))
#: AB_STRESS_AFTER=N: the adverse all-fill world starts at tick N (both
#: lanes' books rest first); 0 = from the first tick, as before
STRESS_AFTER = int(os.getenv("AB_STRESS_AFTER", "0"))
SRC = os.path.join(os.getcwd(), "src") + os.sep

# ---- every AttributeError/TypeError/NameError raised in src/, caught or not
BAD = (AttributeError, TypeError, NameError)
RAISED = []
_mon = getattr(sys, "monitoring", None)      # 3.12+
_TOOL = 3


def _on_raise(code, offset, exc):
    if isinstance(exc, BAD) and code.co_filename.startswith(SRC):
        RAISED.append("%s:%s %s: %s" % (
            code.co_filename[len(SRC):], code.co_qualname,
            type(exc).__name__, str(exc)[:160]))


def _tracer(frame, event, arg):                # 3.11 fallback (the image)
    if not frame.f_code.co_filename.startswith(SRC):
        return None
    def local(f, ev, a):
        if ev == "exception" and isinstance(a[1], BAD):
            RAISED.append("%s:%s %s: %s" % (
                f.f_code.co_filename[len(SRC):], f.f_code.co_name,
                type(a[1]).__name__, str(a[1])[:160]))
        return local
    return local


if _mon is not None:
    _mon.use_tool_id(_TOOL, "flags_on_runtime")
    _mon.register_callback(_TOOL, _mon.events.RAISE, _on_raise)
    _mon.set_events(_TOOL, _mon.events.RAISE)
else:
    sys.settrace(_tracer)

from src import pmus_rn1_replica as R          # noqa: E402
from src import pmus_sports_two_sided as M     # noqa: E402
from src import pmus_sports_live_fair as LF    # noqa: E402
from src import pmus_reward_allocation_advisory as RA  # noqa: E402
from src import pmus_batch_orders as BO        # noqa: E402
from tests.test_pmus_sports_two_sided import FakeVenue  # noqa: E402
from tests.test_pmus_batch_orders import T, Rejected, _record  # noqa: E402


class Clock:
    def __init__(self): self.t = 1_800_000_000.0
    def time(self): self.t += 0.001; return self.t
    def monotonic(self): self.t += 0.001; return self.t - 1_700_000_000.0
    def sleep(self, s): self.t += s
    def __getattr__(self, n):
        import time as _t; return getattr(_t, n)


CL = Clock()
M.time = CL
for _mod in (BO, LF, RA):
    if hasattr(_mod, "time"):
        _mod.time = CL

LEAGUES = ("nba", "nhl", "cfb", "nfl")
MK = ["aec-%s-t%02da-t%02db-2026-11-29" % (LEAGUES[i % 4], i, i)
      for i in range(24)]
#: consecutive Czech table-tennis matches (setkamecz): two on at a time;
#: every TT_EVERY ticks the oldest ends (leaves the slate) and the next
#: one starts, so the lane must roll its capital match to match
TT = ["aec-setkamecz-t%02da-t%02db-2026-11-29" % (i, i) for i in range(30, 42)]
TT_EVERY = int(os.getenv("AB_TT_EVERY", "40"))
#: a wide TT book around an independent fair inside it (programme
#: maxSpread 4.5c): both touch bids carry trading EV >= 0 against live
#: fair's conservative band (~ +-3c) and clear the 2c trading-first edge
TT_BOOK, TT_FAIR = (D("0.46"), D("0.52")), "0.49"


class Intl:
    def __init__(self, g): self.g, self.top = g, {}
    def clock(self): return CL.t
    def fresh(self, tok, age):
        t = self.top.get(tok)
        return None if t is None else dict(t)


class Guard:
    """The intl guard feed: a mid per market, refreshed every tick."""
    require = True; max_age = 20.0
    def __init__(self, mids):
        self.mids = dict(mids); self.intl = Intl(self)
        self.stats = {"blocked": 0, "ok": 0, "no_intl": 0}
        self.on_change = None; self.alt_fair = None; self.tracked = []
        self.refresh()
    def refresh(self):
        for s, m in self.mids.items():
            m = D(str(m))
            self.intl.top[s] = {"bid": m - D("0.005"), "ask": m + D("0.005"),
                                "t": CL.t}
    def token(self, slug): return slug if slug in self.mids else None
    def prefetch(self, slugs): pass
    def track(self, slugs): self.tracked = list(slugs)
    def verdict(self, slug, prices, tick):
        if self.alt_fair is not None:
            self.alt_fair(slug)                   # source-aware path
        return {"ok": True, "why": "x"}
    def status(self): return {"tracked": len(self.tracked)}


class FakeKalshiRef:
    """The Kalshi reference feed (no thread, no network): every second
    market maps; quotes are refreshed every tick."""
    def __init__(self, *a, **k): self.map, self.top = {}, {}
    def note(self, slug, pm_market=None): pass
    def ticker(self, slug): return self.map.get(slug)
    def reading(self, slug):
        q = self.top.get(slug)
        return None if q is None else {"bid": q[0], "ask": q[1],
                                       "age_s": 0.5}
    def start(self): pass
    def status(self): return {"mapped": len(self.map)}


KREF = FakeKalshiRef()


# AB_FC=<scenario> (fair continuity, dev/l5-fair-continuity): the REAL
# src.pmus_sports_xv.IntlGuard (verdict, IntlBook, snapshot_once/validate)
# replaces the fake Guard; only its ws feed and the CLOB snapshot GET are
# fake. Scenarios:
#   quiet      healthy ws that sends ONE book and then nothing (no trades);
#              snapshots of the unchanged book every tick (refresh on)
#   quiet_off  the same world with the snapshot refresh off (control)
#   disconnect after tick FC_AT the snapshot GET fails and ws is silent
#   conflict   after tick FC_AT the snapshot disagrees (jump > max_jump)
#   wrongid    after tick FC_AT the snapshot carries another asset id
#   nomap      a third of the markets never map (token None)
#   placeholder after tick FC_AT the snapshot is a 0.03/0.97 placeholder
#   crossed    after tick FC_AT the snapshot is crossed (bid > ask)
# AB_FC_TS_AGE=<s> (production shape, default 0): the /book `timestamp` is
# the book's LAST-CHANGE time, so a quiet book's snapshot carries a
# timestamp this many seconds old (setkamecz: 13,000-17,000 s).
FC = os.getenv("AB_FC", "")
FC_AT = int(os.getenv("AB_FC_AT", "120"))
FC_TS_AGE = float(os.getenv("AB_FC_TS_AGE", "0"))
FC_BAD = ("disconnect", "conflict", "wrongid", "placeholder", "crossed")
if FC:
    os.environ["PMUS_INTL_SNAPSHOT_REFRESH"] = "0" if FC == "quiet_off" \
        else "1"
    os.environ["PMUS_RN1_CANCEL_LOG"] = "1"
    os.environ["PMUS_LIVE_FAIR_PREMAP"] = "1"
    M.INTL_SNAPSHOT_REFRESH = FC != "quiet_off"
    M.RN1_CANCEL_LOG = M.LIVE_FAIR_PREMAP = True
    from src import pmus_sports_xv as _XV         # noqa: E402

    class RealGuard(_XV.IntlGuard):
        def __init__(self, mids):
            super().__init__(lambda p: {}, lambda p: {}, max_age_s=20.0,
                             require=True, log=M.log)
            self.intl = _XV.IntlBook(clock=lambda: CL.t)
            self.mids = dict(mids)
            self.k = 0
            self.sent_ws = set()
            self.tracked = []
            self.snap_calls = 0
            self.fail_k = None
            for s_ in self.mids:
                bad = FC == "nomap" and (hash(s_) % 3 == 0)
                self.resolved[s_] = None if bad else s_
            if M.INTL_SNAPSHOT_REFRESH:
                self.snapshot_get = self._snap
            self.refresh()

        def track(self, slugs):
            super().track(slugs)
            self.tracked = list(slugs)

        def _book(self, s_, jump=0):
            m = D(str(self.mids[s_])) + D(jump)
            # the exchange timestamp is the LAST CHANGE: FC_TS_AGE old
            # while the mid is unchanged, the move time once it moves
            lc = self.__dict__.setdefault("_last_change", {})
            if s_ not in lc:
                lc[s_] = (self.mids[s_], CL.t - FC_TS_AGE)
            elif lc[s_][0] != self.mids[s_]:
                lc[s_] = (self.mids[s_], CL.t)
            return {"asset_id": s_,
                    "timestamp": str(int(lc[s_][1] * 1000)),
                    "bids": [{"price": str(m - D("0.005")), "size": "50"}],
                    "asks": [{"price": str(m + D("0.005")), "size": "50"}]}

        def _snap(self, tok):
            self.snap_calls += 1
            if self.fail_k is not None and FC == "disconnect":
                raise ConnectionError("intl unreachable")
            if self.fail_k is not None and FC == "conflict":
                return self._book(tok, "0.30")
            if self.fail_k is not None and FC == "wrongid":
                b = self._book(tok)
                b["asset_id"] = "other"
                return b
            if self.fail_k is not None and FC == "placeholder":
                return dict(self._book(tok),
                            bids=[{"price": "0.03", "size": "500"}],
                            asks=[{"price": "0.97", "size": "500"}])
            if self.fail_k is not None and FC == "crossed":
                return dict(self._book(tok),
                            bids=[{"price": "0.60", "size": "50"}],
                            asks=[{"price": "0.50", "size": "50"}])
            return self._book(tok)

        def refresh(self):
            """One fake tick of the ws: a market's book is sent once (on
            subscribe) and then never again, i.e. the book is unchanged."""
            self.k += 1
            vv = getattr(self, "venue", None)
            if vv is not None and self.fail_k is None and \
                    self.k >= FC_AT:
                opn = sorted(oid for oid, o in vv.orders.items()
                             if o["open"])
                if opn:          # fail while something is resting
                    self.open_at_fail, self.fail_k = opn, self.k
            for s_ in self.mids:
                if self.resolved.get(s_) and s_ not in self.sent_ws:
                    b = self._book(s_)
                    self.intl.ingest(dict(b, event_type="book"))
                    self.sent_ws.add(s_)
            if self.snapshot_get is not None:
                self.snapshot_once()
LF.KalshiRef = lambda *a, **k: KREF


class Crash(BaseException):
    """The process dies (not an Exception: nothing in src/ swallows it)."""


BOTH_LOST_EVERY = int(os.getenv("AB_BOTH_LOST_EVERY", "3"))
SETTLED = {}                  # AB_STRESS_SAME: slug -> public YES settle px


class Transport(T):
    """The signed transport: batch create/cancel and the open-order list as
    in tests/test_pmus_batch_orders.T; every other read answers empty
    (no earnings rows, no activities)."""
    uncertain_every = 0           # AB_STRESS_LOTS: every Nth create POST
    n_posts = 0
    n_uncertain = 0

    crash_armed = False           # AB_STRESS_SAME: die after this POST
    crash_any = False
    on_body = None
    n_both_uncertain_posts = 0
    n_both_posts = 0

    def request(self, method, path, body=None, **kw):
        if LADDER:
            REQ_TRACE.append((CL.t, method, str(path).split("?")[0],
                              "research" if "earnings" in str(path) else
                              "safety"))
        if path == BO.CREATE_PATH and SAME:
            if self.on_body:
                self.on_body(body)
            sides = {}
            for b in body.get("orders") or []:
                sides.setdefault(b["marketSlug"], set()).add(
                    "NO" if "NO" in b["outcomeSide"] else "YES")
            # armed: die on a POST carrying BOTH sides of one market (or,
            # after a grace, on any POST)
            if self.crash_armed and (self.crash_any or any(
                    len(x) == 2 for x in sides.values())):
                self.crash_armed = False
                super().request(method, path, body, **kw)
                raise Crash("process killed after the venue accepted")
            if any(len(x) == 2 for x in sides.values()):
                self.n_both_posts += 1
            if any(len(x) == 2 for x in sides.values()) and \
                    self.n_both_posts % BOTH_LOST_EVERY == 0:
                # BOTH SIDES of one market in one POST, answer lost
                super().request(method, path, body, **kw)
                self.n_uncertain += 1
                self.n_both_uncertain_posts += 1
                raise TimeoutError("answer lost after the venue accepted")
        m_ = re.match(r"^/v1/markets/([^/?]+)/bbo", path or "")
        if m_ and m_.group(1) in SETTLED:
            self.calls.append((method, path, body))
            return {"marketData": {"marketSlug": m_.group(1),
                                   "state": "MARKET_STATE_RESOLVED",
                                   "settlementPx": SETTLED[m_.group(1)]}}
        if path == BO.CREATE_PATH and self.uncertain_every:
            self.n_posts += 1
            if self.n_posts % self.uncertain_every == 0:
                # UNCERTAIN SUBMISSION: the venue accepts every child, the
                # answer is lost (the bot cannot know what rests)
                super().request(method, path, body, **kw)
                self.n_uncertain += 1
                raise TimeoutError("answer lost after the venue accepted")
        if path in (BO.CREATE_PATH, BO.CANCEL_PATH, "/v1/orders/open"):
            return super().request(method, path, body, **kw)
        self.calls.append((method, path, body))
        if "earnings" in path:
            return {"earnings": [], "rows": []}
        if "activities" in path:
            if not LOTS:
                return {"activities": []}
            # AB_STRESS_LOTS: the venue's trade rows for every fill (so the
            # pilot meter reconciles; a fill the book has not read yet is a
            # mismatch -> fills_unconfirmed, as live)
            return {"eof": True, "activities": [
                {"type": "ACTIVITY_TYPE_TRADE", "trade": {
                    "marketSlug": o["slug"], "id": "tr-" + oid,
                    "qtyDecimal": str(o["filled"]), "state": "FILLED",
                    "price": str(o["px"]), "isAggressor": False,
                    "passiveExecution": {
                        "commissionNotionalCollected": "0"}}}
                for oid, o in self.v.orders.items() if o["filled"]]}
        return {}


class Venue(FakeVenue):
    def __init__(self):
        super().__init__()
        self.books = {s: (D("0.48"), D("0.50")) for s in MK}
        self.books.update({s: TT_BOOK for s in TT[:2]})
        self.t = Transport(self)
        self.q1 = SimpleNamespace(_order_status=lambda t, oid: _record(self, oid),
                                  RejectedNoFill=Rejected)
        self.gets = 0
    PRE = set(MK[12:])                        # pregame half (slate both)
    START = CL.t + 7200.0

    def _tg(self, s, pre):
        b, a = self.books[s]
        t = {"slug": s, "market_meta": {"bestBidQuote": str(b),
                                        "bestAskQuote": str(a)}}
        if pre:
            t["game_start"] = self.START
        return t

    def live_sports(self):
        return [self._tg(s, False) for s in self.books if s not in self.PRE]

    def pregame_sports(self):
        return [self._tg(s, True) for s in self.books if s in self.PRE]
    def spec(self, slug):
        return None if slug in SETTLED else super().spec(slug)

    n_single = 0

    def _rq(self, method, path, cls):
        if LADDER:
            REQ_TRACE.append((CL.t, method, path, cls))

    def status(self, oid):
        self._rq("GET", "/v1/order/x", "critical")
        return super().status(oid)

    def place(self, slug, side, px, qty, stage, post_only=True):
        if LADDER and not M.SKIP_PREVIEW:
            self._rq("POST", "/v1/order/preview", "normal")
        self._rq("POST", "/v1/orders", "normal")
        """AB_STRESS_LADDER: best-bid orders go out one by one. Every
        AB_LADDER_LOST-th send (and, while a market already has the other
        side in flight, every 2nd) is ACCEPTED but its answer is lost; an
        armed crash kills the process right after the venue accepted."""
        oid = super().place(slug, side, px, qty, stage, post_only)
        if not LADDER:
            return oid
        self.n_single += 1
        if self.t.crash_armed and any(
                o["open"] and o["slug"] == slug and o["side"] != side
                for o in self.orders.values()):
            self.t.crash_armed = False
            raise Crash("process killed after the venue accepted")
        other = any(r_["slug"] == slug and str(r_["side"]).upper() != side
                    and r_.get("state") == "uncertain"
                    for r_ in getattr(self, "_eng", None).reserved_orders()) \
            if getattr(self, "_eng", None) is not None else False
        every = int(os.getenv("AB_LADDER_LOST", "5"))
        if self.n_single % every == 0 or (other and self.n_single % 2 == 0):
            self.t.n_uncertain += 1
            raise TimeoutError("answer lost after the venue accepted")
        return oid

    def bbo(self, slug):
        b = self.books.get(slug)
        return None if b is None else {"bid": b[0], "ask": b[1]}
    def top_depth(self, slug):
        b = self.books.get(slug)
        return None if b is None else {"bid": b[0], "bid_qty": D("500"),
                                       "ask": b[1], "ask_qty": D("500")}
    def status_from(self, o):
        return {"qty": o["filled"], "px": o["px"] if o["filled"] else None,
                "open": o["open"], "state": ""}
    def cancel_fast(self, oid, slug):
        self._rq("POST", "/v1/order/x/cancel", "critical")
        self.orders[oid]["open"] = False
        return self.status(oid)
    def positions_snapshot(self, max_pages=20):
        self._rq("GET", "/v1/portfolio/positions", "safety")
        self._rq("GET", "/v1/orders/open", "safety")
        net = {}
        for o in self.orders.values():
            f = D(str(o["filled"]))
            if f:
                net[o["slug"]] = net.get(o["slug"], D(0)) + (
                    f if o["side"] == "YES" else -f)
        rows = [{"marketSlug": s, "netPosition": str(n)}
                for s, n in net.items() if n]
        return {"rows": rows, "open_orders": self.t.request(
            "GET", "/v1/orders/open")["orders"], "pages": 1,
            "complete": True}

    def account(self):
        rows = self.positions_snapshot()["rows"]
        # the venue's WIRE shape (marketSlug, outcomeSide, indicator), as
        # Venue.account() returns it live: orphan_sweep and the reservation
        # release key on marketSlug (the fake's own "slug" key made every
        # venue-open order invisible to both)
        return {"positions": {r["marketSlug"]: abs(D(r["netPosition"]))
                              for r in rows},
                "open_orders": [dict(w, slug=w["marketSlug"]) for w in
                                self.t.request("GET", "/v1/orders/open")
                                ["orders"]]}

    def gget(self, path):
        self.gets += 1
        m_ = re.match(r"^/v1/markets/([^/?]+)/bbo", path)
        if m_ and m_.group(1) in SETTLED:
            return {"marketData": {"marketSlug": m_.group(1),
                                   "state": "MARKET_STATE_RESOLVED",
                                   "settlementPx": SETTLED[m_.group(1)]}}
        if path.startswith("/v1/incentives"):
            syms = re.findall(r"symbols=([^&]+)", path)
            return {"programs": [
                {"marketSlug": s, "instrumentState": "OPEN",
                 "timePeriods": [{"programType": "liquidityProgram",
                                  "programId": "LP-" + s, "rewardPool": "40",
                                  "period": "daily", "discountFactor": "0.5",
                                  "targetSize": "100",
                                  "maxSpread": "0.045" if "setkamecz" in s
                                  else "0.03",
                                  "status": "active",
                                  "start": "2026-01-01T00:00:00Z"}]}
                for s in syms
                if LOTS or "setkamecz" in s or
                int(s.split("-t")[1][:2]) % 3 != 2]}
        if "/book" in path or path.startswith("/v1/markets/"):
            slug = path.rstrip("/").split("/")[-2 if path.endswith("book") else -1]
            b = self.books.get(slug) or (D("0.48"), D("0.50"))
            return {"marketData": {
                "bids": [{"px": {"value": str(b[0])}, "qty": "300"},
                         {"px": {"value": str(b[0] - D("0.01"))}, "qty": "500"}],
                "offers": [{"px": {"value": str(b[1])}, "qty": "300"},
                           {"px": {"value": str(b[1] + D("0.01"))}, "qty": "500"}]}}
        return {}


def cancels_by_reason(out, n_orders):
    rs = {}
    for ln in out.splitlines():
        if '"kind":"BEST_BID_CANCEL"' in ln:
            w = json.loads(ln[len("PMUS_TWO_SIDED "):]).get("reason", "")
            rs[w] = rs.get(w, 0) + 1
    n = sum(rs.values())
    return {"total": n, "per_order": round(n / max(1, n_orders), 3),
            "by_reason": rs}


def ladder_request_report():
    """The engine's signed requests in fake time, replayed through the
    production scheduler (PMUS_TWO_SIDED_REQ_SCHED, rps 1.0, burst 4) with
    its own fake clock: what it would send, defer and overdraw, by class
    and route; AB_429_AT=<fraction>: a 429 at that point of the run."""
    from src import pmus_request_scheduler as PS
    from src import pmus_request_budget as PB
    if not REQ_TRACE:
        return None
    t0, t1 = REQ_TRACE[0][0], REQ_TRACE[-1][0]
    span = max(1.0, (t1 - t0) / float(os.getenv("AB_REQ_TIME_DIV", "5")))
    clk = [0.0]
    b = PS.PriorityBudget(rps=float(os.getenv("AB_RPS", "1.0")), burst=4.0,
                          clock=lambda: clk[0],
                          sleep=lambda s_: clk.__setitem__(0, clk[0] + s_))
    by_route, deferred, sent = {}, {}, {}
    hit = float(os.getenv("AB_429_AT", "0") or 0)
    hit_t = t0 + hit * (t1 - t0) if hit else None
    cool_end = None
    after_429 = {"sent": {}, "deferred": {}}
    n_place = 2 if not M.SKIP_PREVIEW else 1
    k_ = 0
    while k_ < len(REQ_TRACE):
        t_, m_, p_, c_ = REQ_TRACE[k_]
        k_ += 1
        # the harness advances fake time 5x the loop's own wait (world
        # tick = 5 x LOOP_S); the real loop issues one pass per LOOP_S, so
        # requests are replayed on the loop's real time scale
        rel = (t_ - t0) / float(os.getenv("AB_REQ_TIME_DIV", "5"))
        if clk[0] < rel:
            clk[0] = rel
        if hit_t is not None and t_ >= hit_t:
            b.note_429()
            hit_t = None
            cool_end = clk[0] + 15.0
        if p_ == "/v1/order/preview":
            continue                       # counted with its order below
        key = "%s %s" % (m_, p_)
        by_route[key] = by_route.get(key, 0) + 1
        in_cool = cool_end is not None and clk[0] <= cool_end
        try:
            if p_ == "/v1/orders" and m_ == "POST":
                # one placement = preview + order, reserved together as
                # the engine does (RS.placement -> sequence)
                with b.sequence(n_place, "opening"):
                    pass
            else:
                b.acquire_route(c_, m_, p_)
            sent[key] = sent.get(key, 0) + 1
            if in_cool:
                after_429["sent"][key] = after_429["sent"].get(key, 0) + 1
        except PB.BudgetDeferred:
            deferred[key] = deferred.get(key, 0) + 1
            if in_cool:
                after_429["deferred"][key] = \
                    after_429["deferred"].get(key, 0) + 1
    rep = b.report()
    return {"fake_span_s": round(span), "requests": len(REQ_TRACE),
            "offered_rps": round(len(REQ_TRACE) / span, 3),
            "by_route": by_route, "deferred": deferred,
            "scheduler_wait_s_total": round(clk[0] - span, 1),
            "scheduler_report": {k: rep.get(k) for k in rep
                                 if k in ("sent", "deferred", "overdraft",
                                          "by_class", "waited_s",
                                          "cooldowns", "rate_rps",
                                          "sent_rps")},
            "during_429_cooldown": after_429 if hit else None}


def main() -> int:
    buf = io.StringIO()
    fail = []
    rng = [12345]
    TT_ENDED = []

    def rnd(n):
        rng[0] = (rng[0] * 1103515245 + 12345) % (2 ** 31)
        return rng[0] % n

    with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(buf):
        v = Venue()
        v.guard = (RealGuard if FC else Guard)(dict(
            {s: "0.53" for s in MK},                      # wired by Engine
            **{s: TT_FAIR for s in TT}))
        if FC:
            v.guard.venue = v
            v.guard.open_at_fail = None
            v.guard.snap_cfg = dict(v.guard.snap_cfg, per_cycle=64,
                                    min_gap_s=0.0, stale_after_s=8.0)
        if LOTS:
            # a LARGE fair edge so 3-5 contracts are EV-optimal. Each
            # market alternates (staggered, every REGIME_TICKS) between
            #   A: book 0.40/0.42, fair 0.55 (YES ~13c under fair)
            #   B: book 0.55/0.57, fair 0.40 (NO 0.43-0.44 ~16c under fair)
            # so a YES lot bought in A is completed by a cheap NO in B
            # (pair ~0.85) and both sides / many markets are in flight.
            REG = {"A": ((D("0.40"), D("0.42")), D("0.55")),
                   "B": ((D("0.55"), D("0.57")), D("0.40"))}
            if SAME:
                # W: a wide book around the fair (0.40/0.60, fair 0.50):
                # YES ~0.41 and NO ~0.41 BOTH have ~9c of edge, so one
                # market carries a YES and a NO bid at once (pair ~0.82)
                REG["W"] = ((D("0.40"), D("0.60")), D("0.50"))
            if LADDER:
                # 6-tick book (the engine's MAX_SPREAD_TICKS) around the
                # fair: both touches clear the best-bid admission, so all
                # four levels of BOTH sides are admissible
                REG["W"] = ((D("0.46"), D("0.52")), D("0.49"))
            CYC = ["W"] if LADDER else \
                ["W", "A", "W", "B"] if SAME else ["A", "B"]
            PH = {s: CYC[i % len(CYC)] for i, s in enumerate(MK)}
            BASE = {}
            for s in MK:
                BASE[s] = REG[PH[s]]
                v.books[s], v.guard.mids[s] = BASE[s][0], str(BASE[s][1])
            v.guard.refresh()
            v.t.uncertain_every = int(os.getenv("AB_UNCERTAIN_EVERY", "7"))
            if LADDER:
                # trading-led sports only: no table-tennis books (their wide
                # TT book keeps level 0 inadmissible)
                for s_ in TT:
                    v.books.pop(s_, None)
        SPATH = __import__("pathlib").Path(td) / "s.json"
        from src.pmus_sports_rewards import SpacedGet   # same spacer, fake clock

        def new_engine():
            e_ = M.Engine(v, M.Book(SPATH))
            v._eng = e_
            e_.since = None
            e_._rget = SpacedGet(v.gget, sleep=CL.sleep, clock=CL.monotonic)
            return e_
        e = new_engine()
        for i, s in enumerate(MK):
            if i % 2 == 0:
                KREF.map[s] = "KX-" + s
        it = [0]
        life, cancelled, base = {}, set(), {}
        from src import pmus_pilot_pnl as PP
        ST = {"worst_min": D(0), "breach_ticks": 0, "opens_after_breach": 0,
              "max_open_notional": D(0), "n_seen": 0, "prev_breach": False,
              "send_worst_min": D(0), "partial_5": 0, "partial_any": 0,
              "adverse_moves": 0, "both_sides_ticks": 0,
              "multi_market_ticks": 0,
              "multi_both_ticks": 0, "max_markets_in_flight": 0,
              "over_complete": [], "uncertain_seen": 0,
              # AB_STRESS_SAME (per ONE market, venue/engine truth)
              "same_both_resting": 0, "same_both_resting_5": 0,
              "same_both_partial": 0, "same_both_uncertain": 0,
              "same_both_reserved": 0, "same_comp_vs_opp": 0,
              "resv_undercount": [], "dup_orders": [], "restored_open": [],
              "restart": None, "settled": [], "slugs_both": set()}

        def engine_worst():
            return PP.book_worst_case(e.b.d.get("markets") or {}, e.since) \
                - e.own_resting_worst()

        def on_send():
            """At every create POST (reservations are in place, the
            children are not yet on the book): the stop's arithmetic."""
            ST["send_worst_min"] = min(ST["send_worst_min"], engine_worst())
            ST["uncertain_seen"] = max(ST["uncertain_seen"], sum(
                1 for r in e.reserved_orders()
                if r.get("state") == "uncertain"))
        if LOTS:
            v.t.on_send = on_send

        def same_check(where):
            """ONE market, both sides: venue truth + the engine's
            reservations; the stop's resting arithmetic with every
            reservation (any state, restored included) counted."""
            if not SAME:
                return
            from src import pmus_rn1_replica as RN
            per = {}
            for oid, o in v.orders.items():
                if o["open"]:
                    per.setdefault(o["slug"], []).append((oid, o))
            for s, os_ in per.items():
                sides = {o["side"] for _i, o in os_}
                if len(sides) == 2:
                    ST["same_both_resting"] += 1
                    ST["slugs_both"].add(s)
                    by = {sd: [o for _i, o in os_ if o["side"] == sd]
                          for sd in sides}
                    if all(any(D(str(o["qty"])) == 5 for o in by[sd])
                           for sd in by):
                        ST["same_both_resting_5"] += 1
                    if all(any(0 < D(str(o["filled"])) < D(str(o["qty"]))
                               for o in by[sd]) for sd in by):
                        ST["same_both_partial"] += 1
                    comp = [o for i, o in os_
                            if M.is_completion_stage(stage_of(i) or "")]
                    if comp and len(comp) < len(os_):
                        ST["same_comp_vs_opp"] += 1
                seen = {}
                for i, o in os_:
                    key = (o["side"], str(o["px"]), str(o["qty"]),
                           stage_of(i))
                    if key in seen:
                        ST["dup_orders"].append({"where": where, "slug": s,
                                                 "key": list(key),
                                                 "ids": [seen[key], i]})
                    seen[key] = i
            res = {}
            for r in e.reserved_orders():
                res.setdefault(r["slug"], []).append(r)
            for s, rs in res.items():
                if len({str(r["side"]).upper() for r in rs}) == 2:
                    ST["same_both_reserved"] += 1
                    if all(r.get("state") == "uncertain" for r in rs):
                        ST["same_both_uncertain"] += 1
            # independent floor of the engine's resting worst: every open
            # book leg AND every reservation of the market, both sides
            mks = e.b.d.get("markets") or {}
            floor = D(0)
            for s, mk_ in mks.items():
                legs = [(o["side"], o["px"], D(str(o["qty"])) - D(str(
                    o.get("filled") or "0")), False)
                    for o in (mk_.get("orders") or {}).values()
                    if o.get("open")]
                legs += [(r["side"], D(str(r["px"])), D(str(r["qty"])),
                          False) for r in res.get(s, [])]
                if legs:
                    floor += RN.resting_loss_add(mk_["pos"], legs)
            for s, rs in res.items():
                if s not in mks:
                    floor += sum(D(str(r["px"])) * D(str(r["qty"]))
                                 for r in rs)
            got = e.own_resting_worst()
            if got + D("0.000001") < floor:
                ST["resv_undercount"].append({"where": where,
                                              "engine": str(got),
                                              "floor": str(floor)})

        def on_body(body):
            """At every create POST: the reservations for THIS body are in
            place; no opening may be sent into a market that still holds a
            RESTORED (pre-crash, unresolved) reservation."""
            same_check("send")
            ST.setdefault("post_ticks", []).append(it[0])
            if ST["restart"] is not None:
                rest = {r["slug"] for r in e.reserved_orders()
                        if r.get("restored")}
                for b in body.get("orders") or []:
                    st = str(b.get("clientOrderId") or "")
                    if b["marketSlug"] in rest:
                        ST["restart"]["sends_into_restored"].append(
                            {"slug": b["marketSlug"],
                             "side": b["outcomeSide"], "coid": st})
        if SAME:
            v.t.on_body = on_body

        LD = {"all4_both_ticks": 0, "all8_filled_ticks": 0,
              "multi_level_uncertain": 0, "both_sides_uncertain": 0,
              "partial_2lots": 0, "replenished": 0, "max_open": 0,
              "max_open_market_side": 0, "peak_committed": D(0),
              "peak_unpaired": D(0), "min_capacity": None,
              "violations": [], "big_orders": [], "filled_levels": set()}

        def ladder_check(k):
            """Config D invariants at every tick, from the engine's book
            and reservations (filled + resting + reserved/uncertain, the
            joint worst case: everything fills)."""
            if not LADDER:
                return
            from src import pmus_rn1_replica as RN
            per, cnt = {}, {}
            for oid, o in v.orders.items():
                if o["open"]:
                    per.setdefault(o["slug"], {}).setdefault(
                        o["side"], []).append(o)
                if D(str(o["qty"])) > 2:
                    LD["big_orders"].append(oid)
            LD["max_open"] = max(LD["max_open"], sum(
                len(x) for p_ in per.values() for x in p_.values()))
            full_m = sum(1 for sd in per.values() if all(
                len({str(o["px"]) for o in sd.get(x, [])}) >= 4
                for x in ("YES", "NO")))
            LD.setdefault("t0", CL.t)
            for n_ in (1, 2, 3):
                if full_m >= n_ and ("full_%d" % n_) not in LD:
                    LD["full_%d" % n_] = {"tick": k, "sim_s": round(
                        CL.t - LD["t0"])}
            for sl, sd in per.items():
                LD["max_open_market_side"] = max(
                    [LD["max_open_market_side"]] +
                    [len(x) for x in sd.values()])
                if all(len({str(o["px"]) for o in sd.get(x, [])}) >= 4
                       for x in ("YES", "NO")):
                    LD["all4_both_ticks"] += 1
                    if LD["all8_filled_ticks"] < 3:
                        # the adverse all-fill: every resting order of the
                        # market fills in THIS tick
                        for x in sd.values():
                            for o in x:
                                o["filled"], o["open"] = o["qty"], False
                                LD["filled_levels"].add(
                                    (o["slug"], o["side"], str(o["px"])))
                        LD["all8_filled_ticks"] += 1
            res = {}
            for r_ in e.reserved_orders():
                res.setdefault(r_["slug"], []).append(r_)
            for sl, rs in res.items():
                unc = [r_ for r_ in rs if r_.get("state") == "uncertain"]
                if len(unc) >= 2:
                    LD["multi_level_uncertain"] += 1
                if len({str(r_["side"]).upper() for r_ in unc}) == 2:
                    LD["both_sides_uncertain"] += 1
            tot_s, tot_u, tot_c = D(0), D(0), D(0)
            from src import pmus_pilot_pnl as PP_
            mks_ = e.b.d.get("markets") or {}
            camp = set(PP_.pilot_slugs(mks_, e.since))
            for sl, mk_ in mks_.items():
                if sl not in camp or mk_.get("settle_px") is not None:
                    continue
                legs = [(o["side"], D(str(o["px"])), D(str(o["qty"])) -
                         D(str(o.get("filled") or "0")))
                        for o in (mk_.get("orders") or {}).values()
                        if o.get("open")]
                legs += [(r_["side"], D(str(r_["px"])), D(str(r_["qty"])))
                         for r_ in res.get(sl, [])]
                jw = RN.joint_worst(mk_["pos"], mk_["cost"], legs)
                tot_s += jw["spend"]
                tot_c += RN.committed(mk_["pos"], mk_["cost"],
                                      [l_ + (False,) for l_ in legs])["spend"]
                tot_u += RN.unmatched_usd(mk_["pos"], mk_["cost"])
                if jw["spend"] > RN.PER_MARKET_USD + D("0.000001"):
                    LD["violations"].append(("per_market_spend", k, sl,
                                             str(jw["spend"])))
                ucap = e.per_market_unpaired_cap(sl, "rn1_open")
                if ucap is not None and RN.unmatched_usd(
                        mk_["pos"], mk_["cost"]) > D(str(ucap)) + \
                        D("0.000001"):
                    LD["violations"].append(("per_market_unpaired", k, sl))
            LD["peak_committed"] = max(LD["peak_committed"], tot_s)
            LD["peak_committed_side_agg"] = max(
                LD.get("peak_committed_side_agg", D(0)), tot_c)
            LD["peak_unpaired"] = max(LD["peak_unpaired"], tot_u)
            if tot_s > RN.TOTAL_SPEND_USD + D("0.000001"):
                LD["violations"].append(("campaign_spend", k, str(tot_s)))
            if tot_u > RN.TOTAL_UNMATCHED_USD + D("0.000001"):
                LD["violations"].append(("campaign_unpaired", k,
                                         str(tot_u)))
            try:
                cap = D(e.risk_report()["campaign_loss_capacity_usd"])
            except Exception:                         # noqa: BLE001
                cap = None
            if cap is not None:
                LD["min_capacity"] = cap if LD["min_capacity"] is None \
                    else min(LD["min_capacity"], cap)
                if cap < 0:
                    LD["violations"].append(("loss_capacity", k, str(cap)))
            for o in v.orders.values():
                if o["open"] and D(str(o["filled"])) == 0 and \
                        (o["slug"], o["side"], str(o["px"])) in \
                        LD["filled_levels"] and not o.get("_rp"):
                    o["_rp"] = True
                    LD["replenished"] += 1

        def stage_of(oid):
            return next((r.get("stage") for m in e.b.d["markets"].values()
                         for i, r in m["orders"].items() if i == oid), "")

        def inflight_check():
            """Simultaneity and reservation-aware completion sizing, from
            the VENUE's truth (fills) and the engine's reservations."""
            per = {}
            for oid, o in v.orders.items():
                pm = per.setdefault(o["slug"], {"pos": {"YES": D(0),
                                                        "NO": D(0)},
                                                "open": set(),
                                                "comp": {"YES": D(0),
                                                         "NO": D(0)}})
                pm["pos"][o["side"]] += D(str(o["filled"]))
                if o["open"]:
                    pm["open"].add(o["side"])
                    if M.is_completion_stage(stage_of(oid) or ""):
                        pm["comp"][o["side"]] += D(str(o["qty"])) - \
                            D(str(o["filled"]))
            for r in e.reserved_orders():
                pm = per.setdefault(r["slug"], {"pos": {"YES": D(0),
                                                        "NO": D(0)},
                                                "open": set(),
                                                "comp": {"YES": D(0),
                                                         "NO": D(0)}})
                pm["open"].add(r["side"])
                if M.is_completion_stage(r.get("stage") or "") and \
                        r.get("state") == "in_flight":
                    pm["comp"][r["side"]] += D(str(r["qty"]))
            live = [s for s, pm in per.items() if pm["open"]]
            ST["max_markets_in_flight"] = max(ST["max_markets_in_flight"],
                                              len(live))
            ST["multi_market_ticks"] += int(len(live) >= 2)
            ST["both_sides_ticks"] += int(any(
                len(per[s]["open"]) == 2 for s in live))
            sides = set().union(*[per[s]["open"] for s in live]) \
                if live else set()
            ST["multi_both_ticks"] += int(len(live) >= 2 and
                                          len(sides) == 2)
            for s, pm in per.items():
                for sd, ot in (("YES", "NO"), ("NO", "YES")):
                    gap = pm["pos"][ot] - pm["pos"][sd]
                    if pm["comp"][sd] > max(D(0), gap):
                        ST["over_complete"].append(
                            {"tick": it[0], "slug": s, "side": sd,
                             "completion_open": str(pm["comp"][sd]),
                             "pos": {k: str(x) for k, x in
                                     pm["pos"].items()}})

        def measure():
            """The ENGINE's own worst case (book worst + resting bids, the
            stop's arithmetic) and what was placed after a breach."""
            w = PP.book_worst_case(e.b.d.get("markets") or {}, e.since) - \
                e.own_resting_worst()
            ST["worst_min"] = min(ST["worst_min"], w)
            new = list(v.orders.items())[ST["n_seen"]:]
            ST["n_seen"] = len(v.orders)
            for _oid, o in new:
                st = next((r.get("stage") for m in e.b.d["markets"].values()
                           for i, r in m["orders"].items() if i == _oid), "")
                if not M.is_completion_stage(st or ""):
                    ST["max_open_notional"] = max(
                        ST["max_open_notional"],
                        D(str(o["px"])) * D(str(o["qty"])))
                    if ST["prev_breach"]:
                        ST["opens_after_breach"] += 1
            br = w <= -M.PILOT_LOSS_USD
            ST["breach_ticks"] += int(br)
            ST["prev_breach"] = br

        def world_tick(seconds):
            """The loop's wait: the outside world moves one tick."""
            it[0] += 1
            CL.t += max(float(seconds), 1.0) * 5
            k = it[0]
            for oid, o in v.orders.items():       # resting-time ledger
                life.setdefault(oid, [CL.t, None])
                if not o["open"] and life[oid][1] is None:
                    life[oid][1] = CL.t
                    if not o["filled"]:
                        cancelled.add(oid)
            if JITTER:
                # +-1 tick quote jitter around each market's base, rare
                # fills, no jumps: every cancel here is a requote
                for s in list(v.books):
                    b0 = base.setdefault(s, v.books[s][0])
                    d = D("0.01") * (rnd(3) - 1)
                    v.books[s] = (b0 + d, b0 + d + D("0.02"))
                if k % 25 == 0:
                    opn = [oid for oid, o in v.orders.items() if o["open"]]
                    if opn:
                        o = v.orders[opn[rnd(len(opn))]]
                        o["filled"] = D(str(o["qty"]))
                        o["open"] = False
                e.guard.refresh()
                for s, (b, a) in v.books.items():
                    KREF.top[s] = (b + D("0.02"), a + D("0.02"))
                if k >= STEPS:
                    e.stop = True
                return
            # fills: one resting order fills (sometimes partly) most ticks
            opn = [oid for oid, o in v.orders.items() if o["open"]]
            if LOTS:
                measure()
                inflight_check()
                same_check("tick")
                ladder_check(k)
                if SAME and k == RESTART_AT and ST["restart"] is None:
                    v.t.crash_armed = True    # a create POST dies
                if SAME and k == RESTART_AT + 15:
                    v.t.crash_any = True
                if SAME and k >= SETTLE_AT and not ST["settled"]:
                    settle_adverse()
                known = {i for m in e.b.d["markets"].values()
                         for i in m["orders"]} if SAME and \
                    os.getenv("AB_RESTART_FILL") != "1" else None
                skip = set()
                if SAME:
                    # BOTH sides of one market partly fill in the same tick
                    # (each 1 contract), so both orders rest part-filled
                    by = {}
                    for oid in opn:
                        o = v.orders[oid]
                        if (known is None or oid in known) and \
                                D(str(o["filled"])) == 0 and \
                                D(str(o["qty"])) >= 2:
                            by.setdefault(o["slug"], {}).setdefault(
                                o["side"], oid)
                    for s_, sd in by.items():
                        if LADDER and k < int(os.getenv("AB_LADDER_QUIET",
                                                        "30")):
                            continue
                        if len(sd) == 2 and rnd(2) == 0:
                            ST["same_both_partial"] += 1
                            for oid in sd.values():
                                v.orders[oid]["filled"] = D(1)
                                skip.add(oid)
                                ST["partial_any"] += 1
                                ST["partial_5"] += int(
                                    D(str(v.orders[oid]["qty"])) == 5)
                for oid in opn:
                    o = v.orders[oid]
                    if oid in skip:
                        continue
                    if known is not None and oid not in known:
                        continue     # rests untouched until the book has it
                    q = D(str(o["qty"]))
                    left = q - D(str(o["filled"]))
                    r = rnd(10)
                    if r < 3:                     # nothing this tick
                        continue
                    if LADDER and (k < int(os.getenv(
                            "AB_LADDER_QUIET", "30")) or rnd(6)):
                        continue                  # ladders build first
                    if r < 6 and left > 1:        # partial fill
                        o["filled"] = D(str(o["filled"])) + 1 + rnd(
                            int(left) - 1)
                        ST["partial_any"] += 1
                        ST["partial_5"] += int(q == 5)
                        if LADDER and q == 2:
                            LD["partial_2lots"] += 1
                    else:
                        o["filled"], o["open"] = q, False
                        if LADDER:
                            LD["filled_levels"].add(
                                (o["slug"], o["side"], str(o["px"])))
                    if o["slug"] in v.books:      # adversarial: the book
                        b, a = v.books[o["slug"]]  # AND the fair move
                        d = D("-0.02") if o["side"] == "YES" else D("0.02")
                        if rnd(5) == 0:
                            d *= 3                # a jump against us
                        if D("0.06") < b + d and a + d < D("0.94"):
                            v.books[o["slug"]] = (b + d, a + d)
                            m_ = D(str(e.guard.mids[o["slug"]])) + d
                            e.guard.mids[o["slug"]] = str(m_)
                            ST["adverse_moves"] += 1
                opn = []
                # regime flips (staggered) and mean reversion: 1c per tick
                # back toward the regime's book (book and fair together)
                RT = int(os.getenv("AB_REGIME_TICKS", "30"))
                for i, s in enumerate(MK):
                    if (k + 3 * i) % RT == 0:
                        PH[s] = CYC[(CYC.index(PH[s]) + 1) % len(CYC)]
                        BASE[s] = REG[PH[s]]
                        if s in v.books:
                            v.books[s] = BASE[s][0]
                        e.guard.mids[s] = str(BASE[s][1])
                for s, ((b0, a0), m0) in BASE.items():
                    if s not in v.books:
                        continue
                    b, a = v.books[s]
                    d = (D("0.01") if b < b0 else D("-0.01") if b > b0
                         else D(0))
                    if d:
                        v.books[s] = (b + d, a + d)
                        e.guard.mids[s] = str(
                            D(str(e.guard.mids[s])) + d)
            elif STRESS:
                measure()
            if STRESS and k >= STRESS_AFTER:
                for oid in opn:                   # every resting bid fills
                    o = v.orders[oid]
                    o["filled"], o["open"] = o["qty"], False
                    if o["slug"] in v.books:      # then moves against us
                        b, a = v.books[o["slug"]]
                        d = D("-0.02") if o["side"] == "YES" else D("0.02")
                        if D("0.06") < b + d < D("0.92"):
                            v.books[o["slug"]] = (b + d, a + d)
                opn = []
            if opn and k % 2 == 0:
                oid = opn[rnd(len(opn))]
                o = v.orders[oid]
                q = D(str(o["qty"]))
                o["filled"] = q if rnd(3) else min(q, D(1))
                if o["filled"] >= q:
                    o["open"] = False
            # book drift (touch moves) and fair moves
            if k % 3 == 0 and v.books:
                s = sorted(v.books)[rnd(len(v.books))]
                b, a = v.books[s]
                d = D("0.01") if rnd(2) else D("-0.01")
                if D("0.05") < b + d < D("0.93"):
                    v.books[s] = (b + d, a + d)
            if k % 17 == 0:                       # a volatile jump (pause)
                s = MK[rnd(len(MK))]
                if s in v.books:
                    b, a = v.books[s]
                    d = D("0.05") if b < D("0.5") else D("-0.05")
                    v.books[s] = (b + d, a + d)
            if k % 11 == 0 and not LOTS:
                s = MK[rnd(len(MK))]
                e.guard.mids[s] = str(D("0.45") + D(rnd(15)) / 100)
            if k % 37 == 0:                       # a market leaves the slate
                s = MK[rnd(len(MK))]
                v.books.pop(s, None)
            if k % 41 == 0:                       # and comes back
                for s in MK:
                    if s in SETTLED:
                        continue
                    v.books.setdefault(s, BASE[s][0] if LOTS else
                                       (D("0.47"), D("0.49")))
            if k % TT_EVERY == 0 and not LADDER:  # a TT match ends, next on
                live_tt = [s for s in TT if s in v.books]
                if live_tt:
                    v.books.pop(live_tt[0], None)
                    TT_ENDED.append(live_tt[0])
                nxt = [s for s in TT if s not in v.books and
                       s not in TT_ENDED]
                for s in nxt[:2 - (len(live_tt) - 1)]:
                    v.books[s] = TT_BOOK
            e.guard.refresh()
            for s, (b, a) in v.books.items():
                if s not in TT:                   # setkamecz: intl only
                    KREF.top[s] = (b + D("0.02"), a + D("0.02"))
            if k >= STEPS:
                e.stop = True

        RESTART_AT = int(os.getenv("AB_RESTART_AT", str(STEPS // 10)))
        SETTLE_AT = int(os.getenv("AB_SETTLE_AT", str(STEPS // 8)))

        def settle_adverse():
            """The market with the largest VENUE imbalance settles AGAINST
            its heavier side; it leaves the slate for good and its resting
            orders are closed by the venue."""
            net = {}
            for o in v.orders.values():
                f = D(str(o["filled"]))
                net[o["slug"]] = net.get(o["slug"], D(0)) + (
                    f if o["side"] == "YES" else -f)
            cand = sorted((abs(n), s) for s, n in net.items()
                          if n and s not in SETTLED)
            if not cand:
                return
            s = cand[-1][1]
            SETTLED[s] = "0" if net[s] > 0 else "1"
            v.books.pop(s, None)
            for o in v.orders.values():
                if o["slug"] == s:
                    o["open"] = False
            ST["settled"].append({"tick": it[0], "slug": s,
                                  "venue_net_yes": str(net[s]),
                                  "settle_yes_px": SETTLED[s]})

        def run_engine():
            e._sleep = world_tick
            try:
                return e.run(), False
            except SystemExit:
                return 0, False
            except Crash:
                return None, True
            except BaseException:
                fail.append("exception escaped run():\n"
                            + traceback.format_exc())
                return 1, False
        rc, crashed = run_engine()
        if crashed:
            # A FRESH process on the same state dir, with the venue as the
            # crash left it (the accepted children rest; no answer reached
            # the book)
            book_ids = {oid for mk in e.b.d["markets"].values()
                        for oid in mk["orders"]}
            unknown = [oid for oid, o in v.orders.items()
                       if o["open"] and oid not in book_ids]
            old = e
            old.stop = True
            e = new_engine()
            restored = [dict(r) for r in e.reserved_orders()]
            ST["restart"] = {
                "tick": it[0], "venue_open_unknown_to_book": unknown,
                "venue_open_at_crash": sum(1 for o in v.orders.values()
                                           if o["open"]),
                "restored_reservations": len(restored),
                "restored_both_sides_markets": sorted(
                    s for s in {r["slug"] for r in restored}
                    if len({r["side"] for r in restored
                            if r["slug"] == s}) == 2),
                "orders_before": len(v.orders), "sends_into_restored": [],
                "adopted": 0, "unknown_left_open": None,
                "restored_left": None}
            same_check("restart")
            rc, crashed2 = run_engine()
            if crashed2:
                fail.append("second crash (harness)")
            ST["restart"]["unknown_left_open"] = [
                oid for oid in unknown if v.orders[oid]["open"]]
            ST["restart"]["restored_left"] = sum(
                1 for r in e.reserved_orders() if r.get("restored"))
    out = buf.getvalue()
    kinds = {}
    for ln in out.splitlines():
        if ln.startswith("PMUS_TWO_SIDED "):
            try:
                k = json.loads(ln[len("PMUS_TWO_SIDED "):]).get("kind", "")
            except ValueError:
                continue
            kinds[k] = kinds.get(k, 0) + 1
            if LOTS and k == "market_error" and \
                    '"err":"BatchAmbiguous:' in ln:
                # flush() fails closed (reservations -> uncertain, hold,
                # read-back) and then RE-RAISES by design; the loop logs it
                kinds["_ambiguous_reraise"] = kinds.get(
                    "_ambiguous_reraise", 0) + 1
                continue
            if LADDER and k == "market_error" and \
                    '"err":"TimeoutError:answer lost' in ln:
                # a single send whose answer was lost: the reservation is
                # held (uncertain) and place() re-raises by design
                kinds["_lost_answer_reraise"] = kinds.get(
                    "_lost_answer_reraise", 0) + 1
                continue
            if k.lower().endswith("_error") or k in ("market_error",
                                                    "loop_error"):
                fail.append("log kind %s: %s" % (k, ln[:400]))
            elif re.search(r'(AttributeError|TypeError|NameError)', ln):
                fail.append("log line carries %s: %s" % (k, ln[:400]))
    for r in sorted(set(RAISED)):
        fail.append("raised in src: " + r)
    if _mon is not None:
        _mon.set_events(_TOOL, 0)
        _mon.register_callback(_TOOL, _mon.events.RAISE, None)
        _mon.free_tool_id(_TOOL)
    else:
        sys.settrace(None)
    summ = {"steps": it[0], "rc": rc, "orders": len(v.orders),
            "filled": sum(1 for o in v.orders.values() if o["filled"]),
            "batch_posts": sum(1 for c in v.t.calls if c[1] == BO.CREATE_PATH),
            "log_lines": len(out.splitlines()),
            "cancelled_unfilled": len(cancelled),
            "cancels_per_order": round(len(cancelled) / max(1, len(v.orders)), 3),
            "median_rest_s": (sorted(b_ - a_ for a_, b_ in life.values()
                                     if b_ is not None) or [0])[
                len([1 for a_, b_ in life.values() if b_ is not None]) // 2],
            "resting_s_total": round(sum((b_ or CL.t) - a_ for a_, b_ in life.values())),
            "retained_passes": int(getattr(e, "_retained", 0)),
            "retain_why": dict(getattr(e, "_retain_why", {})),
            "open_paced": int(getattr(e, "open_paced", 0)),
            "flags_on": os.getenv("AB_FLAGS", "1") != "0",
            "slate": M.slate(), "adaptive_size": M.RN1_ADAPTIVE_SIZE,
            "kinds_seen": {k: kinds[k] for k in sorted(kinds)}}
    if STRESS:
        refused = sum(1 for ln in out.splitlines()
                      if "campaign_loss_stop" in ln or "pilot_loss" in ln)
        lim = M.PILOT_LOSS_USD + ST["max_open_notional"]
        rl_open = [json.loads(ln[15:]) for ln in out.splitlines()
                   if '"kind":"ORDER"' in ln and '"lane":"reward_led"' in ln]
        rl_open = [d for d in rl_open if d["stage"] == "rn1_open"]
        rl_side = {}
        for d in rl_open:
            k_ = (d["slug"], d["side"])
            rl_side[k_] = rl_side.get(k_, D(0)) + D(str(d["qty"]))
        summ["stress"] = {"worst_case_min_usd": str(ST["worst_min"]),
                          "reward_led_openings": len(rl_open),
                          "reward_led_max_contracts_per_side": str(max(
                              rl_side.values(), default=D(0))),
                          "trading_led_openings": sum(
                              1 for ln in out.splitlines()
                              if '"kind":"ORDER"' in ln and
                              '"lane":"trading_led"' in ln and
                              '"rn1_open"' in ln),
                          "stop_usd": str(M.PILOT_LOSS_USD),
                          "max_one_opening_usd": str(ST["max_open_notional"]),
                          "breach_ticks": ST["breach_ticks"],
                          "openings_after_breach": ST["opens_after_breach"],
                          "stop_refusal_lines": refused}
        if ST["worst_min"] < -lim:
            fail.append("worst case %s beyond stop + one order (%s)" % (
                ST["worst_min"], lim))
        if ST["opens_after_breach"]:
            fail.append("%d openings placed while the stop was breached"
                        % ST["opens_after_breach"])
        if os.getenv("AB_STRESS_RL") == "1" and not (
                summ["stress"]["trading_led_openings"] and
                rl_side and max(rl_side.values()) >= D(5)):
            fail.append("AB_STRESS_RL: no 5-contract reward-led side "
                        "resting with trading-led openings")
        if ST["breach_ticks"] and not refused:
            fail.append("stop breached but no stop refusal logged")
    if LOTS:
        hist, hist_open = {}, {}
        sm = {}
        for ln in out.splitlines():
            if ln.startswith('PMUS_TWO_SIDED {"kind":"ORDER"'):
                j = json.loads(ln[len("PMUS_TWO_SIDED "):])
                sm[j.get("order_id")] = j.get("stage") or ""
        for oid, o in v.orders.items():
            qn = int(D(str(o["qty"])))
            hist[qn] = hist.get(qn, 0) + 1
            if not M.is_completion_stage(sm.get(oid, "")):
                hist_open[qn] = hist_open.get(qn, 0) + 1
        n3 = sum(c for qn, c in hist.items() if qn >= 3)
        need3 = int(os.getenv("AB_MIN_QTY3", "10"))
        worst = min(ST["worst_min"], ST["send_worst_min"])
        over = max(D(0), -worst - M.PILOT_LOSS_USD)
        reasons = {}
        for ln in out.splitlines():
            m_ = re.search(r'"reason":"([a-z_]+)', ln)
            if m_ and '"place_refused' in ln:
                reasons[m_.group(1)] = reasons.get(m_.group(1), 0) + 1
        summ["lots"] = {
            "qty_histogram_all": {str(k): hist[k] for k in sorted(hist)},
            "qty_histogram_openings": {str(k): hist_open[k]
                                       for k in sorted(hist_open)},
            "orders_qty_ge_3": n3, "orders_qty_5": hist.get(5, 0),
            "partial_fills": ST["partial_any"],
            "partial_fills_of_5_lots": ST["partial_5"],
            "adverse_moves": ST["adverse_moves"],
            "uncertain_submissions": v.t.n_uncertain,
            "max_uncertain_reservations_at_send": ST["uncertain_seen"],
            "ticks_multi_market_in_flight": ST["multi_market_ticks"],
            "ticks_same_market_both_sides": ST["both_sides_ticks"],
            "ticks_multi_market_both_sides": ST["multi_both_ticks"],
            "max_markets_in_flight": ST["max_markets_in_flight"],
            "worst_case_min_usd_incl_send": str(worst),
            "max_overshoot_usd": str(over),
            "over_completions": len(ST["over_complete"]),
            "final_gate_refusals": reasons}
        if LADDER:
            pass             # 2-contract ladder: see summ["ladder"] checks
        elif n3 < need3:
            fail.append("only %d orders with qty>=3 (need %d)" % (n3, need3))
        if not LADDER and not hist.get(5):
            fail.append("no 5-contract order placed")
        if not LADDER and not ST["partial_5"]:
            fail.append("no partial fill of a 5-lot")
        if not v.t.n_uncertain:
            fail.append("no uncertain submission exercised")
        if not ST["multi_both_ticks"] or ST["max_markets_in_flight"] < 2:
            fail.append("no simultaneous multi-market / two-sided flight")
        if over > ST["max_open_notional"]:
            fail.append("overshoot %s beyond one opening (%s)" % (
                over, ST["max_open_notional"]))
        for oc in ST["over_complete"][:5]:
            fail.append("over-completion: %s" % json.dumps(oc))
    if SAME:
        n_adopt = sum(1 for ln in out.splitlines() if '"ORPHAN_ADOPTED"' in ln)
        n_rec = [ln for ln in out.splitlines() if "SETTLEMENT_RECORDED" in ln]
        n_boot = sum(1 for ln in out.splitlines()
                     if ln.startswith('PMUS_TWO_SIDED {"kind":"boot"'))
        both5 = {}
        for oid, o in v.orders.items():
            if D(str(o["qty"])) == 5:
                both5.setdefault(o["slug"], set()).add(o["side"])
        rs = ST["restart"] or {}
        summ["same"] = {
            "ticks_one_market_both_resting": ST["same_both_resting"],
            "ticks_one_market_both_resting_5lots": ST["same_both_resting_5"],
            "ticks_one_market_both_partial": ST["same_both_partial"],
            "checks_one_market_both_reserved": ST["same_both_reserved"],
            "checks_one_market_both_uncertain": ST["same_both_uncertain"],
            "posts_both_sides_answer_lost": v.t.n_both_uncertain_posts,
            "ticks_completion_with_opposite_resting": ST["same_comp_vs_opp"],
            "markets_with_5lot_yes_and_no": sorted(
                s for s, x in both5.items() if len(x) == 2),
            "markets_both_sides_at_once": len(ST["slugs_both"]),
            "reservation_undercounts": len(ST["resv_undercount"]),
            "duplicate_orders": len(ST["dup_orders"]),
            "adverse_settlements": ST["settled"],
            "settlements_recorded": len(n_rec),
            "boots": n_boot, "orphans_adopted": n_adopt,
            "post_ticks": ST.get("post_ticks", [])[-12:],
            "restart": {k: (len(x) if isinstance(x, list) else x)
                        for k, x in rs.items()}}
        if not LADDER and not ST["same_both_resting_5"]:
            fail.append("no tick with 5-lot YES and NO resting in one market")
        if not LADDER and not summ["same"]["markets_with_5lot_yes_and_no"]:
            fail.append("no market with actual 5-contract orders both sides")
        if not ST["same_both_partial"]:
            fail.append("no tick with partial fills on both orders of one "
                        "market")
        if not ST["same_both_uncertain"]:
            fail.append("never both sides of one market uncertain at once")
        if not LADDER and not ST["same_comp_vs_opp"]:
            fail.append("no completion resting with the opposite side "
                        "resting")
        if not ST["settled"] or not n_rec:
            fail.append("no adverse settlement recorded by the engine")
        for x in ST["resv_undercount"][:5]:
            fail.append("reservation undercount: %s" % json.dumps(x))
        for x in ST["dup_orders"][:5]:
            fail.append("duplicate order: %s" % json.dumps(x))
        if not rs:
            fail.append("restart never happened")
        else:
            if not rs["restored_reservations"]:
                fail.append("restart restored no reservation")
            if not rs["venue_open_unknown_to_book"]:
                fail.append("crash left nothing in flight")
            if rs["unknown_left_open"]:
                fail.append("crash orders never adopted/closed: %s"
                            % rs["unknown_left_open"])
            latched = '"kind":"SAFETY_LATCH"' in out and \
                '"why":"position_mismatch"' in out
            if rs["restored_left"] and os.getenv("AB_RESTART_FILL") == "1" \
                    and latched:
                # a crashed child FILLED before the new process could see
                # it: the book cannot attribute the fill, so the engine
                # holds the reservation and latches (fail closed, owner ack)
                summ["same"]["restart"]["fail_closed_latch"] = True
            elif rs["restored_left"]:
                fail.append("%d restored reservations never reconciled"
                            % rs["restored_left"])
            if rs["sends_into_restored"]:
                fail.append("order sent into a market with a restored "
                            "reservation: %s" % rs["sends_into_restored"][:3])
            if not n_adopt:
                fail.append("no orphan adopted after the restart")
            if n_boot != 2:
                fail.append("expected 2 boots, saw %d" % n_boot)
    if LADDER:
        reasons = {}
        for ln in out.splitlines():
            m_ = re.search(r'"kind":"(place_refused_[a-z_]+)".*?'
                           r'"reason":"([a-z_]+)', ln)
            if m_:
                key = m_.group(1) + ":" + m_.group(2)
                reasons[key] = reasons.get(key, 0) + 1
            elif '"kind":"place_refused' in ln:
                k_ = re.search(r'"kind":"([a-z_]+)"', ln).group(1)
                reasons[k_] = reasons.get(k_, 0) + 1
        bbw = {}
        for ln in out.splitlines():
            if '"kind":"BEST_BID_QUOTE"' in ln:
                j = json.loads(ln[len("PMUS_TWO_SIDED "):])
                for w_ in (j.get("why") or {}).values():
                    bbw[str(w_).split(":")[0]] = \
                        bbw.get(str(w_).split(":")[0], 0) + 1
        n_bb_orders = sum(1 for ln in out.splitlines()
                          if ln.startswith('PMUS_TWO_SIDED {"kind":"ORDER"')
                          or '"kind":"BATCH_ORDER"' in ln)
        summ["ladder"] = {
            "limits": {"stop": str(M.PILOT_LOSS_USD),
                       "campaign_spend": str(R.TOTAL_SPEND_USD),
                       "total_unpaired": str(R.TOTAL_UNMATCHED_USD),
                       "per_market": str(R.PER_MARKET_USD),
                       "max_markets": M.MAX_MARKETS,
                       "pace_per_min": M.RN1_OPEN_PACE_PER_MIN},
            "orders_sent": len(v.orders),
            "max_open_orders": LD["max_open"],
            "max_open_one_market_side": LD["max_open_market_side"],
            "ticks_all4_levels_both_sides": LD["all4_both_ticks"],
            "ticks_all8_filled_at_once": LD["all8_filled_ticks"],
            "checks_multi_level_uncertain": LD["multi_level_uncertain"],
            "checks_both_sides_uncertain": LD["both_sides_uncertain"],
            "partial_fills_2lots": LD["partial_2lots"],
            "replenished_levels": LD["replenished"],
            "peak_committed_usd": str(LD["peak_committed"]),
            "peak_committed_side_aggregate_usd": str(
                LD.get("peak_committed_side_agg")),
            "peak_unpaired_usd": str(LD["peak_unpaired"]),
            "min_loss_capacity_usd": str(LD["min_capacity"]),
            "worst_case_min_usd": str(min(ST["worst_min"],
                                          ST["send_worst_min"])),
            "violations": LD["violations"][:10],
            "orders_over_2": len(LD["big_orders"]),
            "refusals_by_reason": dict(sorted(reasons.items(),
                                              key=lambda x: -x[1])),
            "best_bid_why": dict(sorted(bbw.items(), key=lambda x: -x[1])),
            "open_paced": int(getattr(e, "open_paced", 0)),
            "time_to_full_ladders": {n_: LD.get("full_%d" % n_)
                                     for n_ in (1, 2, 3)},
            "cancels": cancels_by_reason(out, len(v.orders)),
            "requests": ladder_request_report()}
        for cond, msg in (
                (LD["all4_both_ticks"], "never all 4 levels on both sides"),
                (LD["all8_filled_ticks"], "never all 8 filled in one tick"),
                (LD["multi_level_uncertain"],
                 "never several levels uncertain at once"),
                (LD["both_sides_uncertain"],
                 "never both sides uncertain at once"),
                (LD["partial_2lots"], "no partial fill of a 2-lot"),
                (LD["replenished"], "no level replenished after a fill"),
                (not LD["violations"], "cap violations: %s"
                 % LD["violations"][:5]),
                (not LD["big_orders"], "orders above 2 contracts"),
                (LD["min_capacity"] is not None,
                 "loss capacity never read")):
            if not cond:
                fail.append("ladder: " + msg)
    if FC:
        lines = out.splitlines()
        canc = [json.loads(ln.split(" ", 1)[1]) for ln in lines
                if '"kind":"RN1_CANCEL"' in ln]
        stale = [c for c in canc if "no_fresh_intl" in str(c.get("reason"))]
        gpull = sum(1 for ln in lines if '"intl_guard_pull"' in ln)
        pre = [ln for ln in lines if '"kind":"order_placed"' in ln or
               '"kind":"placed"' in ln]
        st = v.guard.stats
        summ["fc"] = {"scenario": FC, "cancels": len(canc),
                      "cancels_no_fresh_intl": len(stale),
                      "mandatory": sum(1 for c in canc if c["mandatory"]),
                      "discretionary": sum(1 for c in canc
                                           if not c["mandatory"]),
                      "intl_guard_pulls": gpull,
                      "snap": {k: x for k, x in st.items()
                               if k.startswith("snap")},
                      "no_intl": st.get("no_intl"), "ok": st.get("ok"),
                      "orders": len(v.orders),
                      "reasons": sorted({str(c["reason"]) for c in canc})}
        need = {"RN1_CANCEL": canc} if FC != "nomap" else {}
        for c in canc:
            for f_ in ("slug", "order_id", "age_s", "remaining",
                       "fair_source", "fair_age_s", "trading_edge",
                       "reason", "mandatory"):
                if f_ not in c:
                    fail.append("RN1_CANCEL missing %s" % f_)
        if FC == "quiet":
            if stale or gpull:
                fail.append("quiet book with snapshots still pulled: "
                            "%d no_fresh_intl cancels, %d pulls"
                            % (len(stale), gpull))
            if not st.get("snap_unchanged"):
                fail.append("no unchanged-book snapshot confirmation")
            if not v.orders:
                fail.append("no order placed")
            rej = {k: x for k, x in st.items()
                   if k.startswith("snap_reject_")}
            if rej:
                fail.append("quiet valid book snapshots rejected: %s" % rej)
            summ["fc"]["open_at_end"] = sum(1 for o in v.orders.values()
                                            if o["open"])
            summ["fc"]["exchange_ts_age_s"] = FC_TS_AGE
        if FC == "quiet_off" and v.orders and not (stale or gpull):
            fail.append("control: stale book never refused")
        if FC in FC_BAD:
            oaf = v.guard.open_at_fail or []
            left = [oid for oid in oaf if v.orders[oid]["open"]]
            late = [c for c in canc if c["order_id"] in oaf]
            summ["fc"]["open_at_failure"] = len(oaf)
            summ["fc"]["still_open_at_end"] = len(left)
            summ["fc"]["late_reasons"] = sorted({c["reason"] for c in late})
            if not oaf:
                fail.append("%s: nothing resting when the feed failed "
                            "(test did not exercise the cancel)" % FC)
            if left:
                fail.append("%s: %d orders resting on an invalid fair "
                            "never cancelled" % (FC, len(left)))
            if any(not c["mandatory"] for c in late):
                fail.append("stale-fair cancel marked discretionary: %s"
                            % [c["reason"] for c in late])
            if FC != "disconnect" and not st.get("snap_invalid"):
                fail.append("%s: invalid snapshot not rejected" % FC)
            if FC == "disconnect" and not st.get("snap_err"):
                fail.append("disconnect: snapshot error not counted")
            # after the feed is gone (FC_AT + 20s of stale), no NEW opening
            # may be placed
            t_cut = None
        if FC == "nomap":
            un = {s_ for s_, t_ in v.guard.resolved.items() if not t_}
            bad = [o for o in v.orders.values() if o["slug"] in un and
                   o.get("kind", "open") != "complete" and
                   o["slug"] in MK]
            summ["fc"]["unmapped"] = len(un)
            summ["fc"]["orders_on_unmapped"] = len(bad)
    if os.getenv("AB_OUT"):
        open(os.environ["AB_OUT"], "w").write(out)
    print(json.dumps(summ, indent=1))
    if fail:
        print("FAIL (%d):" % len(fail))
        seen = set()
        for f in fail:
            key = f[:160]
            if key not in seen:
                seen.add(key)
                print("  " + f)
        return 1
    print("PASS: zero *_error log kinds, zero AttributeError/TypeError/"
          "NameError raised in src/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
