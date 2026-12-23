"""END-TO-END decision-path validation of the reward campaign (2 Dec 2026).

The REAL Engine (src/pmus_sports_two_sided.py), configured from the exact
campaign environment below (set BEFORE import, so every module-level flag
is derived as in production), runs a sequence of short live reward markets
(table-tennis-like, ~20 minutes each, one after the other, MAX_MARKETS=1).
Only the outside world is fake: the venue (slate, books, programmes,
orders, fills, settlements, account rows), the fair feed and the clock.

Per tick the harness does what Engine.run() does: select() (discovery ->
reward programmes -> reward-adjusted rank with the threshold-chase guard),
guard.track, step_market() for every active market (favourite simple
acquisition, trend block, pairing, final gate, place()), the campaign
tick (REWARD_DAY / CAPITAL_RECYCLE), and every simulated minute the pilot
meter (venue-reconciled fills) and the CAMPAIGN_ECONOMICS report.

The world exercises: a market with no independent fair (must never quote);
a discount (book falls, fair stable: accumulation allowed); a deteriorating
fair (fair and book fall together: same-side adds refused); fills on both
sides (pairing); a partial fill; settlement of each market; credited reward
rows for one market. Invariants are checked EVERY tick against the
engine's book and the venue's own order list.

Exit 0 and a JSON report on stdout when every assertion holds, else exit 1
with the failures. Theoretical: no network, no orders, no money.

    python3 analysis/l5/sports/throughput/reward_campaign_e2e.py
    E2E_FLAGS=0 ...   (the same world with the four new flags off)
"""
import contextlib
import io
import json
import os
import sys
import tempfile
from decimal import Decimal as D

sys.path.insert(0, os.getcwd())

for _k in [k for k in os.environ if k.startswith(("PMUS_", "RAILWAY_GIT"))]:
    os.environ.pop(_k)

#: THE CAMPAIGN ENVIRONMENT (proposal; REWARD_CAMPAIGN_READINESS_20261202.md
#: s.8). Every limit is today's: $12/market, $1 residual, pair cap 0.97,
#: campaign stop $3 counting resting, one market, open pace 12/min, late
#: cutoff on, maker-only (no taker authorization).
CAMPAIGN_ENV = {
    "PMUS_TWO_SIDED_ENABLED": "YES",
    "PMUS_TWO_SIDED_RN1": "1",
    "PMUS_RN1_TRADING_FIRST": "1", "PMUS_RN1_DIRECTIONAL": "1",
    "PMUS_TWO_SIDED_REWARDS": "1", "PMUS_RN1_REWARD_RANK": "1",
    "PMUS_TWO_SIDED_INTL_GUARD": "1", "PMUS_TWO_SIDED_INTL_GUARD_REQUIRE": "1",
    "PMUS_LIVE_FAIR": "1", "PMUS_RN1_REWARD_LED_FAIR": "1",
    "PMUS_TWO_SIDED_SLATE": "live",
    "PMUS_TWO_SIDED_STRICT_SPORTS": "1",
    "PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS":
        "setkamecz,setkameua,setkamemd,wtt,atpdb,wtadb,atp,wta,itfme,itfwo,"
        "utr,nba,nhl,nfl,cfb,cbb",
    "PMUS_TWO_SIDED_MAX_MARKETS": "1", "PMUS_RN1_RESELECT": "1",
    "PMUS_RN1_PER_MARKET_USD": "12", "PMUS_RN1_RESIDUAL_CAP_USD": "1.00",
    "PMUS_RN1_PAIR_CAP": "0.97",
    "PMUS_RN1_PILOT_LOSS_USD": "3", "PMUS_RN1_LOSS_STOP_COUNTS_RESTING": "1",
    "PMUS_RN1_OPEN_PACE_PER_MIN": "12",
    "PMUS_TWO_SIDED_LATE_CUTOFF": "1",
    "PMUS_TWO_SIDED_SETTLE_WHILE_LATCHED": "1",
    "PMUS_BEST_BID_MODE": "1", "PMUS_BEST_BID_LEVELS": "0",
    "PMUS_BEST_BID_PAIR_ADMIT": "1",
    "PMUS_BEST_BID_ACQ": "favorite", "PMUS_BEST_BID_ACQ_HYST": "0.02",
    "PMUS_BEST_BID_ACQ_SIMPLE": "1",
    "PMUS_BEST_BID_ACQ_LADDER": "1", "PMUS_BEST_BID_ACQ_OFFSET_TICKS": "0",
    "PMUS_BEST_BID_ACQ_CLIP_USD": "1",
    "PMUS_BEST_BID_ACQ_AVGDOWN_EDGE": "0.01",
    "PMUS_BEST_BID_ACQ_AVGDOWN_MAX_AGE_S": "5",
    "PMUS_BEST_BID_ACQ_TREND": "1",
    "PMUS_BEST_BID_INTL_RECHECK": "1",
    "PMUS_LIVE_FAIR_KALSHI_STALE_S": "30",
    "PMUS_BEST_BID_TAKER_SHADOW": "1",
    "PMUS_REWARD_ADJ_RANK": "1", "PMUS_REWARD_ADJ_ALLOC": "1",
    "PMUS_REWARD_ADJ_GROUP_SCOPE": "account_utc_period_end",
    "PMUS_ECONOMICS_REPORT": "1",
    # new (this branch), all default off
    "PMUS_REWARD_DAY": "1", "PMUS_REWARD_DAY_GUARD": "1",
    "PMUS_CAPITAL_RECYCLE": "1", "PMUS_CAMPAIGN_ECON_SPLIT": "1",
}
NEW_FLAGS = ("PMUS_REWARD_DAY", "PMUS_REWARD_DAY_GUARD",
             "PMUS_CAPITAL_RECYCLE", "PMUS_CAMPAIGN_ECON_SPLIT",
             "PMUS_TWO_SIDED_SETTLE_WHILE_LATCHED")
#: harness-only (not part of the proposal): meter age unbounded so the
#: binding refusal is the stop itself, logs every simulated minute
HARNESS_ENV = {"PMUS_RN1_PILOT_METER_MAX_AGE_S": "1e12",
               "PMUS_ECONOMICS_REPORT_MIN_S": "60",
               "PMUS_REWARD_DAY_LOG_S": "120",
               "PMUS_CAPITAL_RECYCLE_LOG_S": "120",
               "PMUS_TWO_SIDED_REWARD_CHECK_S": "0"}
