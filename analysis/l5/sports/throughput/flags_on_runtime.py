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
# AB_STRESS_ROUTE_B=1 (implies AB_STRESS_LADDER's world and checks, with
# the SINGLE-LEVEL configuration and its own coverage): Route B --
# PMUS_BEST_BID_LEVELS=0 (one bid per side at the touch), residual cap
# $1.00, PMUS_BEST_BID_PAIR_ADMIT=1, campaign stop $3 counting resting
# bids, 3 slots. AB_BRAIN=off (default) | observe (PMUS_L5_BRAIN=1) | act
# (PMUS_L5_BRAIN_ACT=1 and _ALLOC=1 as well; a safety check only);
# AB_BRAIN_VALUE=<usd> sets PMUS_L5_BRAIN_UNPAIRED_VALUE_USD.
# Coverage it must see (else exit 1): one bid per side, at the touch; both
# sides resting at once; a fill on one side with the held side not
# replenished beyond the $1.00 invariant; a pairing bid admitted at the
# touch inside the pair cap while the fair value refuses a NEW bid there;
# its fill -> pair counted, residual 0, both sides quoted again; both
# sides filling in one tick; partial fills; a lost answer (uncertain
# submission); crash mid-send + restart; a vol pause and a submission-lock
# HALT with no new bid while cancels proceed; campaign-stop refusals; 3
# slots in use. Invariants every tick: RN1.committed (filled + resting +
# reserved + uncertain) unmatched <= $1.00 per market (engine book AND
# venue truth), per-market $12, campaign caps, loss capacity >= 0, no
# order above 2 contracts, no second bid on a side, no *_error log kind
# but the injected lost answers. AB_STREAM=<file> writes the order /
# cancel / fill stream (brain off and observing must be identical).
ROUTE_B = os.getenv("AB_STRESS_ROUTE_B") == "1"
LADDER = os.getenv("AB_STRESS_LADDER") == "1" or ROUTE_B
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
    if ROUTE_B:
        os.environ.update({
            "PMUS_BEST_BID_LEVELS": "0", "PMUS_BEST_BID_PAIR_ADMIT": "1",
            "PMUS_RN1_RESIDUAL_CAP_USD": "1.00",
            "PMUS_RN1_PILOT_LOSS_USD": "3",
            "PMUS_TWO_SIDED_MAX_MARKETS": "3"})
        _brain = os.getenv("AB_BRAIN", "off")
        if _brain in ("observe", "act"):
            os.environ["PMUS_L5_BRAIN"] = "1"
        if _brain == "act":
            os.environ.update({"PMUS_L5_BRAIN_ACT": "1",
                               "PMUS_L5_BRAIN_ALLOC": "1",
                               "PMUS_L5_BRAIN_REQ_COST_USD": "0.0005"})
        if os.getenv("AB_BRAIN_VALUE"):
            os.environ["PMUS_L5_BRAIN_UNPAIRED_VALUE_USD"] = os.environ[
                "AB_BRAIN_VALUE"]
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
    def sleep(self, s):
        # only the engine loop drives simulated time: a background daemon
        # (e.g. the RC4 resnapshot thread) sleeping on the module clock
        # must not age the account read under the loop (it made every
        # opening place_refused_account_stale with all RC4 flags on)
        if threading.current_thread() is threading.main_thread():
            self.t += s
        else:
            import time as _t; _t.sleep(min(s, 0.01))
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


#: AB_STRESS_ROUTE_B: what the venue sees at every send (see rb_on_place)
RB = {"orders": 0, "at_touch": 0, "viol": [], "pairing_admitted": 0,
      "pairing_oids": [], "halt": False, "orders_in_halt": 0,
      "paused_now": set()}