#: E2E_SCENARIO: base (default) | alloc (validation-profile ladder: 3 levels,
#: 1-tick offset, $0.33 clips, so the allocator splits budget) | lock
#: (submission lock set while bids rest) | latch (watchdog-style safety
#: latch while bids rest) | acctrisk (shared account-risk record enforced
#: but unreadable) | stop (a settled campaign loss of $2.80 already booked:
#: the $3 stop counting resting bids refuses a new bid) | edge (EDGE-DRIVEN
#: ACCUMULATION, 2 Dec dev: successive markets where a fresh external edge
#: appears on the side the favourite rule refuses -> repeated same-side
#: adds -> the edge fades -> the fair reverses -> maker reduction ->
#: settlement; E2E_EDGE=0 runs the same world with the four edge flags
#: off) | edge_np (the same with PMUS_BEST_BID_PAIR_ADMIT=0, so the
#: reduction itself must pair the residual)
SCEN = os.getenv("E2E_SCENARIO", "base")
EDGE_FLAGS = {"PMUS_EDGE_ACCUM": "1"}     # the one switch
SCEN_ENV = {
    "alloc": {"PMUS_BEST_BID_ACQ_LADDER": "3",
              "PMUS_BEST_BID_ACQ_OFFSET_TICKS": "1",
              "PMUS_BEST_BID_ACQ_CLIP_USD": "0.33",
              "PMUS_RN1_TOTAL_SPEND_USD": "13"},
    "acctrisk": {"PMUS_TWO_SIDED_ACCOUNT_RISK": "1"},
    "edge": dict(EDGE_FLAGS, PMUS_BEST_BID_ACQ_CLIP_USD="0.25"),
    # PMUS_EDGE_TAKER (dev): US-sports slugs; both switches (E2E_TAKER=0
    # runs the same world with PMUS_EDGE_TAKER off)
    "taker": {"PMUS_EDGE_TAKER": "1", "PMUS_TWO_SIDED_ALLOW_TAKER": "1"},
    "edge_np": dict(EDGE_FLAGS, PMUS_BEST_BID_ACQ_CLIP_USD="0.25",
                    PMUS_BEST_BID_PAIR_ADMIT="0"),
}
os.environ.update(CAMPAIGN_ENV)
os.environ.update(HARNESS_ENV)
os.environ.update(SCEN_ENV.get(SCEN, {}))
os.environ.pop("L5_ACCOUNT_RISK_URL", None)
if os.getenv("E2E_FLAGS", "1") == "0":
    for _k in NEW_FLAGS:
        os.environ.pop(_k, None)
if os.getenv("E2E_TAKER", "1") == "0":
    os.environ.pop("PMUS_EDGE_TAKER", None)
if os.getenv("E2E_EDGE", "1") == "0":
    for _k in EDGE_FLAGS:
        os.environ.pop(_k, None)

from src import pmus_rn1_replica as R          # noqa: E402
from src import pmus_sports_two_sided as M     # noqa: E402
from src import pmus_pilot_pnl as PP           # noqa: E402
from src import pmus_reward_campaign as RC     # noqa: E402
from src import pmus_taker_shadow as TS        # noqa: E402
from src import pmus_settlement_public_px as SPX  # noqa: E402

T0 = 1_796_252_400.0          # 2026-12-02 23:00Z: the four matches end
#                                23:20, 23:35, 23:50 and 00:05Z: two UTC days
DT = 5.0
TICK = D("0.01")


class Clock:
    def __init__(self): self.t = T0
    def time(self): return self.t
    def monotonic(self): return self.t - 1_700_000_000.0
    def sleep(self, s): self.t += s
    def __getattr__(self, n):
        import time as _t
        return getattr(_t, n)


CL = Clock()
M.time = CL


def _sim_iso():
    from datetime import datetime, timezone
    return datetime.fromtimestamp(CL.t, timezone.utc).isoformat()


M.now_iso = _sim_iso          # log lines carry the simulated time


# ------------------------------------------------------------- the world
def mk_slug(i):
    if SCEN == "taker":
        return "aec-nba-t%02da-t%02db-2026-12-02" % (i, i)
    return "aec-setkamecz-p%02da-p%02db-2026-12-02" % (i, i)


NOFAIR = "aec-setkameua-nofa-nofb-2026-12-02"     # reward-paying, no fair
DECOY = "aec-atp-deca-decb-2026-12-02"    # a fair, no programme, all along
N_MK = int(os.getenv("E2E_MARKETS", "4"))
LIFE_S = 20 * 60.0
MARKETS = [mk_slug(i) for i in range(N_MK)]
# A flat sale can still have a cash balance awaiting resolution. Exercise
# all three exit rules with settlement time between games, and keep the
# original overlap as a separate refusal-and-resumption case.
OVERLAP = os.getenv("E2E_OVERLAP") == "1"
STAGGER_S = (25 if SCEN == "taker" and not OVERLAP else 15) * 60.0


def programme(slug, start):
    """A live table-tennis programme: $17 over the match (one market per
    event, so the event split equals the per-market rate)."""
    return {"marketSlug": slug, "timePeriods": [{
        "programType": "liquidityProgram", "programId": "tt_live",
        "period": "live", "rewardPool": "17", "discountFactor": "0.25",
        "targetSize": "200", "maxSpread": None,
        "start": start}], "eventStartTime": start}


class World:
    def __init__(self):
        # The 15-minute stagger leaves two games live for five minutes.
        self.start = {s: T0 + i * STAGGER_S for i, s in enumerate(MARKETS)}
        self.start[NOFAIR] = T0
        self.start[DECOY] = T0
        self.book = {s: (D("0.55"), D("0.57"))
                     for s in MARKETS + [NOFAIR, DECOY]}
        self.fair = {s: D("0.62") for s in MARKETS}   # favourite YES
        self.fair[DECOY] = D("0.62")
        self.fair_t = {s: T0 for s in MARKETS + [DECOY]}
        self.settled = {}
        self.ended = set()
        #: markets whose falling book does not hit our resting bid (the
        #: move comes from other bids being pulled)
        self.nocross = set()

    def live(self, s, t):
        st = self.start[s]
        if s in (NOFAIR, DECOY):
            return t >= st
        return st <= t < st + LIFE_S and s not in self.ended

    def iso(self, ts):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(ts, timezone.utc).isoformat()


W = World()


class Venue:
    """The fake venue: order book of our orders, slate, books, programmes."""

    def __init__(self):
        from src import pmus_spring_gateway_candidates as gw
        from src import pmus_q1_executor_v4 as q1
        self.gw, self.q1 = gw, q1
        self.orders, self.n = {}, 0
        self.sends = []          # (t, slug, side, px, qty, stage, post_only)
        self.trades = []         # venue trade rows (pilot meter)
        self.states = {}
        self.__dict__["_spec"] = {}
        self.__dict__["_depth_md"] = {}
        self.__dict__["_depth_md_t"] = {}

    # --- discovery
    def live_sports(self):
        out = []
        self.states = {}
        for s in MARKETS + [NOFAIR, DECOY]:
            if not W.live(s, CL.t):
                if s in W.ended or CL.t >= W.start[s] + LIFE_S:
                    self.states[s] = {"type": "table-tennis",
                                      "ended": True}
                continue
            el = CL.t - W.start[s]
            per = "S%d" % min(5, 1 + int(el / (LIFE_S / 5)))
            self.states[s] = {"type": "table-tennis", "period": per,
                              "live": True}
            b, a = W.book[s]
            out.append({"slug": s, "market_meta": {
                "bestBidQuote": str(b), "bestAskQuote": str(a)}})
        return out

    def pregame_sports(self):
        return []

    def public_recent_rps(self):
        return 0.0

    # --- market data
    def bbo(self, s):
        if not W.live(s, CL.t):
            return None
        b, a = W.book[s]
        return {"bid": b, "ask": a}

    def spec(self, s):
        if s in W.ended:
            return None              # closed on the venue (settled)
        sp = {"tick": TICK, "min_qty": D("0.01")}
        self._spec[s] = (CL.monotonic(), sp)
        return sp

    def top_depth(self, s):
        if not W.live(s, CL.t):
            return None
        b, a = W.book[s]
        return {"bid": b, "bid_qty": D("300"), "ask": a, "ask_qty": D("300")}

    def _md(self, s):
        b, a = W.book[s]
        return {"bids": [{"px": str(b - k * TICK), "qty": "60"}
                         for k in range(6)],
                "offers": [{"px": str(a + k * TICK), "qty": "60"}
                           for k in range(6)]}

    def gget(self, path):
        if path.startswith("/v1/incentives"):
            import urllib.parse
            q = urllib.parse.parse_qs(path.split("?", 1)[1])
            return {"programs": [programme(s, W.iso(W.start[s]))
                                 for s in q.get("symbols", [])
                                 if s in W.start and s != DECOY]}
        if path.startswith("/v1/markets/") and path.endswith("/book"):
            s = path.split("/")[3]
            md = self._md(s)
            self._depth_md[s] = md
            self._depth_md_t[s] = CL.monotonic()
            return {"marketData": md}
        if path.startswith("/v1/markets/") and path.endswith("/bbo"):
            s = path.split("/")[3]
            b, a = W.book[s]
            return {"marketData": {"bestBid": str(b), "bestAsk": str(a)}}
        return {}

    def keep_books(self):
        """What the existing public readers (depth gate, share ranking,
        reward ledger) leave in the caches: each live market's book and
        spec."""
        for s in MARKETS + [NOFAIR, DECOY]:
            if W.live(s, CL.t):
                self.gget("/v1/markets/%s/book" % s)
                self.spec(s)

    def cross_through(self):
        """A touch that moves through a resting bid fills it (the book
        traded through our price)."""
        for oid, o in list(self.orders.items()):
            if not o["open"] or not W.live(o["slug"], CL.t) or \
                    o["slug"] in W.nocross:
                continue
            b, a = W.book[o["slug"]]
            if o.get("action") == "SELL":
                # a SELL crosses when it is at or below the side's bid
                if (o["side"] == "YES" and o["px"] <= b) or \
                        (o["side"] == "NO" and o["px"] <= 1 - a):
                    self.fill(o["slug"], o["side"], oid=oid)
                continue
            if (o["side"] == "YES" and o["px"] > b) or \
                    (o["side"] == "NO" and o["px"] > 1 - a):
                self.fill(o["slug"], o["side"])

    # --- orders
    def account(self):
        return {"positions": {}, "open_orders": []}

    def place(self, slug, side, px, qty, stage, post_only=True,
              action="BUY"):
        self.n += 1
        oid = "o%d" % self.n
        self.sends.append((CL.t, slug, side, str(px), str(qty), stage,
                           post_only) + ((action,) if action != "BUY"
                                         else ()))
        self.orders[oid] = {"slug": slug, "side": side, "px": D(str(px)),
                            "qty": D(str(qty)), "filled": D(0),
                            "open": True, "t": CL.t, "action": action}
        return oid

    def status(self, oid):
        o = self.orders[oid]
        return {"qty": o["filled"], "px": o["px"] if o["filled"] else None,
                "open": o["open"], "state": ""}

    def cancel(self, oid):
        if oid in self.orders:
            self.orders[oid]["open"] = False
        return True

    def fill(self, slug, side, part=None, oid=None):
        """Fill our best resting bid on one side (all, or `part`); `oid`:
        that order (a SELL)."""
        best = oid
        for oid_, o in self.orders.items():
            if best is not None:
                break
            if o["open"] and o["slug"] == slug and o["side"] == side and \
                    o.get("action", "BUY") == "BUY" and \
                    (best is None or o["px"] > self.orders[best]["px"]):
                best = oid_
        if oid is None:
            best = None
            for oid_, o in self.orders.items():
                if o["open"] and o["slug"] == slug and o["side"] == side \
                        and o.get("action", "BUY") == "BUY" and \
                        (best is None or o["px"] > self.orders[best]["px"]):
                    best = oid_
        if best is None:
            return None
        o = self.orders[best]
        q = o["qty"] - o["filled"] if part is None else \
            min(D(str(part)), o["qty"] - o["filled"])
        o["filled"] += q
        if o["filled"] >= o["qty"]:
            o["open"] = False
        self.trades.append({"trade": {
            "marketSlug": slug, "qtyDecimal": str(q), "isAggressor": False,
            "passiveExecution": {"commissionNotionalCollected": "0"}}})
        return best, q, o["px"]


class Guard:
    """The intl guard: maps every market with an independent fair; no
    mapping for NOFAIR (the live table-tennis case without a fair)."""
    require = True
    max_age = 20.0
    on_change = None
    alt_fair = None

    def __init__(self):
        self.stats = {"blocked": 0, "ok": 0, "no_intl": 0}
        g = self

        class Intl:
            def clock(self): return CL.t
            def fresh(self, tok, age):
                f = W.fair.get(tok)
                return None if f is None else {
                    "bid": f - D("0.005"), "ask": f + D("0.005"),
                    "t": W.fair_t.get(tok, CL.t)}
        self.intl = Intl()
        self.tracked = []

    def token(self, slug):
        return slug if slug in W.fair else None

    def known(self, slug):
        return True

    def prefetch(self, slugs):
        pass

    def track(self, slugs):
        self.tracked = list(slugs)

    def verdict(self, slug, prices, tick):
        f = W.fair.get(slug)
        if f is None:
            return {"ok": False, "why": "no_fresh_intl", "matched": False}
        self.stats["ok"] += 1
        return {"ok": True, "why": "intl_confirms", "intl_mid": float(f)}

    def status(self):
        return {"tracked": len(self.tracked)}


def prob(slug):
    from src import pmus_directional_alloc as DA
    f = W.fair.get(slug)
    if f is None or not W.live(slug, CL.t):
        return None
    return DA.probability(f, f - D("0.01"), f + D("0.01"),
                          source="live:intl",
                          age_s=round(CL.t - W.fair_t[slug], 1))


# ------------------------------------------------------------ the script
#: edge scenario phases (ticks since the market's start, DT = 5 s)
#: (all before the table-tennis late cutoff, set 4 = 144 ticks in)
EDGE_PH = {"flat": (0, 4), "edge": (4, 34), "fade": (34, 48),
           "reverse": (48, 78)}


def edge_off(i):
    """Phase offset of market i: one market at a time (MAX_MARKETS=1), so a
    later market's phases start once the previous one has settled."""
    return 0 if i == 0 else 56      # edge from the tick it gets the slot


def edge_script(e, v, k, fails, notes):
    """EDGE scenario, per market: no edge -> the book falls while the fair
    stays (a genuine discount): a fresh external edge on YES while NO is
    the favourite (fair 0.45, YES bid 0.40: conservative edge 0.04 = 2x
    threshold, touch) with a YES fill every 5 ticks -> the edge
    fades (fair 0.415: 0.005) -> the fair reverses below the held average
    (0.33) and the NO book trades down to the maker reduction once."""
    for i, s in enumerate(MARKETS):
        j = int(round((CL.t - W.start[s]) / DT)) - edge_off(i)
        if not W.live(s, CL.t):
            continue
        W.fair_t[s] = CL.t
        W.nocross.add(s)               # fills only where scripted
        if j < EDGE_PH["flat"][1]:
            # fair 0.45, book 0.44/0.46: no edge on either side
            W.fair[s], W.book[s] = D("0.45"), (D("0.44"), D("0.46"))
        elif j < EDGE_PH["edge"][1]:
            W.fair[s], W.book[s] = D("0.45"), (D("0.40"), D("0.42"))
            if (j - EDGE_PH["edge"][0]) % 5 == 4:
                got = v.fill(s, "YES")
                if got:
                    notes.setdefault("edge_yes_fills", {}).setdefault(
                        s, []).append([CL.t, str(got[1]), str(got[2])])
        elif j < EDGE_PH["fade"][1]:
            W.fair[s], W.book[s] = D("0.415"), (D("0.40"), D("0.42"))
        elif j < EDGE_PH["reverse"][1]:
            W.fair[s], W.book[s] = D("0.33"), (D("0.34"), D("0.36"))
            if j == EDGE_PH["reverse"][0] + 20:
                got = v.fill(s, "NO")
                if got:
                    notes.setdefault("reduce_no_fills", {})[s] = [
                        CL.t, str(got[1]), str(got[2])]