def rb_on_place(v, slug, side, px, qty):
    """Route B, at EVERY send, from the venue's own state (independent of
    the engine's log): the bid is at the touch, at most 2 contracts, the
    only bid of its side, never during a halt or a pause; a pairing bid
    (admitted while the fair value refuses a new one) is inside the pair
    cap and no larger than the unpaired contracts."""
    RB["orders"] += 1
    px, qty = D(str(px)), D(str(qty))
    b = v.books.get(slug)
    touch = None if b is None else (b[0] if side == "YES" else D(1) - b[1])
    if touch is None or px != touch:
        RB["viol"].append(("not_at_touch", slug, side, str(px), str(touch)))
    else:
        RB["at_touch"] += 1
    if qty > 2:
        RB["viol"].append(("qty_above_2", slug, side, str(qty)))
    if any(o["open"] and o["slug"] == slug and o["side"] == side
           for o in v.orders.values()):
        RB["viol"].append(("second_bid_same_side", slug, side, str(px)))
    if RB["halt"]:
        RB["orders_in_halt"] += 1
        RB["viol"].append(("order_during_halt", slug, side))
    eng = getattr(v, "_eng", None)
    mk = None if eng is None else (eng.b.d.get("markets") or {}).get(slug)
    if mk is not None and float(mk.get("vol_pause_until") or 0) > CL.t:
        RB["viol"].append(("order_during_pause", slug, side))
    if mk is not None and side in (getattr(eng, "_bb_pair_sides", None)
                                   or ()):
        o_ = "NO" if side == "YES" else "YES"
        po, ps = D(str(mk["pos"][o_])), D(str(mk["pos"][side]))
        RB["pairing_admitted"] += 1
        if po <= ps or px + D(str(mk["cost"][o_])) / po > \
                R.PAIR_CAP + D("0.0000001"):
            RB["viol"].append(("pairing_bid_outside_pair_cap", slug, side,
                               str(px)))
        if qty > po - ps:
            RB["viol"].append(("pairing_bid_above_unpaired", slug, side,
                               str(qty), str(po - ps)))
        return True
    return False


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
                # An explicitly complete empty page exercises the loss stop.
                # The negative control omits the terminal marker.
                if os.getenv("AB_INCOMPLETE_ACTIVITIES") == "1":
                    return {"activities": []}
                return {"activities": [], "eof": True}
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

    def place(self, slug, side, px, qty, stage, post_only=True):
        """AB_STRESS_LADDER: best-bid orders go out one by one. Every
        AB_LADDER_LOST-th send (and, while a market already has the other
        side in flight, every 2nd) is ACCEPTED but its answer is lost; an
        armed crash kills the process right after the venue accepted."""
        _pb = rb_on_place(self, slug, side, px, qty) if ROUTE_B else False
        oid = super().place(slug, side, px, qty, stage, post_only)
        if not LADDER:
            return oid
        if _pb:
            RB["pairing_oids"].append(oid)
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
        if b is not None and os.getenv("AB_BOOK_OWN") == "1" and \
                getattr(M, "REWARD_LEDGER", False):
            # as the real Venue.top_depth: the book this depth read
            # fetched is kept for the reward ledger (no second request)
            self.__dict__.setdefault("_depth_md", {})[slug] = self.gget(
                "/v1/markets/%s/book" % slug)["marketData"]
        return None if b is None else {"bid": b[0], "bid_qty": D("500"),
                                       "ask": b[1], "ask_qty": D("500")}
    def status_from(self, o):
        return {"qty": o["filled"], "px": o["px"] if o["filled"] else None,
                "open": o["open"], "state": ""}
    def cancel_fast(self, oid, slug):
        self.orders[oid]["open"] = False
        return self.status(oid)
    def positions_snapshot(self, max_pages=20):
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
            if os.getenv("AB_BOOK_OWN") == "1":
                # reward ledger (30 Nov): as at the venue, the public book
                # also shows OUR resting orders (a NO bid at n is an offer
                # at 1 - n); competing size as below (AB_BOOK_DEPTH at the
                # touch, default 300, and 500 one tick behind)
                dq = D(os.getenv("AB_BOOK_DEPTH", "300"))
                bids = {b[0]: dq, b[0] - D("0.01"): D(500)}
                offs = {b[1]: dq, b[1] + D("0.01"): D(500)}
                for o in self.orders.values():
                    if not o.get("open") or o.get("slug") != slug:
                        continue
                    left = D(str(o["qty"])) - D(str(o.get("filled") or 0))
                    if left <= 0:
                        continue
                    px = D(str(o["px"]))
                    if str(o["side"]).upper() == "YES":
                        bids[px] = bids.get(px, D(0)) + left
                    else:
                        offs[D(1) - px] = offs.get(D(1) - px, D(0)) + left
                return {"marketData": {
                    "bids": [{"px": {"value": str(p_)}, "qty": str(q_)}
                             for p_, q_ in sorted(bids.items(),
                                                  reverse=True)],
                    "offers": [{"px": {"value": str(p_)}, "qty": str(q_)}
                               for p_, q_ in sorted(offs.items())]}}
            return {"marketData": {
                "bids": [{"px": {"value": str(b[0])}, "qty": "300"},
                         {"px": {"value": str(b[0] - D("0.01"))}, "qty": "500"}],
                "offers": [{"px": {"value": str(b[1])}, "qty": "300"},
                           {"px": {"value": str(b[1] + D("0.01"))}, "qty": "500"}]}}
        return {}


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
        otick = {}                     # oid -> [seen, closed, first fill]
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

        RBT = {"both_resting_ticks": 0, "both_fill_ticks": 0,
               "one_sided_ticks": 0, "held_not_replenished_ticks": 0,
               "held_resting_inside_cap_ticks": 0, "pair_completed": 0,
               "requoted_after_pair": 0, "await": {}, "prev_un": {},
               "pause_ticks": 0, "cancels_in_pause": 0, "prev_open": {},
               "max_slots": 0, "peak_committed_unmatched": D(0),
               "peak_venue_unmatched": D(0), "peak_filled_unmatched": D(0),
               "max_open_side": 0, "halt_ticks": 0, "cancels_in_halt": 0,
               "orders_after_halt": 0, "halt_done": False,
               "halt_open_at_start": 0, "pairing_filled": 0}

        def rb_check(k):
            """Route B, every tick: the $1.00 residual invariant on the
            engine's book (filled + resting + reserved + uncertain) and on
            the venue's truth, one bid per side, and the coverage events."""
            if not ROUTE_B:
                return
            from src import pmus_rn1_replica as RN
            cap = RN.RESIDUAL_CAP_USD + D("0.0000001")
            res = {}
            for r_ in e.reserved_orders():
                res.setdefault(r_["slug"], []).append(r_)
            mks_ = e.b.d.get("markets") or {}
            # an order rests untouched until the engine's book has it
            known_ = {i_ for m_ in mks_.values() for i_ in m_["orders"]}
            ven = {}
            for oid, o in v.orders.items():
                vm = ven.setdefault(o["slug"], {
                    "pos": {"YES": D(0), "NO": D(0)},
                    "cost": {"YES": D(0), "NO": D(0)}, "open": []})
                fq = D(str(o["filled"]))
                vm["pos"][o["side"]] += fq
                vm["cost"][o["side"]] += fq * D(str(o["px"]))
                if o["open"]:
                    vm["open"].append((oid, o))
            now_open = {}
            for sl, vm in ven.items():
                if sl in SETTLED:
                    continue
                legs = [(o["side"], D(str(o["px"])), D(str(o["qty"])) -
                         D(str(o["filled"])), False) for _i, o in vm["open"]]
                pos_ = {a: str(b_) for a, b_ in vm["pos"].items()}
                cost_ = {a: str(b_) for a, b_ in vm["cost"].items()}
                cu = RN.committed(pos_, cost_, legs)["unmatched"]
                RBT["peak_venue_unmatched"] = max(
                    RBT["peak_venue_unmatched"], cu)
                if cu > cap:
                    RB["viol"].append(("residual_cap_venue_truth", k, sl,
                                       str(cu)))
                by = {}
                for oid, o in vm["open"]:
                    by.setdefault(o["side"], []).append(oid)
                    now_open[oid] = sl
                RBT["max_open_side"] = max([RBT["max_open_side"]] + [
                    len(x) for x in by.values()])
                if any(len(x) > 1 for x in by.values()):
                    RB["viol"].append(("two_bids_one_side", k, sl))
                both = len(by) == 2
                RBT["both_resting_ticks"] += int(both)
                un = vm["pos"]["YES"] - vm["pos"]["NO"]
                if un != 0:
                    RBT["one_sided_ticks"] += 1
                    hs = "YES" if un > 0 else "NO"
                    if hs in by:
                        RBT["held_resting_inside_cap_ticks"] += 1
                    else:
                        RBT["held_not_replenished_ticks"] += 1
                pu = RBT["prev_un"].get(sl, D(0))
                if pu != 0 and un == 0 and vm["pos"]["YES"] > 0:
                    RBT["pair_completed"] += 1
                    RBT["await"][sl] = k
                if sl in RBT["await"] and un != 0:
                    RBT["await"].pop(sl, None)
                if sl in RBT["await"] and un == 0 and both:
                    RBT["requoted_after_pair"] += 1
                    RBT["await"].pop(sl, None)
                RBT["prev_un"][sl] = un
                if both and k >= int(os.getenv("AB_LADDER_QUIET", "30")) \
                        and not RB["halt"] and k < STOP_AT and \
                        RBT["both_fill_ticks"] < 3 + k // 100 and all(
                            D(str(o["filled"])) == 0 and _i in known_
                            for _i, o in vm["open"]):
                    # BOTH sides of one market fill completely in this tick
                    for _i, o in vm["open"]:
                        o["filled"], o["open"] = o["qty"], False
                    RBT["both_fill_ticks"] += 1
            for sl, mk_ in mks_.items():
                if mk_.get("settle_px") is not None or sl in SETTLED:
                    continue
                legs = [(o["side"], D(str(o["px"])), D(str(o["qty"])) -
                         D(str(o.get("filled") or "0")), False)
                        for o in (mk_.get("orders") or {}).values()
                        if o.get("open")]
                legs += [(r_["side"], D(str(r_["px"])), D(str(r_["qty"])),
                          False) for r_ in res.get(sl, [])]
                cu = RN.committed(mk_["pos"], mk_["cost"], legs)["unmatched"]
                fu = RN.unmatched_usd(mk_["pos"], mk_["cost"])
                RBT["peak_committed_unmatched"] = max(
                    RBT["peak_committed_unmatched"], cu)
                RBT["peak_filled_unmatched"] = max(
                    RBT["peak_filled_unmatched"], fu)
                if cu > cap:
                    RB["viol"].append(("residual_cap_committed", k, sl,
                                       str(cu)))
                if fu > cap:
                    RB["viol"].append(("residual_cap_filled", k, sl,
                                       str(fu)))
            # pause: a market the engine holds in a vol pause
            paused = {sl for sl, mk_ in mks_.items()
                      if float(mk_.get("vol_pause_until") or 0) > CL.t}
            gone = [oid for oid, sl in RBT["prev_open"].items()
                    if oid not in now_open and
                    D(str(v.orders[oid]["filled"])) < D(str(
                        v.orders[oid]["qty"])) and oid not in RBT.get(
                        "world_closed", ())]
            RBT["cancels_in_pause"] += sum(
                1 for oid in gone if RBT["prev_open"][oid] in
                (RB["paused_now"] | paused))
            if RB["halt"]:
                RBT["halt_ticks"] += 1
                RBT["cancels_in_halt"] += len(gone)
            elif RBT["halt_done"]:
                RBT["orders_after_halt"] = RB["orders"] - RBT.get(
                    "orders_at_halt_end", RB["orders"])
            RBT["pause_ticks"] += len(paused)
            RB["paused_now"] = paused
            RBT["prev_open"] = now_open
            RBT["max_slots"] = max(RBT["max_slots"], e.slots_used())
            RBT["max_flat_quoting"] = max(
                RBT.get("max_flat_quoting", 0), sum(
                    1 for sl, vm in ven.items() if sl not in SETTLED and
                    vm["open"] and vm["pos"]["YES"] == vm["pos"]["NO"]))
            RBT["max_quoting"] = max(RBT.get("max_quoting", 0), sum(
                1 for sl, vm in ven.items() if sl not in SETTLED and
                vm["open"]))
            # PAIRING drill: a market holds one side; the fair moves 5c
            # TOWARD the held side, so the fair value refuses a new bid on
            # the other side while its touch still locks a pair inside the
            # pair cap. The pairing bid the engine then sends is filled.
            for oid in RB["pairing_oids"]:
                o = v.orders[oid]
                if o["open"] and oid in known_ and not RB["halt"] and \
                        k < STOP_AT and \
                        RBT.get("pairing_fills_forced", 0) < 4 and \
                        D(str(o["filled"])) == 0:
                    o["filled"], o["open"] = o["qty"], False
                    RBT["pairing_fills_forced"] = RBT.get(
                        "pairing_fills_forced", 0) + 1
            if k >= int(os.getenv("AB_LADDER_QUIET", "30")) and \
                    not RB["halt"] and k < STOP_AT and \
                    RBT.get("drills", 0) < 8 and \
                    k - RBT.get("drill_k", -99) >= 12:
                for sl, vm in sorted(ven.items()):
                    un = vm["pos"]["YES"] - vm["pos"]["NO"]
                    if un == 0 or sl in SETTLED or sl not in v.books or \
                            sl in paused or sl in RBT.get("drilled", ()):
                        continue
                    hs = "YES" if un > 0 else "NO"
                    if any(o["side"] != hs for _i, o in vm["open"]):
                        continue           # the other side already rests
                    b_, a_ = v.books[sl]
                    ls_px = (D(1) - a_) if hs == "YES" else b_
                    if ls_px + vm["cost"][hs] / vm["pos"][hs] > \
                            RN.PAIR_CAP:
                        continue           # the pair cap would refuse it
                    d_ = D("0.05") if hs == "YES" else D("-0.05")
                    e.guard.mids[sl] = str(D(str(e.guard.mids[sl])) + d_)
                    RBT["drills"] = RBT.get("drills", 0) + 1
                    RBT["drill_k"] = k
                    RBT.setdefault("drilled", set()).add(sl)
                    break
            RBT["pairing_filled"] = sum(
                1 for oid in RB["pairing_oids"]
                if D(str(v.orders[oid]["filled"])) > 0)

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
                otick.setdefault(oid, [k, None, None])
                if not o["open"] and otick[oid][1] is None:
                    otick[oid][1] = k
                if o["filled"] and otick[oid][2] is None:
                    otick[oid][2] = k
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
                rb_check(k)
                if ROUTE_B:
                    # HALT drill (submission lock): from HALT_AT for HALT_N
                    # ticks nothing may be sent; the fair of every quoted
                    # market moves 5c first, so resting bids fail their
                    # admission and must still be cancelled
                    _kn = {i_ for m_ in e.b.d["markets"].values()
                           for i_ in m_["orders"]}
                    if RBT.get("halt_at") is None and k >= HALT_AT and \
                            ST["restart"] is not None and sum(
                                1 for i_, o in v.orders.items()
                                if o["open"] and i_ in _kn) >= 2:
                        # the first tick from HALT_AT with bids resting
                        RBT["halt_at"] = k
                        os.environ[M.SUBMISSION_LOCK_ENV] = "1"
                        RB["halt"] = True
                        RBT["halt_open_at_start"] = sum(
                            1 for o in v.orders.values() if o["open"])
                        for s_ in {o["slug"] for o in v.orders.values()
                                   if o["open"]}:
                            if s_ in v.books:
                                b_, a_ = v.books[s_]
                                v.books[s_] = (b_ + D("0.05"), a_ + D("0.05"))
                                e.guard.mids[s_] = str(D(str(
                                    e.guard.mids[s_])) + D("0.05"))
                    elif RBT.get("halt_at") is not None and \
                            k == RBT["halt_at"] + HALT_N:
                        os.environ.pop(M.SUBMISSION_LOCK_ENV, None)
                        RB["halt"] = False
                        RBT["halt_done"] = True
                        RBT["orders_at_halt_end"] = RB["orders"]
                if SAME and k == RESTART_AT and ST["restart"] is None:
                    v.t.crash_armed = True    # a create POST dies
                if SAME and k == RESTART_AT + 15:
                    v.t.crash_any = True
                if SAME and k >= SETTLE_AT and not ST["settled"]:
                    settle_adverse()
                _net = {}
                if ROUTE_B and k >= STOP_AT:
                    # STOP drill (from STOP_AT to the end): every 2 ticks
                    # ONE resting bid of a market without unpaired
                    # inventory fills (a new one-sided position), a bid
                    # that would pair one never fills, and every 9 ticks a
                    # one-sided market settles AGAINST the side held. The
                    # $3 campaign stop (realized + worst case of what is
                    # held and resting) then has to refuse new bids, and
                    # loss capacity stays >= 0
                    if (k - STOP_AT) % 9 == 0 and len(ST["settled"]) < 14:
                        settle_adverse()
                    if k == STOP_AT:
                        # every book one tick lower around the same fair,
                        # so a YES bid at the touch stays admissible
                        # without the random fills that moved the books
                        REG["W"] = ((D("0.45"), D("0.51")), D("0.49"))
                        for s_ in MK:
                            BASE[s_] = REG["W"]
                    for o in v.orders.values():
                        _net[o["slug"]] = _net.get(o["slug"], D(0)) + (
                            D(str(o["filled"])) if o["side"] == "YES"
                            else -D(str(o["filled"])))
                if ROUTE_B and k >= STOP_AT and (k - STOP_AT) % 2 == 0:
                    _kn = {i_ for m_ in e.b.d["markets"].values()
                           for i_ in m_["orders"]}
                    for oid in opn:
                        o = v.orders[oid]
                        if o["open"] and oid in _kn and \
                                D(str(o["filled"])) == 0 and \
                                not _net.get(o["slug"]):
                            o["filled"], o["open"] = o["qty"], False
                            break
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
                        if ROUTE_B and k >= STOP_AT:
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
                    if ROUTE_B and k >= STOP_AT:
                        continue     # the stop drill decides every fill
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
                if ROUTE_B:
                    # ... of a market with a resting NO bid, when there is
                    # one: the jump (book and fair +5c) invalidates it
                    _c = sorted({o["slug"] for o in v.orders.values()
                                 if o["open"] and o["side"] == "NO" and
                                 o["slug"] in v.books and
                                 v.books[o["slug"]][0] < D("0.5")})
                    if _c:
                        s = _c[rnd(len(_c))]
                if s in v.books:
                    b, a = v.books[s]
                    d = D("0.05") if b < D("0.5") else D("-0.05")
                    v.books[s] = (b + d, a + d)
                    if ROUTE_B:
                        # the fair moves with the jump: a resting side now
                        # fails its admission while the market is paused
                        e.guard.mids[s] = str(D(str(e.guard.mids[s])) + d)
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

        # the world is busiest in its first ~200 ticks (pregame markets
        # reach kick-off, per-market caps fill): the drills run inside it
        HALT_AT = int(os.getenv("AB_HALT_AT",
                                str(min(100, STEPS * 2 // 5))))
        HALT_N = int(os.getenv("AB_HALT_N", "12"))
        STOP_AT = int(os.getenv("AB_STOP_AT",
                                str(min(140, STEPS * 11 // 20))))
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
            for oid_, o in v.orders.items():
                if o["slug"] == s:
                    if o["open"] and ROUTE_B:
                        RBT.setdefault("world_closed", set()).add(oid_)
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
        summ["incomplete_activity_reads"] = sum(
            1 for ln in out.splitlines() if '"kind":"ACCOUNT_AUDIT"' in ln
            and '"reason":"ACTIVITY_HISTORY_INCOMPLETE"' in ln)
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
        if not ST["same_both_uncertain"] and not ROUTE_B:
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
            "open_paced": int(getattr(e, "open_paced", 0))}
        for cond, msg in (
                (LD["all4_both_ticks"] or ROUTE_B,
                 "never all 4 levels on both sides"),
                (LD["all8_filled_ticks"] or ROUTE_B,
                 "never all 8 filled in one tick"),
                (LD["multi_level_uncertain"] or ROUTE_B,
                 "never several levels uncertain at once"),
                (LD["both_sides_uncertain"] or ROUTE_B,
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
    if ROUTE_B:
        n_pair_locked = kinds.get("PAIR_LOCKED", 0)
        n_stop = sum(1 for ln in out.splitlines()
                     if '"place_refused' in ln and
                     "campaign_loss_stop" in ln)
        n_lock = sum(1 for ln in out.splitlines()
                     if '"place_refused' in ln and "submission_lock" in ln)
        # the acting brain leaves out what the stop would refuse
        n_brain_stop = sum(1 for ln in out.splitlines()
                           if '"kind":"L5_BRAIN_DECISION"' in ln and
                           ("loss_stop_would_refuse" in ln or
                            "loss_capacity_scarce" in ln))
        injected = kinds.get("_lost_answer_reraise", 0)
        other_err = {k_: c_ for k_, c_ in kinds.items()
                     if (k_.lower().endswith("_error") or k_ in (
                         "market_error", "loop_error"))}
        other_err["market_error"] = other_err.get("market_error", 0) - \
            injected
        other_err = {k_: c_ for k_, c_ in other_err.items() if c_}
        rs = ST["restart"] or {}
        summ["route_b"] = {
            "config": {"levels": list(M.BEST_BID_LEVELS),
                       "residual_cap_usd": str(R.RESIDUAL_CAP_USD),
                       "pair_admit": bool(M.BEST_BID_PAIR_ADMIT),
                       "pair_cap": str(R.PAIR_CAP),
                       "per_market_usd": str(R.PER_MARKET_USD),
                       "stop_usd": str(M.PILOT_LOSS_USD),
                       "max_markets": M.MAX_MARKETS,
                       "brain": os.getenv("AB_BRAIN", "off"),
                       "brain_on": M.l5_brain_on(),
                       "brain_act": bool(M.L5_BRAIN_ACT),
                       "brain_config": {
                           k_: (sorted(x_) if isinstance(x_, frozenset)
                                else x_) for k_, x_ in
                           M.l5_brain_config().items()}
                       if M.L5_BRAIN_ACT else None},
            "orders_sent": RB["orders"], "orders_at_touch": RB["at_touch"],
            "max_open_bids_one_market_side": RBT["max_open_side"],
            "ticks_both_sides_resting": RBT["both_resting_ticks"],
            "ticks_one_sided_inventory": RBT["one_sided_ticks"],
            "ticks_held_side_not_replenished":
                RBT["held_not_replenished_ticks"],
            "ticks_held_side_resting_inside_cap":
                RBT["held_resting_inside_cap_ticks"],
            "pairing_bids_admitted_fair_refusing": RB["pairing_admitted"],
            "pairing_bids_filled": RBT["pairing_filled"],
            "pairs_completed": RBT["pair_completed"],
            "pair_locked_lines": n_pair_locked,
            "requoted_both_sides_after_pair": RBT["requoted_after_pair"],
            "ticks_both_sides_filled_at_once": RBT["both_fill_ticks"],
            "partial_fills_2lots": LD["partial_2lots"],
            "lost_answers_injected": v.t.n_uncertain,
            "lost_answer_reraises_logged": injected,
            "crash_restart": bool(rs),
            "pause_market_ticks": RBT["pause_ticks"],
            "cancels_during_pause": RBT["cancels_in_pause"],
            "halt": {"at_tick": RBT.get("halt_at"),
                     "ticks": RBT["halt_ticks"],
                     "open_at_start": RBT["halt_open_at_start"],
                     "orders_sent_in_halt": RB["orders_in_halt"],
                     "cancels_in_halt": RBT["cancels_in_halt"],
                     "lock_refusal_lines": n_lock,
                     "orders_after_halt": RBT["orders_after_halt"]},
            "campaign_stop_refusals": n_stop,
            "adverse_settlements": len(ST["settled"]),
            "min_loss_capacity_usd": str(LD["min_capacity"]),
            "max_slots_used": RBT["max_slots"],
            "max_markets_quoting_without_unpaired_inventory":
                RBT.get("max_flat_quoting"),
            "max_markets_quoting": RBT.get("max_quoting"),
            "pairing_drills": RBT.get("drills", 0),
            "brain_loss_capacity_drops": n_brain_stop,
            "peak_unmatched_committed_usd": str(
                RBT["peak_committed_unmatched"]),
            "peak_unmatched_venue_truth_usd": str(
                RBT["peak_venue_unmatched"]),
            "peak_unmatched_filled_usd": str(RBT["peak_filled_unmatched"]),
            "error_kinds_not_injected": other_err,
            "violations": RB["viol"][:10], "violations_n": len(RB["viol"])}
        for cond, msg in (
                (tuple(M.BEST_BID_LEVELS) == (0,) and
                 R.RESIDUAL_CAP_USD == D("1.00") and M.BEST_BID_PAIR_ADMIT
                 and M.MAX_MARKETS == 3 and M.PILOT_LOSS_USD == D("3"),
                 "not the Route B configuration"),
                (RB["orders"] and RB["at_touch"] == RB["orders"],
                 "a bid was not at the touch"),
                (RBT["max_open_side"] == 1, "not one bid per side"),
                (RBT["both_resting_ticks"], "never both sides resting"),
                (RBT["one_sided_ticks"] and
                 RBT["held_not_replenished_ticks"],
                 "never a one-sided fill with the held side left alone"),
                (RB["pairing_admitted"],
                 "no pairing bid admitted while the fair refused a new bid"),
                (RBT["pairing_filled"], "no pairing bid filled"),
                (RBT["pair_completed"] and n_pair_locked,
                 "no pair completed and counted"),
                (RBT["requoted_after_pair"],
                 "never both sides quoted again after a pair"),
                (RBT["both_fill_ticks"],
                 "never both sides filled in one tick"),
                (LD["partial_2lots"], "no partial fill"),
                (v.t.n_uncertain and injected,
                 "no lost answer / uncertain submission"),
                (bool(rs), "no crash and restart"),
                (RBT["pause_ticks"], "no vol pause"),
                (RBT["cancels_in_pause"],
                 "no cancel proceeded during a pause"),
                (RBT["halt_ticks"] and not RB["orders_in_halt"],
                 "the halt did not block new bids"),
                (RBT["cancels_in_halt"],
                 "no cancel proceeded during the halt"),
                (RBT["orders_after_halt"],
                 "quoting did not resume after the halt"),
                (n_stop or (M.L5_BRAIN_ACT and n_brain_stop),
                 "the $3 campaign stop never refused a bid"),
                (RBT["max_slots"] >= 3, "3 slots never in use"),
                (not other_err, "error kinds other than the injected lost "
                 "answers: %s" % other_err),
                (not RB["viol"], "violations: %s" % RB["viol"][:5])):
            if not cond:
                fail.append("route_b: " + msg)
    if os.getenv("AB_STREAM"):
        # the order / cancel / fill stream, in venue order
        with open(os.environ["AB_STREAM"], "w") as fh:
            for oid, o in v.orders.items():
                fh.write(json.dumps([oid, o["slug"], o["side"], str(o["px"]),
                                     str(o["qty"]), str(o["filled"]),
                                     bool(o["open"]), oid in cancelled,
                                     otick.get(oid)], default=str) + "\n")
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