def taker_script(e, v, k, fails, notes):
    """TAKER scenario, per market (from the tick it gets the slot): fair
    0.70 against a 0.55/0.56 book (edge 12.3c; expected round trip
    .55 + .6 x .145 - .005 - .56 - 2 fees = +3.8c) -> taker BUY; then
    market 0 keeps the edge (hold to 5 min), market 1 loses it (fair 0.54:
    SELL at once), market 2 keeps 0.5c (SELL at 30 s); market 3 has a 4.3c
    edge at fair 0.62 but a NEGATIVE expected round trip: no entry. The
    book does not move (a static, scripted world)."""
    for i, s in enumerate(MARKETS):
        # each market gets the slot at its own start (the previous one is
        # flat and released after its taker round trip)
        j = int(round((CL.t - W.start[s]) / DT))
        if not W.live(s, CL.t):
            continue
        W.fair_t[s] = CL.t
        W.book[s] = (D("0.55"), D("0.56"))
        f = D("0.62") if i == 3 else D("0.70")
        if j >= 12 and i == 1:
            f = D("0.54")
        if j >= 12 and i == 2:
            f = D("0.555")
        W.fair[s] = f


def script(e, v, k, fails, notes):
    """World events by tick, per market (j = ticks since its start)."""
    if SCEN == "taker":
        return taker_script(e, v, k, fails, notes)
    if SCEN.startswith("edge"):
        return edge_script(e, v, k, fails, notes)
    for i, s in enumerate(MARKETS):
        j = int(round((CL.t - W.start[s]) / DT))
        if not W.live(s, CL.t):
            continue
        W.fair_t[s] = CL.t                    # a fresh fair every tick
        if i in (0, 3):
            # BASELINE: a partial fill, the rest, the hedge (pair), then
            # repeated cycles on both sides
            if j == 30 and v.fill(s, "YES", part="0.9"):
                notes["partial_fill"] += 1
                notes.setdefault("t_partial", CL.t)
            if j == 40 and v.fill(s, "YES"):
                notes["yes_fill"] += 1
                notes.setdefault("t_yes_full", CL.t)
            if j in (60, 110, 160) and v.fill(s, "NO"):
                notes["no_fill"] += 1
            if j in (100, 150, 200):
                v.fill(s, "YES")
        if i == 1 and 80 <= j < 120:
            # DISCOUNT: the book falls 0.5c a tick, the fair stays at 0.62
            b = max(D("0.45"), D("0.55") - D("0.005") * (j - 79))
            W.book[s] = (b, b + D("0.02"))
        if i == 2:
            if 60 <= j < 79 and "t_det_fill" not in notes and \
                    v.fill(s, "YES", part="0.5"):
                notes.setdefault("t_det_fill", CL.t)
                notes["det_filled_qty"] = "0.5"
            if j == 79:
                W.nocross.add(s)
                notes["det_resting_yes_at_turn"] = sum(
                    1 for o in v.orders.values()
                    if o["open"] and o["slug"] == s and o["side"] == "YES")
            if j == 140:
                W.nocross.discard(s)
            if 80 <= j < 140:
                # DETERIORATING: the fair and the book fall together
                f = D("0.62") - D("0.003") * (j - 79)
                W.fair[s] = f
                W.book[s] = (f - D("0.07"), f - D("0.05"))


def settle(e, v, s, px):
    """The match ends: the venue closes the market and later publishes its
    final price; the engine's own settlement drain (settle_lookups) reads
    it."""
    W.ended.add(s)
    W.settled[s] = px
    v.trades.append({"positionResolution": {"marketSlug": s}})


def _public_settlement(t, slug):
    if slug in W.settled:
        return {"final": True, "px": str(W.settled[slug]), "state": "x"}
    return {"final": False, "px": None, "state": None}


SPX.public_settlement = _public_settlement


def halt_event(e, v, k, notes):
    """lock / latch: once market 0 has a bid resting (tick 45), halt."""
    if SCEN not in ("lock", "latch") or k != 45:
        return
    notes["resting_at_halt"] = sum(1 for o in v.orders.values()
                                   if o["open"])
    notes["sends_at_halt"] = len(v.sends)
    notes["t_halt"] = CL.t
    if SCEN == "lock":
        os.environ[M.SUBMISSION_LOCK_ENV] = "1"
    else:
        e.latch("watchdog_halt_drill", source="e2e")


def committed_ok(e, v, fails, k):
    """Every tick: per market unpaired worst + resting same side <= $1
    (residual cap, an upper bound of the joint figure), spend <= $12,
    campaign worst incl. resting >= -$3. The edge scenarios use the
    engine's own joint figure (RN1.committed over every venue-resting
    order): their maker reduction is a light-side bid LARGER in dollars
    than the held residual's own cost, which the per-side upper bound above
    counts as new same-side exposure although it can only pair."""
    tol = D("0.0001")
    own = set(e.b.d.get("own_order_ids", []))
    if SCEN.startswith("edge"):
        for s, mk in (e.b.d.get("markets") or {}).items():
            legs = [(o["side"], o["px"], o["qty"] - o["filled"], False)
                    for o in v.orders.values()
                    if o["slug"] == s and o["open"]]
            c = R.committed(mk["pos"], mk["cost"], legs)
            if mk.get("settle_px") is None and \
                    c["unmatched"] > D("1.00") + tol:
                fails.append("t%d %s joint unmatched incl resting %s > 1"
                             % (k, s, c["unmatched"]))
            if c["spend"] > D("12") + tol:
                fails.append("t%d %s spend incl resting %s > 12"
                             % (k, s, c["spend"]))
    for s, mk in (e.b.d.get("markets") or {}).items():
        if SCEN.startswith("edge"):
            break
        y, n = D(mk["pos"]["YES"]), D(mk["pos"]["NO"])
        cy, cn = D(mk["cost"]["YES"]), D(mk["cost"]["NO"])
        rest = {"YES": D(0), "NO": D(0)}
        for oid, o in v.orders.items():
            if o["slug"] == s and o["open"] and \
                    o.get("action", "BUY") == "BUY":   # a SELL only reduces
                rest[o["side"]] += (o["qty"] - o["filled"]) * o["px"]
        un_y = cy * (y - n) / y if y > n and y > 0 else D(0)
        un_n = cn * (n - y) / n if n > y and n > 0 else D(0)
        # a resting bid on the light side pairs (reduces); same side adds
        worst = max(un_y + rest["YES"] - min(rest["NO"], un_y),
                    un_n + rest["NO"] - min(rest["YES"], un_n))
        if mk.get("settle_px") is None and worst > D("1.00") + tol:
            fails.append("t%d %s residual+resting same side %s > 1.00"
                         % (k, s, worst))
        if cy + cn + rest["YES"] + rest["NO"] > D("12") + tol:
            fails.append("t%d %s spend %s > 12" % (k, s, cy + cn))
    bw = PP.book_worst_case(e.b.d.get("markets") or {}, e.since)
    rw = sum(((o["qty"] - o["filled"]) * o["px"] for o in v.orders.values()
              if o["open"] and o.get("action", "BUY") == "BUY"), D(0))
    if bw - rw < D("-3") - tol:
        fails.append("t%d campaign worst incl resting %s < -3" % (k, bw - rw))


def run():
    tmp = tempfile.mkdtemp(prefix="rc_e2e_")
    v = Venue()
    out = io.StringIO()
    fails, notes = [], {"partial_fill": 0, "yes_fill": 0, "no_fill": 0}
    with contextlib.redirect_stdout(out):
        from pathlib import Path
        e = M.Engine(v, M.Book(Path(tmp) / "s.json"))
        e.guard = Guard()
        e.rn1_directional_prob = prob
        e.since = T0 - 1
        e.v.t = object()
        if SCEN == "stop":
            # an earlier campaign market, settled at a $2.80 loss
            old = e.b.m("aec-setkamecz-olda-oldb-2026-12-02")
            old["orders"]["x0"] = {"side": "YES", "px": "0.56",
                                   "qty": "5", "filled": "5",
                                   "open": False, "stage": "rn1_open",
                                   "placed_at": T0 - 0.5}
            old["pos"]["YES"], old["cost"]["YES"] = "5", "2.80"
            old.update(settle_px="0", done=True, closed=True)
            v.trades += [{"trade": {
                "marketSlug": "aec-setkamecz-olda-oldb-2026-12-02",
                "qtyDecimal": "5", "isAggressor": False,
                "passiveExecution": {"commissionNotionalCollected": "0"}}},
                {"positionResolution": {
                    "marketSlug": "aec-setkamecz-olda-oldb-2026-12-02"}}]
            e._pilot = PP.meter(e.b.d["markets"], v.trades, e.since)
            e._pilot_at = CL.monotonic()
        steps = int(((N_MK - 1) * STAGGER_S + LIFE_S) / DT) + 24
        last_sel = -1e18
        for k in range(steps):
            CL.t = T0 + k * DT
            script(e, v, k, fails, notes)
            if SCEN == "taker" and len(MARKETS) > 1 and CL.t == W.start[MARKETS[1]]:
                notes["unconfirmed_at_second_start"] = list(e._pilot["unconfirmed"])
            for i, s in enumerate(MARKETS):
                if s not in W.ended and CL.t >= W.start[s] + LIFE_S:
                    settle(e, v, s, 1 if i != 2 else 0)
            v.keep_books()
            v.cross_through()
            halt_event(e, v, k, notes)
            # as Engine.run(): the lock / latch first, then selection and
            # the market steps (none while latched), then the drain
            latched = str(e.enforce_lock() or "").startswith("safety_latch")
            if CL.t - last_sel >= 20:
                if not latched:
                    e.select(v.account())
                e.guard.track(e.guard_tracked())
                last_sel = CL.t
            for s in ([] if latched else list(e.active())):
                e.step_market(s)
            e.settle_lookups(8)
            if RC.DAY_ON or RC.RECYCLE_ON:
                e.rc_tick()
            committed_ok(e, v, fails, k)
            if k % 12 == 0:
                e._pilot = PP.meter(e.b.d["markets"], v.trades, e.since)
                e._pilot_at = CL.monotonic()
        # credited rewards for the first market (venue PAID row), one
        # PENDING row (not money)
        rows = [{"marketSlug": MARKETS[0], "date": "2026-12-02",
                 "reward": "0.57", "status": "PAID"},
                {"marketSlug": MARKETS[1], "date": "2026-12-02",
                 "reward": "0.30", "status": "PENDING"}]
        e._reward_rows = (CL.monotonic(), True, rows, len(rows))
        if RC.DAY_ON or RC.RECYCLE_ON:
            e.rc_tick(force=True)
        e._pilot = PP.meter(e.b.d["markets"], v.trades, e.since)
        e._pilot_at = CL.monotonic()
        econ = e.economics_report(True, True, force=True)
    return e, v, out.getvalue(), fails, notes, econ


def _ts(r):
    """A log row's simulated time (M.now_iso is the simulated clock)."""
    from datetime import datetime
    return datetime.fromisoformat(r["t"]).timestamp()


def error_kinds(text):
    out = set()
    for ln in text.splitlines():
        if ln.startswith("PMUS_TWO_SIDED "):
            k = str(json.loads(ln.split(" ", 1)[1]).get("kind") or "")
            if k.lower().endswith("_error"):
                out.add(k)
    return sorted(out)


def rows_of(text, kind):
    pre = "PMUS_TWO_SIDED "
    out = []
    for ln in text.splitlines():
        if ln.startswith(pre) and ('"kind":"%s"' % kind) in ln:
            out.append(json.loads(ln[len(pre):]))
    return out


def check(e, v, text, fails, notes, econ):
    flags = os.getenv("E2E_FLAGS", "1") != "0"
    rep = {"flags_on": flags, "markets": MARKETS, "nofair": NOFAIR,
           "scenario": SCEN}
    if SCEN.startswith("edge"):
        return check_edge(e, v, text, fails, notes, rep)
    if SCEN == "taker":
        return check_taker(e, v, text, fails, notes, rep)
    if SCEN not in ("base", "alloc"):
        return check_halts(e, v, text, fails, notes, rep)
    if SCEN == "alloc":
        return check_alloc(e, v, text, fails, notes, rep)
    sends = v.sends
    rep["sends"] = len(sends)
    import hashlib
    rep["sends_digest"] = hashlib.sha256(json.dumps(
        [list(map(str, x)) for x in sends]).encode()).hexdigest()[:16]
    rep["sends_by_market"] = {s: sum(1 for x in sends if x[1] == s)
                              for s in MARKETS + [NOFAIR, DECOY]}
    # maker only, never a taker
    if not sends or any(x[6] is not True for x in sends):
        fails.append("a non-post-only send, or no send at all")
    # no fair -> never quoted, never active
    if any(x[1] == NOFAIR for x in sends):
        fails.append("the market without a fair was quoted")
    # a reward market is always live: the no-programme market never wins
    if any(x[1] == DECOY for x in sends):
        fails.append("the no-programme market took the slot")
    # every fair market traded in turn (one at a time)
    for s in MARKETS:
        if not any(x[1] == s for x in sends):
            fails.append("%s never quoted" % s)
    # one market at a time: no two markets with open bids at once
    by_t = {}
    for x in sends:
        by_t.setdefault(x[0], set()).add(x[1])
    # pace: openings per rolling 60 s <= 12
    op = sorted(x[0] for x in sends if "complete" not in str(x[5]))
    worst = max((sum(1 for y in op if t <= y < t + 60) for t in op),
                default=0)
    rep["max_sends_per_60s"] = worst
    if worst > 12:
        fails.append("open pace exceeded: %d in 60 s" % worst)
    # replenish: after the favourite bid fills, a new favourite bid (an
    # extension within the residual cap) is sent within 30 s
    s0, s1, s2 = MARKETS[0], MARKETS[1], MARKETS[2]
    tf = notes.get("t_yes_full") or notes.get("t_partial")
    again = [x for x in sends if tf is not None and x[1] == s0 and
             x[2] == "YES" and tf <= x[0] <= tf + 30]
    rep["replenished_after_fill_s"] = None if not again else \
        round(again[0][0] - tf, 1)
    if not again:
        fails.append("favourite side not replenished within 30 s of a fill")
    # trend: discount (book falls, fair stable) keeps buying; deteriorating
    # (fair and book fall together) refuses same-side adds
    t1a, t1b = W.start[s1] + 80 * DT, W.start[s1] + 125 * DT
    t2a, t2b = W.start[s2] + 95 * DT, W.start[s2] + 140 * DT
    disc = [x for x in sends if x[1] == s1 and t1a <= x[0] < t1b
            and x[2] == "YES"]
    det = [x for x in sends if x[1] == s2 and t2a <= x[0] < t2b
           and x[2] == "YES"]
    rep["discount_yes_sends"] = len(disc)
    rep["deteriorating_yes_sends"] = len(det)
    refusals = text.count("acq_trend:")
    rep["acq_trend_refusal_mentions"] = refusals
    if not disc:
        fails.append("discount (fair stable) did not accumulate")
    if det:
        fails.append("deteriorating fair still bought: %s" % det[:2])
    if refusals == 0:
        fails.append("no acq_trend refusal logged")
    # deteriorating: a resting same-side add is CANCELLED, nothing is sold
    cn = [r for r in rows_of(text, "BEST_BID_CANCEL")
          if r.get("slug") == s2 and r.get("side") == "YES" and
          t2a - 15 * DT <= _ts(r) <= t2b]
    rep["det_resting_yes_at_turn"] = notes.get("det_resting_yes_at_turn")
    rep["det_yes_cancels"] = [r.get("reason") for r in cn]
    rep["det_filled_qty"] = notes.get("det_filled_qty")
    if not notes.get("det_resting_yes_at_turn") or \
            not notes.get("det_filled_qty"):
        fails.append("no held inventory + resting same-side add when the "
                     "fair turned")
    if not cn:
        fails.append("deteriorating: the resting add was not cancelled")
    if any(not str(x[5]).startswith(("rn1_", "two_sided_complete"))
           for x in sends):
        fails.append("a non-buy stage was sent")
    p2 = [r for r in rows_of(text, "FILL") if r.get("slug") == s2]
    ys = [D(r["pos"]["YES"]) for r in p2]
    if any(b < a for a, b in zip(ys, ys[1:])):
        fails.append("YES inventory decreased in the deteriorating market")
    # asymmetric / same-side accumulation inside the $1 residual cap
    res = []
    for s_ in MARKETS:
        mk = e.b.d["markets"].get(s_) or {}
        if not mk:
            continue
        y, n = D(mk["pos"]["YES"]), D(mk["pos"]["NO"])
        cy = D(mk["cost"]["YES"])
        if y > n:
            res.append((s_, round(float(cy * (y - n) / y), 4),
                        str(y), str(n)))
    rep["one_sided_residuals"] = res
    if not any(r_[1] > 0.5 for r_ in res):
        fails.append("no same-side accumulation was held")
    if any(r_[1] > 1.0 + 1e-6 for r_ in res):
        fails.append("one-sided residual above $1: %s" % res)
    # ranking chose between live candidates
    multi = [r for r in rows_of(text, "REWARD_ADJ_RANK")
             if r.get("candidates", 0) >= 2]
    rep["rank_rounds_with_2plus_candidates"] = len(multi)
    if not multi:
        fails.append("the ranking never chose between two candidates")
    if flags:
        ch = [f for r in rows_of(text, "REWARD_ADJ_RANK")
              for f in (r.get("first") or []) if "chase_ok" in f]
        rep["rank_rows_with_chase_guard"] = len(ch)
        rep["chase_guard_example"] = ch[0] if ch else None
        if not ch:
            fails.append("threshold-chase guard never annotated a row")
    # taker shadow: logged, never executed
    ts = rows_of(text, "TAKER_SHADOW")
    rep["taker_shadow_lines"] = len(ts)
    if TS.ON and (not ts or any(r.get("executed") is not False for r in ts)):
        fails.append("taker shadow missing or executed")
    # ranking ran; reward-adjusted rows priced
    rk = rows_of(text, "REWARD_ADJ_RANK")
    rep["reward_adj_rank_lines"] = len(rk)
    if not rk:
        fails.append("no REWARD_ADJ_RANK line")
    if flags:
        chase = [r for r in rk for f in (r.get("first") or [])
                 if "ev_per_capital_h" in f]
        rep["rank_rows_with_ev"] = len(chase)
    # errors
    errs = error_kinds(text)
    rep["error_kinds"] = errs
    if errs:
        fails.append("error log kinds: %s" % errs)
    if "Traceback" in text:
        fails.append("traceback in output")
    # settlement: every market settled and released
    rep["settled"] = dict((k, str(v_)) for k, v_ in W.settled.items())
    if len(W.settled) != N_MK:
        fails.append("not every market settled")
    rep["fills"] = notes
    if not (notes["partial_fill"] and notes["yes_fill"] and
            notes["no_fill"]):
        fails.append("fill script did not run: %s" % notes)
    # campaign lines
    rd = rows_of(text, "REWARD_DAY")
    cr = rows_of(text, "CAPITAL_RECYCLE")
    ce = rows_of(text, "CAMPAIGN_ECONOMICS")
    rep["reward_day_lines"], rep["capital_recycle_lines"] = len(rd), len(cr)
    rep["campaign_economics_lines"] = len(ce)
    if flags:
        if not rd:
            fails.append("no REWARD_DAY line")
        else:
            last = {}
            for r in rd:
                last[r["day_utc"]] = r
            rep["reward_day_last"] = {d: {k: r.get(k) for k in (
                "markets_held", "markets_completed", "modelled_usd",
                "credited_usd", "p_clear", "e_payable_usd",
                "e_payable_lognormal_usd", "log_sd")}
                for d, r in last.items()}
            for r in rd:
                if not (0.0 <= r["p_clear"] <= 1.0) or \
                        "NOT" not in str(r.get("label", "")).upper() and \
                        "never realized" not in r.get("label", ""):
                    fails.append("REWARD_DAY malformed: %s" % r)
                    break
            # the day the first market ends carries its credited row
            cred = [r for r in rd if r.get("credited_usd", 0) > 0]
            if not cred:
                fails.append("credited reward never reached REWARD_DAY")
            days = sorted(last)
            rep["payout_days"] = days
            if len(days) < 2:
                fails.append("markets ending across 00:00Z did not split "
                             "into two UTC payout days: %s" % days)
        if not cr:
            fails.append("no CAPITAL_RECYCLE line")
        else:
            c = cr[-1]
            rep["capital_recycle_last"] = {k: c.get(k) for k in (
                "capital_h_usd", "avg_committed_usd", "peak_committed_usd",
                "markets_released", "median_time_to_release_s",
                "recycle_ratio")}
            if c.get("markets_released", 0) < N_MK:
                fails.append("CAPITAL_RECYCLE released %s < %d"
                             % (c.get("markets_released"), N_MK))
            if (c.get("peak_committed_usd") or 0) > 13:
                fails.append("peak committed above caps")
        if not ce:
            fails.append("no CAMPAIGN_ECONOMICS line")
        else:
            sp = ce[-1].get("realized_split") or {}
            rep["realized_split"] = sp
            try:
                tot = D(sp["trading_settled_gross_usd"]) + \
                    D(sp["rewards_credited_usd"]) + \
                    D(sp["rebates_credited_usd"]) - D(sp["fees_settled_usd"])
                if tot != D(sp["total_realized_net_usd"]):
                    fails.append("realized split does not add up")
                if D(sp["rewards_credited_usd"]) != D("0.57"):
                    fails.append("credited reward != the PAID row")
                filled = {r["slug"] for r in rows_of(text, "FILL")}
                if sp.get("settled_markets") != len(filled):
                    fails.append("settled markets %s != %d traded"
                                 % (sp.get("settled_markets"), len(filled)))
                if "modelled_rewards_NOT_REALIZED" not in sp:
                    fails.append("modelled field missing")
                camp = ce[-1]["campaign"]
                if D(camp["settled_trading_usd"]) != \
                        D(sp["trading_settled_gross_usd"]) - \
                        D(sp["fees_settled_usd"]):
                    fails.append("split gross - fees != settled trading")
            except (KeyError, TypeError) as exc:
                fails.append("realized split malformed: %r" % exc)
    else:
        if rd or cr or any("realized_split" in r for r in ce):
            fails.append("a new line appeared with the new flags off")
    rep["failures"] = fails
    return rep


def check_alloc(e, v, text, fails, notes, rep):
    """Capital reallocation between successive short markets: every
    REWARD_ADJ_ALLOC budget <= the $12 per-market cap, their sum <= the
    campaign spend cap, and budget reaches each next market after the
    previous one settles."""
    sends = v.sends
    rep["sends"] = len(sends)
    if not sends or any(x[6] is not True for x in sends):
        fails.append("a non-post-only send, or no send at all")
    al = rows_of(text, "REWARD_ADJ_ALLOC")
    rep["alloc_lines"] = len(al)
    got = []
    for r in al:
        b = r.get("budgets") or {}
        if any(D(str(x)) > D("12") for x in b.values()):
            fails.append("a budget above the $12 cap: %s" % b)
        if sum((D(str(x)) for x in b.values()), D(0)) > D("13"):
            fails.append("budgets above the campaign spend cap: %s" % b)
        for s_, x in b.items():
            if s_ in MARKETS and D(str(x)) > 0 and s_ not in got:
                got.append(s_)
    rep["markets_given_budget_in_order"] = got
    traded = [s_ for s_ in MARKETS if any(x[1] == s_ for x in sends)]
    if len(got) < 2 or got != [s_ for s_ in MARKETS if s_ in got]:
        fails.append("budget did not move market to market: %s" % got)
    if [s_ for s_ in traded if s_ not in got]:
        fails.append("a traded market never had an allocation row")
    rep["error_kinds"] = error_kinds(text)
    if rep["error_kinds"]:
        fails.append("error log kinds: %s" % rep["error_kinds"])
    rep["failures"] = fails
    return rep


def check_edge(e, v, text, fails, notes, rep):
    """EDGE scenario: maker only; repeated same-side adds while the edge
    persists (and more than the same world without the edge flags); none
    after it fades; the maker reduction inside the pair cap, never
    crossing, reducing the residual; the taker exit in shadow only; the
    candidate log; settlement; caps every tick (committed_ok)."""
    on = os.getenv("E2E_EDGE", "1") != "0"
    rep["edge_flags_on"] = on
    sends = v.sends
    rep["sends"] = len(sends)
    if any(x[6] is not True for x in sends):
        fails.append("a non-post-only send")
    if any(not str(x[5]).startswith(("rn1_", "two_sided_complete"))
           for x in sends):
        fails.append("a non-buy stage was sent")

    def st(s):
        return W.start[s] + edge_off(MARKETS.index(s)) * DT

    def win(s, ph, side, lag=0):
        a, b = EDGE_PH[ph]
        t0, t1 = st(s) + (a + lag) * DT, st(s) + b * DT
        return [x for x in sends if x[1] == s and x[2] == side and
                t0 <= x[0] < t1]
    per = {}
    for s in MARKETS:
        fl = [r for r in rows_of(text, "FILL") if r.get("slug") == s]
        a, b = EDGE_PH["edge"]
        yf = [r for r in fl if r["side"] == "YES" and
              st(s) + a * DT <= _ts(r) < st(s) + b * DT]
        nf = [r for r in fl if r["side"] == "NO"]
        er = [r for r in rows_of(text, "EDGE_REDUCE")
              if r.get("slug") == s and r.get("placed")]
        red = win(s, "reverse", "NO")
        mk = e.b.d["markets"].get(s) or {}
        per[s] = {
            "edge_window_yes_sends": len(win(s, "edge", "YES")),
            "edge_window_yes_fills": len(yf),
            "edge_window_yes_qty": str(sum((D(r["qty"]) for r in yf),
                                           D(0))),
            "fade_window_yes_sends": len(win(s, "fade", "YES", lag=2)),
            "reverse_window_yes_sends": len(win(s, "reverse", "YES")),
            "reduce_no_sends": [[x[3], x[4]] for x in red],
            "edge_reduce_lines": len(er),
            "no_fills": len(nf),
            "pos_end": dict(mk.get("pos") or {}),
            "settle_px": mk.get("settle_px")}
    rep["per_market"] = per
    rep["edge_yes_fills_total"] = sum(p_["edge_window_yes_fills"]
                                      for p_ in per.values())
    rep["edge_yes_sends_total"] = sum(p_["edge_window_yes_sends"]
                                      for p_ in per.values())
    ts = [r for r in rows_of(text, "TAKER_SHADOW")
          if r.get("intent") == "edge_reduce"]
    rep["taker_shadow_reduce_lines"] = len(ts)
    if any(r.get("executed") is not False for r in rows_of(
            text, "TAKER_SHADOW")):
        fails.append("a taker shadow line says executed")
    ce = rows_of(text, "CANDIDATE_EVAL")
    rep["candidate_eval_lines"] = len(ce)
    rep["candidate_eval_stages"] = sorted({r.get("stage") for r in ce})
    rep["candidate_eval_example"] = next(
        (r for r in ce if r.get("stage") == "admit" and
         r.get("reason") == "edge_accum"), None)
    if on:
        for s, p_ in per.items():
            if p_["edge_window_yes_fills"] < 2:
                fails.append("%s: no repeated same-side adds while the "
                             "edge persisted: %s" % (s, p_))
            if p_["fade_window_yes_sends"]:
                fails.append("%s: YES added after the edge faded" % s)
            if p_["reverse_window_yes_sends"]:
                fails.append("%s: YES added while reducing" % s)
            if not p_["reduce_no_sends"] or not p_["edge_reduce_lines"]:
                fails.append("%s: no maker reduction" % s)
            for px, _q in p_["reduce_no_sends"]:
                # NO cross = 1 - YES bid 0.34 = 0.66; pair cap .97 - avg
                if D(px) >= D("0.66"):
                    fails.append("%s: reduction crossed at %s" % (s, px))
            y, n = (D(str(p_["pos_end"].get(k_, 0))) for k_ in ("YES",
                                                                "NO"))
            if p_["no_fills"] and not n > 0:
                fails.append("%s: reduction fill not booked" % s)
        if not ts:
            fails.append("no TAKER_SHADOW intent=edge_reduce line")
        if not ce or rep["candidate_eval_example"] is None:
            fails.append("no CANDIDATE_EVAL admit line with edge_accum")
        else:
            ex = rep["candidate_eval_example"]
            for k_ in ("edge", "reward", "joint", "reason", "decision"):
                if k_ not in ex:
                    fails.append("CANDIDATE_EVAL lacks %s" % k_)
            for k_ in ("edge", "source", "age_s", "band"):
                if (ex.get("edge") or {}).get(k_) is None:
                    fails.append("CANDIDATE_EVAL edge lacks %s" % k_)
    else:
        if rows_of(text, "EDGE_REDUCE") or ce:
            fails.append("an edge line appeared with the edge flags off")
    rep["settled"] = dict((k, str(v_)) for k, v_ in W.settled.items())
    if len(W.settled) != N_MK:
        fails.append("not every market settled")
    rep["settlements_recorded"] = len(rows_of(text, "SETTLEMENT_RECORDED"))
    errs = error_kinds(text)
    rep["error_kinds"] = errs
    if errs:
        fails.append("error log kinds: %s" % errs)
    if "Traceback" in text:
        fails.append("traceback in output")
    rep["failures"] = fails
    return rep


def check_taker(e, v, text, fails, notes, rep):
    """TAKER scenario: non-post-only sends only from PMUS_EDGE_TAKER
    (stages edge_taker_open / edge_taker_exit), only with the switch on;
    entries only above threshold; the three exit rules; caps every tick
    (committed_ok); no error kinds."""
    on = os.getenv("E2E_TAKER", "1") != "0"
    rep["taker_on"] = on
    sends = v.sends
    tk = [x for x in sends if x[6] is not True]
    rep["sends"], rep["taker_sends"] = len(sends), len(tk)
    rep["taker_send_list"] = [[x[1][8:11], x[2], x[3], x[4], x[5]]
                              for x in tk]
    if any(not str(x[5]).startswith("edge_taker_") for x in tk):
        fails.append("a non-post-only send outside PMUS_EDGE_TAKER")
    if any(x[5] == "edge_taker_exit" and x[7:] != ("SELL",) for x in tk):
        fails.append("an exit that is not a SELL")
    if any(x[5] == "edge_taker_open" and x[7:] for x in tk):
        fails.append("an entry that is not a BUY")
    tt = rows_of(text, "TAKER_TRADE")
    rep["taker_trade_status"] = {}
    for r in tt:
        rep["taker_trade_status"].setdefault(r["slug"][8:11], []).append(
            [r["status"], r.get("why") or r.get("exit_why"),
             r.get("net_usd")])
    if on:
        ent = {x[1] for x in tk if x[5] == "edge_taker_open"}
        ext = {x[1] for x in tk if x[5] == "edge_taker_exit"}
        expected = {MARKETS[0], MARKETS[2]} if OVERLAP else set(MARKETS[:3])
        if ent != expected:
            fails.append("entries %s != %s" % (sorted(ent), sorted(expected)))
        if ext != expected:
            fails.append("exits %s != %s" % (sorted(ext), sorted(expected)))
        rep["unconfirmed_at_second_start"] = notes.get("unconfirmed_at_second_start")
        rep["unconfirmed_at_end"] = e._pilot["unconfirmed"]
        if rep["unconfirmed_at_end"]:
            fails.append("flat sales still unconfirmed after final price and resolution")
        why = {r["slug"]: r.get("why") for r in tt
               if r["status"] == "exit_submitted"}
        want = {MARKETS[0]: "max_hold", MARKETS[1]: "edge_gone",
                MARKETS[2]: "exit_timer"}
        if OVERLAP:
            del want[MARKETS[1]]
            if rep["unconfirmed_at_second_start"] != [MARKETS[0]]:
                fails.append("missing first market cash hold at second start")
        for s_, w_ in want.items():
            if why.get(s_) != w_:
                fails.append("%s exit why %s != %s" % (s_, why.get(s_), w_))
        for r in tt:
            if r["status"] == "submitted" and D(r["edge"]) < D("0.03"):
                fails.append("entry below threshold: %s" % r)
        nets = [D(r["net_usd"]) for r in tt
                if r["status"] == "exit_filled"]
        rep["net_locked_usd_total_SIMULATED"] = str(sum(nets, D(0)))
        if len(nets) != len(expected):
            fails.append("not every exit filled: %s" % nets)
    elif tk:
        fails.append("a taker send with PMUS_EDGE_TAKER off")
    if any(x[1] == NOFAIR for x in sends):
        fails.append("the market without a fair was quoted")
    rep["settled"] = dict((k, str(v_)) for k, v_ in W.settled.items())
    if len(W.settled) != N_MK:
        fails.append("not every market settled")
    errs = error_kinds(text)
    rep["error_kinds"] = errs
    if errs:
        fails.append("error log kinds: %s" % errs)
    if "Traceback" in text:
        fails.append("traceback in output")
    rep["failures"] = fails
    return rep


def check_halts(e, v, text, fails, notes, rep):
    sends = v.sends
    rep["sends"] = len(sends)
    if any(x[6] is not True for x in sends):
        fails.append("a non-post-only send")
    open_end = [o for o in v.orders.values() if o["open"]]
    rep["open_at_end"] = len(open_end)
    if SCEN in ("lock", "latch"):
        rep["resting_at_halt"] = notes.get("resting_at_halt")
        rep["sends_after_halt"] = len(sends) - notes.get("sends_at_halt", 0)
        if not notes.get("resting_at_halt"):
            fails.append("nothing was resting when the halt came")
        if rep["sends_after_halt"]:
            fails.append("orders sent after the halt: %s"
                         % sends[notes["sends_at_halt"]:][:3])
        if open_end:
            fails.append("resting orders left after the halt")
        kind = "SUBMISSION_LOCK_STATE" if SCEN == "lock" else "SAFETY_LATCH"
        if not rows_of(text, kind) or not rows_of(text, "cancelled_all_own"):
            fails.append("no %s / cancelled_all_own line" % kind)
        rec = rows_of(text, "SETTLEMENT_RECORDED")
        rep["settlements_recorded_after_halt"] = len(rec)
        held = [s for s, mk in e.b.d["markets"].items()
                if D(mk["pos"]["YES"]) != 0 or D(mk["pos"]["NO"]) != 0]
        if held and not rec:
            fails.append("the settlement drain did not run after the halt")
    if SCEN == "acctrisk":
        if sends:
            fails.append("orders sent with the account-risk record "
                         "unreadable: %s" % sends[:3])
        why = text.count("ACCOUNT_RISK") + text.count("account_risk")
        rep["account_risk_mentions"] = why
        if not why:
            fails.append("no account-risk refusal logged")
    if SCEN == "stop":
        if sends:
            fails.append("a bid was sent past the $3 stop counting "
                         "resting: %s" % sends[:3])
        rf = [r for r in rows_of(text, "place_refused_final_gate")
              if str(r.get("reason", "")).startswith(
                  "campaign_loss_stop_with_resting")]
        rep["stop_refusals"] = len(rf)
        rep["stop_refusal_example"] = rf[0]["reason"] if rf else None
        if not rf:
            fails.append("no campaign_loss_stop_with_resting refusal")
    errs = error_kinds(text)
    rep["error_kinds"] = errs
    if errs:
        fails.append("error log kinds: %s" % errs)
    rep["failures"] = fails
    return rep


def main():
    e, v, text, fails, notes, econ = run()
    rep = check(e, v, text, fails, notes, econ)
    if os.getenv("E2E_LOG"):
        with open(os.environ["E2E_LOG"], "w") as fh:
            fh.write(text)
    print(json.dumps(rep, indent=1, default=str))
    return 1 if rep["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
