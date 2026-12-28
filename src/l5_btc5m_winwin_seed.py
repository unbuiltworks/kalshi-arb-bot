"""BTC5m two-sided Win-Win seed + protected accumulation (pure; stdlib only; no I/O).

DEFAULT OFF. Only `L5_BTC5M_WINWIN_SEED=ON` makes the executor call this module; unset or any other value and
the executor never imports it. It is a controller MODE inside the existing executor, not a service: every order it
proposes is a post-only maker BUY that the executor sends through `_place`, so every existing hard cap,
reservation, the post-only guard, the arming chain, the one-market rule and every stop still apply. There is NO
taker path in this module (taker completion exists only as an offline replay comparison under
analysis/l5/btc5m/divergence/tools/); `propose()` can only ever return `post_only=True`.

STATE (logged every step)
  qty/cost        venue-confirmed filled UP/DOWN quantity and all-in cost (fees included), from the durable ledger
  payoff[o]       settlement value if outcome o wins = qty[o] - total cost
  floor           min(qty_UP, qty_DOWN) - C  (= min over outcomes of payoff; complementary $1 contracts)
  reserved_floor  ANY-SUBSET BOUND. For each outcome o separately: payoff[o] minus the FULL remaining cost
                  (q_left * (px + fee/share)) of every outstanding order (resting, partially filled, cancel-pending,
                  just submitted) on the side that does NOT pay in o; orders on the side that pays in o are
                  reserved at min(0, q_left*(1 - px) - fee), i.e. 0 for any buy below $1. A buy's contribution
                  to outcome o is linear in its filled quantity, so over every subset of orders and every partial
                  quantity the minimum for o is reached by filling exactly the non-paying orders completely and
                  nothing else. Hence reserved_floor = min over all fill subsets and partial amounts, per outcome,
                  of the settlement payoff -- not just the all-fill case.
  high_water      max filled floor reached in fill order (durable: recomputed from the ledger's fills)
  threshold       the configured floor for the budget mode (below)
  budget          max(0, reserved_floor - threshold)
  max_qty[side]   the largest next purchase on `side` at its maker price that keeps reserved_floor >= threshold

POSITION STATES
  SEEDING                  flat, inside the seed window: one seed leg at a time, maker, below the prevailing bid
  SEED_PARTIAL             one leg filled (or both filled without a positive floor yet)
  SEED_FAILED              flat after the seed window: no further orders this window
  WIN_WIN_ESTABLISHED      high_water > 0 and no accumulation budget / too late
  PROTECTED_ACCUMULATION   high_water > 0 and budget > 0: cheap-side / reversal adds within the budget
  LATE                     t >= last_add_s: no new orders

BUDGET MODES (`mode`)
  FLOOR0    threshold 0: the reserved floor never goes below zero once seeded
  PCT       threshold retain_frac * high_water (requires high_water > 0)
  DOWNSIDE  threshold -downside_usd (an approved bounded downside; the executor's caps still bind)
Seeding is the one place the floor may be negative: the seed legs are bounded by seed_downside_usd.
PROTECTED-MODE INVARIANT: in WIN_WIN_ESTABLISHED / PROTECTED_ACCUMULATION no proposal may take reserved_floor
below threshold, which bounds the floor after every outstanding order fills simultaneously.
No accumulation rule is established by settled evidence; this mode is under offline test only.

PHASE SCHEDULE (param `phased`, default 0 = the policy above, unchanged). With phased=1, by seconds into the window:
  EARLY   t <  early_until_s     seed, then attractive acquisition: same-side swing adds and complements
  MIDDLE  early_until_s <= t < late_from_s
                                 complements on swings and same-side swing adds, each only within the budget
                                 (protected) or within seed_downside_usd (unprotected)
  LATE_COMPLETION late_from_s <= t < complete_until_s
                                 NO new exposure: only a COMPLETE of the light side, at most the imbalance
  LATE    t >= complete_until_s  no orders
Decisions use the AGGREGATE inventory: the payoff vector of all filled lots (all-in cost incl. fees) with every
outstanding order reserved at its worst (any subset, any partial fill). No initial profitable pair is required.
  COMPLETE (any phase): buy the outcome with the lowest reserved payoff, q <= the payoff gap, priced at
    min(maker bid, 1 - d(t) - fee); before the late phase additionally lowered until the whole matched inventory
    keeps floor >= d(t) per matched share once it fills (no early near-par completion). Allowed iff the whole-inventory worst case is STRICTLY higher once it fills
    (hence >= before at every partial fill) and the price + fee <= mid (expected-at-mid not lowered). d(t) falls
    linearly from disc_early to disc_late: completion becomes more aggressive toward settlement and may deploy
    additional capital when that reduces downside (executor caps still bind).
  EXTEND (EARLY/MIDDLE): replenish a side at its bid when it is `swing` below that side's own average lot cost.
  ACQUIRE (EARLY only; replaces the one-shot seed legs): repeated acquisition of either side at its bid,
    cheaper side first, when price + fee <= mid (positive expected value at mid).
  EXTEND/ACQUIRE keep the reserved floor >= threshold (protected) or >= -seed_downside_usd (not yet protected).
A residual with no floor-improving completion is held to settlement; this module never sells.

PAIR MODE (phased=2, default off; phased=1 unchanged). Objective: profitable AGGREGATE pair acquisition, not a
forecast of BTC direction. Same phase schedule. EARLY/MIDDLE: a lot of side S at its maker bid (add_qty, within
the budget) is admitted iff, with every outstanding order and this lot filled and the unmatched shares completed
at the achievable complement cost C_target(t) (the opposite side's bid less the training offset reached with
simulated maker fill probability >= pair_q for the seconds remaining, PAIR_DROP; none when even the current
price fills with probability < pair_q), the projected aggregate cost <= paired shares * (1 - margin(t)),
margin falling linearly from pair_margin_early (t=0) to pair_margin_late (late_from_s). The lot must also keep
|imbalance| <= max_imbalance_shares when it adds to the imbalance, and the any-subset reserved floor >= the
budget threshold. The light side is preferred, then the cheaper price.
Option-B fix (owner-approved): before every lot, a COMPLETE of the lowest-payoff outcome is proposed at any time
before LATE_COMPLETION, sized to the any-subset payoff gap (capped by the executor cap room), priced at
min(maker bid, 1 - margin(t) - fee - heavy-side average lot cost), and admitted iff the any-subset floor strictly
rises once it fills: no pair_admits and no c_target. A lot is also admitted when it lowers the projected cost
per paired share (marginal effect; sunk near-par pairs do not block it); locked profit may be reinvested down to
the budget threshold, never below. There is NO bid+fee<=mid gate and no
directional or adverse-selection filter on opening/accumulation buys. LATE_COMPLETION and LATE are exactly the
phased=1 logic (floor-improving COMPLETE only; residual held). [Superseded for LATE_COMPLETION by the option-B
fix below: PAIR's late phase places only a PROFITABLE floor-improving COMPLETE; it never buys a loss-making pair.]
No accumulation rule is established by settled evidence.
"""
import json
import os
from decimal import Decimal as D, InvalidOperation

ENV = "L5_BTC5M_WINWIN_SEED"
PARAMS_ENV = "L5_BTC5M_WINWIN_SEED_PARAMS"
REASON = "WINWIN_SEED"
INVALID = "INVALID"
UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")

SEEDING, SEED_PARTIAL, SEED_FAILED = "SEEDING", "SEED_PARTIAL", "SEED_FAILED"
WIN_WIN_ESTABLISHED, PROTECTED_ACCUMULATION, LATE = "WIN_WIN_ESTABLISHED", "PROTECTED_ACCUMULATION", "LATE"
MODES = ("FLOOR0", "PCT", "DOWNSIDE")

DEFAULTS = {"mode": "PCT", "seed_qty": D("1"), "seed_offset_ticks": D("6"), "seed_max_pair": D("0.98"),
            "seed_until_s": D("90"), "seed_downside_usd": D("0.60"), "swing": D("0.20"), "add_qty": D("0.5"),
            "retain_frac": D("0.5"), "downside_usd": D("0.10"), "last_add_s": D("285"),
            "maker_fee_per_share": D("0"), "min_qty": D("0.01"),
            "phased": D("0"), "early_until_s": D("120"), "late_from_s": D("210"), "complete_until_s": D("295"),
            "disc_early": D("0.20"), "disc_late": D("0.02"),
            "pair_q": D("0.75"), "pair_margin_early": D("0.10"), "pair_margin_late": D("0.02"),
            "max_imbalance_shares": D("2"), "two_sided_open": D("0")}
BOUNDS = {"seed_qty": (ZERO, D("10")), "seed_offset_ticks": (ZERO, D("20")), "seed_max_pair": (D("0.5"), ONE),
          "seed_until_s": (ZERO, D("300")), "seed_downside_usd": (ZERO, D("2")), "swing": (ZERO, D("0.5")),
          "add_qty": (ZERO, D("10")), "retain_frac": (ZERO, ONE), "downside_usd": (ZERO, D("2")),
          "last_add_s": (ZERO, D("300")), "maker_fee_per_share": (ZERO, D("0.05")), "min_qty": (ZERO, ONE),
          "phased": (ZERO, D("2")), "early_until_s": (ZERO, D("300")), "late_from_s": (ZERO, D("300")),
          "complete_until_s": (ZERO, D("300")), "disc_early": (D("0.01"), D("0.5")),
          "disc_late": (D("0.01"), D("0.5")), "pair_q": (D("0.25"), D("0.75")),
          "pair_margin_early": (ZERO, D("0.5")), "pair_margin_late": (ZERO, D("0.5")),
          "max_imbalance_shares": (ZERO, D("10")), "two_sided_open": (ZERO, ONE)}
LATE_COMPLETION = "LATE_COMPLETION"
EARLY, MIDDLE = "EARLY", "MIDDLE"
PAIR_MODE = D("2")
# PAIR mode (phased=2) achievable-complement table, derived OFFLINE from SIMULATED MAKER FILLS on TRAINING
# tapes only by analysis/l5/btc5m/divergence/tools/derive_ctarget.py (first 60% of the chronologically sorted
# window cache, 1213 windows; the 809 held-out windows were not read; sim_ww.py fill model: touch-through by
# one tick, queue share 0.5, 2 s latency, 0.5-share lot). Entry i (30*i..30*i+29 s remaining) for fill
# probability p is the largest offset below the side's current price at which a resting maker bid fully filled
# before the window ended in >= p of training samples; None = even at the current price the simulated fill
# rate was < p (no achievable completion). Symmetric in side; uses no direction.
PAIR_BUCKET_S = 30
_N = None
PAIR_DROP = {D("0.25"): (_N,) + tuple(D(x) for x in ("0.01", "0.13", "0.21", "0.26", "0.32", "0.37", "0.41",
                                                      "0.44", "0.47")),
             D("0.5"): (_N, _N) + tuple(D(x) for x in ("0", "0.04", "0.09", "0.12", "0.16", "0.21", "0.26",
                                                        "0.32")),
             D("0.75"): (_N, _N, _N, _N) + tuple(D(x) for x in ("0.01", "0.02", "0.04", "0.07", "0.09", "0.11"))}


from src import l5_btc5m_be_completion as BE  # noqa: E402


#: SIZE A/B (L5_BTC5M_SIZE_ALTERNATE=ON, default OFF). Per-window opening (flat two-sided OPEN_2S) qty
#: per side; set by the runner for the window being run, None = unchanged (add_qty). Only the opening
#: pair size changes; accumulation sizes, completion, pricing and limits are untouched.
SIZE_ENV = "L5_BTC5M_SIZE_ALTERNATE"
SIZE_QTYS_ENV = "L5_BTC5M_SIZE_AB_QTYS"
SIZE_DEFAULT_QTYS = (D("0.5"), D("1.0"))
SIZE_STATE = {"arm": None, "open_qty": None, "last_open": None, "open_target": None}


def size_alternate_on(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get(SIZE_ENV) or "").strip() == "ON"


def size_ab_qtys(env=None):
    """(even, odd) opening qty per side. Missing/invalid -> (0.5, 1.0)."""
    env = os.environ if env is None else env
    raw = (env.get(SIZE_QTYS_ENV) or "").strip()
    if not raw:
        return SIZE_DEFAULT_QTYS
    try:
        a, b = (D(x.strip()) for x in raw.split(","))
        if all(x.is_finite() and D("0.01") <= x <= D("2") for x in (a, b)):
            return (a, b)
    except (ValueError, InvalidOperation, TypeError):
        pass
    return SIZE_DEFAULT_QTYS


def size_arm_for(window_start, t0, period_s=300):
    """'S0' (even k, first qty) or 'S1' (odd k, second qty). Unknown T0 / before T0 -> 'S0'."""
    try:
        k = int(round((window_start - t0).total_seconds())) // int(period_s)
    except Exception:                                          # noqa: BLE001
        return "S0"
    return "S1" if k >= 0 and k % 2 == 1 else "S0"


#: S1-ONLY RISK LIMITS (owner Option 3, 2026-12-14). Only while the window's size arm is S1 and
#: L5_BTC5M_SIZE_ALTERNATE=ON, L5_BTC5M_SIZE_S1_LIMITS (JSON {"unmatched_usd", "window_loss_usd"}, string
#: decimals) replaces those two limits everywhere they bind (module TWO_SIDED_LIMITS, the executor's env
#: readers, the controller params built from them). Each value is clamped to SIZE_S1_LIMITS_MAX. Absent,
#: malformed, non-positive, or any S0 window: no override (the S0 / tonight limits, unchanged).
SIZE_S1_LIMITS_ENV = "L5_BTC5M_SIZE_S1_LIMITS"
SIZE_S1_LIMITS_MAX = {"unmatched_usd": D("0.80"), "window_loss_usd": D("0.80")}


def _STAGE():
    from src import l5_btc5m_stage_limits as _m
    return _m


def size_s1_limits(env=None, name=None):
    """{key: Decimal} for the S1 limits (or the limits JSON under env `name`), or None (fail closed)."""
    env = os.environ if env is None else env
    raw = (env.get(name or SIZE_S1_LIMITS_ENV) or "").strip()
    if not raw:
        return None
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict) or not doc or set(doc) - set(SIZE_S1_LIMITS_MAX):
            return None
        out = {}
        for k, v in doc.items():
            if isinstance(v, bool) or not isinstance(v, (str, int, float)):
                return None
            x = D(str(v))
            if not x.is_finite() or x <= ZERO:
                return None
            #: STAGE LIMITS (l5_btc5m_stage_limits; unset: SIZE_S1_LIMITS_MAX exactly): the clamp is the
            #: ceiling the configured stage states in the owner documents
            out[k] = min(x, _STAGE().ceiling(k, SIZE_S1_LIMITS_MAX[k], env=env))
        return out
    except (ValueError, InvalidOperation, TypeError):
        return None


def size_limit_override(key, env=None):
    """The S1 value of limit `key` for the current window, or None (no override). With SIZE A/B off, the
    ALL-WINDOW profile (SIZE_ALL_LIMITS_ENV, same keys, same ceilings) applies in every window."""
    prof = size_limit_profile(env)
    if prof is None:
        return None
    lim = size_s1_limits(env, SIZE_ALL_LIMITS_ENV if prof == "ALL" else None)
    return None if lim is None else lim.get(key)


#: ALL-WINDOW LIMIT PROFILE (default unset: nothing changes). L5_BTC5M_SIZE_ALL_LIMITS, the SAME JSON, keys
#: and code ceilings as the S1 profile (SIZE_S1_LIMITS_MAX: 0.80 / 0.80), read ONLY while SIZE A/B is off
#: (L5_BTC5M_SIZE_ALTERNATE != ON; with A/B on the historical S0/S1 rule stands exactly). It is explicit
#: limit configuration: no opening quantity sets, implies or widens it, and no ceiling moves.
SIZE_ALL_LIMITS_ENV = "L5_BTC5M_SIZE_ALL_LIMITS"


def size_limit_profile(env=None):
    """'S1' (A/B on, S1 window), 'ALL' (A/B off, valid all-window limits) or None (no override in force)."""
    if size_alternate_on(env):
        return "S1" if SIZE_STATE.get("arm") == "S1" else None
    return "ALL" if size_s1_limits(env, SIZE_ALL_LIMITS_ENV) is not None else None


#: SIZE-AWARE OPENING (default unset: byte-identical). L5_BTC5M_OPEN_QTY = q (0.01..20, cent grid): the flat
#: two-sided opening quotes q per side in EVERY window (no odd/even dependence). Read only while SIZE A/B is
#: off; with L5_BTC5M_SIZE_ALTERNATE=ON the historical S0/S1 sizing stands exactly and this is ignored.
#: Unreadable / out of range = INVALID: a flat window opens NOTHING (OPEN_QTY_INVALID); held inventory is
#: managed as if unset. The quantity is a REQUEST: every limit (unmatched, window loss, per side, exposure,
#: reservation cap, max_imbalance_shares, the reserve) is separate configuration and binds unchanged; a size
#: that does not fit is clipped by the existing 1 / 0.5 / 0.25 ladder or refused, with the binding limit in
#: the trace. No limit, taker permission or loss budget is derived from it.
#: With it set, "opening established" is min(qty) >= open_threshold = min(q, the opening quantity the limits
#: actually admitted while flat); equal partial fills below it are NOT an established opening -- the opening
#: continues for the remainder (OPEN_REMAINDER) and nothing that waits for the opening (heavy-side quotes,
#: cheap ladder, lot complement) starts early. If the limits admit no remainder the held balanced quantity
#: becomes the opening (it is as large as the limits allow).
#: SIZES ABOVE 10 AND THE STRICT RULE. The accepted range is 0.01..20. A request above OPEN_QTY_CLIP_MAX (10),
#: or any request with L5_BTC5M_OPEN_QTY_STRICT=ON (exact; default unset: unchanged clip-or-refuse), is
#: ALL-OR-NOTHING while flat: the two-sided opening is placed only at exactly the requested quantity on both
#: sides, under the limits as they are explicitly configured; otherwise NOTHING is opened and the trace says
#: OPEN_QTY_LIMITS_NOT_CONFIGURED with the limit that bound. It is never clipped to a smaller opening, and no
#: limit, ceiling, taker permission, allowance or loss budget is raised, scaled or derived from the request.
#: Only while a valid request above 10 is set, the params validator accepts max_imbalance_shares up to that
#: request (code bound 10 otherwise, unchanged); the value itself is still the operator's explicit
#: configuration and its default (2) does not move.
OPEN_QTY_ENV = "L5_BTC5M_OPEN_QTY"
OPEN_QTY_STRICT_ENV = "L5_BTC5M_OPEN_QTY_STRICT"
OPEN_QTY_MIN, OPEN_QTY_MAX = D("0.01"), D("20")
OPEN_QTY_CLIP_MAX = D("10")
OPEN_QTY_NOT_CONFIGURED = "OPEN_QTY_LIMITS_NOT_CONFIGURED"

#: ADAPTIVE OPENING SIZE (default unset: byte-identical). L5_BTC5M_ADAPTIVE_OPEN_SIZE = "ON" (exact) applies only
#: to a STRICT size-aware opening. The full requested opening is always tried first, unchanged. Only when it is
#: refused SOLELY by quantity-dependent whole-set risk bounds (ADAPTIVE_QTY_BOUNDS: UNMATCHED / WINDOW_LOSS /
#: PER_SIDE; never EXPOSURE, CAP_ROOM, RESERVE, MAX_IMBALANCE_SHARES, a missing two-sided quote or any upstream
#: price / economic / stale / approval check, which return before sizing) is the largest smaller quantity on
#: the existing 0.01 grid evaluated, at the SAME proposer prices, through the SAME _check (cap room, subset
#: risk, reserve). That quantity becomes the established opening target. EXPANSION toward the request: once
#: that opening is established, fully paired (filled UP == DOWN, nothing pending) and never stranded since, the
#: two-sided remainder (request - held, never above the request) is quoted at the same maker prices and passes
#: the same checks (full, else largest admissible). Any unpaired filled leg after establishment latches the
#: expansion OFF for the window. Not a progressive strategy: nothing changes when the full opening is eligible.
ADAPTIVE_OPEN_ENV = "L5_BTC5M_ADAPTIVE_OPEN_SIZE"
ADAPTIVE_QTY_BOUNDS = frozenset({"UNMATCHED", "WINDOW_LOSS", "PER_SIDE"})
ADAPTIVE_STATE = {"q": None, "stranded": False}


def adaptive_open_on(env=None) -> bool:
    return ((os.environ if env is None else env).get(ADAPTIVE_OPEN_ENV) or "").strip() == "ON"


def adaptive_reset():
    ADAPTIVE_STATE.update(q=None, stranded=False)


#: PROGRESSIVE OPENING (default unset: byte-identical). L5_BTC5M_PROGRESSIVE_OPEN = "1,3" (strictly increasing
#: per-side quantities, each on the 0.01 grid, at least 0.01 and below the request L5_BTC5M_OPEN_QTY, at most 4
#: stages). Applies only with L5_BTC5M_ADAPTIVE_OPEN_SIZE=ON and a STRICT size-aware opening; otherwise it is
#: INVALID and the flat opening is refused (fail closed). The flat opening is the FIRST stage on both sides at
#: the proposer's unchanged maker prices, through the unchanged checks; it is recorded as the adaptive opening,
#: so the request stays the scaling target of lots and rungs. The existing adaptive EXPANSION then quotes, once
#: the held inventory is fully paired with nothing pending and never stranded, the two-sided remainder up to the
#: NEXT stage (then the request) instead of straight to the request. Any unpaired leg after establishment
#: latches expansion off for the window (existing STOPPED_AFTER_STRAND); completion and recovery are unchanged.
PROGRESSIVE_OPEN_ENV = "L5_BTC5M_PROGRESSIVE_OPEN"
PROGRESSIVE_MAX_STAGES = 4


def progressive_stages(env=None):
    """None when unset; INVALID when unreadable or its preconditions are missing; else the stage tuple."""
    env = os.environ if env is None else env
    raw = (env.get(PROGRESSIVE_OPEN_ENV) or "").strip()
    if not raw:
        return None
    rq = open_qty(env)
    if rq in (None, INVALID) or not adaptive_open_on(env) or not open_qty_strict(env):
        return INVALID
    try:
        st = tuple(D(x.strip()) for x in raw.split(","))
    except (ValueError, InvalidOperation, TypeError):
        return INVALID
    if not 1 <= len(st) <= PROGRESSIVE_MAX_STAGES:
        return INVALID
    prev = ZERO
    for x in st:
        if not x.is_finite() or x < VENUE_QTY_STEP or x % VENUE_QTY_STEP or x <= prev or x >= rq:
            return INVALID
        prev = x
    return st


#: EXPANSION RESERVE (default unset: byte-identical). L5_BTC5M_PROGRESSIVE_EXPAND_RESERVE = "RETAIN_BUDGET"
#: (exact) changes ONE check for ONE kind of order: the two-sided adaptive / progressive EXPANSION set quoted
#: while the held opening is fully paired. Its any-subset reserved floor must stay >= min(high water - B,
#: current filled floor), B = L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD (the owner-approved retention budget, at
#: most 0.40), instead of retain_frac * high water. Observed live 2026-12-18: a 1/1 opening locking $0.10 left
#: a 50% retention budget of $0.05, so every expansion toward the next stage was cut to ~0.08 per side.
#: Without a readable budget the existing rule applies (fail closed). Cap room, subset risk (window loss,
#: unmatched, per side), exposure, account and every executor check are unchanged.
EXPAND_RESERVE_ENV = "L5_BTC5M_PROGRESSIVE_EXPAND_RESERVE"


def expand_reserve_required(qty, cost, fills, env=None):
    """None = existing rule; else the protected floor for an expansion set."""
    if ((os.environ if env is None else env).get(EXPAND_RESERVE_ENV) or "").strip() != "RETAIN_BUDGET":
        return None
    b = loss_open_retain_budget(env)
    hw = high_water(fills)
    if b is None or hw is None or not all(qty[s] > 0 for s in SIDES):
        return None
    return min(hw - b, floor(qty, cost))


#: EXPANSION FILL (default unset: byte-identical). L5_BTC5M_EXPAND_FILL = "ON" (exact) changes two things, only
#: while the adaptive / progressive EXPANSION set is the proposal:
#:   * the cheap ladder keeps the expansion set's DEAR-side order (maker, post-only) instead of dropping it, at
#:     the largest size <= its quoted size for which the caller's unchanged whole-set check passes, and the
#:     cheap side's rungs may each grow to (cheap-side expansion qty / number of rungs) when that is above the
#:     configured rung size -- rungs in total never above the expansion room, every set still `fits`;
#:   * the STOPPED_AFTER_STRAND latch clears once the held inventory is balanced again (filled UP == DOWN,
#:     nothing pending) and the whole-inventory payoff floor is restored (min(Q) - C >= 0, Win-Win).
#: No cap, reserve, subset-risk, exposure, per-order or live-order-count check is changed; no taker path.
EXPAND_FILL_ENV = "L5_BTC5M_EXPAND_FILL"


def expand_fill_on(env=None) -> bool:
    return ((os.environ if env is None else env).get(EXPAND_FILL_ENV) or "").strip() == "ON"


def progressive_next(held, env=None):
    """The next expansion target above the held paired quantity: the next stage, else the request."""
    st = progressive_stages(env)
    rq = open_qty(env)
    if st in (None, INVALID):
        return rq
    for x in st:
        if x > held:
            return x
    return rq


#: Venue quantity grid of the executor (src/l5_btc5m_execution.py MIN_QTY 0.01 and `_order_fault`
#: QTY_BELOW_MIN / QTY_OFF_GRID: the executor never rounds, it refuses). Adaptive quantities are floored to
#: this grid and refused below the venue minimum (book `min_trade_qty` when present, cfg min_qty, 0.01).
VENUE_QTY_STEP = D("0.01")


def venue_min_qty(cfg, book=None):
    v = None
    try:
        raw = (book or {}).get("min_trade_qty") if isinstance(book, dict) else None
        v = D(str(raw)) if raw is not None else None
    except (ValueError, InvalidOperation, TypeError):
        v = None
    cand = [cfg["min_qty"], VENUE_QTY_STEP] + ([v] if v is not None and v.is_finite() and v > 0 else [])
    m = max(cand)
    # a minimum off the grid is rounded UP to the grid (never admits a smaller order)
    return (m / VENUE_QTY_STEP).to_integral_value(rounding="ROUND_CEILING") * VENUE_QTY_STEP


def scaling_target(cfg, env=None):
    """The quantity accumulation lots / replenishment / ladder rungs scale from. open_threshold, except that
    an ADAPTIVE smaller opening keeps the REQUESTED opening (e.g. 5) as the inventory scaling target: lots do
    not shrink with the smaller opening. Every whole-set limit check still clips or refuses."""
    if adaptive_open_on(env) and ADAPTIVE_STATE["q"] is not None:
        q = open_qty(env)
        if q not in (None, INVALID):
            return q
    return open_threshold(cfg, env)


def open_qty(env=None):
    """None when unset or SIZE A/B is on; INVALID when unreadable; else the per-side opening quantity."""
    env = os.environ if env is None else env
    raw = (env.get(OPEN_QTY_ENV) or "").strip()
    if not raw or size_alternate_on(env):
        return None
    try:
        v = D(raw)
    except (ValueError, InvalidOperation, TypeError):
        return INVALID
    if not v.is_finite() or not OPEN_QTY_MIN <= v <= OPEN_QTY_MAX or v % D("0.01"):
        return INVALID
    return v


def size_aware(env=None) -> bool:
    return open_qty(env) not in (None, INVALID)


def open_qty_strict(env=None) -> bool:
    """All-or-nothing flat opening: a valid request above 10, or any valid request with the strict switch."""
    q = open_qty(env)
    if q in (None, INVALID):
        return False
    env = os.environ if env is None else env
    return q > OPEN_QTY_CLIP_MAX or (env.get(OPEN_QTY_STRICT_ENV) or "").strip() == "ON"


def open_threshold(cfg, env=None):
    """The matched quantity at which the opening is established. Unset: add_qty (unchanged)."""
    q = open_qty(env)
    if q in (None, INVALID):
        return cfg["add_qty"]
    t = SIZE_STATE.get("open_target")
    return q if t is None or t <= ZERO else min(q, t)


def opening_established(qty, cfg, env=None) -> bool:
    """Unset: min(qty) >= add_qty, or any balanced non-zero inventory (unchanged). Size-aware: the matched
    quantity has reached open_threshold; balanced partial fills below it are not established."""
    m = min(qty[UP], qty[DOWN])
    if m >= open_threshold(cfg, env):
        return True
    if size_aware(env):
        return False
    return m > 0 and abs(qty[UP] - qty[DOWN]) < cfg["min_qty"]


#: INVENTORY-AWARE LOTS (default unset: unchanged 0.5 accumulation lot, ladder rungs as configured).
#: L5_BTC5M_SIZE_AWARE_LOTS = "ON" or JSON {"accum_frac", "rung_frac", "min_rung_frac"} (each 0.01..2):
#: the two-sided accumulation / replenishment lot and the cheap-ladder rung (and its minimum) are these
#: fractions of open_threshold (the opening quantity actually established), on the cent grid, at least
#: min_qty. Defaults 1 / 0.24 / 0.10 reproduce today's 0.5 / 0.12 / 0.05 at a 0.5 opening. Light-side
#: complements stay the exact gap / unmatched quantity (already inventory-derived). Quantities only: every
#: order still passes the same whole-set limit checks, which clip or refuse.
SIZE_LOTS_ENV = "L5_BTC5M_SIZE_AWARE_LOTS"
SIZE_LOTS_DEFAULT = {"accum_frac": D("1"), "rung_frac": D("0.24"), "min_rung_frac": D("0.10")}


def size_lots(env=None):
    """None when unset (off); INVALID when unreadable (off); else the validated fractions."""
    raw = ((os.environ if env is None else env).get(SIZE_LOTS_ENV) or "").strip()
    if not raw:
        return None
    out = dict(SIZE_LOTS_DEFAULT)
    if raw == "ON":
        return out
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict) or set(doc) - set(out):
            return INVALID
        for k, v in doc.items():
            if isinstance(v, bool) or not isinstance(v, (str, int, float)):
                return INVALID
            x = D(str(v))
            if not x.is_finite() or not D("0.01") <= x <= D("2"):
                return INVALID
            out[k] = x
    except (ValueError, InvalidOperation, TypeError):
        return INVALID
    return INVALID if out["min_rung_frac"] > out["rung_frac"] else out


def _lot(frac, cfg, env=None):
    q = (frac * scaling_target(cfg, env)).quantize(D("0.01"), rounding="ROUND_DOWN")
    return max(q, cfg["min_qty"], D("0.01"))


def scaled_factor(cfg, env=None):
    """SIZE-SCALED STAGE (l5_btc5m_stage_limits.scaled_stage; default None = off): the opening actually
    established, in contracts (open_threshold; the stage's contracts once the opening is admitted), the
    factor the accumulation lot and the replenishment clip are scaled by relative to a one-contract
    opening. None when the stage is not in force, so a one-contract stage and every unset configuration
    keep today's sizes exactly."""
    if _STAGE().scaled_stage(env) is None or not size_aware(env):
        return None
    k = scaling_target(cfg, env)
    return k if k > ZERO else None


def accum_lot(cfg, env=None):
    """The accumulation / replenishment lot per side: add_qty unless SIZE_LOTS_ENV is on. Under the SIZE-SCALED
    stage (SIZE_LOTS_ENV unset), add_qty x the established opening in contracts (proportional to opening size;
    add_qty exactly at one contract). Every whole-set limit check still clips or refuses it."""
    sl = size_lots(env)
    if sl is None:
        k = scaled_factor(cfg, env)
        if k is not None and k != 1:
            return max((cfg["add_qty"] * k).quantize(D("0.01"), rounding="ROUND_DOWN"), cfg["min_qty"],
                       D("0.01"))
    return cfg["add_qty"] if sl in (None, INVALID) else _lot(sl["accum_frac"], cfg, env)


def replenish_clip(lo, hi, cfg, env=None):
    """The dynamic-inventory replenishment clip range: as configured unless SIZE_LOTS_ENV is on, then scaled
    by open_threshold / add_qty (1 at a 0.5 opening), cent grid. Under the SIZE-SCALED stage (SIZE_LOTS_ENV
    unset) scaled by the established opening in contracts (1 at a one-contract opening)."""
    if size_lots(env) is None:
        k = scaled_factor(cfg, env)
        if k is not None and k != 1:
            c = lambda x: max(D("0.01"), (x * k).quantize(D("0.01"), rounding="ROUND_DOWN"))   # noqa: E731
            return c(lo), c(hi)
    if size_lots(env) in (None, INVALID) or cfg["add_qty"] <= ZERO:
        return lo, hi
    k = scaling_target(cfg, env) / cfg["add_qty"]
    c = lambda x: max(D("0.01"), (x * k).quantize(D("0.01"), rounding="ROUND_DOWN"))   # noqa: E731
    return c(lo), c(hi)


#: L5_BTC5M_LADDER_RUNG_SCALE = "ON" (exactly; DEFAULT OFF): under the SIZE-SCALED stage with SIZE_LOTS_ENV
#: unset, the cheap ladder's rung_qty / min_rung_qty are scaled by the established opening in contracts, as
#: accum_lot and replenish_clip already are (0.12 / 0.05 -> 0.60 / 0.25 at five contracts). Unset, any other
#: value, a one-contract opening or no scaled stage: the configured rungs exactly. Every limit check (exposure,
#: imbalance, unmatched, window loss, retention, reservation) still clips or refuses the scaled rungs.
LADDER_RUNG_SCALE_ENV = "L5_BTC5M_LADDER_RUNG_SCALE"


def ladder_rung_scale(env=None) -> bool:
    return ((os.environ if env is None else env).get(LADDER_RUNG_SCALE_ENV) or "").strip() == "ON"


def ladder_rung_qtys(cl, cfg, env=None):
    """(rung_qty, min_rung_qty) of the cheap ladder: as configured unless SIZE_LOTS_ENV is on, or (default off)
    LADDER_RUNG_SCALE_ENV is ON under the SIZE-SCALED stage, then x the established opening in contracts."""
    sl = size_lots(env)
    if sl is None and ladder_rung_scale(env):
        k = scaled_factor(cfg, env)
        if k is not None and k != 1:
            c = lambda x: max(D("0.01"), (x * k).quantize(D("0.01"), rounding="ROUND_DOWN"))   # noqa: E731
            hi = c(cl["rung_qty"])
            return hi, min(hi, c(cl["min_rung_qty"]))
    if sl in (None, INVALID):
        return cl["rung_qty"], cl["min_rung_qty"]
    hi = _lot(sl["rung_frac"], cfg, env)
    return hi, min(hi, _lot(sl["min_rung_frac"], cfg, env))


def set_size_arm(arm, env=None):
    if arm not in ("S0", "S1"):
        SIZE_STATE.update(arm=None, open_qty=None, last_open=None, open_target=None)
        return
    q = size_ab_qtys(env)
    SIZE_STATE.update(arm=arm, open_qty=q[0] if arm == "S0" else q[1], last_open=None, open_target=None)


def _note_open(tries, orders):
    """SIZE A/B evidence of the flat opening's sizing: intended qty, what the ladder proposed, and every
    clip step with the limit that bound it (UNMATCHED / WINDOW_LOSS / PER_SIDE / EXPOSURE / CAP_ROOM /
    RESERVE). Recorded only while a size arm is set; never changes a decision."""
    if SIZE_STATE.get("arm") is None:
        return
    SIZE_STATE["last_open"] = {
        "intended_open_qty": str(SIZE_STATE.get("open_qty")),
        "proposed_qty": {s: str(q) for s, q, _ in (orders or [])},
        "clips": [{"scale": t.get("scale"), "set": t.get("set"),
                   "bound": t.get("breach") or [t.get("why")]}
                  for t in tries if t.get("why") != "LARGEST_ADMISSIBLE"]}


def _note_open_target(sa, flat, est, tot, qty, tries, orders, tr):
    """SIZE-AWARE only (sa None = no-op): remember the opening quantity the limits admitted while flat (the
    established threshold is relative to it), and when a balanced partial opening has NO admissible
    remainder, accept the held quantity as the opening. Records why a size was clipped or refused."""
    if sa is None:
        return
    clips = [{"scale": t.get("scale"), "set": t.get("set"), "bound": t.get("breach") or [t.get("why")]}
             for t in tries if t.get("why") != "LARGEST_ADMISSIBLE"]
    if clips and not est:
        tr["size_aware"]["clips"] = clips
    if flat:
        got = [q for _, q, _ in orders]
        SIZE_STATE["open_target"] = max(got) if len(got) == 2 else None
        tr["size_aware"]["admitted_open_qty"] = None if len(got) != 2 else str(max(got))
    elif not est and tot[UP] == tot[DOWN] and qty[UP] == qty[DOWN] and qty[UP] > 0:
        if not orders:
            SIZE_STATE["open_target"] = qty[UP]
            tr["size_aware"]["open_remainder"] = "NOT_ADMISSIBLE_OPENING_ACCEPTED_AT_HELD_QTY"
        else:
            tr["size_aware"]["open_remainder"] = {s: str(q) for s, q, _ in orders}


def on(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENV) or "").strip() == "ON"


#: RETENTION ACTIVATION (research parameter of INDEPENDENT V1; absent by default). The seed key and its closed
#: set of values, in USD of LOCKED worst-case profit. With it, the retention rule (keep `retain_frac` of the
#: best locked floor) applies only once the greatest locked floor has reached that amount; below it an order is
#: still bounded by the mode's modeled downside and every other limit, and a locked floor smaller than the
#: amount is NOT protected (it can be given back down to the modeled downside).
RETAIN_FROM_KEY = "retain_from_usd"
RETAIN_FROM_ALLOWED = (D("0.05"), D("0.10"))


def retention_active(cfg, peak):
    """True when the retention rule applies at this greatest locked floor `peak`: any positive floor without
    the activation key (unchanged), or a floor at or above the configured activation amount. Latched by the
    caller passing the PEAK (never the current floor), so it does not switch off again."""
    a = cfg.get(RETAIN_FROM_KEY) if isinstance(cfg, dict) else None
    return peak > ZERO if a is None else peak >= a


def config(env=None):
    env = os.environ if env is None else env
    raw = (env.get(PARAMS_ENV) or "").strip()
    out = dict(DEFAULTS)
    if not raw:
        return out
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict):
            return INVALID
        for k, v in doc.items():
            if k == "independent_v1":
                if v is not True or env.get("L5_BTC5M_INVENTORY_FIRST") != "ON":
                    return INVALID
                out[k] = True
                continue
            if k == "two_sided_open" and isinstance(v, bool):
                out[k] = ONE if v else ZERO
                continue
            if k == RETAIN_FROM_KEY:
                # RESEARCH PARAMETER (independent v1 only; absent = the 50% rule from any positive
                # floor, exactly as before). A JSON number from the closed set, nothing else.
                if type(v) is not float or D(str(v)) not in RETAIN_FROM_ALLOWED:
                    return INVALID
                out[k] = D(str(v)).quantize(TICK)
                continue
            if k not in DEFAULTS or isinstance(v, bool):
                return INVALID
            if k == "mode":
                if v not in MODES:
                    return INVALID
                out[k] = v
                continue
            x = D(str(v))
            lo, hi = BOUNDS[k]
            if k == "max_imbalance_shares":
                _oq = open_qty(env)
                if _oq not in (None, INVALID) and _oq > hi:
                    hi = _oq                                # only with a valid request above 10 (see OPEN_QTY_ENV)
            if not x.is_finite() or not lo <= x <= hi:
                return INVALID
            out[k] = x
    except (ValueError, InvalidOperation, TypeError):
        return INVALID
    if RETAIN_FROM_KEY in out and not out.get("independent_v1"):
        return INVALID
    if out.get("independent_v1") and (
            two_sided(out) or out["mode"] != "PCT" or out["retain_frac"] < D(".50")
            or (open_qty_strict(env) and open_qty(env) != D(".10"))
            or out["phased"] != PAIR_MODE):
        return INVALID
    if out["phased"] not in (ZERO, ONE, PAIR_MODE):
        return INVALID
    if out["phased"] == PAIR_MODE and (out["pair_q"] not in PAIR_DROP
                                       or out["pair_margin_late"] > out["pair_margin_early"]):
        return INVALID
    if out["two_sided_open"] not in (ZERO, ONE) or (out["two_sided_open"] == ONE
                                                    and out["phased"] != PAIR_MODE):
        return INVALID
    if out["phased"] != ZERO and not (out["early_until_s"] <= out["late_from_s"] <= out["complete_until_s"]
                                     and out["disc_late"] <= out["disc_early"]):
        return INVALID
    return out


def phased(cfg):
    """phase schedule active (phased=1 PHASED or phased=2 PAIR)."""
    return cfg.get("phased", ZERO) in (ONE, PAIR_MODE)


def pair_mode(cfg):
    return cfg.get("phased", ZERO) == PAIR_MODE


def phase_of(t, cfg):
    if t >= cfg["complete_until_s"]:
        return LATE
    if t >= cfg["late_from_s"]:
        return LATE_COMPLETION
    return EARLY if t < cfg["early_until_s"] else MIDDLE


def discount(t, cfg):
    """required pair discount d(t): disc_early until early_until_s, linear to disc_late at late_from_s."""
    a, b = cfg["early_until_s"], cfg["late_from_s"]
    if t <= a:
        return cfg["disc_early"]
    if t >= b:
        return cfg["disc_late"]
    return cfg["disc_early"] + (cfg["disc_late"] - cfg["disc_early"]) * (t - a) / (b - a)


def _d(x):
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def _cent(x):
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def _q(x):
    return x.quantize(D("0.01"), rounding="ROUND_FLOOR")


def contrib(side, q, px, fee):
    return {o: (q if o == side else ZERO) - q * px - fee for o in SIDES}


def payoffs(qty, cost):
    tot = cost[UP] + cost[DOWN]
    return {o: qty[o] - tot for o in SIDES}


def floor(qty, cost):
    """min(Qup, Qdown) - C."""
    return min(qty[UP], qty[DOWN]) - (cost[UP] + cost[DOWN])


def reserved(qty, cost, pending):
    """per-outcome payoff with every outstanding order [(side, q_left, px, fee)] reserved at its worst."""
    p = payoffs(qty, cost)
    for side, q, px, fee in pending:
        c = contrib(side, q, px, fee)
        for o in SIDES:
            p[o] += min(ZERO, c[o])
    return p


def all_fill(qty, cost, pending):
    """per-outcome payoff if EVERY outstanding order filled at once (used by the invariant tests)."""
    p = payoffs(qty, cost)
    for side, q, px, fee in pending:
        c = contrib(side, q, px, fee)
        for o in SIDES:
            p[o] += c[o]
    return p


def high_water(fills):
    """fills [(side, q, cost_incl_fee)] in fill order -> max filled floor reached (may be negative; None if no
    fill)."""
    qty = {UP: ZERO, DOWN: ZERO}
    cost = {UP: ZERO, DOWN: ZERO}
    hw = None
    for side, q, c in fills:
        qty[side] += q
        cost[side] += c
        f = floor(qty, cost)
        hw = f if hw is None or f > hw else hw
    return hw


def bid_of(side, book):
    if not isinstance(book, dict):
        return None
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None
    return b if side == UP else ONE - a


def threshold(cfg, hw):
    m = cfg["mode"]
    if m == "FLOOR0":
        return ZERO
    if m == "PCT":
        return cfg["retain_frac"] * hw if hw is not None and hw > 0 else None
    return -cfg["downside_usd"]


def max_qty(side, px, fee_ps, res, thr):
    """largest q with min over outcomes of res[o] + min(0, contrib_o(q)) >= thr. For a maker buy below 1 the
    winning-side contribution is positive (reserved as 0), the other side loses q*(px+fee)."""
    if thr is None or px is None or px <= 0:
        return ZERO
    o = DOWN if side == UP else UP
    if res[side] < thr:
        return ZERO
    room = res[o] - thr
    if room <= 0:
        return ZERO
    unit = px + fee_ps
    if px + fee_ps >= ONE:           # no positive side: both outcomes lose
        return ZERO
    return _q(room / unit)


def state_of(qty, cost, pending, fills, t, cfg):
    hw = high_water(fills)
    filled = {s: qty[s] > 0 for s in SIDES}
    if phased(cfg):
        if t >= cfg["complete_until_s"]:
            return LATE, hw
        if t >= cfg["late_from_s"]:
            return LATE_COMPLETION, hw
    elif t >= cfg["last_add_s"]:
        return LATE, hw
    if not any(filled.values()):
        if t < cfg["seed_until_s"]:
            return SEEDING, hw
        return (SEEDING, hw) if pending else (SEED_FAILED, hw)
    if hw is not None and hw > 0 and all(filled.values()):
        return PROTECTED_ACCUMULATION, hw      # downgraded to WIN_WIN_ESTABLISHED by propose() when budget 0
    return SEED_PARTIAL, hw


def reserve_breach(*, qty, cost, pending, fills, cfg):
    """True when, in a protected state, the any-subset reserved floor of ALL outstanding orders is below the
    current threshold (e.g. a PCT threshold rose with a new high water). The executor then cancels this mode's
    order by exact id."""
    hw = high_water(fills)
    if hw is None or hw <= 0 or not all(qty[s] > 0 for s in SIDES):
        return False
    thr = threshold(cfg, hw)
    return thr is not None and min(reserved(qty, cost, pending).values()) < thr


#: RETENTION AFTER A NON-PROFITABLE OPENING (default unset: unchanged). The retention rule protects a share of
#: the locked profit only once a profitable pair exists (high water > 0); after an opening completed at or
#: above $1 (high water <= 0) nothing was protected and a full two-sided add was judged on the hard limits
#: alone. L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD = B (0..0.40, cent grid): with both sides filled and high
#: water <= 0, the any-subset reserved floor of every outstanding order must stay >= min(high water - B,
#: current filled floor) -- the same form as the profitable case with the threshold high water - B. The budget
#: is anchored on the high water, so it is spent once per window, never re-granted after an adverse fill; an
#: order that cannot lower the floor in any fill subset (a profitable light-side COMPLETE) stays admissible.
#: Hard limits unchanged. Unreadable value: treated as 0 (fail closed: no floor-lowering add).
LOSS_OPEN_RETAIN_ENV = "L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD"


def loss_open_retain_budget(env=None):
    """None when unset (rule off); else the budget, 0 when unreadable or out of [0, 0.40] / off the cent grid."""
    raw = ((os.environ if env is None else env).get(LOSS_OPEN_RETAIN_ENV) or "").strip()
    if not raw:
        return None
    v = _d(raw)
    if v is None or not v.is_finite() or not ZERO <= v <= D("0.40") or v % D("0.01"):
        return ZERO
    return v


def loss_open_required(qty, cost, fills):
    """the protected floor of the rule above, or None when it does not apply (switch unset, no fill yet, one
    side empty, or a profitable pair exists -- the existing retention rule then governs)."""
    b = loss_open_retain_budget()
    hw = high_water(fills)
    if b is None or hw is None or hw > 0 or not all(qty[s] > 0 for s in SIDES):
        return None
    return min(hw - b, floor(qty, cost))


#: CHEAP-SIDE LADDER (owner 2026-12-16; default unset = this function is never called and nothing changes).
#: KEEP VALID RESTING (2026-12-16; default unset = nothing changes). "ON" = a price band of 2 ticks, or an
#: integer "1".."5" = that many ticks; anything else = off. Two places read it, both only ever KEEP an order
#: that is already resting: the executor's set step (Btc5mExecutor._keep_valid_resting) and the engine's rest
#: scoring (dynamic_inventory.engine: an order the proposer would re-place unchanged is not withdrawn).
KEEP_VALID_RESTING_ENV = "L5_BTC5M_KEEP_VALID_RESTING"


def keep_valid_resting_ticks(env=None):
    """None = off (unset or unreadable); else the price band in ticks."""
    raw = ((os.environ if env is None else env).get(KEEP_VALID_RESTING_ENV) or "").strip()
    if raw == "ON":
        return 2
    return int(raw) if raw in ("1", "2", "3", "4", "5") else None


#: L5_BTC5M_WW_CHEAP_LADDER = "ON" (defaults) or a JSON object {"margins": [...], "rung_qty": "...",
#: "min_rung_qty": "..."}. Once the opening pair is established (both sides hold one opening lot) and before the
#: late phase, the side with the LOWER bid is quoted as several small resting maker bids instead of one order:
#: rung k rests at min(own bid, 1 - fee - A - margin_k), where A is the ACTUAL acquisition cost of the other
#: side that the rung would pair with -- the dearest still-unmatched lot of the FIFO pair ledger
#: (maker_hybrid.pair_ledger; a matched contract is never used twice), or the other side's average cost when
#: every contract is already matched. With A = 0.48 and the default margins the rungs are 0.35 / 0.30 / 0.25 /
#: 0.20 (when the bid is under a level, the rungs step down from the bid by the level spacing). A resting rung
#: at or below the top level keeps its price (patience: not chased down); a filled rung's place is taken by
#: the next free level on the next step, and the highest levels win the available order places. The
#: other (dearer) side is quoted only when the controller proposes a COMPLEMENT there (pairing unmatched
#: cheap-side contracts); its two-sided / extend accumulation is not placed. Sizes: one common quantity per
#: rung, the largest (<= rung_qty, 0.01 grid) for which EVERY outstanding order plus ALL rungs passes the
#: caller's unchanged checks (`fits`: exposure cap, any-subset hard limits, retention incl. the loss-opening
#: budget); if none fits the deepest rung is dropped and the rest re-sized. Never more orders than `slots`
#: (the executor's hard live-order bound). Post-only bids at or below the own bid only; no taker, no new limit.
CHEAP_LADDER_ENV = "L5_BTC5M_WW_CHEAP_LADDER"
CHEAP_LADDER_FLIP_BAND = D("0.10")
CHEAP_LADDER_DEFAULT = {"margins": [D("0.17"), D("0.22"), D("0.27"), D("0.32")], "rung_qty": D("0.12"),
                        "min_rung_qty": D("0.05")}


def cheap_ladder_config(env=None):
    """None when unset (off); INVALID when unreadable (off, traced); else the validated parameters."""
    raw = ((os.environ if env is None else env).get(CHEAP_LADDER_ENV) or "").strip()
    if not raw:
        return None
    out = dict(CHEAP_LADDER_DEFAULT)
    if raw == "ON":
        return out
    try:
        doc = json.loads(raw)
    except ValueError:
        return INVALID
    if not isinstance(doc, dict) or set(doc) - set(out):
        return INVALID
    if "margins" in doc:
        ms = doc["margins"]
        if not isinstance(ms, list) or not 1 <= len(ms) <= 5:
            return INVALID
        ms = [_d(m) for m in ms]
        if any(m is None or not m.is_finite() or not ZERO < m <= D("0.60") or m % TICK for m in ms) \
                or any(b <= a for a, b in zip(ms, ms[1:])):
            return INVALID
        out["margins"] = ms
    for k in ("rung_qty", "min_rung_qty"):
        if k in doc:
            v = _d(doc[k])
            if v is None or not v.is_finite() or not TICK <= v <= D("0.50") or v % TICK:
                return INVALID
            out[k] = v
    if out["min_rung_qty"] > out["rung_qty"]:
        return INVALID
    return out


#: LOT-PRICED COMPLEMENT (owner 2026-12-16, live 14:30Z: three DOWN rungs bought at 0.03 were to be paired by
#: UP bids capped at 0.68-0.78 while UP traded 0.93-0.98, because the completion cap is the pair target less
#: the AVERAGE cost of the whole held side -- opening contracts that are already matched included -- and the
#: order was priced to turn the whole window Win-Win). L5_BTC5M_WW_LOT_COMPLEMENT_CEILING = c (0.90..0.99 on
#: the cent grid; unset = nothing changes; anything else = off) and only with the cheap-side ladder on:
#: a COMPLEMENT / COMPLETE the controller already proposes for the light side is priced from the pair
#: ledger's still-UNMATCHED lots alone: price <= floor_cent(c - fee - weighted unit cost of the unmatched
#: lots), never above that side's own bid (maker, post-only), never below the controller's own price, for at
#: most the unmatched quantity. Each such fill is a pair under c on its own; it is not required to repair
#: the opening. Matched contracts are in no lot here, so they cannot be counted twice. The caller's whole-set
#: check (`fits`: exposure cap, any-subset limits, retention incl. the loss-opening budget) decides; when it
#: refuses, the controller's proposal stands unchanged.
LOT_COMPLEMENT_ENV = "L5_BTC5M_WW_LOT_COMPLEMENT_CEILING"
LOT_COMPLEMENT_KINDS = ("COMPLEMENT", "COMPLETE")


def lot_complement_ceiling(env=None):
    raw = ((env if env is not None else os.environ).get(LOT_COMPLEMENT_ENV) or "").strip()
    if not raw:
        return None
    v = _d(raw)
    if v is None or v != _cent(v) or not (D("0.90") <= v <= D("0.99")):
        return INVALID
    return v


#: WHOLE-POSITION REBALANCE on the seed path (default OFF; exactly
#: L5_BTC5M_WHOLE_POSITION_REBALANCE=ON, the same switch as the controller /
#: adaptive-completion correction). While the window's worst settlement
#: outcome -- filled cost incl. fees plus EVERY outstanding order (cancel-
#: pending included) at its worst fill -- is still a LOSS (Win-Win not yet
#: reached), a maker buy of the underweight side AT ITS BEST BID is not pulled
#: under the touch by the per-lot cap (ceiling - fee - unit cost) when it
#: strictly improves that worst outcome; its quantity is the one (0.01 lots,
#: at most the unmatched quantity) that maximises the worst outcome. Once the
#: worst outcome is >= 0 nothing changes (normal profitable accumulation).
#: The caller's whole-set check (`fits`: exposure cap, any-subset limits,
#: retention, extend guard) and every executor gate still decide.
WPR_ENV = "L5_BTC5M_WHOLE_POSITION_REBALANCE"


def whole_position_rebalance_on(env=None):
    return ((env if env is not None else os.environ).get(WPR_ENV) or "").strip() == "ON"


def wpr_worst(qty, cost, pending):
    """The window's worst settlement outcome (USD; < 0 is a loss): every outstanding order at its worst."""
    return min(reserved(qty, cost, pending).values())


def wpr_fill_range(*, qty, cost, pending, side, px, fee, amount, min_qty):
    """Conditional on fills at this price, with existing orders reserved.
    No credit for a future reversal or unfilled orders. Never authorizes a buy.
    """
    base = reserved(qty, cost, pending)
    delta = contrib(side, D("1"), px, fee)
    after = {o: base[o] + amount * delta[o] for o in SIDES}
    low, high = max(TICK, min_qty), amount
    for o in SIDES:
        if delta[o] > ZERO:
            low = max(low, (-base[o] / delta[o] / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK + TICK)
        elif delta[o] < ZERO:
            high = min(high, (base[o] / -delta[o] / TICK).to_integral_value(rounding="ROUND_CEILING") * TICK - TICK)
        elif base[o] <= ZERO:
            high = ZERO
    feasible = low <= high
    return dict(if_filled={o: str(after[o]) for o in SIDES},
                worst_after=str(min(after.values())), qty=str(amount),
                win_win_if_filled=min(after.values()) > ZERO,
                first_positive_qty=str(low) if feasible else None,
                last_positive_qty=str(high) if feasible else None)


def wpr_complement_qty(*, qty, cost, pending, side, px, fee, qty_max, min_qty, allow_locked=False):
    """(qty or None, trace): the 0.01-lot quantity <= qty_max of `side` at `px` (+`fee`/ct) maximising the
    worst outcome, only when that worst outcome is currently a loss and strictly improves. Pure.
    `allow_locked` (PROFIT_INTERVAL research switch only): also when the worst outcome is already positive --
    the floor-maximising quantity, still only when it strictly improves."""
    w0 = wpr_worst(qty, cost, pending)
    tr = {"worst_before": str(w0.quantize(D("0.0001")))}
    if w0 >= ZERO and not allow_locked:
        tr["why"] = "FLOOR_LOCKED"
        return None, tr
    best, n = None, int(_q(qty_max) / TICK) if qty_max is not None and qty_max > 0 else 0
    for k in range(1, n + 1):
        q_ = TICK * k
        #: judged AS FILLED (an outstanding order is reserved at its worst, never credited)
        w = wpr_worst(dict(qty, **{side: qty[side] + q_}), dict(cost, **{side: cost[side] + q_ * (px + fee)}),
                      pending)
        if best is None or w > best[0]:
            best = (w, q_)
    if best is None or not best[0] > w0 or best[1] < min_qty:
        tr["why"] = "NOT_IMPROVING"
        return None, tr
    tr.update(why="OK", worst_after=str(best[0].quantize(D("0.0001"))), qty=str(best[1]))
    return best[1], tr


#: WHOLE-POSITION SIZING (default OFF; exactly L5_BTC5M_WHOLEPOS_SIZING=ON). Quantity rules only -- no price,
#: cap, ceiling, per-contract gate or limit is changed, and the opening taker recovery (0.08/ct, 0.04 open
#: loss, 1.15 ceiling) is not touched. Re-evaluated every step on the current inventory, so it re-sizes after
#: every fill, partial fill and reversal:
#:   (a) COMPLEMENT SIZE: when the cheap-side ladder quotes the UNDERWEIGHT side, its top rung is sized to the
#:       whole-position gap-closure quantity -- the largest 0.01 lot <= the other side's unmatched quantity
#:       that strictly raises the window's worst settlement outcome (filled cost incl. fees, every outstanding
#:       order reserved at its worst) -- instead of the fixed rung clip, cut by the caller's unchanged whole-set
#:       check (`fits`: exposure cap, any-subset limits, retention, extend guard) and never below the clip.
#:   (b) CONDITIONAL ACCUMULATION: a buy that ADDS to the overweight side (heavy-side accumulation lot, or a
#:       ladder rung beyond the other side's unmatched quantity) is quoted only when it strictly raises the
#:       whole-position worst case, or an INDICATIVE maker completion is provable now (`wholepos_add_ok`:
#:       post-only at the other side's bid within the existing complement ceiling, visible depth, fresh book,
#:       add + completion pass any-subset risk and room). Never called locked profit (post-opening taker is
#:       off). Otherwise it is not quoted (complements are never affected).
#: Win-Win protection stays the separate L5_BTC5M_WINWIN_PROTECT switch; the predictive opening trigger stays
#: L5_BTC5M_INV_RECOVERY. Unset: every function below returns its input unchanged / is never consulted.
WHOLEPOS_SIZING_ENV = "L5_BTC5M_WHOLEPOS_SIZING"


def wholepos_sizing_on(env=None):
    return ((env if env is not None else os.environ).get(WHOLEPOS_SIZING_ENV) or "").strip() == "ON"


def ask_of(side, book):
    if not isinstance(book, dict):
        return None
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None
    return a if side == UP else ONE - b


def wholepos_gap_qty(*, qty, cost, pending, side, px, fee, qty_max, min_qty):
    """The largest 0.01 lot q <= qty_max of `side` at `px` (+`fee`/ct) whose fill strictly raises the
    whole-position worst outcome (every outstanding order reserved at its worst); None if none does. The worst
    outcome is concave in q, so the improving set is an interval starting at the smallest lot. Pure."""
    w0 = wpr_worst(qty, cost, pending)
    best, n = None, int(_q(qty_max) / TICK) if qty_max is not None and qty_max > 0 else 0
    for k in range(n, 0, -1):
        q_ = TICK * k
        w = wpr_worst(dict(qty, **{side: qty[side] + q_}), dict(cost, **{side: cost[side] + q_ * (px + fee)}),
                      pending)
        if w > w0:
            best = q_
            break
    if best is None or best < min_qty:
        return None
    return best


def wholepos_stale_s():
    """The existing decision-book staleness threshold (controller `Params.stale_book_s`)."""
    from src.l5_btc5m_controller import Params as _P
    return D(str(_P().stale_book_s))


def wholepos_ceiling():
    """The existing lot-complement ceiling (L5_BTC5M_WW_LOT_COMPLEMENT_CEILING) or None (unset / invalid)."""
    c = lot_complement_ceiling()
    return None if c is None or c == INVALID else c


def wholepos_add_ok(*, qty, cost, pending, side, px, q, fee, book, fits=None, ceiling=None, stale_s=None,
                    others=()):
    """`_wholepos_add_ok` (below); with WHOLEPOS_SURPLUS_ENV (default off) a refusal is re-judged as a
    surplus-funded add (`surplus_add_eval`, the step's p estimate) that must also pass `fits` on `others`."""
    ok, why = _wholepos_add_ok(qty=qty, cost=cost, pending=pending, side=side, px=px, q=q, fee=fee, book=book,
                               fits=fits, ceiling=ceiling, stale_s=stale_s, others=others)
    if ok or fits is None or not wholepos_surplus_on():
        return ok, why
    pu, pa = SURPLUS_STATE["p"]
    ok_s, why_s, _ = surplus_add_eval(qty=qty, cost=cost, pending=pending, side=side, px=px, q=q, fee=fee,
                                      p_up=pu, p_age_s=pa)
    if ok_s and fits(list(others) + [{"side": side, "price": px, "qty": q, "post_only": True,
                                      "kind": "SURPLUS_ADD"}]):
        return True, "SURPLUS_FUNDED"
    return ok, why


def _wholepos_add_ok(*, qty, cost, pending, side, px, q, fee, book, fits=None, ceiling=None, stale_s=None,
                     others=()):
    """(ok, why) for a buy of `q` on `side` at `px` that ADDS to the overweight side. Admitted iff
    (1) WORST_CASE_RISES: judged as filled, it strictly raises the whole-position worst case (every outstanding
        order reserved at its worst); or
    (2) INDICATIVE_MAKER_COMPLETION -- what the controller can actually do with post-opening taker OFF: a
        post-only maker completion of the same `q` on the other side at that side's bid, with
        px + fee + bid + fee <= the existing complement ceiling (`ceiling`), the counterparty's visible size at
        the touch >= q, the book no older than `stale_s` (the existing staleness threshold), and the add AND
        the completion together passing the caller's whole-set check `fits` (any-subset limits, room,
        retention) on top of `others`. INDICATIVE only: the completion is a resting quote, not a fill, so this
        is never locked profit. Any part that cannot be proven refuses. Pure apart from `fits`."""
    o = DOWN if side == UP else UP
    w0 = wpr_worst(qty, cost, pending)
    w1 = wpr_worst(dict(qty, **{side: qty[side] + q}), dict(cost, **{side: cost[side] + q * (px + fee)}), pending)
    if w1 > w0:
        return True, "WORST_CASE_RISES"
    pc = bid_of(o, book)
    if pc is None:
        return False, "BOOK_UNREADABLE"
    age = _d(book.get("age_s"))
    lim = _d(stale_s) if stale_s is not None else None
    if age is None or lim is None or age < ZERO or age > lim:
        return False, "BOOK_STALE_OR_AGE_UNKNOWN"
    if ceiling is None:
        return False, "NO_COMPLEMENT_CEILING"
    if px + fee + pc + fee > ceiling:
        return False, "NO_MAKER_COMPLETION_WITHIN_CEILING"
    dep = _d(book.get("ask_shares" if o == UP else "bid_shares"))
    if dep is None:
        return False, "DEPTH_UNKNOWN"
    if dep < q:
        return False, "DEPTH_SHORT"
    if fits is None:
        return False, "RISK_UNPROVEN"
    add = {"side": side, "price": px, "qty": q, "post_only": True, "kind": "WHOLEPOS_ADD_PROBE"}
    comp = {"side": o, "price": pc, "qty": q, "post_only": True, "kind": "WHOLEPOS_COMPLETION_PROBE"}
    if not fits(list(others) + [add, comp]):
        return False, "CONDITIONAL_EXPOSURE_DOES_NOT_FIT"
    return True, "INDICATIVE_MAKER_COMPLETION"


#: WHOLE-POSITION SURPLUS-FUNDED ACCUMULATION (default OFF; exactly L5_BTC5M_WHOLEPOS_SURPLUS=ON AND
#: L5_BTC5M_WHOLEPOS_SIZING=ON). Owner direction 2026-12-19: strict monotonic worst-case protection is NOT the
#: governing accumulation rule; after Win-Win an add may temporarily SPEND part of the positive settlement floor
#: when its marginal expected economics justify it, bounded by the risk limits already in force. Nothing here
#: raises a price cap, ceiling, per-contract gate, imbalance cap, room, any-subset limit, cutoff or taker
#: permission; every order still passes the caller's whole-set check (`fits`: any-subset limits + room) and
#: every executor gate (extend/cycle profit guards, reservation, envelope). Selling stays disabled.
#:   (1) SURPLUS-FUNDED ADD (`surplus_add_eval`): with the whole position Win-Win (reserved worst case w0 > 0,
#:       every outstanding order at its worst) an add of q at px on side S is admissible iff
#:         E[dpayoff] = q * (p_S - px) - fee_total > ev_margin_per_ct * q      (p_S from the controller's own
#:           fresh p estimate; fee_total = q * maker fee for a post-only quote; the venue taker reference
#:           ceil_cent(0.11 p (1-p) q) is traced, never assumed; uncredited rewards/rebates count 0 -- any
#:           positive `reward_credit` refuses), AND
#:         the floor after the add with the complement/rebalancing order NEVER filling (every outstanding order
#:           dropped AND, separately, reserved at its worst; the min of both) >= max(w0 - surplus_frac * w0,
#:           -min(window_loss_usd, unmatched_usd)) (the bound_limits already in force).
#:   (2) DYNAMIC HEAVY-SIDE SIZE (`surplus_heavy_qty`): the heavy add is the largest 0.01 lot in
#:       [clip, imbalance-cap room] admissible under (1) and `fits`; never below the clip (0 = no surplus add).
#:   (3) WHOLE-POSITION COMPLEMENT (`surplus_complement`): the light-side complement of q at p keeps both
#:       reserved payoffs >= g (complement_floor_usd): (g - R_L)/(1 - p - f) <= q <= (R_H - g)/(p + f) and
#:       p + f <= min((R_L + q - g)/q, (R_H - g)/q); quoted maker-first at min(existing capped price, that) --
#:       never above the existing price, so the lot complement ceiling and every cap still bind.
#:   (4) CONTINUOUS REPLENISHMENT: no latch -- every step re-evaluates on current inventory, so after a
#:       complement fills the next add/complement may be quoted in the same window; the late path (>= last_add_s
#:       210 s, late completion, 270/295 s cutoffs) never reaches this block, and the outstanding-order and
#:       one-market bounds are the executor's.
#:   (5) REVERSALS: each flip of the heavy side (filled + outstanding) increments a per-window counter (reset
#:       when the window is flat); above max_reversals no surplus-funded add is admitted (the R10b rule decides).
WHOLEPOS_SURPLUS_ENV = "L5_BTC5M_WHOLEPOS_SURPLUS"
WHOLEPOS_SURPLUS_PARAMS_ENV = "L5_BTC5M_WHOLEPOS_SURPLUS_PARAMS"
#: r3 (owner 2026-12-19 13:27Z): the spend budget is ANCHORED per window -- `surplus_frac` of the window's
#: surplus anchor A (the high-water of the reserved any-subset worst case while Win-Win, cancel-in-flight orders
#: counted), never of the CURRENT floor, so repeated steps cannot geometrically erode the original surplus:
#: every add must keep the never-fills worst case >= max(A * (1 - surplus_frac), retain_floor_usd). A configured
#: retained floor is kept; every cent above it (up to the fraction) may be spent. `heavy_min_qty` (0 = the clip)
#: lets the dynamic heavy size go below the clip down to the venue minimum (`venue_min_qty`), dev only.
SURPLUS_DEFAULTS = {"surplus_frac": D("0.5"), "ev_margin_per_ct": D("0.01"), "max_p_age_s": D("10"),
                    "max_reversals": D("3"), "complement_floor_usd": D("0"), "retain_floor_usd": D("0"),
                    "heavy_min_qty": D("0"), "p_edge_validated": D("0"),
                    "open_pair_ceiling": D("0"), "ff_taker": D("0"),
                    "pfree_basis": D("1"), "ff_raise": D("0")}
#: ACTION CLASSES (owner 14:17Z): GUARANTEED_IMPROVEMENT (the reserved worst case rises), BOUNDED_RISK_REDUCTION
#: (a complement that reduces the stranded/one-sided risk; never depends on p), SPECULATIVE_SURPLUS (spends Win-Win
#: surplus on a p-based EV). Speculative adds FAIL CLOSED (`EV_UNSUPPORTED`) unless `p_edge_validated` is 1: the
#: production p has shown no calibration edge over the book (Brier 0.168 vs mid 0.160).
SURPLUS_BOUNDS = {"surplus_frac": (ZERO, ONE), "ev_margin_per_ct": (ZERO, D("0.10")),
                  "max_p_age_s": (ZERO, D("60")), "max_reversals": (ZERO, D("10")),
                  "complement_floor_usd": (ZERO, D("0.50")), "retain_floor_usd": (ZERO, D("0.50")),
                  "heavy_min_qty": (ZERO, D("1")), "p_edge_validated": (ZERO, ONE),
                  "open_pair_ceiling": (ZERO, D("0.98")), "ff_taker": (ZERO, ONE),
                  "pfree_basis": (ZERO, ONE), "ff_raise": (ZERO, ONE)}
#: inflight: own orders whose cancel is requested but unconfirmed (they can still fill: counted at their worst)
SURPLUS_STATE = {"heavy": None, "reversals": 0, "p": (None, None), "limits": None, "anchor": None,
                 "inflight": []}


def wholepos_surplus_on(env=None):
    e = env if env is not None else os.environ
    return wholepos_sizing_on(e) and (e.get(WHOLEPOS_SURPLUS_ENV) or "").strip() == "ON"


def surplus_params(env=None):
    """The defaults overridden by L5_BTC5M_WHOLEPOS_SURPLUS_PARAMS (JSON object, each key bounded); INVALID on
    any unknown key, unreadable or out-of-bounds value (the caller then admits no surplus-funded add)."""
    e = env if env is not None else os.environ
    out = dict(SURPLUS_DEFAULTS)
    raw = (e.get(WHOLEPOS_SURPLUS_PARAMS_ENV) or "").strip()
    if not raw:
        return out
    try:
        js = json.loads(raw)
    except ValueError:
        return INVALID
    if not isinstance(js, dict):
        return INVALID
    for k, v in js.items():
        x = _d(v)
        if k not in SURPLUS_BOUNDS or x is None or not SURPLUS_BOUNDS[k][0] <= x <= SURPLUS_BOUNDS[k][1]:
            return INVALID
        out[k] = x
    return out


def surplus_reset():
    SURPLUS_STATE.update(heavy=None, reversals=0, anchor=None)


def surplus_pending(pending):
    """`pending` plus every cancel-in-flight own order not already in it (any subset may still fill)."""
    out, left = list(pending), list(pending)
    for x in SURPLUS_STATE.get("inflight") or ():
        k = tuple(x[:3])
        hit = next((y for y in left if tuple(y[:3]) == k), None)
        if hit is not None:
            left.remove(hit)
            continue
        out.append(tuple(x))
    return out


def surplus_note_anchor(qty, cost, pending):
    """Raise the window's surplus anchor to the current reserved worst case (only ever up within a window;
    reset when flat). Returns the anchor (None until Win-Win is first reached)."""
    w = wpr_worst(qty, cost, surplus_pending(pending))
    a = SURPLUS_STATE.get("anchor")
    if w > ZERO and (a is None or w > a):
        SURPLUS_STATE["anchor"] = w
    return SURPLUS_STATE.get("anchor")


def surplus_note_heavy(tot):
    """Track heavy-side flips (filled + outstanding); flat -> new window, counter reset. Returns the count."""
    if tot[UP] == ZERO and tot[DOWN] == ZERO:
        surplus_reset()
        return 0
    if tot[UP] == tot[DOWN]:
        return SURPLUS_STATE["reversals"]
    h = UP if tot[UP] > tot[DOWN] else DOWN
    if SURPLUS_STATE["heavy"] is not None and h != SURPLUS_STATE["heavy"]:
        SURPLUS_STATE["reversals"] += 1
    SURPLUS_STATE["heavy"] = h
    return SURPLUS_STATE["reversals"]


def taker_fee_total(p, q):
    """ceil_cent(0.11 * p * (1 - p) * q): the venue taker fee reference for q contracts at p (USD)."""
    x = D("0.11") * _d(p) * (ONE - _d(p)) * _d(q)
    return (x / TICK).to_integral_value(rounding="ROUND_CEILING") * TICK


def _never_fills_worst(qty, cost, pending):
    """min over {every outstanding order dropped (never fills), every outstanding order at its worst}."""
    return min(min(payoffs(qty, cost).values()), wpr_worst(qty, cost, pending))


def surplus_add_eval(*, qty, cost, pending, side, px, q, fee, p_up, p_age_s, limits=None, prm=None,
                     reward_credit=ZERO, reversals=None, anchor=None):
    """(ok, why, doc) for a surplus-funded add of q on `side` at px (+fee/ct, post-only maker). Pure."""
    prm = surplus_params() if prm is None else prm
    doc = {"side": side, "price": str(px), "qty": str(q)}
    if prm == INVALID:
        return False, "SURPLUS_PARAMS_INVALID", doc
    nrev = SURPLUS_STATE["reversals"] if reversals is None else reversals
    if nrev > int(prm["max_reversals"]):
        doc["reversals"] = nrev
        return False, "REVERSAL_BOUND", doc
    if _d(reward_credit) is None or _d(reward_credit) != ZERO:
        return False, "UNCREDITED_REWARD_IN_JUSTIFICATION", doc
    pending = surplus_pending(pending)
    w0 = wpr_worst(qty, cost, pending)
    doc["worst_before"] = str(w0.quantize(D("0.0001")))
    if not w0 > ZERO:
        return False, "NOT_WINWIN", doc
    a0 = SURPLUS_STATE.get("anchor") if anchor is None else anchor
    a0 = w0 if a0 is None or a0 < w0 else a0
    doc["action_class"] = "SPECULATIVE_SURPLUS"
    if prm["p_edge_validated"] != ONE:
        #: r7 P-FREE EXECUTABLE-PRICE BASIS (owner 15:10Z; p has no demonstrated edge). Still SPECULATIVE (the
        #: complement may never fill); admitted only if, from CURRENT EXECUTABLE prices and the position:
        #:   (A) PAIR_UNDER_CEILING: px + fee + the opposite side's current ASK (executable now) <= the lot
        #:       complement ceiling (default 0.98) -- the add can still be completed under the ceiling; or
        #:   (B) BELOW_SIDE_AVERAGE: px + fee < the side's existing average all-in cost (cheaper than held);
        #: and, in both cases, the anchored floor / retained floor / loss caps below (complement never fills).
        if prm["pfree_basis"] != ONE:
            return False, "EV_UNSUPPORTED", doc
        bk = SURPLUS_STATE.get("book")
        o_ = DOWN if side == UP else UP
        ao = ask_of(o_, bk) if bk is not None else None
        cl = wholepos_ceiling()
        cl = cl if cl is not None else FIRST_FILL_DEFAULT_CEILING
        basis = []
        if ao is not None and px + fee + ao <= cl:
            basis.append("PAIR_UNDER_CEILING")
        if qty[side] > ZERO and px + fee < cost[side] / qty[side]:
            basis.append("BELOW_SIDE_AVERAGE")
        doc.update(basis=basis, opp_ask=None if ao is None else str(ao), ceiling=str(cl))
        if not basis:
            return False, "NO_PFREE_BASIS", doc
    else:
        pu, pa = _d(p_up), _d(p_age_s)
        if pu is None or not ZERO < pu < ONE or pa is None or pa < ZERO or pa > prm["max_p_age_s"]:
            return False, "NO_FRESH_P_ESTIMATE", doc
        ps_ = pu if side == UP else ONE - pu
        ev = q * (ps_ - px) - q * fee
        doc.update(p_side=str(ps_), ev=str(ev.quantize(D("0.0001"))),
                   taker_fee_ref=str(taker_fee_total(px, q)))
        if not ev > prm["ev_margin_per_ct"] * q:
            return False, "EV_BELOW_MARGIN", doc
    return _surplus_floor_check(qty=qty, cost=cost, pending=pending, side=side, px=px, q=q, fee=fee,
                                limits=limits, prm=prm, a0=a0, w0=w0, doc=doc)


def _surplus_floor_check(*, qty, cost, pending, side, px, q, fee, limits, prm, a0, w0, doc):
    """The anchored-floor / loss-cap check with the complement assumed NEVER to fill (any pending subset)."""
    q1, c1 = dict(qty, **{side: qty[side] + q}), dict(cost, **{side: cost[side] + q * (px + fee)})
    w1 = _never_fills_worst(q1, c1, pending)
    lim = bound_limits(limits if limits is not None else SURPLUS_STATE["limits"])
    loss_cap = min(lim["window_loss_usd"], lim["unmatched_usd"])
    #: anchored budget (r3): a fraction of the window's anchor A, never of the current (already spent) floor
    fl = max(a0 - prm["surplus_frac"] * a0, prm["retain_floor_usd"], -loss_cap)
    doc.update(worst_never_fills=str(w1.quantize(D("0.0001"))), floor_min=str(fl.quantize(D("0.0001"))),
               anchor=str(a0.quantize(D("0.0001"))), surplus_spent=str((w0 - w1).quantize(D("0.0001"))),
               spent_of_anchor=str((a0 - w1).quantize(D("0.0001"))))
    if w1 < fl:
        return False, "SURPLUS_BUDGET_EXCEEDED", doc
    return True, "SURPLUS_FUNDED", doc


def surplus_heavy_qty(*, qty, cost, pending, side, px, clip, q_hi, fee, fits, p_up, p_age_s, limits=None,
                      prm=None):
    """(q, doc): the largest 0.01 lot in [clip, q_hi] admissible under `surplus_add_eval` and `fits` (the
    caller's any-subset + room check on the add); 0 when even the clip is not. The never-fills floor falls
    linearly in q and `fits` is monotone, so: descending scan for the economics, bisection for `fits`."""
    if clip <= 0 or q_hi < clip:
        return ZERO, {"why": "CLIP_NOT_PLACEABLE", "clip": str(clip), "q_hi": str(q_hi)}
    ks = list(range(int(_q(q_hi) / TICK), int(_q(clip) / TICK) - 1, -1))
    top, doc = None, None
    for k in ks:
        ok, why, d_ = surplus_add_eval(qty=qty, cost=cost, pending=pending, side=side, px=px, q=TICK * k,
                                       fee=fee, p_up=p_up, p_age_s=p_age_s, limits=limits, prm=prm)
        if ok:
            top, doc = k, d_
            break
        doc = dict(d_, why=why)
        if why not in ("SURPLUS_BUDGET_EXCEEDED",):
            return ZERO, doc
    if top is None:
        return ZERO, doc
    lo, hi, got = int(_q(clip) / TICK), top, None
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits([{"side": side, "price": px, "qty": TICK * mid, "post_only": True, "kind": "SURPLUS_ADD"}]):
            got, lo = mid, mid + 1
        else:
            hi = mid - 1
    if got is None:
        return ZERO, dict(doc, why="DOES_NOT_FIT")
    return TICK * got, dict(doc, why="SURPLUS_FUNDED", qty=str(TICK * got))


def surplus_complement(*, qty, cost, pending, side, px, q, fee, min_qty, g=None, prm=None):
    """r3: `pending` is counted with every cancel-in-flight order (and the caller passes this step's new heavy
    add). A complement that strictly RAISES the reserved worst case is risk-reducing: its price is never lowered
    (only its quantity may be cut to the interval, and only while it still raises the worst case), so neither
    this pricing nor the reversal bound can block a risk-reducing complement."""
    pending = surplus_pending(pending)
    p2, q2, doc = _surplus_complement(qty=qty, cost=cost, pending=pending, side=side, px=px, q=q, fee=fee,
                                      min_qty=min_qty, g=g, prm=prm)
    if (p2, q2) == (px, q) or q <= 0:
        return p2, q2, doc

    def w_after(pp, qq):
        return wpr_worst(dict(qty, **{side: qty[side] + qq}), dict(cost, **{side: cost[side] + qq * (pp + fee)}),
                         pending)
    w0 = wpr_worst(qty, cost, pending)
    if w_after(px, q) > w0:
        qk = q2 if w_after(px, q2) > w0 and q2 >= min_qty else q
        return px, qk, dict(doc, why="RISK_REDUCING_PRICE_KEPT", price=str(px), qty=str(qk),
                            action_class="BOUNDED_RISK_REDUCTION")
    return p2, q2, doc


def _surplus_complement(*, qty, cost, pending, side, px, q, fee, min_qty, g=None, prm=None):
    """(price, qty, doc) for the light-side complement from the whole position's payoff gap (see (3)). Never
    above `px` (already inside every cap); q only shrinks to the feasible interval. Unchanged when no
    feasible (price >= 1 tick, q >= min_qty) point exists."""
    prm = surplus_params() if prm is None else prm
    if prm == INVALID or q <= 0:
        return px, q, {"why": "UNCHANGED"}
    g = prm["complement_floor_usd"] if g is None else g
    r = reserved(qty, cost, pending)
    o = DOWN if side == UP else UP
    rl, rh = r[side], r[o]
    doc = {"g": str(g), "R_light": str(rl.quantize(D("0.0001"))), "R_heavy": str(rh.quantize(D("0.0001")))}
    u = px + fee
    q2 = q
    if ZERO < u < ONE:
        qhi = (rh - g) / u
        qlo = max(ZERO, (g - rl) / (ONE - u))
        doc.update(q_lo=str(qlo.quantize(D("0.0001"))), q_hi=str(qhi.quantize(D("0.0001"))))
        if qlo <= qhi and _q(qhi) >= min_qty and q > qhi:
            q2 = _q(qhi)
    pmax = min((rl + q2 - g) / q2, (rh - g) / q2) - fee
    p2 = min(px, _cent(pmax))
    if p2 < TICK:
        return px, q, dict(doc, why="INFEASIBLE_KEEP")
    doc.update(why="OK", price=str(p2), qty=str(q2))
    return p2, q2, doc


def opening_competitive(*, book, fee, T, lim):
    """(prices or None, doc) for a synchronized two-sided post-only opening (see (2o) in propose_set). Pure."""
    b = {s: bid_of(s, book) for s in SIDES}
    a = {s: ask_of(s, book) for s in SIDES}
    if any(v is None for v in list(b.values()) + list(a.values())):
        return None, {"why": "BOOK_UNREADABLE"}
    px = {s: (b[s] + TICK if b[s] + TICK < a[s] else b[s]) for s in SIDES}
    px = {s: min(px[s], lim[s]) for s in SIDES}
    lo = {s: max(TICK, b[s] - TICK) for s in SIDES}
    while px[UP] + px[DOWN] + 2 * fee > T:
        s = UP if px[UP] - lo[UP] >= px[DOWN] - lo[DOWN] and px[UP] > lo[UP] else DOWN
        if px[s] <= lo[s]:
            return None, {"why": "NO_PAIR_WITHIN_TARGET", "T": str(T)}
        px[s] -= TICK
    kind = {s: ("INSIDE" if px[s] > b[s] else "AT_BID" if px[s] == b[s] else "BELOW_BID") for s in SIDES}
    return px, {"why": "OK", "price": {s: str(px[s]) for s in SIDES}, "placement": kind,
                "pair_all_in": str(px[UP] + px[DOWN] + 2 * fee), "T": str(T)}


#: first-fill complement margin under the pair ceiling (USD/ct); no new switch
FIRST_FILL_DEFAULT_CEILING = D("0.98")


def first_fill_taker(*, side, qty, cost, book, q, ceiling=None, per_ct_cap=D("0.08"), total_cap=D("0.04"),
                     taker_used_usd=ZERO, prm=None):
    """(order or None, doc): OFFLINE, default-off (params `ff_taker` = 1) first-fill TAKER completion of a
    one-leg opening, within the EXISTING allowance: venue taker fee per contract <= `per_ct_cap` (0.08) and the
    window's cumulative taker allowance (fees, `taker_used_usd` + this) <= `total_cap` (0.04), pair all-in
    (heavy avg + ask + fee/ct) <= the lot ceiling, quantity <= the light-side gap. Risk-REDUCING only; never p.
    The caller must still pass the executor's taker permission scope; this proposes, it does not authorize."""
    prm = surplus_params() if prm is None else prm
    if prm == INVALID or prm["ff_taker"] != ONE:
        return None, {"why": "FF_TAKER_OFF"}
    o = DOWN if side == UP else UP
    if not (qty[side] == ZERO and qty[o] > ZERO):
        return None, {"why": "NOT_ONE_LEG"}
    a = ask_of(side, book)
    if a is None:
        return None, {"why": "BOOK_UNREADABLE"}
    q = min(_q(q), _q(qty[o] - qty[side]))
    if q <= ZERO:
        return None, {"why": "NO_GAP"}
    fee_t = taker_fee_total(a, q)
    avg = cost[o] / qty[o]
    ceil_ = ceiling if ceiling is not None else FIRST_FILL_DEFAULT_CEILING
    doc = {"price": str(a), "qty": str(q), "fee_total": str(fee_t), "fee_per_ct": str((fee_t / q).quantize(D("0.0001"))),
           "pair_all_in": str((avg + a + fee_t / q).quantize(D("0.0001"))), "action_class": "BOUNDED_RISK_REDUCTION"}
    if fee_t / q > per_ct_cap:
        return None, dict(doc, why="FEE_PER_CT_ABOVE_CAP")
    if _d(taker_used_usd) + fee_t > total_cap:
        return None, dict(doc, why="TAKER_ALLOWANCE_EXHAUSTED")
    if avg + a + fee_t / q > ceil_:
        return None, dict(doc, why="PAIR_ABOVE_CEILING")
    return ({"side": side, "price": a, "qty": q, "post_only": False, "kind": "FIRST_FILL_TAKER"},
            dict(doc, why="OK"))


def first_fill_complement(*, side, qty, cost, book, fee, px, q, ceiling=None, pair_target=None):
    """(price or None, doc): after ONE opening leg filled, the risk-reducing complement on `side` is quoted
    post-only at min(ask - 1 tick, ceiling - fee - heavy all-in average) -- never at or above the ask, never a
    pair above the lot ceiling (default 0.98), never below the existing price. The already-authorized taker
    fallback is only EVALUATED here (ask + taker fee vs the same ceiling and the 0.08/ct gate) and never sent:
    the executor's existing fallback and its 0.04 opening cap stay the only taker path. Pure."""
    o = DOWN if side == UP else UP
    if not (qty[side] == ZERO and qty[o] > ZERO):
        return None, {"why": "NOT_ONE_LEG"}
    a = ask_of(side, book)
    if a is None:
        return None, {"why": "BOOK_UNREADABLE"}
    avg = cost[o] / qty[o]
    ceil_ = ceiling if ceiling is not None else FIRST_FILL_DEFAULT_CEILING
    if pair_target is not None:
        #: patience: the existing time-decaying pair target binds too (replay: a 0.98 cap at the first fill
        #: gave away the opening pair margin in two-leg windows -- see REPORT)
        ceil_ = min(ceil_, _d(pair_target))
    cap = _cent(ceil_ - fee - avg)
    maker = min(a - TICK, cap)
    tf = taker_fee_total(a, q) / q if q > 0 else None
    doc = {"heavy_avg": str(avg.quantize(D("0.0001"))), "ask": str(a), "maker_cap": str(cap),
           "taker_eval": {"price": str(a), "fee_per_ct": None if tf is None else str(tf.quantize(D("0.0001"))),
                          "pair_all_in": None if tf is None else str((avg + a + tf).quantize(D("0.0001"))),
                          "within_ceiling": bool(tf is not None and avg + a + tf <= ceil_),
                          "fee_within_0_08": bool(tf is not None and tf <= D("0.08")),
                          "sent": False, "note": "evaluation only; the executor's authorized fallback decides"},
           "risk": "RISK_REDUCING"}
    if maker < TICK or maker <= px:
        return None, dict(doc, why="EXISTING_PRICE_KEPT")
    return maker, dict(doc, why="MAKER_RAISED", price=str(maker))


def lot_complement(*, want, qty, own, book, cfg, fee, open_lots, fits, ceiling, cost=None, pending=None,
                   wpr=False, slots_free=None):
    """(orders, trace); `want` is returned unchanged whenever the rule does not apply. `cost`, `pending`
    (every outstanding order [(side, q_left, px, fee)]), `wpr` and `slots_free` are passed only with the
    whole-position rebalance switch on; without them the behaviour is exactly the earlier one."""
    tr = {"on": True, "ceiling": str(ceiling)}
    # The controller already chose a live maker at its real remainder.
    # A later lot-price improvement must not undo that decision on this
    # same tick. Recheck the final ladder, including other resting risk.
    for w in want:
        if w.get("payoff_dwell") is not True or w.get("kind") not in LOT_COMPLEMENT_KINDS:
            continue
        s, q, px = w["side"], w["qty"], w["price"]
        other = DOWN if s == UP else UP
        if (w.get("post_only") is True and ZERO < q <= qty[other] - qty[s]
                and [(sd, rem, p) for sd, rem, p in (own or []) if sd == s] == [(s, q, px)]
                and ZERO < px <= (bid_of(s, book) or ZERO) and fits(want)):
            return want, dict(tr, why="KEEP_PAYOFF_DWELL", side=s, price=str(px), qty=str(q))
    if wpr and cost is not None and pending is not None:
        got = _wpr_lot_complement(want=want, qty=qty, cost=cost, pending=pending, book=book, cfg=cfg, fee=fee,
                                  open_lots=open_lots, fits=fits, ceiling=ceiling, slots_free=slots_free)
        if got is not None:
            return got
    if min(qty[UP], qty[DOWN]) < open_threshold(cfg):
        tr["why"] = "OPENING_NOT_ESTABLISHED"
        return want, tr
    un = {s: [(q_, u_) for q_, u_ in ((open_lots or {}).get(s) or []) if q_ > 0] for s in SIDES}
    heavy = [s for s in SIDES if sum((q_ for q_, _ in un[s]), ZERO) >= cfg["min_qty"]]
    if len(heavy) != 1:
        tr["why"] = "NO_UNMATCHED_LOT" if not heavy else "LEDGER_BOTH_SIDES_OPEN"
        return want, tr
    h = heavy[0]
    o = DOWN if h == UP else UP
    idx = [i for i, w in enumerate(want) if w["side"] == o and w.get("kind") in LOT_COMPLEMENT_KINDS]
    if len(idx) != 1:
        tr["why"] = "NO_COMPLEMENT_PROPOSED" if not idx else "SEVERAL_COMPLEMENTS"
        return want, tr
    w = want[idx[0]]
    uq = sum((q_ for q_, _ in un[h]), ZERO)
    unit = sum((q_ * u_ for q_, u_ in un[h]), ZERO) / uq
    bid = bid_of(o, book)
    cap = _cent(ceiling - fee - unit)
    tr.update(side=o, unmatched_side=h, unmatched_qty=str(uq), unmatched_unit_cost=str(unit.quantize(D("0.0001"))),
              cap=str(cap), bid=None if bid is None else str(bid), controller_price=str(w["price"]))
    if bid is None:
        tr["why"] = "BOOK_UNREADABLE"
        return want, tr
    px = min(cap, bid)
    #: patience: an own resting bid within one tick under the touch and inside the cap is kept, not chased
    for sd, q_, p_ in (own or []):
        if sd == o and p_ is not None and q_ > 0 and bid - TICK <= p_ <= min(cap, bid):
            px = p_
    if px < TICK or px <= w["price"]:
        tr["why"] = "NOT_ABOVE_CONTROLLER"
        return want, tr
    q = min(w["qty"], _cent(uq))
    if q < cfg["min_qty"]:
        tr["why"] = "BELOW_MIN_QTY"
        return want, tr
    nw = dict(w, price=px, qty=q, post_only=True, lot_priced=True)
    out = [nw if i == idx[0] else x for i, x in enumerate(want)]
    if not fits(out):
        tr["why"] = "DOES_NOT_FIT"
        return want, tr
    tr.update(why="OK", price=str(px), qty=str(q), pair_cost=str((unit + px + fee).quantize(D("0.0001"))))
    return out, tr


def _wpr_lot_complement(*, want, qty, cost, pending, book, cfg, fee, open_lots, fits, ceiling, slots_free):
    """WHOLE-POSITION REBALANCE override of `lot_complement` (see WPR_ENV): (orders, trace) when it applies,
    else None (the earlier rule then runs unchanged)."""
    if min(qty[UP], qty[DOWN]) < open_threshold(cfg):
        return None
    un = {s: [(q_, u_) for q_, u_ in ((open_lots or {}).get(s) or []) if q_ > 0] for s in SIDES}
    heavy = [s for s in SIDES if sum((q_ for q_, _ in un[s]), ZERO) >= cfg["min_qty"]]
    if len(heavy) != 1:
        return None
    h = heavy[0]
    o = DOWN if h == UP else UP
    bid = bid_of(o, book)
    if bid is None:
        return None
    uq = sum((q_ for q_, _ in un[h]), ZERO)
    unit = sum((q_ * u_ for q_, u_ in un[h]), ZERO) / uq
    cap = _cent(ceiling - fee - unit)
    _pi = profit_interval_on()
    if cap >= bid and not _pi:
        return None                       # the per-lot cap does not bind: the earlier rule prices it
    idx = [i for i, w in enumerate(want) if w["side"] == o and w.get("kind") in LOT_COMPLEMENT_KINDS]
    if len(idx) > 1:
        return None
    #: the order this replaces (if any) is still outstanding (cancel-pending) and counts at its worst
    #: PROFIT_INTERVAL_EXTEND (research, default off): the unmatched quantity is a STRATEGY clip; the search
    #: may reach uq + max_imbalance_shares, and the whole-set `fits` (exposure cap, any-subset hard limits,
    #: PCT retention) below still cuts it to the largest admissible quantity -- safety is never relaxed
    _qmax = uq + cfg["max_imbalance_shares"] if profit_extend_on() else uq
    q_w, wtr = wpr_complement_qty(qty=qty, cost=cost, pending=pending, side=o, px=bid, fee=fee,
                                  qty_max=_qmax, min_qty=cfg["min_qty"], allow_locked=_pi)
    tr = {"on": True, "ceiling": str(ceiling), "whole_position_rebalance": dict(
        wtr, side=o, bid=str(bid), per_lot_cap=str(cap), unmatched_qty=str(uq),
        **({"research": {"interval": _pi, "qty_max": str(_qmax)}} if _pi else {}))}
    if q_w is None:
        return None
    if not idx and (slots_free is None or slots_free < 1):
        tr["whole_position_rebalance"]["why"] = "NO_SLOT"
        return want, tr

    def build(q_):
        if idx:
            nw = dict(want[idx[0]], price=bid, qty=q_, post_only=True, lot_priced=True, wpr=True)
            return [nw if i == idx[0] else x for i, x in enumerate(want)]
        return list(want) + [{"side": o, "price": bid, "qty": q_, "post_only": True, "kind": "COMPLEMENT",
                              "state": "WHOLE_POSITION_REBALANCE", "lot_priced": True, "wpr": True}]
    out = build(q_w)
    if not fits(out):
        #: the worst outcome is concave in the quantity and improves from 0 up to the optimum, so every
        #: smaller quantity still improves it: the largest one the whole-set check admits (0.01 lots)
        lo, hi, got = int(cfg["min_qty"] / TICK), int(q_w / TICK) - 1, None
        while lo <= hi:
            mid = (lo + hi) // 2
            if fits(build(TICK * mid)):
                got, lo = mid, mid + 1
            else:
                hi = mid - 1
        if got is None:
            tr["whole_position_rebalance"]["why"] = "DOES_NOT_FIT"
            return None
        q_w = TICK * got
        out = build(q_w)
        tr["whole_position_rebalance"]["fit_reduced_qty"] = str(q_w)
    # Report the final risk-admitted quantity, not the unconstrained optimum.
    tr["whole_position_rebalance"].update(wpr_fill_range(
        qty=qty, cost=cost, pending=pending, side=o, px=bid, fee=fee,
        amount=q_w, min_qty=cfg["min_qty"]))
    tr.update(why="OK_WHOLE_POSITION_REBALANCE", price=str(bid), qty=str(q_w))
    return out, tr


def cheap_ladder(*, want, qty, cost, own, book, t_in_window_s, cfg, fee, slots, open_lots, fits, cl, pending=None,
                 stale_s=None, asym_ctx=None):
    """`_cheap_ladder_base`, then -- only when the executor passes `asym_ctx` (it does so only with
    L5_BTC5M_ASYM_ACCUM set) -- controlled asymmetric accumulation (src/l5_btc5m_asym_accum.py), which can
    only grow the top rung's quantity within `fits`. Without `asym_ctx`: exactly the base call."""
    kw = {} if pending is None and stale_s is None else {"pending": pending, "stale_s": stale_s}
    out, tr = _cheap_ladder_base(want=want, qty=qty, cost=cost, own=own, book=book, t_in_window_s=t_in_window_s,
                                 cfg=cfg, fee=fee, slots=slots, open_lots=open_lots, fits=fits, cl=cl, **kw)
    if asym_ctx is None:
        return out, tr
    if causal_ladder_on():
        # Later growth would bypass the confirmed-gap and surplus decision.
        return out, dict(tr, asym={"on": False, "why": "CAUSAL_LADDER_NO_GROWTH"})
    from src import l5_btc5m_asym_accum as AA
    tr = dict(tr)
    try:
        if AA.mode() != "ON":
            tr["asym"] = {"on": False, "why": "FLAG_INVALID_NO_GROWTH"}
        elif tr.get("why") not in ("OK", None) and not any(o.get("kind") == "LADDER_RUNG" for o in out):
            tr["asym"] = {"on": True, "why": "LADDER_NOT_PLACED:%s" % tr.get("why")}
        else:
            out, tr["asym"] = AA.extend(out, qty=qty, cost=cost, pending=asym_ctx.get("pending"), fee=fee,
                                        fits=fits, limits=asym_ctx.get("limits"),
                                        market=asym_ctx.get("market"))
    except Exception as exc:                                    # noqa: BLE001
        #: fail closed: the ladder's own (already admitted) set, never anything larger
        tr["asym"] = {"on": True, "why": "ERROR_NO_GROWTH", "error": type(exc).__name__}
    return out, tr


def _cheap_ladder_base(*, want, qty, cost, own, book, t_in_window_s, cfg, fee, slots, open_lots, fits, cl,
                       pending=None, stale_s=None):
    """(orders, trace). `want` = the controller's proposal for this step (returned unchanged whenever the
    ladder does not apply); `own` = this mode's resting orders [(side, q_left, px)]; `open_lots` = the pair
    ledger's still-unmatched lots {side: [(qty, unit cost)]}; `fits(orders)` = the caller's whole-set check."""
    tr = {"on": True}
    t = _d(t_in_window_s)
    b = {s: bid_of(s, book) for s in SIDES}
    if t is None or b[UP] is None:
        tr["why"] = "BOOK_OR_TIME_UNREADABLE"
        return want, tr
    if phase_of(t, cfg) not in (EARLY, MIDDLE) or t >= cfg["last_add_s"]:
        tr["why"] = "LATE_PHASE"
        return want, tr
    if min(qty[UP], qty[DOWN]) < open_threshold(cfg):
        tr["why"] = "OPENING_NOT_ESTABLISHED"
        return want, tr
    if b[UP] == b[DOWN]:
        tr["why"] = "NO_CHEAP_SIDE"
        return want, tr
    own = [(sd, q_, p_) for sd, q_, p_ in (own or []) if p_ is not None and q_ > 0]

    def plan(c):
        o = DOWN if c == UP else UP
        lots = [(q_, u_) for q_, u_ in ((open_lots or {}).get(o) or []) if q_ > 0]
        un = sum((q_ for q_, _ in lots), ZERO)
        if un >= cfg["min_qty"]:
            a, src = max(u_ for _, u_ in lots), "DEAREST_UNMATCHED_LOT"
        else:
            a, src, un = cost[o] / qty[o], "AVERAGE_COST_ALL_MATCHED", ZERO
        caps = [x for x in (_cent(ONE - fee - a - m) for m in cl["margins"]) if x >= TICK]
        return o, a, src, un, caps

    c = UP if b[UP] < b[DOWN] else DOWN
    if abs(b[UP] - b[DOWN]) < CHEAP_LADDER_FLIP_BAND:
        #: near even money the side does not flip from step to step: a side already holding resting rungs
        #: (own bids at or below its top level) keeps the ladder
        held = [s_ for s_ in SIDES if plan(s_)[4] and any(sd == s_ and p_ <= plan(s_)[4][0] for sd, _, p_ in own)]
        if len(held) == 1:
            c = held[0]
    o, a, src, unmatched, caps = plan(c)
    tr.update(side=c, bid=str(b[c]), anchor=str(a.quantize(D("0.0001"))), anchor_source=src,
              unmatched_other_side=str(unmatched))
    keep = [w for w in want if w["side"] == o and w.get("kind") == "COMPLEMENT"]
    _xc = None
    if expand_fill_on() and any(w.get("expand") for w in want):
        #: EXPANSION FILL: keep the expansion set's dear-side order at the largest size that fits
        _xd = [w for w in want if w["side"] == o and w.get("expand") and w not in keep]
        _xc = sum((w["qty"] for w in want if w["side"] == c and w.get("expand")), ZERO)
        for w in _xd:
            best_, lo_, hi_ = None, int(cfg["min_qty"] / TICK), int(w["qty"] / TICK)
            while lo_ <= hi_:
                mid_ = (lo_ + hi_) // 2
                if fits(keep + [dict(w, qty=mid_ * TICK, post_only=True)]):
                    best_, lo_ = mid_, mid_ + 1
                else:
                    hi_ = mid_ - 1
            if best_ is not None:
                keep = keep + [dict(w, qty=best_ * TICK, post_only=True)]
        tr["expand_fill"] = {"dear_kept": [{"price": str(w["price"]), "qty": str(w["qty"])}
                                           for w in keep if w.get("expand")], "cheap_room": str(_xc)}
    dropped = [w for w in want if w["side"] == o and w not in keep and not (
        _xc is not None and w.get("expand") and any(k.get("expand") for k in keep))]
    if dropped:
        tr["dear_side_not_placed"] = [{"kind": w.get("kind"), "price": str(w["price"]), "qty": str(w["qty"])}
                                      for w in dropped]
    base = [w for w in want if w["side"] == c]
    n = int(slots) - len(keep)
    tr["levels"] = [str(x) for x in caps]
    #: level targets: the top rung at min(own bid, level 1); each next rung at its own level or one level
    #: spacing under the rung above, whichever is lower -- always progressively cheaper, never above the bid
    targets = []
    for i, hi in enumerate(caps):
        gap = cl["margins"][i] - cl["margins"][i - 1] if i else None
        px = min(b[c], hi) if not targets else min(hi, targets[-1][0] - gap)
        if px < TICK:
            break
        targets.append((px, cl["margins"][i]))
    _ms = cl["margins"]
    space = min([y - x for x, y in zip(_ms, _ms[1:])] or [TICK])
    #: PATIENCE: a resting rung at or below the top level is still an attractive price; it is kept where it
    #: is (it is not chased down when the bid falls under it). New levels fill the free places at least one
    #: spacing away from every kept rung; the highest `n` prices are the ladder, so when the market moves up
    #: a new higher level replaces the deepest stale rung.
    rungs = [(p_, "RESTING") for p_ in sorted({p_ for sd, _, p_ in own if sd == c and caps and p_ <= caps[0]},
                                              reverse=True)]
    for px, m in targets:
        if all(abs(px - p_) >= space for p_, _ in rungs):
            rungs.append((px, m))
    rungs = sorted(rungs, key=lambda r_: r_[0], reverse=True)[:max(0, n)]
    if not rungs:
        tr["why"] = "NO_SLOT" if n <= 0 else "NO_LEVEL"
        return (keep + base) if fits(keep + base) else keep, tr

    def build(rs, q):
        out, used = [], ZERO
        for px, m in rs:
            out.append({"side": c, "price": px, "qty": q, "post_only": True, "kind": "LADDER_RUNG",
                        "state": "CHEAP_LADDER", "phase": phase_of(t, cfg), "margin": str(m),
                        "class": "COMPLEMENT" if used + q <= unmatched else "NEW_EXPOSURE"})
            used += q
        return keep + out

    _rq, _mrq = ladder_rung_qtys(cl, cfg)
    lo_n, hi_n = int(_mrq / TICK), int(_rq / TICK)
    if wholepos_sizing_on():
        return _wholepos_ladder(rungs=rungs, build=build, keep=keep, base=base, fits=fits, qty=qty, cost=cost,
                                pending=pending, book=book, cfg=cfg, fee=fee, c=c, unmatched=unmatched, lo_n=lo_n,
                                hi_n=hi_n, tr=tr, xc=_xc, stale_s=stale_s)
    while rungs:
        best, lo, hi = None, lo_n, hi_n
        if _xc is not None:
            hi = max(hi_n, int(_xc / TICK) // len(rungs))
        while lo <= hi:
            mid = (lo + hi) // 2
            if fits(build(rungs, mid * TICK)):
                best, lo = mid, mid + 1
            else:
                hi = mid - 1
        if best is not None:
            tr.update(why="OK", rung_qty=str(best * TICK),
                      rungs=[{"price": str(px), "margin": str(m)} for px, m in rungs])
            return build(rungs, best * TICK), tr
        rungs = rungs[:-1]
    tr["why"] = "NO_RUNG_FITS"
    return (keep + base) if fits(keep + base) else keep, tr


def _filled_above(qty, cost, rungs, fee):
    """Inventory with every HIGHER rung of the same side filled: a deeper rung is only reached on a fall
    through all of them, so a rung beyond the unmatched quantity is judged on that inventory."""
    q2, c2 = dict(qty), dict(cost)
    for x in rungs:
        q2[x["side"]] += x["qty"]
        c2[x["side"]] += x["qty"] * (x["price"] + fee)
    return q2, c2


#: Default OFF. A separate acquisition experiment for the live seed ladder.
CAUSAL_LADDER_ENV = "L5_BTC5M_CAUSAL_LADDER"


def causal_ladder_on(env=None):
    e = os.environ if env is None else env
    return wholepos_sizing_on(e) and e.get(CAUSAL_LADDER_ENV) == "ON"


def causal_ladder(*, rungs, keep, fits, qty, cost, pending, book, cfg, fee, ceiling, stale_s):
    """Limit the existing ladder to acquisition justified by confirmed holdings.

    Other rungs are outstanding, not filled inventory, even when a lower bid
    is reached. Reserve them at their worst. A rung entirely inside the
    remaining filled gap is an ordinary complement. A mixed/excess rung
    must pass the existing marginal economics check as a full order; if
    not, retain only the portion covered by the remaining gap, if tradable.
    Never increase a price, quantity or slot count. Existing gates still
    decide every retained order, including complements. This is a
    counterfactual order-admission rule, not a fill or profit prediction.
    """
    minimum = venue_min_qty(cfg, book)
    if not fits(list(keep)):
        return [], [{"why": "KEPT_SET_DOES_NOT_FIT"}]
    # pending excludes the replaced set. Keep and previously admitted rungs
    # are still exposed; surplus_pending includes cancel-in-flight orders.
    pend = list(pending or [])
    pend += [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in keep]
    chosen, details = [], []
    for w in rungs:
        side, q, px = w["side"], w["qty"], w["price"]
        other = DOWN if side == UP else UP
        outstanding = surplus_pending(pend) if wholepos_surplus_on() else pend
        same_side = sum((q_ for s_, q_, _, _ in outstanding if s_ == side), ZERO)
        gap = _q(max(ZERO, qty[other] - qty[side] - same_side))
        covered = min(gap, q)
        d = {"side": side, "price": str(px), "qty_before": str(q),
             "confirmed_gap_free": str(gap), "covered_qty": str(covered)}
        def admit(size):
            if size <= gap:
                return True, "FILLED_GAP"
            return wholepos_add_ok(qty=qty, cost=cost, pending=outstanding,
                side=side, px=px, q=size, fee=fee, book=book, fits=fits,
                ceiling=ceiling, stale_s=stale_s, others=list(keep) + chosen)

        ok, why = admit(q)
        size = q if ok else ZERO
        if not ok and wholepos_surplus_on():
            # Reuse the configured surplus floor. When the full clip is
            # unaffordable, try the exact quantity the remaining budget can
            # fund without requiring a second fill. No new loss allowance.
            prm = surplus_params()
            w0 = wpr_worst(qty, cost, outstanding)
            if prm != INVALID and w0 > ZERO:
                anchor = max(w0, SURPLUS_STATE.get("anchor") or w0)
                lim = bound_limits(SURPLUS_STATE["limits"])
                fl = max(anchor * (ONE - prm["surplus_frac"]), prm["retain_floor_usd"],
                         -min(lim["window_loss_usd"], lim["unmatched_usd"]))
                funded = min(q, max_qty(side, px, fee, reserved(qty, cost, outstanding), fl))
                if minimum <= funded < q:
                    ok_f, why_f = admit(funded)
                    if ok_f:
                        size = funded
                        why = "RESIZED:" + why_f
        if size < minimum:
            # Preserve a tradable risk-reducing portion, even if the
            # speculative tail is unaffordable or cannot be justified.
            if covered < minimum:
                details.append(dict(d, why=why, qty_after="0"))
                continue
            size = covered
            why = "GAP_ONLY:" + why
        leg = w if size == q else dict(w, qty=size)
        leg = dict(leg, **{"class": "COMPLEMENT" if size <= gap else "NEW_EXPOSURE"})
        if not fits(list(keep) + chosen + [leg]):
            details.append(dict(d, why="SET_DOES_NOT_FIT", qty_after="0"))
            continue
        details.append(dict(d, why=why, qty_after=str(leg["qty"])))
        chosen.append(leg)
        pend.append((side, leg["qty"], px, leg["qty"] * fee))
    return chosen, details


def _wholepos_ladder(*, rungs, build, keep, base, fits, qty, cost, pending, book, cfg, fee, c, unmatched, lo_n, hi_n,
                     tr, xc=None, stale_s=None):
    """The cheap ladder under WHOLEPOS_SIZING_ENV: the same rung prices and slots; the top rung takes the
    whole-position complement quantity (never below the clip the unchanged search admits), rungs beyond the
    other side's unmatched quantity only under `wholepos_add_ok`. Every returned set passes `fits`. `pending`:
    every outstanding order NOT of this mode [(side, q_left, px, fee)] (this mode's own resting orders are
    replaced by the returned set, so they are not counted twice)."""
    pend = [tuple(x) for x in (pending or [])]
    pend += [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in keep]
    doc = {"on": True}
    ceil_ = wholepos_ceiling()
    while rungs:
        best, lo, hi = None, lo_n, hi_n
        if xc is not None:
            #: the same clip search as the switch-off ladder (EXPANSION FILL room included): never below it
            hi = max(hi_n, int(xc / TICK) // len(rungs))
        while lo <= hi:
            mid = (lo + hi) // 2
            if fits(build(rungs, mid * TICK)):
                best, lo = mid, mid + 1
            else:
                hi = mid - 1
        if best is None:
            rungs = rungs[:-1]
            continue
        out = build(rungs, best * TICK)
        rs = [w for w in out if w.get("kind") == "LADDER_RUNG"]
        #: (b) new exposure beyond the unmatched quantity: only when it raises the worst case or locks now
        kept_r, dropped, used = [], [], ZERO
        for w in rs:
            straddle = used < unmatched           # part of this rung still pairs an unmatched lot: kept at clip
            used += w["qty"]
            if not causal_ladder_on() and w.get("class") == "NEW_EXPOSURE" and not straddle:
                q2_, c2_ = _filled_above(qty, cost, kept_r, fee)
                ok_, why_ = wholepos_add_ok(qty=q2_, cost=c2_, pending=pend,
                    side=c, px=w["price"], q=w["qty"], fee=fee, book=book, fits=fits, ceiling=ceil_,
                    stale_s=stale_s, others=keep + kept_r)
                doc.setdefault("admission", []).append({"price": str(w["price"]), "why": why_,
                                                        "label": "INDICATIVE" if ok_ and why_ !=
                                                        "WORST_CASE_RISES" else None})
                if not ok_:
                    dropped.append({"price": str(w["price"]), "qty": str(w["qty"]), "why": why_})
                    continue
            kept_r.append(w)
        if dropped:
            doc["new_exposure_refused"] = dropped
        #: (a) the top rung: whole-position gap closure of the other side's unmatched quantity
        if kept_r and unmatched >= cfg["min_qty"]:
            top = kept_r[0]
            gq = wholepos_gap_qty(qty=qty, cost=cost, pending=pend + [
                (x["side"], x["qty"], x["price"], x["qty"] * fee) for x in kept_r[1:]],
                side=c, px=top["price"], fee=fee, qty_max=unmatched, min_qty=cfg["min_qty"])
            doc.update(gap_qty=None if gq is None else str(gq), clip_qty=str(top["qty"]),
                       unmatched_other_side=str(unmatched))
            if gq is not None and gq > top["qty"]:
                lo2, hi2, got = int(top["qty"] / TICK) + 1, int(gq / TICK), None
                while lo2 <= hi2:
                    mid = (lo2 + hi2) // 2
                    cand = keep + [dict(top, qty=mid * TICK, wholepos=True)] + kept_r[1:]
                    if fits(cand):
                        got, lo2 = mid, mid + 1
                    else:
                        hi2 = mid - 1
                if got is not None:
                    top2 = dict(top, qty=got * TICK, wholepos=True, **{"class": "COMPLEMENT"})
                    #: the upsized top rung consumes the unmatched quantity: the rungs under it are re-judged
                    #: (a rung now wholly beyond it is new exposure and needs the same admission)
                    rest_, used2 = [], top2["qty"]
                    for w in kept_r[1:]:
                        straddle2 = used2 < unmatched
                        used2 += w["qty"]
                        if not causal_ladder_on() and not straddle2:
                            q2_, c2_ = _filled_above(qty, cost, [top2] + rest_, fee)
                            ok2_, why2_ = wholepos_add_ok(qty=q2_, cost=c2_, pending=pend,
                                side=c, px=w["price"], q=w["qty"], fee=fee, book=book, fits=fits, ceiling=ceil_,
                                stale_s=stale_s, others=keep + [top2] + rest_)
                            if not ok2_:
                                doc.setdefault("new_exposure_refused", []).append(
                                    {"price": str(w["price"]), "qty": str(w["qty"]), "why": why2_})
                                continue
                            w = dict(w, **{"class": "NEW_EXPOSURE"})
                        rest_.append(w)
                    kept_r = [top2] + rest_
                    doc["top_qty"] = str(got * TICK)
                else:
                    doc["top_qty_why"] = "DOES_NOT_FIT"
        if causal_ladder_on():
            # Audit the final sized rungs, including a top-rung enlargement.
            # Do not fall back to unaudited ladder orders if all are refused.
            kept_r, doc["causal_ladder"] = causal_ladder(
                rungs=kept_r, keep=keep, fits=fits, qty=qty, cost=cost,
                pending=pending, book=book, cfg=cfg, fee=fee,
                ceiling=ceil_, stale_s=stale_s)
            if not kept_r:
                tr.update(why="NO_CAUSAL_RUNG_ADMITTED", wholepos_sizing=doc)
                return (keep if fits(keep) else []), tr
        res = keep + kept_r
        if not kept_r:
            tr.update(why="NO_RUNG_ADMITTED", wholepos_sizing=doc)
            return (keep + base) if fits(keep + base) else keep, tr
        tr.update(why="OK", rung_qty=str(best * TICK), rungs=[{"price": str(w["price"]), "qty": str(w["qty"]),
                                                               "margin": w.get("margin")} for w in kept_r],
                  wholepos_sizing=doc)
        return res, tr
    tr["why"] = "NO_RUNG_FITS"
    return (keep + base) if fits(keep + base) else keep, tr


#: PAYOFF-RANKED SLOTS (candidate 2026-12-16; default unset = this function is never called and nothing
#: changes). L5_BTC5M_WW_PAYOFF_SLOTS = "ON" (defaults) or a JSON object of the keys of PAYOFF_SLOTS_DEFAULT;
#: only with the cheap-side ladder on. ONE evaluation admits and ranks the orders that take the (unchanged)
#: live-order places: for every candidate -- the ladder's result plus a COMPLEMENT / COMPLETE of the
#: controller's own proposal that the ladder replaced by rungs (lot-priced when that switch is set) -- the
#: value of its fill on top of the WHOLE inventory (pair ledger's unmatched lots, both settlement outcomes,
#: all-in cost incl. fee):
#:   * the part that pairs with a still-unmatched lot of the other side: locked = q_c * (1 - p - fee - unit
#:     cost of those lots). Certain once filled; no future fill is assumed.
#:   * the rest is NEW EXPOSURE and is valued twice, never as if its complement were guaranteed:
#:       - complement assumed: q_n * (1 - (p + fee) - (c + fee)), c = min(ceiling - fee - (p + fee), the
#:         other side's bid projected to the moment this bid fills);
#:       - no complement at all: expected -q_n * (fee + adverse_ticks), worst case -q_n * (p + fee);
#:     weighted by an explicit, conservative complement probability
#:       pi = complement_fill * max(0, 1 - gap / max_gap_ticks) * min(1, time left to last_add / time_ref_s)
#:            * max(0, 1 - backlog_gap / max_gap_ticks)
#:     gap = ticks the other side's bid must fall for that complement to rest at the touch; backlog_gap = the
#:     same for the unmatched lots ALREADY held on this side (inventory that cannot be complemented now is not
#:     added to). These numbers are stated assumptions, not fitted to anything.
#: New exposure is admitted only when its weighted value >= min_ev_usd (an order is cut to its pairing part,
#: or dropped); it MAY lower the worst case -- the bound on the no-complement loss is the caller's unchanged
#: whole-set check (`fits`: exposure cap, any-subset limits, retention / loss-opening budget, ladder guard),
#: plus, only when base_usd / locked_frac are given, at-risk cost of unmatched inventory per side <=
#: base_usd + locked_frac * locked matched profit. Places are taken in this order: orders that only pair
#: held unmatched inventory at no loss (nearest the touch first, then the larger locked value), then the
#: rest by value. A complement is thus ranked ahead of a new rung, never a veto of it. The rule
#: only drops, shrinks, reorders, or restores the controller's own complement; every set it returns passes
#: `fits`, and when the ladder's own result does not pass it that result is returned untouched.
PAYOFF_SLOTS_ENV = "L5_BTC5M_WW_PAYOFF_SLOTS"
PAYOFF_SLOTS_DEFAULT = {"complement_fill": D("0.6"), "max_gap_ticks": D("8"), "time_ref_s": D("90"),
                        "adverse_ticks": D("1"), "ceiling": D("0.98"), "min_ev_usd": ZERO,
                        "base_usd": None, "locked_frac": None}
_PS_BOUNDS = {"complement_fill": (ZERO, ONE), "max_gap_ticks": (ONE, D("50")), "time_ref_s": (ONE, D("300")),
              "adverse_ticks": (ZERO, D("20")), "ceiling": (D("0.90"), D("0.99")),
              "min_ev_usd": (D("-0.05"), D("0.05")), "base_usd": (ZERO, D("2")), "locked_frac": (ZERO, ONE)}


#: MEASUREMENT MODE: L5_BTC5M_WW_PAYOFF_SLOTS = "MEASURE" (defaults) or "MEASURE:{...json of the same keys...}".
#: The live decision is EXACTLY the switch-off one (`payoff_slots_config` reads such a value as unset, so the
#: live branch is never entered); the executor evaluates the rule beside it and writes what it WOULD have
#: admitted / refused / restored into the step trace (cheap_ladder.payoff_slots_measure), only on a decision
#: where the result differs, rate-limited. See Btc5mExecutor._payoff_slots_measure.
PAYOFF_SLOTS_MEASURE = "MEASURE"


def payoff_slots_measure_config(env=None):
    """None unless the value is MEASURE / MEASURE:{json}; INVALID when its parameters are unreadable; else the
    validated parameters (the same keys and bounds as the live switch)."""
    raw = ((os.environ if env is None else env).get(PAYOFF_SLOTS_ENV) or "").strip()
    if raw == PAYOFF_SLOTS_MEASURE:
        return dict(PAYOFF_SLOTS_DEFAULT)
    if not raw.startswith(PAYOFF_SLOTS_MEASURE + ":"):
        return None
    body = raw[len(PAYOFF_SLOTS_MEASURE) + 1:].strip()
    if not body.startswith("{"):
        return INVALID
    return payoff_slots_config({PAYOFF_SLOTS_ENV: body})


def payoff_slots_config(env=None):
    """None when unset (off) or in measurement mode (live decision = off); INVALID when unreadable (off,
    traced); else the validated parameters."""
    raw = ((os.environ if env is None else env).get(PAYOFF_SLOTS_ENV) or "").strip()
    if not raw or raw == PAYOFF_SLOTS_MEASURE or raw.startswith(PAYOFF_SLOTS_MEASURE + ":"):
        return None
    out = dict(PAYOFF_SLOTS_DEFAULT)
    if raw == "ON":
        return out
    try:
        doc = json.loads(raw)
    except ValueError:
        return INVALID
    if not isinstance(doc, dict) or set(doc) - set(out):
        return INVALID
    for k, v in doc.items():
        if v is None and k in ("base_usd", "locked_frac"):
            out[k] = None
            continue
        v = None if isinstance(v, bool) else _d(v)
        lo, hi = _PS_BOUNDS[k]
        if v is None or not lo <= v <= hi:
            return INVALID
        out[k] = v
    return out


# Research only. Applied to the payoff-ranked ladder's final proposal, before
# reconciliation of own orders. Existing orders of this mode are replaced by
# the proposal, so only OTHER pending orders consume its gap here.
FINISH_GAP_ENV = "L5_BTC5M_WW_FINISH_GAP"
INCREMENTAL_REPAIR_ENV = "L5_BTC5M_WW_INCREMENTAL_REPAIR"


def finish_gap(*, orders, qty, cost, pending, cfg, fee, fits):
    """Cap aggregate light-side buys to filled inventory still available to pair.

    A profitable position can continue laddering under its existing reserve.
    With no positive floor and a gap, take no further heavy-side risk. Once
    balanced, the usual admission checks govern the next cycle. Never infer
    future fills or enlarge, raise or create a quote.
    """
    delta = qty[UP] - qty[DOWN]
    if not delta or not opening_established(qty, cfg):
        return orders, {"why": "BALANCED_OR_OPENING"}
    light = DOWN if delta > ZERO else UP
    held = sum((q for s, q, _, _ in pending if s == light), ZERO)
    left = max(ZERO, _q(abs(delta) - held))
    before = floor(qty, cost)
    tr = {"light": light, "gap": str(abs(delta)), "pending_light": str(held),
          "room": str(left), "floor": str(before), "actions": []}
    chosen = []
    for w in orders:
        if w["side"] != light:
            if before <= ZERO:
                tr["actions"].append("DEFER_HEAVY")
                continue
        else:
            q = min(left, w["qty"])
            if q < cfg["min_qty"] or w["price"] + fee >= ONE:
                tr["actions"].append("NO_PAIR_ROOM_OR_GAIN")
                continue
            if q < w["qty"]:
                w = dict(w, qty=q)
                tr["actions"].append("CLIP_TO_GAP")
            left -= q
        chosen.append(w)
    if chosen and not fits(chosen):
        return [], dict(tr, why="RECHECK_REFUSED", admitted=[])
    after = all_fill(qty, cost, list(pending) + [
        (w["side"], w["qty"], w["price"], w["qty"] * fee) for w in chosen])
    return chosen, dict(tr, why="CHECKED", payoff_all_fill={s: str(v) for s, v in after.items()}, admitted=[
        [w["side"], str(w["price"]), str(w["qty"])] for w in chosen])


def repair_balanced(*, orders, qty, cost, pending, cfg, fee, fits, book, stale_s,
                    ceiling, fills, future_fits, t_in_window_s=None):
    """After a balanced loss, admit at most one existing maker proposal.
    Target a positive floor on BOTH outcomes if it subsequently pairs at
    the opposite bid. Reserve against no completion. No future order here.
    """
    before = floor(qty, cost)
    if before > ZERO or qty[UP] != qty[DOWN] or not opening_established(qty, cfg):
        return orders, {"why": "OUTSIDE_BALANCED_REPAIR"}
    tr = {"floor_now": str(before), "target": str(PAYOFF_MIN_IMPROVE)}
    required = loss_open_required(qty, cost, fills)
    if required is None or required >= before or pending:
        return [], dict(tr, why="NO_UNCOMMITTED_BUDGET")
    age = _d(book.get("age_s")) if isinstance(book, dict) else None
    limit = _d(stale_s)
    if (age is None or limit is None or not age.is_finite() or not limit.is_finite()
            or not ZERO <= age <= limit or ceiling is None or not ZERO < ceiling < ONE):
        return [], dict(tr, why="BOOK_OR_CEILING_UNPROVEN")
    options, steps = [], []
    # Optional fallback only if NO ordinary one-cycle repair qualifies.
    # No credit for future fills. Only the real fill ledger can start the
    # next cycle. The original losing-opening budget remains binding.
    t = _d(t_in_window_s)
    incremental = (os.environ.get(INCREMENTAL_REPAIR_ENV) == "ON"
                   and os.environ.get(FINISH_GAP_ENV) == "REPAIR"
                   and before < ZERO and t is not None
                   and ZERO <= t <= cfg["last_add_s"] - D("30"))
    # Only after the original priced set has produced no valid plan,
    # try a strictly cheaper version of a ranked order. With the opposite
    # bid stressed to its ask, gain >= spend requires 2*px + 3*fee <= bid.
    # No new side, no extra size, at most one cent of additional loss.
    candidates = [(w, None) for w in orders]
    if incremental and position_build_on() and wholepos_sizing_on() and fee >= ZERO:
        allowance = min(D("0.01"), before - required)
        primary, cheaper = [], []
        for w in orders:
            s, original = w["side"], w["price"]
            bid = bid_of(s, book) if s in SIDES else None
            if bid is None or w.get("post_only") is not True or not TICK <= original <= bid:
                continue
            stress = _cent((bid - 3 * fee) / 2)
            prices = [original]
            if max(TICK, bid - PREPAIR_OFFSET) <= stress < original:
                prices.append(stress)
            for px in prices:
                # Apply the same cap on the next step when the resting
                # quote becomes the base proposal. Never ratchet its size.
                limit = _q(min(w["qty"], D("0.12"), allowance / (px + fee)))
                if limit < venue_min_qty(cfg, book):
                    continue
                order = dict(w, price=px, qty=limit)
                if px == original:
                    primary.append((order, None))
                else:
                    cheaper.append((order, original))
        candidates = primary + cheaper
    for w, old_price in candidates:
        if old_price is not None and (options or steps):
            break
        note = tr if old_price is None else dict(tr, repriced_from=str(old_price))
        s, px = w["side"], w["price"]
        if s not in SIDES or w.get("post_only") is not True or px < TICK:
            continue
        other = DOWN if s == UP else UP
        opp = bid_of(other, book)
        # UP bid and DOWN bid use the native bid and ask respectively.
        # Check queue depth at the indicative maker price AND retain the
        # old opposite-ask liquidity guard. Neither promises a fill.
        bid_depth = _d(book.get("bid_shares" if other == UP else "ask_shares"))
        ask_depth = _d(book.get("ask_shares" if other == UP else "bid_shares"))
        if bid_depth is None or ask_depth is None:
            continue
        depth = min(bid_depth, ask_depth)
        if (opp is None or opp < TICK or opp % TICK
                or px > bid_of(s, book) or px + opp + 2 * fee > ceiling):
            continue
        margin = ONE - px - opp - 2 * fee
        # Round up to the venue grid, never beyond the existing approved proposal.
        q = max(venue_min_qty(cfg, book), ((PAYOFF_MIN_IMPROVE - before) / margin).quantize(
            VENUE_QTY_STEP, rounding="ROUND_CEILING"))
        if incremental and q > w["qty"] and fee >= ZERO:
            # One small existing maker proposal. If only the add fills,
            # allow at most 1 cent additional loss AND respect the floor.
            # Require a conditional gain covering at least a quarter of
            # the distance to target. Stress the second maker price to
            # today's opposite ask. This does not authorize a crossing.
            allowance = min(D("0.01"), before - required)
            clip = _q(min(w["qty"], depth, D("0.12"), allowance / (px + fee)))
            stress_px = ONE - bid_of(s, book)
            gain = clip * margin
            spend = clip * (px + fee)
            stress_gain = clip * (ONE - px - stress_px - 2 * fee)
            if (clip >= venue_min_qty(cfg, book) and spend <= allowance
                    and gain >= max(PAYOFF_MIN_IMPROVE, (PAYOFF_MIN_IMPROVE - before) / 4)
                    and stress_gain >= spend and stress_gain >= PAYOFF_MIN_IMPROVE):
                small = dict(w, qty=clip)
                future = dict(side=other, price=opp, qty=clip)
                if fits([small]) and future_fits(small, future):
                    steps.append((spend, -gain, small, dict(
                        note, why="CONDITIONAL_REPAIR_STEP", side=s, price=str(px),
                        qty=str(clip), floor_add_only=str(before - spend),
                        opposite_bid=str(opp), if_paired=str(before + gain),
                        stressed_pair_gain=str(stress_gain))))
        paid = q * (px + fee)
        projected = before + q * margin
        if (q > min(w["qty"], depth) or projected < PAYOFF_MIN_IMPROVE or before - paid < required):
            continue
        small = dict(w, qty=q)
        future = dict(side=other, price=opp, qty=q)
        if fits([small]) and future_fits(small, future):
            options.append((paid, small, dict(note, why="CONDITIONAL_REPAIR", side=s, price=str(px),
                                             qty=str(q), floor_add_only=str(before - paid),
                                             opposite_bid=str(opp), if_paired=str(projected))))
    if not options and steps:
        _, _, pick, detail = min(steps, key=lambda x: x[:2])
        return [dict(pick, balanced_repair=True)], detail
    if not options:
        return [], dict(tr, why="NO_PROVEN_REPAIR_QUOTE")
    _, pick, detail = min(options, key=lambda x: x[0])
    return [dict(pick, balanced_repair=True)], detail


def payoff_slots(*, want, out, qty, cost, pending, own, book, t_in_window_s, cfg, fee, slots, open_lots,
                 pairs, fits, ps, lot_ceiling=None):
    """(orders, trace). `want` = the controller's proposal before the ladder; `out` = the ladder's result
    (returned unchanged whenever the rule does not apply or changes nothing); `pending` = outstanding orders
    that are not this mode's; `pairs` = the pair ledger's matched pairs; `fits` = the caller's whole-set check."""
    tr = {"on": True}
    t = _d(t_in_window_s)
    b = {s: bid_of(s, book) for s in SIDES}
    if t is None or b[UP] is None:
        tr["why"] = "BOOK_OR_TIME_UNREADABLE"
        return out, tr
    if min(qty[UP], qty[DOWN]) < cfg["add_qty"]:
        tr["why"] = "OPENING_NOT_ESTABLISHED"
        return out, tr
    if not out and not want:
        tr["why"] = "NOTHING_PROPOSED"
        return out, tr
    if out and not fits(out):
        tr["why"] = "BASELINE_NOT_FIT_UNCHANGED"
        return out, tr
    ceiling = lot_ceiling if lot_ceiling is not None else ps["ceiling"]
    un = {s: [(q_, u_) for q_, u_ in ((open_lots or {}).get(s) or []) if q_ > 0] for s in SIDES}
    uq = {s: sum((q_ for q_, _ in un[s]), ZERO) for s in SIDES}
    ucost = {s: sum((q_ * u_ for q_, u_ in un[s]), ZERO) for s in SIDES}
    unit = {s: (ucost[s] / uq[s] if uq[s] > 0 else None) for s in SIDES}
    locked = sum(((ONE - p_["cost_per_pair"]) * p_["qty"] for p_ in (pairs or [])), ZERO)
    tf = min(ONE, max(ZERO, (cfg["last_add_s"] - t) / ps["time_ref_s"]))
    mg = ps["max_gap_ticks"]
    back = {}
    for s in SIDES:
        o = DOWN if s == UP else UP
        g = ZERO
        if uq[s] >= cfg["min_qty"]:
            g = max(ZERO, b[o] - _cent(ceiling - fee - unit[s])) / TICK
        back[s] = g
    budget = None
    if ps["base_usd"] is not None or ps["locked_frac"] is not None:
        budget = (ps["base_usd"] or ZERO) + (ps["locked_frac"] or ZERO) * max(ZERO, locked)
    f4 = lambda x: str(x.quantize(D("0.0001")))        # noqa: E731
    tr.update(ceiling=str(ceiling), time_factor=f4(tf), locked_matched_usd=f4(locked),
              unmatched={s: {"qty": str(uq[s]), "cost": f4(ucost[s]), "backlog_gap_ticks": str(back[s])}
                         for s in SIDES},
              budget_usd=None if budget is None else f4(budget),
              payoff_now={s: f4(v) for s, v in payoffs(qty, cost).items()})
    rest = {(sd, p_) for sd, q_, p_ in (own or []) if p_ is not None and q_ > 0}
    cands = [dict(w) for w in out]
    for w in want:
        #: the controller's own complement that the ladder replaced by rungs on its side
        if w.get("kind") not in LOT_COMPLEMENT_KINDS or any(
                x["side"] == w["side"] and x.get("kind") in LOT_COMPLEMENT_KINDS for x in out):
            continue
        o = DOWN if w["side"] == UP else UP
        if uq[o] < cfg["min_qty"]:
            continue
        c = dict(w)
        if lot_ceiling is not None:
            c = lot_complement(want=[c], qty=qty, own=own, book=book, cfg=cfg, fee=fee, open_lots=open_lots,
                               fits=lambda _o: True, ceiling=lot_ceiling)[0][0]
        c = dict(c, qty=min(c["qty"], _q(uq[o])), post_only=True, payoff_slot="CONTROLLER_COMPLEMENT")
        #: not restored when an order of the ladder's result, at the same or a higher price, already pairs at
        #: least that much held unmatched inventory: the smaller complement would only take that order's
        #: place (one order per price), i.e. withdraw a resting order for one that pairs no more
        if any(x["side"] == c["side"] and x["price"] >= c["price"] and min(x["qty"], _q(uq[o])) >= c["qty"]
               for x in out):
            continue
        #: restored only as a pair at or under 1 all-in (never a complement that locks a loss)
        if c["qty"] >= cfg["min_qty"] and TICK <= c["price"] <= b[c["side"]] \
                and c["price"] + fee + unit[o] <= ONE:
            cands.append(c)

    def value(c, rem):
        s = c["side"]
        o = DOWN if s == UP else UP
        q, p = c["qty"], c["price"]
        qc = min(q, _q(rem[o]))
        qn = q - qc
        lock = qc * (ONE - p - fee - unit[o]) if qc > 0 else ZERO
        ev = {"side": s, "price": str(p), "qty": str(q), "pairs_qty": str(qc), "new_qty": str(qn),
              "locked_usd": f4(lock)}
        new = ZERO
        if qn > 0:
            proj = min(D("0.99"), b[o] + max(ZERO, b[s] - p))
            cap = _cent(ceiling - fee - (p + fee))
            cpx = min(cap, proj)
            gap = max(ZERO, proj - cap) / TICK
            pi = ZERO if cpx < TICK else (ps["complement_fill"] * max(ZERO, ONE - gap / mg) * tf
                                          * max(ZERO, ONE - back[s] / mg))
            with_c = qn * (ONE - (p + fee) - (cpx + fee)) if cpx >= TICK else ZERO
            none_e = -qn * (fee + ps["adverse_ticks"] * TICK)
            worst = -qn * (p + fee)
            new = pi * with_c + (ONE - pi) * none_e
            ev.update(complement_px=str(cpx), gap_ticks=str(gap), complement_prob=f4(pi),
                      value_complement_assumed_usd=f4(with_c), value_no_complement_expected_usd=f4(none_e),
                      value_no_complement_worst_usd=f4(worst), new_exposure_value_usd=f4(new))
        ev["value_usd"] = f4(lock + new)
        return qc, qn, lock, new, ev

    sel, evs, dropped = [], [], []
    rem = dict(uq)
    risk = dict(ucost)                  # at-risk all-in cost of unmatched inventory per side, held + selected
    left = list(cands)
    while left and len(sel) < int(slots):
        scored = []
        for c in left:
            qc, qn, lock, new, ev = value(c, rem)
            why = None
            if qn > 0:
                slack = qn * TICK / 2 if (c["side"], c["price"]) in rest else ZERO      # no flicker at the line
                if new < ps["min_ev_usd"] - slack:
                    why = "NEW_EXPOSURE_VALUE"
                elif budget is not None and risk[c["side"]] + qn * (c["price"] + fee) > budget:
                    why = "PROFIT_BUDGET"
            if why is not None:
                #: cut to the part that pairs with held unmatched inventory, or drop
                if qc >= cfg["min_qty"]:
                    c = dict(c, qty=qc, payoff_cut=why)
                    qc, qn, lock, new, ev = value(c, rem)
                else:
                    dropped.append(dict(ev, why=why))
                    continue
            pure = qn == 0 and lock >= 0
            scored.append((1 if pure else 0, c["price"] if pure else ZERO, lock + new, c, qc, qn, ev))
        if not scored:
            break
        scored.sort(key=lambda x: x[:3], reverse=True)
        _, _, _, c, qc, qn, ev = scored[0]
        left = [x for x in left if not (x["side"] == c["side"] and x["price"] == c["price"])]
        if not fits(sel + [c]):
            dropped.append(dict(ev, why="DOES_NOT_FIT"))
            continue
        s = c["side"]
        rem[DOWN if s == UP else UP] -= qc
        risk[s] += qn * (c["price"] + fee)
        if c.get("kind") == "LADDER_RUNG":
            c = dict(c, **{"class": "COMPLEMENT" if qn == 0 else "NEW_EXPOSURE"})
        sel.append(c)
        evs.append(ev)
    key = lambda ws: sorted((w["side"], w["price"], w["qty"]) for w in ws)      # noqa: E731
    af = all_fill(qty, cost, list(pending) + [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in sel])
    tr.update(selected=evs, dropped=dropped, payoff_all_fill={s: f4(v) for s, v in af.items()})
    if key(sel) == key(out):
        tr["why"] = "UNCHANGED"
        return out, tr
    if sel and not fits(sel):          # cannot happen (checked as built); never return an unchecked set
        tr["why"] = "RESULT_NOT_FIT_UNCHANGED"
        return out, tr
    tr["why"] = "OK"
    return sel, tr


def set_reserve_ok(*, qty, cost, pending, fills, cfg):
    """TWO-SIDED (post-pair accumulation) form of `reserve_breach`: the any-subset reserved floor of ALL
    outstanding orders (`pending` must include the proposed set) must stay >= min(threshold, current filled
    floor). Identical to `not reserve_breach` while the filled floor is at or above the threshold; once a
    residual fill has put the filled floor below the high-water threshold, orders that cannot lower it in any
    fill subset (a profitable light-side COMPLETE of at most the gap) stay admissible, and any order that
    would lower it further (heavy-side EXTEND, a two-sided add) is still refused. The threshold, the high water
    and the reserved-floor arithmetic are unchanged; no rebate or reward is used."""
    hw = high_water(fills)
    if hw is None or hw <= 0 or not all(qty[s] > 0 for s in SIDES):
        req = loss_open_required(qty, cost, fills)
        return req is None or min(reserved(qty, cost, pending).values()) >= req
    thr = threshold(cfg, hw)
    if thr is None:
        return True
    return min(reserved(qty, cost, pending).values()) >= min(thr, floor(qty, cost))


def snapshot(*, qty, cost, pending, fills, t_in_window_s, cfg, book):
    """Everything the mode logs each step (strings, for JSON)."""
    t = _d(t_in_window_s)
    st, hw = state_of(qty, cost, pending, fills, t if t is not None else D("999"), cfg)
    res = reserved(qty, cost, pending)
    thr = threshold(cfg, hw)
    rf = min(res.values())
    mq = {}
    for s in SIDES:
        b = bid_of(s, book)
        mq[s] = None if b is None else str(max_qty(s, b, cfg["maker_fee_per_share"], res, thr))
    return {"state": st, "qty": {s: str(qty[s]) for s in SIDES}, "cost": {s: str(cost[s]) for s in SIDES},
            "total_cost": str(cost[UP] + cost[DOWN]),
            "payoff": {s: str(v) for s, v in payoffs(qty, cost).items()},
            "floor": str(floor(qty, cost)), "reserved_payoff": {s: str(v) for s, v in res.items()},
            "reserved_floor": str(rf), "high_water": None if hw is None else str(hw),
            "threshold": None if thr is None else str(thr),
            "budget": "0" if thr is None else str(max(ZERO, rf - thr)),
            "n_reserved": len(pending), "max_qty": mq, "mode": cfg["mode"]} if not phased(cfg) else {
            "state": st, "qty": {s: str(qty[s]) for s in SIDES}, "cost": {s: str(cost[s]) for s in SIDES},
            "total_cost": str(cost[UP] + cost[DOWN]),
            "payoff": {s: str(v) for s, v in payoffs(qty, cost).items()},
            "floor": str(floor(qty, cost)), "reserved_payoff": {s: str(v) for s, v in res.items()},
            "reserved_floor": str(rf), "high_water": None if hw is None else str(hw),
            "threshold": None if thr is None else str(thr),
            "budget": "0" if thr is None else str(max(ZERO, rf - thr)),
            "n_reserved": len(pending), "max_qty": mq, "mode": cfg["mode"],
            "phase": phase_of(t if t is not None else D("999"), cfg),
            "discount": str(discount(t if t is not None else D("999"), cfg))}


def propose(*, qty, cost, pending, fills, book, t_in_window_s, cfg, cap_usd=None):
    """(order or None, trace). order = {side, price, qty, post_only: True, kind, state}. At most one order; the
    executor keeps at most one resting order of this mode (one outstanding order)."""
    if cfg == INVALID or not isinstance(cfg, dict):
        return None, {"why": "PARAMS_INVALID"}
    t = _d(t_in_window_s)
    if t is None:
        return None, {"why": "TIME_UNREADABLE"}
    if bid_of(UP, book) is None:
        return None, {"why": "BOOK_UNREADABLE"}
    snap = snapshot(qty=qty, cost=cost, pending=pending, fills=fills, t_in_window_s=t, cfg=cfg, book=book)
    tr = {"snapshot": snap}
    st = snap["state"]
    f = cfg["maker_fee_per_share"]
    total = cost[UP] + cost[DOWN]
    cap_room = None if cap_usd is None else D(str(cap_usd)) - total - sum(q * px + fe for _, q, px, fe in pending)
    res = reserved(qty, cost, pending)
    if pair_mode(cfg):       # PAIR (phased=2): aggregate pair-acquisition admission, no directional gate
        return _propose_pair(qty=qty, cost=cost, pending=pending, fills=fills, book=book, t=t, cfg=cfg, st=st,
                             snap=snap, tr=tr, res=res, cap_room=cap_room)
    if phased(cfg):          # phased: ACQUIRE replaces the one-shot seed legs
        return _propose_phased(qty=qty, cost=cost, pending=pending, book=book, t=t, cfg=cfg, st=st, snap=snap,
                               tr=tr, res=res, cap_room=cap_room)
    if st in (LATE, SEED_FAILED):
        tr["why"] = st
        return None, tr
    res = reserved(qty, cost, pending)
    order = None
    if st in (SEEDING, SEED_PARTIAL) and t < cfg["seed_until_s"]:
        # seed legs: one at a time, maker, offset below the prevailing bid, any opening price split
        need = [s for s in SIDES if qty[s] + sum(q for sd, q, _, _ in pending if sd == s) < cfg["seed_qty"]]
        if not need:
            tr["why"] = "SEED_WAITING"
            return None, tr
        # first leg: the side with the lower bid; second leg priced so the pair is <= seed_max_pair
        need.sort(key=lambda s: bid_of(s, book))
        s = need[0]
        o = DOWN if s == UP else UP
        px = bid_of(s, book) - cfg["seed_offset_ticks"] * TICK
        if qty[o] > 0:
            px = min(px, cfg["seed_max_pair"] - cost[o] / qty[o] - f)
        px = _cent(px)
        q = cfg["seed_qty"] - qty[s] - sum(qq for sd, qq, _, _ in pending if sd == s)
        # seed downside: the reserved floor may not go below -seed_downside_usd
        q = min(q, max_qty(s, px, f, res, -cfg["seed_downside_usd"]))
        order = (s, px, q, "SEED")
    elif st == SEED_PARTIAL:
        # after the seed window: only a discounted completion of a missing / light leg within the budget
        s = UP if qty[UP] < qty[DOWN] else DOWN
        o = DOWN if s == UP else UP
        b = bid_of(s, book)
        if b is None or qty[o] <= 0 or b + cost[o] / qty[o] + f > ONE - cfg["swing"]:
            tr["why"] = "NO_DISCOUNTED_COMPLETION"
            return None, tr
        q = min(qty[o] - qty[s], max_qty(s, b, f, res, -cfg["seed_downside_usd"]))
        order = (s, b, q, "COMPLETE")
    else:
        thr = threshold(cfg, D(snap["high_water"]))
        best = None
        for s in SIDES:
            b = bid_of(s, book)
            if b is None or b < TICK:
                continue
            if not b + f <= cost[s] / qty[s] - cfg["swing"]:
                continue       # only a side cheap relative to its own lots (a swing / reversal)
            q = min(cfg["add_qty"], max_qty(s, b, f, res, thr))
            if best is None or b < best[1]:
                best = (s, b, q, "ACCUM")
        if best is None or best[2] < cfg["min_qty"]:
            tr["why"] = "NO_OPPORTUNITY" if best is None else "NO_BUDGET"
            snap["state"] = WIN_WIN_ESTABLISHED
            return None, tr
        order = best
    s, px, q, kind = order
    if px is None or px < TICK:
        tr["why"] = "PRICE_BELOW_TICK"
        return None, tr
    if cap_room is not None:
        q = min(q, max(ZERO, cap_room) / (px + f))
    q = _q(q)
    if q < cfg["min_qty"]:
        tr["why"] = "CAP_OR_BUDGET"
        return None, tr
    # protected-mode invariant re-check on the exact order
    if st == PROTECTED_ACCUMULATION:
        thr = threshold(cfg, D(snap["high_water"]))
        after = reserved(qty, cost, list(pending) + [(s, q, px, q * f)])
        if thr is None or min(after.values()) < thr:
            tr["why"] = "INVARIANT_REFUSED"
            return None, tr
    tr["why"] = "OK"
    return {"side": s, "price": px, "qty": q, "post_only": True, "kind": kind, "state": st}, tr



def mid_of(side, book):
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    m = (b + a) / 2
    return m if side == UP else ONE - m


def floor_if_filled(res, side, q, px, fee_ps):
    """any-subset worst case with this order FILLED (others still reserved at worst). The floor is concave and
    piecewise linear in the filled fraction, so if it is >= min(res) at q it is >= min(res) at every partial
    fill in between."""
    c = contrib(side, q, px, q * fee_ps)
    return min(res[o] + c[o] for o in SIDES)


def _improve(res, book, t, cfg, qty):
    """aggregate floor-raising buy: the outcome with the lowest any-subset reserved payoff is the light side;
    buying it at px (<= maker bid, <= 1 - d(t) - fee) raises the whole-inventory worst case when it fills,
    for any q up to the gap res[heavy] - res[light]. Independent of individual lot pairing."""
    if res[UP] == res[DOWN]:
        return None
    s = UP if res[UP] < res[DOWN] else DOWN
    o = DOWN if s == UP else UP
    f = cfg["maker_fee_per_share"]
    b = bid_of(s, book)
    if b is None:
        return None
    d = discount(t, cfg)
    px = _cent(min(b, ONE - d - f))
    gap = res[o] - res[s]
    if phase_of(t, cfg) != LATE_COMPLETION:
        # EARLY/MIDDLE: the AGGREGATE matched inventory, once this fills, must keep a margin of d(t) per matched
        # share (floor_after >= d(t) * matched_after), i.e. no near-par completion before the late phase
        while px >= TICK:
            qq = gap
            m = min(qty[s] + qq, qty[o])
            if floor_if_filled(res, s, qq, px, f) >= d * m:
                break
            px -= TICK
    if px < TICK or px + f >= ONE:
        return None
    return (s, px, gap, "COMPLETE")


def _propose_phased(*, qty, cost, pending, book, t, cfg, st, snap, tr, res, cap_room):
    """phased policy over the AGGREGATE inventory payoff vector (see module doc). No profitable pair or
    established Win-Win is required for accumulation: early/middle adds are bounded by the reserved-floor
    threshold (protected) or -seed_downside_usd (not yet protected) and by the executor's caps."""
    f = cfg["maker_fee_per_share"]
    ph = phase_of(t, cfg)
    tr["phase"] = ph
    if ph == LATE or st == LATE:
        tr["why"] = LATE
        return None, tr
    flat = not any(qty[x] > 0 for x in SIDES)
    if flat and ph == LATE_COMPLETION:
        tr["why"] = "FLAT_NO_NEW_EXPOSURE"
        return None, tr
    hw = D(snap["high_water"]) if snap["high_water"] is not None else None
    protected = hw is not None and hw > 0 and all(qty[x] > 0 for x in SIDES)
    thr = threshold(cfg, hw) if protected else -cfg["seed_downside_usd"]
    if thr is None:
        tr["why"] = "NO_THRESHOLD"
        return None, tr
    rf = min(res.values())
    cands = []
    imp = _improve(res, book, t, cfg, qty)
    if imp is not None and not flat:
        cands.append(imp)
    if ph != LATE_COMPLETION and t < cfg["last_add_s"]:
        for s in SIDES:
            b = bid_of(s, book)
            if b is None or b < TICK:
                continue
            q = min(cfg["add_qty"], max_qty(s, b, f, res, thr))
            o_ = DOWN if s == UP else UP
            if qty[s] > 0 and b + f <= cost[s] / qty[s] - cfg["swing"]:
                cands.append((s, b, q, "EXTEND"))          # replenish / average down on a swing
            elif qty[o_] > 0 and b + f + cost[o_] / qty[o_] <= ONE - discount(t, cfg):
                cands.append((s, b, q, "COMPLEMENT"))      # swing complement beyond the imbalance
            elif ph == EARLY:
                cands.append((s, b, q, "ACQUIRE"))         # repeated early acquisition, either side
    ok = []
    for s, px, q, kind in cands:
        if q < cfg["min_qty"]:
            continue
        if px + f > mid_of(s, book):                         # never lowers expected-at-mid payoff
            continue
        ok.append((s, px, q, kind))
    if not ok:
        tr["why"] = "NO_IMPROVING_ACTION_HOLD_RESIDUAL" if ph == LATE_COMPLETION else "NO_OPPORTUNITY"
        if protected:
            snap["state"] = WIN_WIN_ESTABLISHED
        return None, tr
    # a COMPLETE executable at the bid always goes first; a patient (below-bid) COMPLETE waits behind EARLY/MIDDLE
    # acquisition so the controller keeps accumulating instead of parking its one order
    rank = {"COMPLEMENT": 1, "EXTEND": 2, "ACQUIRE": 3}

    def _rk(c):
        if c[3] == "COMPLETE":
            return (0 if c[1] >= (bid_of(c[0], book) or ONE) else 4, c[1])
        return (rank[c[3]], c[1])
    s, px, q, kind = sorted(ok, key=_rk)[0]
    if cap_room is not None:
        q = min(q, max(ZERO, cap_room) / (px + f))
    q = _q(q)
    if q < cfg["min_qty"]:
        tr["why"] = "CAP_OR_BUDGET"
        return None, tr
    if kind == "COMPLETE":
        # whole-inventory worst case must strictly improve when it fills, and never fall below min(rf, thr)
        if not floor_if_filled(res, s, q, px, f) > rf:
            tr["why"] = "NOT_FLOOR_IMPROVING"
            return None, tr
        if protected and floor_if_filled(res, s, q, px, f) < thr:
            tr["why"] = "INVARIANT_REFUSED"
            return None, tr
    else:
        after = reserved(qty, cost, list(pending) + [(s, q, px, q * f)])
        if min(after.values()) < thr:
            tr["why"] = "INVARIANT_REFUSED"
            return None, tr
    tr["why"] = "OK"
    return {"side": s, "price": px, "qty": q, "post_only": True, "kind": kind, "state": st, "phase": ph}, tr


# ----------------------------------------------------------------------------------------- PAIR mode (phased=2)
def c_target(side, book, t, cfg):
    """achievable maker cost per share of `side` before the window ends (pair_q = required simulated maker
    fill probability): its current bid less the training offset for the seconds remaining (at least one tick), plus the maker fee. Not a forecast of
    direction: the same table applies to both sides."""
    b = bid_of(side, book)
    if b is None:
        return None
    rem = max(ZERO, D("300") - t)
    i = min(int((rem - 1) // PAIR_BUCKET_S) if rem >= 1 else 0, 9)
    d = PAIR_DROP[cfg["pair_q"]][i]
    if d is None:
        return None                      # simulated maker fill rate below pair_q even at the current price
    return max(TICK, b - d) + cfg["maker_fee_per_share"]


LOSSCAP_ENV = "L5_BTC5M_LOSSCAP_COMPLETION"
LOSSCAP_PARAMS_ENV = "L5_BTC5M_LOSSCAP_PARAMS"
LOSSCAP_MODES = ("OFF", "BREAKEVEN", "EV")
LOSSCAP_DEFAULTS = {"cap": D("1.00"), "ev_margin": D("0.01"), "max_p_age_s": D("10"), "haircut": D("0.028")}
#: haircut: adverse-selection haircut on the mid-implied probability, read only by the BASE2 payoff completion
#: (src/l5_btc5m_base2.payoff_completion)
LOSSCAP_BOUNDS = {"cap": (D("0.50"), D("1.00")), "ev_margin": (ZERO, D("0.05")), "max_p_age_s": (ZERO, D("60")),
                  "haircut": (ZERO, D("0.10"))}


def losscap_config(env=None):
    """BOUNDED LOSS-CAP COMPLETION (2026-12-13, C4 13:25Z), default OFF. Returns None (OFF / unset), INVALID
    (unparseable: the caller treats it as OFF and logs it) or {"mode", "cap", "ev_margin", "max_p_age_s"}.
    The cap is the all-in pair cost (both legs' prices + fees) it may complete at; it can never exceed 1.00."""
    env = os.environ if env is None else env
    mode = (env.get(LOSSCAP_ENV) or "").strip().upper() or "OFF"
    if mode not in LOSSCAP_MODES:
        return INVALID
    if mode == "OFF":
        return None
    out = dict(LOSSCAP_DEFAULTS, mode=mode)
    raw = (env.get(LOSSCAP_PARAMS_ENV) or "").strip()
    if raw:
        try:
            doc = json.loads(raw)
            if not isinstance(doc, dict):
                return INVALID
            for k, v in doc.items():
                if k not in LOSSCAP_DEFAULTS or isinstance(v, bool):
                    return INVALID
                x = D(str(v))
                lo, hi = LOSSCAP_BOUNDS[k]
                if not x.is_finite() or not lo <= x <= hi:
                    return INVALID
                out[k] = x
        except (ValueError, InvalidOperation, TypeError):
            return INVALID
    return out


def losscap_price(*, side, heavy_avg, fee, bid, base_px, p_up, p_age_s, lc):
    """Maker price for the missing leg under the loss cap, or None, plus a trace. PURE.

    Applies only when the existing completion price `base_px` (min(bid, T - fee - heavy avg)) sits BELOW the
    side's own bid, i.e. the missing side moved away. Candidate: min(bid, cap - fee - heavy_avg) floored to the
    tick -- never above the bid (a resting maker bid; post-only, never crosses), pair cost never above `cap`.
    BREAKEVEN: complete when the expected loss of holding the residual, P(missing side wins) x heavy avg cost,
    exceeds the locked loss of completing max(0, heavy_avg + px + fee - 1).
    EV: complete only if EV(complete) >= EV(hold) - ev_margin, per share 1 - heavy_avg - px - fee versus
    (1 - p_s) - heavy_avg, i.e. px + fee <= p_s + ev_margin. p_up is the step's model probability; unreadable
    or stale -> refused. A quote is not a fill; no reward or rebate enters."""
    tr = {"mode": lc["mode"], "cap": str(lc["cap"]), "side": side, "base_px": str(base_px)}
    if base_px >= bid:
        tr["why"] = "NOT_MOVED_AWAY"
        return None, tr
    p = _d(p_up)
    age = _d(p_age_s)
    if p is None or not ZERO <= p <= ONE:
        tr["why"] = "P_UNREADABLE"
        return None, tr
    if age is None or age > lc["max_p_age_s"]:
        tr["why"] = "P_STALE"
        return None, tr
    ps = p if side == UP else ONE - p
    px = min(bid, _cent(lc["cap"] - fee - heavy_avg))
    tr.update(p_side=str(ps), px=str(px))
    if px <= base_px or px < TICK or px + fee >= ONE:
        tr["why"] = "CAP_NOT_ABOVE_BASE"
        return None, tr
    locked = max(ZERO, heavy_avg + px + fee - ONE)
    el_hold = ps * heavy_avg
    ev_c, ev_h = ONE - heavy_avg - px - fee, (ONE - ps) - heavy_avg
    tr.update(locked_loss=str(locked), exp_loss_hold=str(el_hold), ev_complete=str(ev_c), ev_hold=str(ev_h))
    if lc["mode"] == "BREAKEVEN":
        ok = el_hold > locked
    else:
        ok = ev_c >= ev_h - lc["ev_margin"]
    if not ok:
        tr["why"] = "HOLD_PREFERRED"
        return None, tr
    tr["why"] = "LOSSCAP_COMPLETE"
    return px, tr


def pair_margin(t, cfg):
    """required aggregate margin per paired share: pair_margin_early at t=0, linear to pair_margin_late at
    late_from_s."""
    a, b = cfg["pair_margin_early"], cfg["pair_margin_late"]
    e = cfg["late_from_s"]
    if e <= 0 or t >= e:
        return b
    return a + (b - a) * t / e


def projected(qty, cost, pending, book, t, cfg):
    """aggregate projection: every outstanding order filled, then the unmatched shares completed at
    c_target. Returns (projected_cost, paired_shares, unmatched) or None when no complement is priceable."""
    q = dict(qty)
    c = cost[UP] + cost[DOWN]
    for sd, ql, px, fe in pending:
        q[sd] += ql
        c += ql * px + fe
    h = UP if q[UP] >= q[DOWN] else DOWN
    l_ = DOWN if h == UP else UP
    un = q[h] - q[l_]
    if un <= 0:
        return c, q[h], ZERO
    ct = c_target(l_, book, t, cfg)
    if ct is None:
        return None
    return c + un * ct, q[h], un


def pair_admits(qty, cost, pending, book, t, cfg):
    """True iff the aggregate inventory (all orders filled) has a plausible profitable completion path:
    projected_cost <= paired_shares * (1 - margin(t))."""
    pr = projected(qty, cost, pending, book, t, cfg)
    if pr is None:
        return False
    pc, n, _ = pr
    return n > 0 and pc <= n * (ONE - pair_margin(t, cfg))


def _propose_pair(*, qty, cost, pending, fills, book, t, cfg, st, snap, tr, res, cap_room):
    """PAIR policy (phased=2). EARLY/MIDDLE: first a floor-improving COMPLETE of the lowest-payoff outcome sized
    to the payoff gap (no c_target, no pair_admits); then accumulation lots of either side at the maker bid,
    light side first, iff the aggregate after the lot passes pair_admits or lowers the projected cost per
    paired share, the imbalance stays <= max_imbalance_shares (when the lot adds to it) and the any-subset
    reserved floor stays >= the budget threshold. No bid+fee<=mid gate, no
    directional or adverse-selection filter. LATE_COMPLETION: only the same profitable floor-improving
    COMPLETE (pair limit 1 - pair_margin_late - fee - heavy-side average lot cost; never a loss-making pair;
    residual held otherwise). LATE: nothing. A below-bid (resting) COMPLETE ranks after admissible lots."""
    ph = phase_of(t, cfg)
    tr["phase"] = ph
    if ph == LATE:
        tr["why"] = LATE
        return None, tr
    late = ph == LATE_COMPLETION       # profitable COMPLETE of the light side only; never a loss-making pair
    f = cfg["maker_fee_per_share"]
    hw = D(snap["high_water"]) if snap["high_water"] is not None else None
    protected = hw is not None and hw > 0 and all(qty[x] > 0 for x in SIDES)
    thr = threshold(cfg, hw) if protected else -cfg["seed_downside_usd"]
    if not late and (thr is None or t >= cfg["last_add_s"]):
        tr["why"] = "NO_THRESHOLD" if thr is None else LATE
        return None, tr
    tot = {s: qty[s] + sum(ql for sd, ql, _, _ in pending if sd == s) for s in SIDES}
    tr["margin"] = str(pair_margin(t, cfg))
    tr["c_target"] = {s: (None if c_target(s, book, t, cfg) is None else str(c_target(s, book, t, cfg)))
                      for s in SIDES}
    cands, refused = [], {}
    rf = min(res.values())
    # (1) COMPLETE: a floor-improving buy of the outcome with the lowest any-subset reserved payoff, at
    # min(maker bid, 1 - margin(t) - fee - heavy-side average lot cost), sized to the payoff gap (the actual unmatched inventory, pending and fees included), capped by the
    # executor cap room. Admissible at any time before LATE_COMPLETION; needs no c_target and no pair_admits:
    # it is judged only by its marginal effect (the whole-inventory worst case strictly rises once it fills).
    if any(qty[x] > 0 for x in SIDES) and res[UP] != res[DOWN]:
        s = UP if res[UP] < res[DOWN] else DOWN
        o = DOWN if s == UP else UP
        b = bid_of(s, book)
        # profitable: the completed pair (this price + fee + the heavy side's average all-in lot cost) keeps
        # margin(t); priced at min(maker bid, that limit), so a non-profitable completion rests below the bid
        if b is not None and qty[o] > 0:
            b = _cent(min(b, ONE - pair_margin(t, cfg) - f - cost[o] / qty[o]))
        if b is not None and b >= TICK and b + f < ONE:
            q = res[o] - res[s]
            if cap_room is not None:
                q = min(q, max(ZERO, cap_room) / (b + f))
            q = _q(q)
            if q < cfg["min_qty"]:
                refused["COMPLETE"] = "CAP_OR_BUDGET"
            elif not floor_if_filled(res, s, q, b, f) > rf:
                refused["COMPLETE"] = "NOT_FLOOR_IMPROVING"
            else:
                # executable at the maker bid: first; resting below the bid: after the lots, so the one
                # outstanding order is not parked while accumulation is still admissible
                cands.append((0 if b >= bid_of(s, book) else 3, b, s, q, "COMPLETE"))
    # (2) accumulation lots (add_qty within the budget): admitted when the aggregate after the lot has a
    # profitable completion path (pair_admits) OR the lot lowers the projected all-in cost per paired share
    # (marginal improvement; sunk near-par pairs do not block it). Imbalance cap and the any-subset reserved
    # floor >= threshold (locked profit may be reinvested down to the threshold, never below) still bind.
    pr0 = projected(qty, cost, pending, book, t, cfg)
    for s in (() if late else SIDES):
        o = DOWN if s == UP else UP
        b = bid_of(s, book)
        if b is None or b < TICK or b + f >= ONE:
            continue
        q = min(cfg["add_qty"], max_qty(s, b, f, res, thr))
        if cap_room is not None:
            q = min(q, max(ZERO, cap_room) / (b + f))
        q = _q(q)
        if q < cfg["min_qty"]:
            refused[s] = "BUDGET"
            continue
        imb_before = abs(tot[s] - tot[o])
        imb_after = abs(tot[s] + q - tot[o])
        light = tot[s] < tot[o]
        if imb_after > imb_before and imb_after > cfg["max_imbalance_shares"]:
            refused[s] = "IMBALANCE_CAP"
            continue
        lot = (s, q, b, q * f)
        after_pend = list(pending) + [lot]
        pr1 = projected(qty, cost, after_pend, book, t, cfg)
        ok_ = pair_admits(qty, cost, after_pend, book, t, cfg) or (
            pr1 is not None and pr0 is not None and pr0[1] > 0 and pr1[1] > 0
            and pr1[0] / pr1[1] < pr0[0] / pr0[1])
        if not ok_:
            refused[s] = "NO_PROFITABLE_COMPLETION_PATH"
            continue
        after = reserved(qty, cost, after_pend)
        if min(after.values()) < thr:
            refused[s] = "INVARIANT_REFUSED"
            continue
        kind = ("COMPLEMENT" if light else "EXTEND" if tot[s] > 0 else "ACQUIRE")
        if wholepos_sizing_on() and tot[s] > tot[o] and opening_established(qty, cfg):
            #: WHOLE-POSITION SIZING (b) on the single-order path: an overweight add needs the worst case to
            #: rise, or a provable INDICATIVE maker completion; no whole-set check here -> RISK_UNPROVEN refuses
            ok_w, why_w = wholepos_add_ok(qty=qty, cost=cost, pending=pending, side=s, px=b, q=q, fee=f, book=book,
                                          fits=None, ceiling=wholepos_ceiling(), stale_s=wholepos_stale_s())
            if not ok_w:
                refused[s] = "WHOLEPOS_" + why_w
                continue
        cands.append((1 if light else 2, b, s, q, kind))
    tr["refused"] = refused
    if not cands:
        tr["why"] = "NO_IMPROVING_ACTION_HOLD_RESIDUAL" if late else "NO_ADMISSIBLE_LOT"
        if protected:
            snap["state"] = WIN_WIN_ESTABLISHED
        return None, tr
    _, px, s, q, kind = sorted(cands)[0]
    tr["why"] = "OK"
    _pj = projected(qty, cost, list(pending) + [(s, q, px, q * f)], book, t, cfg)
    tr["projected"] = None if _pj is None else [str(x) for x in _pj]
    return {"side": s, "price": px, "qty": q, "post_only": True, "kind": kind, "state": st, "phase": ph}, tr


# ------------------------------------------------------- TWO-SIDED OPEN (phased=2, two_sided_open=1)
# Default off. With {"phased": 2, "two_sided_open": true} the PAIR mode proposes a SET of resting maker bids,
# at most one per side, instead of one order: both rest at once, priced so that the two prices plus fees are
# <= 1 - margin(t) (the pair target), so either fill alone is a bounded residual and both fills lock a
# profitable pair. The light side is additionally capped at 1 - margin(t) - fee - the heavy side's average
# all-in lot cost (profitable completion only). Before a set is proposed (and again in the executor before any
# order of it is placed or kept), the settlement payoff of EVERY subset of the outstanding orders filling --
# each order at every fill level on the clip grid, which includes all 2^n full/none vertices -- is evaluated
# on top of the filled inventory and must stay within the window limits below. No rebate or reward is used.
TWO_SIDED_LIMITS = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"), "side_usd": D("1.20"),
                    "exposure_usd": D("2.00")}
RISK_GRID_LEVELS = 11            # fill levels per order (0 .. q); vertices (0, q) always included


def two_sided(cfg):
    return isinstance(cfg, dict) and pair_mode(cfg) and cfg.get("two_sided_open", ZERO) == ONE


def bound_limits(limits=None):
    """the module limits, only ever TIGHTENED by the executor's configured values (each when > 0)."""
    out = dict(TWO_SIDED_LIMITS)
    for k in out:
        #: STAGE LIMITS (default unset: TWO_SIDED_LIMITS byte-identical): the value the configured stage
        #: states in the behaviour-probe campaign document replaces the module constant
        out[k] = _STAGE().ceiling(k, out[k])
    for k in ("unmatched_usd", "window_loss_usd"):
        ov = size_limit_override(k)
        if ov is not None:
            out[k] = ov
    for k, v in (limits or {}).items():
        x = _d(v)
        if k in out and x is not None and x > ZERO and x < out[k]:
            out[k] = x
    return out


def _levels(q, gran):
    q = _d(q) or ZERO
    if q <= ZERO:
        return [ZERO]
    step = max(gran, q / (RISK_GRID_LEVELS - 1))
    lv, x = [], ZERO
    while x < q:
        lv.append(x)
        x += step
    lv.append(q)
    return lv


def subset_risk(qty, cost, orders, limits, gran=D("0.01")):
    """Every subset (and partial fill on the clip grid) of `orders` [(side, q_left, px, fee)] filling on top
    of the filled inventory. Metrics per state: window loss max_o(C - Q_o), unmatched cost (heavy - light
    shares at the heavy side's average all-in cost), per-side all-in cost, total all-in cost. Loss is linear
    in the fill fractions, so its maximum over the fill box is at one of the 2^n vertices (enumerated); the
    other metrics are evaluated on the full grid. The window loss must also stay within the unmatched limit
    (the fix2 any-subset floor discipline). Returns {ok, worst, breach, n_orders, n_vertices, n_states}."""
    import itertools
    lim = bound_limits(limits)
    loss_cap = min(lim["window_loss_usd"], lim["unmatched_usd"])
    orders = [(s, _d(q) or ZERO, _d(px) or ZERO, _d(fe) or ZERO) for s, q, px, fe in orders]
    grids = [_levels(q, gran) for _, q, _, _ in orders]
    worst = {"loss": None, "unmatched": None, "side": None, "exposure": None}
    arg = {}
    n = 0
    for combo in itertools.product(*grids):
        n += 1
        Q, Cs = dict(qty), dict(cost)
        for (s, q, px, fe), x in zip(orders, combo):
            if x > 0:
                Q[s] += x
                Cs[s] += x * px + (fe * x / q if q > 0 else ZERO)
        C = Cs[UP] + Cs[DOWN]
        h = UP if Q[UP] >= Q[DOWN] else DOWN
        l_ = DOWN if h == UP else UP
        m = {"loss": max(C - Q[UP], C - Q[DOWN]),
             "unmatched": (Q[h] - Q[l_]) * Cs[h] / Q[h] if Q[h] > 0 else ZERO,
             "side": max(Cs[UP], Cs[DOWN]), "exposure": C}
        for k, v in m.items():
            if worst[k] is None or v > worst[k]:
                worst[k] = v
                arg[k] = [str(x) for x in combo]
    breach = []
    if worst["loss"] > loss_cap:
        breach.append("WINDOW_LOSS")
    if worst["unmatched"] > lim["unmatched_usd"]:
        breach.append("UNMATCHED")
    if worst["side"] > lim["side_usd"]:
        breach.append("PER_SIDE")
    if worst["exposure"] > lim["exposure_usd"]:
        breach.append("EXPOSURE")
    return {"ok": not breach, "breach": breach, "worst": {k: str(v) for k, v in worst.items()},
            "worst_fill": arg, "limits": {k: str(v) for k, v in lim.items()}, "n_orders": len(orders),
            "n_vertices": 2 ** len(orders), "n_states": n}


def _be_on():
    from src import l5_btc5m_be_completion as _B
    return _B.on()


def _be_late(*, qty, cost, pending, book, f, cap_usd, limits, cfg):
    """([order] or [], trace), or (None, None) when the inventory is not one-sided, i.e. balanced or the
    initial pair already established (the caller then falls through to the unchanged late path)."""
    m0 = min(qty[UP], qty[DOWN])
    if qty[UP] == qty[DOWN] or opening_established(qty, cfg):
        return None, None
    h = UP if qty[UP] > qty[DOWN] else DOWN
    s = DOWN if h == UP else UP
    tot_s = qty[s] + sum(q for sd, q, _, _ in pending if sd == s)
    gap = _q(qty[h] - tot_s)
    px, btr = BE.price(side=s, book=book, heavy_avg=cost[h] / qty[h], fee=f, m=BE.margin())
    tr = {"two_sided": "LATE_BE_COMPLETION", "be_completion": btr}
    if px is None or gap <= ZERO:
        return None, None
    o = {"side": s, "price": px, "qty": gap, "post_only": True, "kind": "COMPLEMENT", "state": BE.STATE}
    if cap_usd is not None:
        committed = cost[UP] + cost[DOWN] + sum(q * p + fe for _, q, p, fe in pending)
        if committed + gap * (px + f) > D(str(cap_usd)):
            tr["why"] = "CAP_ROOM"
            return [], tr
    rk = subset_risk(qty, cost, list(pending) + [(s, gap, px, gap * f)], limits)
    tr["subset_risk"] = rk
    if not rk["ok"]:
        tr["why"] = "SUBSET_RISK_REFUSED"
        return [], tr
    tr["why"] = "OK"
    return [o], tr


# C2-RESTORATION GATES (2026-12-13, C2_VS_LATER audit). Every default preserves today's behaviour exactly.
ATOMIC_SET_ENV = "L5_BTC5M_WINWIN_ATOMIC_SET"                 # OFF: no rollback of placed set legs (C2)
COMPLETION_REPRICE_ENV = "L5_BTC5M_WINWIN_COMPLETION_REPRICE"  # OFF (C2) | DYNAMIC; unset = C4 reprice
POSTPAIR_SIZING_ENV = "L5_BTC5M_WINWIN_POSTPAIR_SIZING"        # LADDER: 1/0.5/0.25 after the pair (C2)
COMPLETION_CAP_ENV = "L5_BTC5M_WINWIN_COMPLETION_CAP"          # DYNAMIC only: pair-cost cap, 0.50..0.98
COMPLETION_RISK_ENV = "L5_BTC5M_WINWIN_COMPLETION_RISK"        # DYNAMIC only: weight of the unpaired loss
COMPLETION_CAP_MAX = D("0.98")      # near-$1 completion stays locked: anything above is clamped down


def _envu(k):
    return (os.environ.get(k) or "").strip().upper()


def atomic_set_on():
    return _envu(ATOMIC_SET_ENV) != "OFF"


def completion_reprice_mode():
    v = _envu(COMPLETION_REPRICE_ENV)
    return v if v in ("OFF", "DYNAMIC") else "C4"


def postpair_ladder():
    return _envu(POSTPAIR_SIZING_ENV) == "LADDER"


def completion_cap(default):
    v = _d(os.environ.get(COMPLETION_CAP_ENV))
    if v is None or v <= D("0.50"):
        return default
    return min(v, COMPLETION_CAP_MAX)


# EXECUTION CORRECTIONS v2 (2026-12-14, default OFF; unset = byte-for-byte a778abd9 behaviour).
#  STALE_LEG_TICKS=N (1..20): a kept own resting price is withdrawn (re-priced on this step's book by the
#    unchanged rules) once the admissible target has moved N or more ticks above it.
#  OPEN_SYNC=ON: while flat (no inventory, no fill) the two opening legs are never priced on different books:
#    if only one leg would be kept and the other is (re)priced, both are re-priced on this snapshot.
#  COMPLETION_CONTINUOUS=ON: with COMPLETION_REPRICE=OFF the light-side completion is still re-evaluated
#    every step (the C4 rule: min(own bid, T - fee - heavy avg)) and additionally capped at a pair cost of
#    COMPLETION_CONT_CAP (0.96). Never crosses, never above the pair target, sizes unchanged.
STALE_LEG_TICKS_ENV = "L5_BTC5M_WW_STALE_LEG_TICKS"
OPEN_SYNC_ENV = "L5_BTC5M_WW_OPEN_SYNC"
COMPLETION_CONT_ENV = "L5_BTC5M_WW_COMPLETION_CONTINUOUS"
COMPLETION_CONT_CAP = D("0.96")


def stale_leg_ticks():
    v = (os.environ.get(STALE_LEG_TICKS_ENV) or "").strip()
    try:
        n = int(v)
    except ValueError:
        return None
    return n if 1 <= n <= 20 else None


def open_sync_on():
    return _envu(OPEN_SYNC_ENV) == "ON"


# OPENING TOUCH CAP (2026-12-18, default unset: byte-identical). L5_BTC5M_WW_OPEN_TOUCH_TICKS = N (integer
# 1..5). Applies ONLY to the flat opening (no filled inventory, no fills, nothing pending): each opening leg is
# priced at most N ticks below its own bid (the pair-target shade is capped at N), instead of shading both bids
# down to the early pair target (0.90), which at the observed bid sums of 0.98..0.99 put every opening leg
# 4..5 ticks below its touch (a leg that fills only when the other side has moved away). The capped pair
# (prices + fees) must stay <= L5_BTC5M_WW_OPEN_TOUCH_PAIR_MAX (0.90..0.96, default 0.96 = the spring
# completion discipline); otherwise this step opens nothing (OPEN_TOUCH_PAIR_ABOVE_MAX) and is re-evaluated
# next step. A resting opening leg that has drifted more than N ticks below its bid is repriced. Once any leg
# fills the cap is inactive, so completion / recovery / pivot paths are untouched. Subset risk, caps and
# every limit still apply unchanged. Invalid values = unset.
OPEN_TOUCH_TICKS_ENV = "L5_BTC5M_WW_OPEN_TOUCH_TICKS"
OPEN_TOUCH_PAIR_MAX_ENV = "L5_BTC5M_WW_OPEN_TOUCH_PAIR_MAX"
OPEN_TOUCH_PAIR_MAX = D("0.96")


def open_touch_ticks():
    v = (os.environ.get(OPEN_TOUCH_TICKS_ENV) or "").strip()
    try:
        n = int(v)
    except ValueError:
        return None
    return n if 1 <= n <= 5 else None


def open_touch_pair_max():
    v = _d(os.environ.get(OPEN_TOUCH_PAIR_MAX_ENV))
    if v is None or v != _cent(v) or not D("0.90") <= v <= OPEN_TOUCH_PAIR_MAX:
        return OPEN_TOUCH_PAIR_MAX
    return v


def completion_continuous_on():
    return _envu(COMPLETION_CONT_ENV) == "ON"


# COMPLETION PAYOFF (2026-12-16, default OFF; unset or anything but exactly "ON" = byte-for-byte unchanged).
# The light-side completion cap above is a PAIR-COST rule on the heavy side's AVERAGE lot cost
# (px <= T - fee - heavy_avg). It ignores what the light side already holds, so after the initial pair a small
# heavy-side add is asked to carry the whole heavy average (0.5@0.41 + 0.12@0.13 -> avg 0.356 -> DOWN capped at
# 0.57 while DOWN trades 0.88), and before the pair a one-legged opening can never be completed above
# T - heavy_avg however bad the hold is. With the switch ON the cap is ALSO evaluated on the actual settlement
# payoff of the whole filled inventory if the completion fills (g shares at px, fee included):
#     worst_after(px) = qty[light] + g - (cost[UP] + cost[DOWN]) - g * (px + fee)      (payoff under EITHER
#     outcome when g is the whole gap; the lower of the two otherwise)
#   ACCUMULATION (profitable complement): worst_after >= max(matched_after * (1 - T),
#     worst_now + max(MIN_IMPROVE, g * (1 - T)), MIN_IMPROVE): the whole matched inventory still costs <= the
#     SAME pair target T(t) per paired share, and the minimum settlement payoff rises by at least the pair
#     margin on the completed shares (so the completion itself is never bought above T - fee: near-$1
#     completion stays locked). PROFIT PROTECTION: worst_after is also >= the highest floor the filled
#     inventory has already locked (WW.high_water), so an add and its complement together never surrender
#     accumulated locked profit; when the market is beyond that price the bid rests at it. Never locks a loss.
#   RECOVERY (loss-reducing, only while the initial pair is NOT established, worst_now < 0, and a completion at
#     the side's bid would itself lock a loss, i.e. the market has moved out of the range in which the unchanged
#     rule can still complete at a profit or at break-even; until then the opening leg keeps its patience):
#     worst_after >= max(-budget, worst_now + MIN_IMPROVE); budget = the EXISTING adaptive-completion loss budget
#     (L5_BTC5M_AC_LOSS_BUDGET_USD, only with L5_BTC5M_ADAPTIVE_COMPLETION exactly ON; else 0 = no loss is ever
#     locked). Nothing is ever bid above that cap: when the market gaps beyond it the bid RESTS at the cap.
# The price is min(side bid, cap): post-only maker, never above the bid, never crosses. It only ever RAISES the
# price the unchanged rules produce (a lower payoff cap is ignored), sizes are unchanged, and every existing
# check (cap room, any-subset limits, reserve, retention, pre-send, reservation) still runs on the result.
# CHURN: an own resting completion is kept while it is within PAYOFF_HYST_TICKS of the target (or above the bid
# but inside the cap); it is re-priced up only when the target has moved >= PAYOFF_MOVE_TICKS AND it has rested
# the existing adaptive-completion dwell (L5_BTC5M_AC_MIN_DWELL_S, default 20 s; unknown age = keep). A resting
# price above the cap is always withdrawn. The executor's cancel-first replace is unchanged.
# Values: exactly "ON" = both classes; exactly "ACCUMULATION" = the profitable class only (no loss is ever
# locked); anything else = off.
COMPLETION_PAYOFF_ENV = "L5_BTC5M_WW_COMPLETION_PAYOFF"
PAYOFF_MIN_IMPROVE = D("0.002")
PAYOFF_HYST_TICKS = 1
PAYOFF_MOVE_TICKS = 2
PAYOFF_BUDGET_MAX = D("0.50")


def completion_payoff_mode():
    """"ON" (accumulation + budget-bounded recovery), "ACCUMULATION" (never locks a loss) or None (off)."""
    v = (os.environ.get(COMPLETION_PAYOFF_ENV) or "").strip()
    return v if v in ("ON", "ACCUMULATION") else None


def completion_payoff_on():
    return completion_payoff_mode() is not None


def _payoff_num(env, dflt):
    raw = (os.environ.get(env) or "").strip()
    v = _d(raw) if raw else D(dflt)
    return v if v is not None and v >= 0 else None


def completion_payoff_budget():
    """the EXISTING adaptive-completion loss budget, read exactly as the executor reads it; 0 unless
    L5_BTC5M_ADAPTIVE_COMPLETION is exactly ON and the budget reads as a number in [0, 0.50]."""
    if completion_payoff_mode() != "ON" or (os.environ.get("L5_BTC5M_ADAPTIVE_COMPLETION") or "").strip() != "ON":
        return ZERO
    b = _payoff_num("L5_BTC5M_AC_LOSS_BUDGET_USD", "0.05")
    return ZERO if b is None or b > PAYOFF_BUDGET_MAX else b


def completion_payoff_dwell():
    v = _payoff_num("L5_BTC5M_AC_MIN_DWELL_S", "20")
    return D("20") if v is None else v


def payoff_completion_cap(*, side, qty, cost, g, fee, T, budget, bid=None, rest_px=None, locked=None):
    """(cap price or None, trace) of a light-side completion of `g` shares judged on the settlement payoff of
    the whole FILLED inventory. `budget` 0 = accumulation only. Pure."""
    o = DOWN if side == UP else UP
    tot = cost[UP] + cost[DOWN]
    pay = payoffs(qty, cost)
    worst0 = min(pay.values())
    tr = {"side": side, "qty": str(g), "payoff_now": {k: str(v) for k, v in pay.items()},
          "worst_now": str(worst0), "budget_usd": str(budget)}
    if g <= 0 or qty[o] - qty[side] < g:
        tr["why"] = "GAP_NOT_FILLED_INVENTORY"
        return None, tr
    m = qty[side] + g
    need = worst0 + PAYOFF_MIN_IMPROVE

    def cap_for(level):
        return _cent((m - tot - level) / g - fee)
    level = max(m * (ONE - T), worst0 + max(PAYOFF_MIN_IMPROVE, g * (ONE - T)), PAYOFF_MIN_IMPROVE)
    if locked is not None and locked > 0:
        # PROFIT PROTECTION: the completion restores at least the highest floor the filled inventory has
        # already locked (an add + its complement never surrender accumulated locked profit)
        tr["locked_high_water"] = str(locked)
        level = max(level, locked)
    acc = cap_for(level)
    tr["cap_accumulation"] = str(acc)
    cap = acc
    if budget > 0 and worst0 < 0:
        rec = cap_for(max(-budget, need))
        tr["cap_recovery"] = str(rec)
        # engaged only once a completion AT THE TOUCH would itself lock a loss (the market has left the range
        # in which the unchanged rule can still complete without one), or while a recovery bid already rests
        at_touch = None if bid is None else m - tot - g * (bid + fee)
        tr["recovery_engaged"] = bool((at_touch is not None and at_touch < 0)
                                      or (rest_px is not None and acc < rest_px <= rec))
        if tr["recovery_engaged"]:
            cap = max(cap, rec)
    cap = min(cap, _cent(ONE - fee) - TICK)
    if cap < TICK:
        tr["why"] = "CAP_BELOW_TICK"
        return None, tr
    tr["cap"] = str(cap)
    tr["_acc"] = acc
    tr["_after"] = lambda px: {side: m - tot - g * (px + fee), o: qty[o] - tot - g * (px + fee)}
    return cap, tr


def payoff_completion_quote(*, side, qty, cost, g, fee, T, budget, bid, base_px, rest_px, rest_age_s,
                            base_cap=None, locked=None):
    """(price or None, class or None, trace): the light-side completion quote under COMPLETION PAYOFF.
    None = the unchanged rules' price stands."""
    cap, tr = payoff_completion_cap(side=side, qty=qty, cost=cost, g=g, fee=fee, T=T, budget=budget, bid=bid,
                                    rest_px=rest_px, locked=locked)
    acc, after = tr.pop("_acc", None), tr.pop("_after", None)
    if cap is None:
        return None, None, tr
    tgt = min(bid, cap)
    tr["target"] = str(tgt)
    if tgt < TICK or tgt <= (base_px if base_cap is None else max(base_px, base_cap)):
        # the unchanged rule already admits this price (its own patience decides when to move to it)
        tr["why"] = "NOT_ABOVE_EXISTING_RULE"
        return None, None, tr
    px, why = tgt, "PLACE"
    if rest_px is not None:
        if rest_px > cap:
            why = "REST_ABOVE_CAP"
        elif rest_px >= tgt - PAYOFF_HYST_TICKS * TICK:
            px, why = rest_px, "KEEP_HYSTERESIS"
        elif tgt - rest_px < PAYOFF_MOVE_TICKS * TICK or rest_age_s is None \
                or D(str(rest_age_s)) < completion_payoff_dwell():
            px, why = rest_px, "KEEP_DWELL"
        else:
            why = "REPRICE_TARGET_MOVED"
    if px <= base_px:
        tr["why"] = why if rest_px is not None and px == rest_px else "NOT_ABOVE_EXISTING_RULE"
        return None, None, tr
    cls = "ACCUMULATION" if px <= acc else "RECOVERY"
    tr.update(why=why, price=str(px), **{"class": cls},
              payoff_if_filled={k: str(v) for k, v in after(px).items()})
    return px, cls, tr


def _completion_locked(*, side, qty, cost, g, fee, T, budget, bid, rest_px, fills, cfg, t):
    """The floor the completion must restore: the filled high water (unchanged), or with PROFIT KEEP on
    (l5_btc5m_profit_keep, default unset) its retained share once the uneven position has waited."""
    from src import l5_btc5m_profit_keep as PK
    hw = high_water(fills)
    pk = PK.config()
    if pk is None:
        return hw
    strict, _ = payoff_completion_cap(side=side, qty=qty, cost=cost, g=g, fee=fee, T=T, budget=budget, bid=bid,
                                      rest_px=rest_px, locked=hw)
    return PK.completion_lock(pk, established=opening_established(qty, cfg), hw=hw, strict_cap=strict, bid=bid,
                              rest_px=rest_px, waited_s=PK.waited(tuple(fills), t))


def _payoff_late(o, tr, *, qty, cost, pending, fills, book, t, cfg, cap_usd, own, own_age, ph):
    """the late single order with the COMPLETION PAYOFF quote applied to the light-side completion (or `o`)."""
    f = cfg["maker_fee_per_share"]
    m0 = min(qty[UP], qty[DOWN])
    est0 = opening_established(qty, cfg)
    for s in SIDES:
        h = DOWN if s == UP else UP
        g = _q(qty[h] - qty[s] - sum(ql for sd, ql, _, _ in pending if sd == s))
        if not qty[h] > qty[s] or g < cfg["min_qty"] or (o is not None and o["side"] != s):
            continue
        rest_px = next((_d(p_) for sd, _, p_ in (own or []) if sd == s and _d(p_) is not None), None)
        px, cls, tr["completion_payoff"] = payoff_completion_quote(
            side=s, qty=qty, cost=cost, g=g, fee=f, T=ONE - pair_margin(t, cfg),
            budget=ZERO if est0 else completion_payoff_budget(), bid=bid_of(s, book),
            base_px=ZERO if o is None else o["price"], rest_px=rest_px, rest_age_s=(own_age or {}).get(s),
            locked=_completion_locked(side=s, qty=qty, cost=cost, g=g, fee=f, T=ONE - pair_margin(t, cfg),
                                      budget=ZERO if est0 else completion_payoff_budget(), bid=bid_of(s, book),
                                      rest_px=rest_px, fills=fills, cfg=cfg, t=t))
        if px is None:
            continue
        committed = cost[UP] + cost[DOWN] + sum(q_ * p_ + fe for _, q_, p_, fe in pending)
        if cap_usd is not None and committed + g * (px + f) > D(str(cap_usd)):
            tr["completion_payoff"]["why"] = "CAP_ROOM"
            continue
        tr["why"] = "OK"
        return {"side": s, "price": px, "qty": g, "post_only": True, "kind": "COMPLETE",
                "state": (tr.get("snapshot") or {}).get("state"), "phase": ph, "payoff_completion": cls}
    return o


def dynamic_completion_price(*, side, book, heavy_avg, fee, cap, t, rest=None, risk=None):
    """EXPECTED-NET completion price of the missing leg (REPRICE=DYNAMIC). Candidates: every cent from 6 ticks
    below the bid up to min(bid, cap - fee - heavy_avg) (joining the bid is allowed whenever the pair at the bid
    is within the cap after fees; never crosses). For each price p:
      gain(p) = P_fill(p, time left) * [ (1 - heavy - p - fee) - (mid_heavy - heavy) + risk * heavy * (1 - mid_heavy) ]
    i.e. the value of the locked pair over staying one-sided at the book's fair value, plus the weighted loss
    avoided if the heavy side loses. P_fill is the training-tape maker fill table by offset below the bid and
    time remaining (interpolated). HOLD_BETTER is replaced by this comparison: a deeper price is chosen only when its extra
    discount outweighs the lower fill probability. A resting price is KEPT unless the new price scores strictly
    higher AND is more likely to fill (higher), so queue position is never thrown away for a cheaper quote."""
    def fill_prob(off, left):
        # piecewise-linear through the training-tape table points (offset at which P = 0.75 / 0.5 / 0.25 in
        # this time bucket), P = 1 at the bid (joining), 0 at twice the 0.25 offset; a missing point is skipped
        if left <= 0:
            return ZERO
        i = min(len(PAIR_DROP[D("0.25")]) - 1, int(left // PAIR_BUCKET_S))
        pts = [(ZERO, ONE)] + [(PAIR_DROP[q][i], q) for q in (D("0.75"), D("0.5"), D("0.25"))
                                if PAIR_DROP[q][i] is not None]
        pts.append((max(pts[-1][0] * 2, pts[-1][0] + TICK), ZERO))
        off = max(ZERO, off)
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if off <= x1:
                return y0 if x1 <= x0 else y0 + (y1 - y0) * (off - x0) / (x1 - x0)
        return ZERO
    b = bid_of(side, book)
    o = DOWN if side == UP else UP
    if b is None:
        return None, {"why": "BOOK_UNREADABLE"}
    mid_up = (_d(book["bid"]) + _d(book["ask"])) / 2
    mid_h = mid_up if o == UP else ONE - mid_up
    risk = D("1") if risk is None else risk
    hi = min(b, _cent(cap - fee - heavy_avg))
    tr = {"cap": str(cap), "hi": str(hi), "bid": str(b), "mid_heavy": str(mid_h)}
    if hi < TICK:
        tr["why"] = "CAP_BELOW_TICK"
        return None, tr
    left = D("300") - t

    def gain(p):
        pf = fill_prob(b - p, left)
        return pf * ((ONE - heavy_avg - p - fee) - (mid_h - heavy_avg) + risk * heavy_avg * (ONE - mid_h)), pf
    best, bg, bpf = None, None, None
    p = hi
    while p >= TICK and p >= hi - 6 * TICK:
        g, pf = gain(p)
        if bg is None or g > bg:
            best, bg, bpf = p, g, pf
        p -= TICK
    tr.update(price=str(best), gain=str(bg), p_fill=str(bpf))
    if rest is not None and rest <= hi:
        rg, rpf = gain(rest)
        if not (bg > rg and best > rest):
            tr.update(why="KEEP_RESTING", price=str(rest), gain=str(rg), p_fill=str(rpf))
            return rest, tr
    tr["why"] = "OK" if bg is not None and bg > 0 else "NO_POSITIVE_GAIN"
    return best, tr


#: RESEARCH SIZING (#259, 2026-12-20; every switch DEFAULT UNSET = byte-identical, nothing here runs). Three
#: quantity-only refinements applied to propose_set's final per-side quote. Each can only LOWER a quantity
#: (never raise it, never add an order, never change a price); every order still passes the same downstream
#: whole-set limit checks. No live caller enables them; research/default-off.
#:  L5_BTC5M_WW_OPEN_WORSTCASE_USD = B (0.01..0.40): FLAT opening only. Either leg may fill and the other never
#:    fill, so each leg's one-leg worst case q*(px+fee) must be <= B; both legs take the smaller quantity so
#:    the opening stays a pair. Below the minimum quantity: no opening.
#:  L5_BTC5M_WW_PROFIT_INTERVAL = "ON": QUANTITY SELECTION for a light-side COMPLETION (one side behind). Over
#:    the 0.01-lot quantities in [min_qty, proposed], judged AS FILLED with every other outstanding order
#:    reserved at its worst (never credited), the quantity that MAXIMISES the worst settlement outcome is
#:    chosen (smallest such quantity on ties). With a positive range (wpr_fill_range) this is the floor-
#:    maximising point inside it (POSITIVE_FLOOR); without one it is the least-loss point (LOSS_REDUCTION, never
#:    labelled a locked profit). Never above the controller's proposal, which carries the existing limits.
#:  L5_BTC5M_WW_PROFIT_INTERVAL_EXTEND = "ON" (only with PROFIT_INTERVAL=ON): the search may go ABOVE the
#:    controller's proposal -- the proposal (gap / lot size) is a STRATEGY clip -- but every candidate must pass
#:    the SAFETY checks unchanged: venue minimum, max_imbalance_shares, the exposure cap (cap_usd), the
#:    any-subset hard limits (subset_risk on every outstanding order + the other quote + the candidate) and
#:    the existing PCT retention (set_reserve_ok). No limits passed (unprovable): never extends. Never
#:    changes a price; a maker bid rests, so book depth bounds only a taker, which this never creates.
#:  Protected-profit reserve: NOT duplicated here. The existing PCT retention (DEFAULTS mode "PCT",
#:  retain_frac 0.5: threshold = 0.5 x filled-floor high water, set_reserve_ok on the whole outstanding set at
#:  every admission point) already ratchets with the high water.
OPEN_WORSTCASE_ENV = "L5_BTC5M_WW_OPEN_WORSTCASE_USD"
PROFIT_INTERVAL_ENV = "L5_BTC5M_WW_PROFIT_INTERVAL"
PROFIT_EXTEND_ENV = "L5_BTC5M_WW_PROFIT_INTERVAL_EXTEND"


def _bounded(env_name, lo, hi, env=None):
    """None when unset; INVALID when unreadable or outside [lo, hi] (callers fail closed)."""
    raw = ((os.environ if env is None else env).get(env_name) or "").strip()
    if not raw:
        return None
    v = _d(raw)
    return v if v is not None and v.is_finite() and lo <= v <= hi else INVALID


def open_worstcase_usd(env=None):
    return _bounded(OPEN_WORSTCASE_ENV, D("0.01"), D("0.40"), env)


def profit_interval_on(env=None):
    return ((os.environ if env is None else env).get(PROFIT_INTERVAL_ENV) or "").strip() == "ON"


def profit_extend_on(env=None):
    return profit_interval_on(env) and \
        ((os.environ if env is None else env).get(PROFIT_EXTEND_ENV) or "").strip() == "ON"


def research_sizing(*, qty, cost, pending, fills, px, q0, fee, flat, min_qty, env=None, limits=None,
                    cap_usd=None, cfg=None, max_imbalance=None):
    """(new q0, trace or None). Pure. Only ever lowers q0[side]; see the block comment above."""
    wc, pi = open_worstcase_usd(env), profit_interval_on(env)
    if wc is None and not pi:
        return q0, None
    q = dict(q0)
    tr = {}
    if wc is not None and flat:
        if wc is INVALID:
            q = {s: ZERO for s in SIDES}
            tr["open_worstcase"] = "INVALID"
        else:
            cap = min(_q(wc / (px[s] + fee)) if px[s] + fee > ZERO else q[s] for s in SIDES)
            new = min(min(q.values()), cap)
            if new < min_qty:
                new = ZERO
            tr["open_worstcase"] = {"budget": str(wc), "qty": str(new),
                                    "leg_worst": {s: str(new * (px[s] + fee)) for s in SIDES}}
            q = {s: min(q[s], new) for s in SIDES}
    if pi and not flat:
        tot = {s: qty[s] + sum((q_ for sd, q_, _, _ in pending if sd == s), ZERO) for s in SIDES}
        for s in SIDES:
            o = DOWN if s == UP else UP
            if not (tot[s] < tot[o] and q[s] >= min_qty):
                continue
            best = None
            k = _q(min_qty)
            upper = q[s]
            if profit_extend_on(env) and limits is not None and cfg is not None and max_imbalance is not None:
                oth = [(o, q[o], px[o], q[o] * fee)] if q[o] > ZERO else []
                tot0 = cost[UP] + cost[DOWN] + sum((a * b + c for _, a, b, c in list(pending) + oth), ZERO)

                def safe(k_):
                    leg = (s, k_, px[s], k_ * fee)
                    if tot[s] + k_ - tot[o] > max_imbalance:
                        return False
                    if cap_usd is not None and tot0 + k_ * (px[s] + fee) > D(str(cap_usd)):
                        return False
                    allo = list(pending) + oth + [leg]
                    return bool(subset_risk(qty, cost, allo, limits)["ok"]) and \
                        set_reserve_ok(qty=qty, cost=cost, pending=allo, fills=fills or [], cfg=cfg)
                kk = q[s] + TICK
                while safe(kk):
                    upper = kk
                    kk += TICK
                tr.setdefault("profit_extend", {})[s] = {"proposed": str(q[s]), "safe_upper": str(upper)}
            while k <= upper:
                w = min(reserved(dict(qty, **{s: qty[s] + k}), dict(cost, **{s: cost[s] + k * (px[s] + fee)}),
                                 pending).values())
                if best is None or w > best[0]:
                    best = (w, k)
                k += TICK
            r = wpr_fill_range(qty=qty, cost=cost, pending=pending, side=s, px=px[s], fee=fee,
                               amount=q[s], min_qty=min_qty)
            if best is None:
                continue
            cls = "POSITIVE_FLOOR" if best[0] > ZERO else "LOSS_REDUCTION"
            tr.setdefault("profit_interval", {})[s] = {
                "class": cls, "proposed": str(q[s]), "selected": str(best[1]), "worst_after": str(best[0]),
                "range": [r["first_positive_qty"], r["last_positive_qty"]]}
            q[s] = best[1]
    return q, tr


def propose_set(*, qty, cost, pending, fills, book, t_in_window_s, cfg, cap_usd=None, limits=None, own=None,
                losscap=None, p_up=None, p_age_s=None, own_age=None, research_offset=None):
    """TWO-SIDED PAIR policy: (list of orders, at most one per side; trace). `pending` = every outstanding
    order NOT of this mode's set; `own` = this mode's resting set [(side, q_left, px)], re-proposed each step.
    PATIENCE: an own resting bid keeps its price while it is still at or below the side's bid, the pair target
    against the other side's quote and the profitable-completion / average-down caps (so it waits for the
    market instead of being re-pegged every step); the other side is then priced against it."""
    if not two_sided(cfg):
        return [], {"why": "TWO_SIDED_OFF"}
    t = _d(t_in_window_s)
    if t is None:
        return [], {"why": "TIME_UNREADABLE"}
    if bid_of(UP, book) is None:
        return [], {"why": "BOOK_UNREADABLE"}
    ph = phase_of(t, cfg)
    f = cfg["maker_fee_per_share"]
    if wholepos_surplus_on():
        #: WHOLEPOS_SURPLUS (default off): this step's p estimate and limits, read by the ladder's add check
        SURPLUS_STATE.update(p=(p_up, p_age_s), limits=limits, book=book)
        if qty[UP] == ZERO and qty[DOWN] == ZERO and not pending and not own and not SURPLUS_STATE["inflight"]:
            surplus_reset()                                 # flat: a new window, reversal counter reset
        else:
            surplus_note_anchor(qty, cost, list(pending) + [(sd, q_, p_, q_ * f) for sd, q_, p_ in own
                                                            if p_ is not None])
    _be = _be_on()
    if _be and ph != LATE and t < cfg["complete_until_s"]:
        # BREAK-EVEN COMPLETION (default OFF), late single-order path: the light-side completion of a
        # one-sided inventory is priced min(BE_cap, ask - 1 tick) and risk-checked exactly as below
        o, tr = _be_late(qty=qty, cost=cost, pending=pending, book=book, f=f, cap_usd=cap_usd, limits=limits,
                         cfg=cfg) \
            if (ph == LATE_COMPLETION or t >= cfg["last_add_s"]) else (None, None)
        if tr is not None:
            return o, tr
    if ph in (LATE, LATE_COMPLETION) or t >= cfg["last_add_s"]:
        # late: exactly the single-order PAIR policy (profitable floor-improving COMPLETE only), risk-checked
        o, tr = propose(qty=qty, cost=cost, pending=pending, fills=fills, book=book, t_in_window_s=t,
                        cfg=cfg, cap_usd=cap_usd)
        tr["two_sided"] = "LATE_SINGLE"
        if completion_payoff_on() and ph == LATE_COMPLETION:
            # COMPLETION PAYOFF (default OFF) in the late-completion phase: the same quote, same checks below
            o = _payoff_late(o, tr, qty=qty, cost=cost, pending=pending, fills=fills, book=book, t=t, cfg=cfg, cap_usd=cap_usd,
                             own=own, own_age=own_age, ph=ph)
        if o is None:
            return [], tr
        rk = subset_risk(qty, cost, list(pending) + [(o["side"], o["qty"], o["price"], o["qty"] * f)], limits)
        tr["subset_risk"] = rk
        if not rk["ok"]:
            tr["why"] = "SUBSET_RISK_REFUSED"
            return [], tr
        return [o], tr
    snap = snapshot(qty=qty, cost=cost, pending=pending, fills=fills, t_in_window_s=t, cfg=cfg, book=book)
    tr = {"snapshot": snap, "phase": ph, "two_sided": True}
    st = snap["state"]
    T = ONE - pair_margin(t, cfg)
    tr["pair_target"] = str(T)
    b = {s: bid_of(s, book) for s in SIDES}
    # (1) pair-target split: both prices + fees <= T; the excess is shaded off both bids equally (whole cents)
    e = b[UP] + b[DOWN] + 2 * f - T
    shade = ZERO if e <= 0 else (e / 2 / TICK).to_integral_value(rounding="ROUND_CEILING") * TICK
    px = {s: _cent(b[s] - shade) for s in SIDES}
    _ot = open_touch_ticks()
    if _ot is not None and not (qty[UP] == 0 and qty[DOWN] == 0 and not fills and not pending):
        _ot = None
    # Offline explicit argument only. No environment or live caller enables this.
    exact = research_offset is not None and not (qty[UP] or qty[DOWN] or fills or pending)
    if exact:
        if type(research_offset) is not int or research_offset not in (0, 1):
            raise ValueError("research_offset must be 0 or 1")
        if _ot is not None and research_offset > _ot:
            return [], dict(tr, why="OFFSET_ABOVE_CAP")
        target = T if _ot is None else open_touch_pair_max()
        _ot = research_offset
    if _ot is not None:
        # OPENING TOUCH CAP (OPEN_TOUCH_TICKS_ENV; default unset: nothing here runs)
        shade = _ot * TICK if exact else min(shade, _ot * TICK)
        px = {s: _cent(b[s] - shade) for s in SIDES}
        _opm = target if exact else open_touch_pair_max()
        tr["open_touch"] = {"ticks": _ot, "pair_max": str(_opm), "bid_sum": str(b[UP] + b[DOWN]),
                            "prices": {s: str(px[s]) for s in SIDES}}
        if px[UP] + px[DOWN] + 2 * f > _opm:
            tr["why"] = "OPEN_TOUCH_PAIR_ABOVE_MAX"
            return [], tr
        T = _opm
    # (2) profitable completion only: the light side never pays more than T - fee - heavy average lot cost;
    # the heavy side only adds below its own average all-in lot cost (averaging down, one tick at least)
    own = [(sd, _d(q) or ZERO, _d(p)) for sd, q, p in (own or [])]
    tot = {s: qty[s] + sum(ql for sd, ql, _, _ in pending if sd == s) + sum(q for sd, q, _ in own if sd == s)
           for s in SIDES}
    lim_px = {s: b[s] for s in SIDES}
    for s in SIDES:
        o = DOWN if s == UP else UP
        if qty[o] > qty[s] and qty[o] > 0:
            lim_px[s] = min(lim_px[s], _cent(T - f - cost[o] / qty[o]))
        elif qty[s] > qty[o] and qty[s] > 0:
            lim_px[s] = min(lim_px[s], _cent(cost[s] / qty[s] - f) - TICK)
        px[s] = min(px[s], lim_px[s])
    keep_target = T
    if wholepos_surplus_on() and qty[UP] == 0 and qty[DOWN] == 0 and not fills and not pending \
            and _ot is None:
        # (2o) COMPETITIVE SYNCHRONIZED OPENING (WHOLEPOS_SURPLUS; default off): both post-only legs start one
        # tick inside the bid where that is strictly below the ask, else at the bid, and are lowered a tick at a
        # time (the dearer leg first, never below bid - 1 tick or lim_px) until the pair + fees fits the pair
        # target T; if no such pair exists the existing prices stand. Nothing crosses; no fill is assumed.
        #: r6 (owner 14:50Z): the ECONOMIC opening target is the existing pair target T (cfg pair_margin_early
        #: 0.10 -> T 0.90 at t=0, `pair_margin`); the docs authorize no cap change. The lot-complement ceiling
        #: (L5_BTC5M_WW_LOT_COMPLEMENT_CEILING 0.98, `lot_complement_ceiling`) governs COMPLEMENTS, not openings,
        #: so a higher opening pair is RESEARCH ONLY via params `open_pair_ceiling` (default 0 = T; never above
        #: that ceiling). Each leg stays strictly below its ask (post-only), at most bid + 1 tick.
        _spo = surplus_params()
        _oc = _spo["open_pair_ceiling"] if _spo != INVALID else ZERO
        _cl = wholepos_ceiling()
        _To = T if _oc <= ZERO else min(_oc, _cl if _cl is not None else FIRST_FILL_DEFAULT_CEILING)
        _op = opening_competitive(book=book, fee=f, T=_To,
                                  lim={s_: (ask_of(s_, book) or ZERO) - TICK for s_ in SIDES})
        tr["opening_competitive"] = _op[1]
        if _op[0] is not None:
            px = dict(_op[0])
            # A still-flat pair exactly matching the fresh competitive
            # opening must not be split by the ordinary completion target.
            if (os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON" and _oc > ZERO
                    and len(own) == 2 and {sd: p for sd, _, p in own} == px):
                keep_target = _To
    rest = {sd: p for sd, _, p in own if p is not None}
    kept = [s for s in SIDES if s in rest and rest[s] <= lim_px[s]]
    if exact:
        kept = [s for s in kept if rest[s] == px[s]]
    elif _ot is not None:
        kept = [s for s in kept if b[s] - rest[s] <= _ot * TICK]
    # (2a) COMPLETION REPRICE (2026-12-13, C3 one-sided windows): once one leg has FILLED and the initial pair
    # is not yet established, the light side is a completion: it is quoted at the best admissible maker price
    # min(own bid, T - fee - heavy average all-in cost) -- no pair-target shading against the heavy side's
    # quote (the heavy side is held, INITIAL_PAIR_FIRST) and NO patience on a stale resting price below that
    # target: a resting partner left at its original price while T(t) and the bid moved up is replaced (the
    # executor cancels it by exact id and confirms before the new price is placed). Never above the bid (so
    # never crosses), never above lim_px (pair target / profitable completion), sizes unchanged.
    m0 = min(qty[UP], qty[DOWN])
    est0 = opening_established(qty, cfg)
    _rp = completion_reprice_mode()
    _cc = completion_continuous_on() and _rp == "OFF"
    if _cc:
        _rp = "C4"
        tr["completion_continuous"] = True
    tr["completion_reprice_mode"] = _rp
    for s in SIDES:
        o = DOWN if s == UP else UP
        if _rp == "OFF" or est0 or not qty[o] > qty[s]:
            continue
        if _rp == "DYNAMIC":
            _cap = completion_cap(T)
            _dp, tr["completion_dynamic"] = dynamic_completion_price(
                side=s, book=book, heavy_avg=cost[o] / qty[o], fee=f, cap=_cap, t=t,
                rest=rest.get(s), risk=_d(os.environ.get(COMPLETION_RISK_ENV)))
            if _dp is None:
                continue
            lim_px[s] = max(_dp, min(b[s], _cent(_cap - f - cost[o] / qty[o])))
            px[s] = _dp
            if s in rest and rest[s] == _dp:
                if s not in kept:
                    kept.append(s)
            elif s in kept:
                kept.remove(s)
            continue
        if _cc:
            lim_px[s] = min(lim_px[s], _cent(COMPLETION_CONT_CAP - f - cost[o] / qty[o]))
        tgt = min(b[s], lim_px[s])
        if _be:
            # (2a'') BREAK-EVEN COMPLETION (default OFF): min(BE_cap, ask - 1 tick), jumped to at once and
            # re-evaluated every step; never crosses, never above BE_cap
            _bp, tr["be_completion"] = BE.price(side=s, book=book, heavy_avg=cost[o] / qty[o], fee=f,
                                                m=BE.margin())
            if _bp is not None:
                tgt = _bp
                lim_px[s] = _bp
                if s in kept and rest[s] != _bp:
                    kept.remove(s)
        if losscap:
            # (2a') BOUNDED LOSS-CAP COMPLETION (default OFF): the missing side moved away; a maker completion
            # up to the cap may replace the target when holding the residual is expected to cost more
            _lp, tr["losscap"] = losscap_price(side=s, heavy_avg=cost[o] / qty[o], fee=f, bid=b[s], base_px=tgt,
                                               p_up=p_up, p_age_s=p_age_s, lc=losscap)
            if _lp is not None and not (_be and tr.get("be_completion", {}).get("why") == "OK"
                                        and _lp <= tgt):
                tgt = _lp
                lim_px[s] = max(lim_px[s], _lp)
        px[s] = tgt
        if s in rest:
            if s in kept and tgt > rest[s]:
                kept.remove(s)
                tr["completion_reprice"] = {"side": s, "old_px": str(rest[s]), "new_px": str(tgt),
                                            "reason": "BETTER_ADMISSIBLE_MAKER"}
            elif s not in kept:
                tr["completion_reprice"] = {"side": s, "old_px": str(rest[s]), "new_px": str(tgt),
                                            "reason": "RESTING_ABOVE_ADMISSIBLE"}
            else:
                tr["completion_reprice"] = {"side": s, "old_px": str(rest[s]), "new_px": str(rest[s]),
                                            "reason": "AT_BEST_ADMISSIBLE"}
        else:
            tr["completion_reprice"] = {"side": s, "old_px": None, "new_px": str(tgt),
                                        "reason": "PARTNER_ABSENT"}
    _sl = stale_leg_ticks()
    if _sl is not None:
        for s in list(kept):
            if px[s] - rest[s] >= _sl * TICK:
                kept.remove(s)
                tr.setdefault("stale_leg", {})[s] = {"rest": str(rest[s]), "target": str(px[s])}
    if open_sync_on() and qty[UP] == 0 and qty[DOWN] == 0 and not fills and len(kept) == 1:
        _k = kept[0]
        _o = DOWN if _k == UP else UP
        if rest[_k] != px[_k]:
            tr["open_sync"] = {"side": _k, "rest": str(rest[_k]), "fresh": str(px[_k]), "partner": _o}
            kept = []
    if len(kept) == 2 and rest[UP] + rest[DOWN] + 2 * f > keep_target:
        kept = [max(kept, key=lambda s: b[s] - rest[s])]      # keep the deeper one
    for s in kept:
        o = DOWN if s == UP else UP
        px[s] = rest[s]
        if o not in kept:
            px[o] = min(lim_px[o], _cent(T - 2 * f - rest[s]))
    tr["kept_prices"] = {s: str(px[s]) for s in kept}
    tot0 = {s: tot[s] - sum(q for sd, q, _ in own if sd == s) for s in SIDES}
    tot = tot0
    # SIZE-AWARE OPENING (OPEN_QTY_ENV; default unset: _sa None, nothing below changes)
    _sa, _est_sa = (open_threshold(cfg) if size_aware() else None), opening_established(qty, cfg)
    _flat = tot[UP] == 0 and tot[DOWN] == 0
    if _sa is not None:
        if _flat and not fills:
            SIZE_STATE["open_target"] = None
            _sa = open_threshold(cfg)
            if adaptive_open_on():
                adaptive_reset()
        tr["size_aware"] = {"intended_open_qty": str(open_qty()), "open_threshold": str(_sa),
                            "established": _est_sa, "accum_lot": str(accum_lot(cfg))}
    elif open_qty() == INVALID and _flat:
        tr["why"] = "OPEN_QTY_INVALID"
        return [], tr
    _pg = progressive_stages() if _sa is not None else None
    if _pg == INVALID:
        if _flat:
            tr["why"] = "PROGRESSIVE_OPEN_INVALID"
            return [], tr
        _pg = None
    if _pg:
        tr["size_aware"]["progressive"] = {"stages": [str(x) for x in _pg]}
    # (3) sizes: add_qty per side when balanced; the light side quotes exactly the gap; imbalance cap per fill
    gap = abs(tot[UP] - tot[DOWN])
    q0 = {}
    for s in SIDES:
        o = DOWN if s == UP else UP
        q = gap if tot[s] < tot[o] else accum_lot(cfg)      # the light side completes the gap exactly
        if tot[UP] == 0 and tot[DOWN] == 0 and SIZE_STATE.get("open_qty") is not None:
            q = SIZE_STATE["open_qty"]                      # SIZE A/B: flat opening pair only
        if _sa is not None and tot[UP] == tot[DOWN] and not _est_sa:
            q = _sa - tot[s]                                # SIZE-AWARE: the opening (or its remainder)
            if _pg and _flat:
                q = _pg[0]                                  # PROGRESSIVE: the first stage
        if tot[s] + q - tot[o] > cfg["max_imbalance_shares"]:
            q = max(ZERO, cfg["max_imbalance_shares"] + tot[o] - tot[s])
        q0[s] = _q(q)
    # ADAPTIVE OPENING SIZE expansion (ADAPTIVE_OPEN_ENV; default off: _xp False, nothing changes)
    _xp = False
    if _sa is not None and not _flat and adaptive_open_on() and ADAPTIVE_STATE["q"] is not None:
        _ax = tr["size_aware"].setdefault("adaptive", {"opened_qty": str(ADAPTIVE_STATE["q"])})
        if _est_sa and qty[UP] != qty[DOWN]:
            ADAPTIVE_STATE["stranded"] = True
        _rq0 = _q(progressive_next(tot[UP]) if _pg else open_qty())
        if (ADAPTIVE_STATE["stranded"] and expand_fill_on() and qty[UP] == qty[DOWN] == tot[UP] == tot[DOWN]
                and not pending and floor(qty, cost) >= ZERO):
            #: EXPANSION FILL: balanced again with the Win-Win floor restored -- the latch clears
            ADAPTIVE_STATE["stranded"] = False
            _ax["strand_cleared"] = "FLOOR_RESTORED"
        if ADAPTIVE_STATE["stranded"]:
            _ax["expand"] = "STOPPED_AFTER_STRAND"
        elif _est_sa and qty[UP] == qty[DOWN] == tot[UP] == tot[DOWN] and tot[UP] < _rq0 and not pending:
            _rem = {s: _q(_rq0 - tot[s]) for s in SIDES}
            if min(_rem.values()) < venue_min_qty(cfg, book):
                _ax["expand"] = "REMAINDER_BELOW_VENUE_MIN"
            else:
                q0 = _rem
                _xp = True
                _ax["expand"] = {s: str(q0[s]) for s in SIDES}
                if expand_reserve_required(qty, cost, fills) is not None:
                    _ax["reserve"] = "RETAIN_BUDGET"
    # (3') WHOLE-POSITION SIZING (WHOLEPOS_SIZING_ENV; default off: nothing here runs). An add to the
    # overweight side is quoted only if it raises the whole-position worst case or locks executably now.
    #: FIRST-FILL ACTIVATION (WHOLEPOS_SURPLUS; default off): the first confirmed fill activates the
    #: whole-inventory logic below -- the opening-established prerequisite is dropped for it only (every safety
    #: check, limit, cap and cutoff still applies)
    _ff = wholepos_surplus_on() and (qty[UP] > 0 or qty[DOWN] > 0)
    if wholepos_sizing_on() and (est0 or _ff) and tot[UP] != tot[DOWN]:
        _hv = UP if tot[UP] > tot[DOWN] else DOWN
        _pw = list(pending) + [(sd, q_, p_, q_ * f) for sd, q_, p_ in own if p_ is not None and sd != _hv]
        _tot0 = cost[UP] + cost[DOWN] + sum((q_ * p_ + fe_ for _, q_, p_, fe_ in pending), ZERO)

        def _wfits(orders, _pw=_pw, _tot0=_tot0):
            #: any-subset hard limits + room (cap_usd) on everything outstanding + `orders`; unprovable = no
            if limits is None:
                return False
            add_ = [(w["side"], w["qty"], w["price"], w["qty"] * f) for w in orders]
            if cap_usd is not None and _tot0 + sum((q_ * p_ + fe_ for _, q_, p_, fe_ in add_), ZERO) \
                    > D(str(cap_usd)):
                return False
            return bool(subset_risk(qty, cost, list(_pw) + add_, limits)["ok"])
        if q0[_hv] >= cfg["min_qty"] and px[_hv] >= TICK:
            _doc = {"heavy": _hv, "price": str(px[_hv])}
            _ok, _why = wholepos_add_ok(qty=qty, cost=cost, pending=_pw, side=_hv, px=px[_hv], q=q0[_hv], fee=f,
                                        book=book, fits=_wfits, ceiling=wholepos_ceiling(),
                                        stale_s=wholepos_stale_s())
            _doc.update(qty=str(q0[_hv]), why=_why,
                        label=("SURPLUS_FUNDED_NOT_LOCKED" if _why == "SURPLUS_FUNDED" else "INDICATIVE")
                        if _ok and _why != "WORST_CASE_RISES" else None)
            if wholepos_surplus_on():
                _doc["action_class"] = ("GUARANTEED_IMPROVEMENT" if _why == "WORST_CASE_RISES" else
                                        "SPECULATIVE_SURPLUS" if _why == "SURPLUS_FUNDED" else
                                        "INDICATIVE_MAKER_COMPLETION" if _ok else None)
            tr["wholepos_sizing"] = _doc
            if not _ok:
                q0[_hv] = ZERO
        if wholepos_surplus_on():
            #: SURPLUS-FUNDED ACCUMULATION (WHOLEPOS_SURPLUS_ENV; default off): dynamic heavy size funded by the
            #: Win-Win surplus, whole-position complement price/qty on the light side, reversal-bounded
            _sd = {"reversals": surplus_note_heavy(tot), "anchor": None if SURPLUS_STATE["anchor"] is None
                   else str(SURPLUS_STATE["anchor"].quantize(D("0.0001")))}
            _sp = surplus_params()
            _clip = accum_lot(cfg)
            if _sp != INVALID and _sp["heavy_min_qty"] > ZERO:
                #: dev-only smaller heavy clip, never below the venue minimum (no capital change: every limit binds)
                _clip = min(_clip, max(_sp["heavy_min_qty"], venue_min_qty(cfg, book)))
            _ls = DOWN if _hv == UP else UP
            #: r3: this step's new light order is outstanding too (any subset may fill)
            _pwh = list(_pw) + ([(_ls, q0[_ls], px[_ls], q0[_ls] * f)]
                                if _ls not in kept and q0[_ls] > ZERO and px[_ls] >= TICK else [])
            _qhi = _q(max(ZERO, cfg["max_imbalance_shares"] + tot[_ls] - tot[_hv]))
            if px[_hv] >= TICK and _clip >= cfg["min_qty"] and _qhi >= _clip:
                _qs, _sd["heavy"] = surplus_heavy_qty(qty=qty, cost=cost, pending=_pwh, side=_hv, px=px[_hv],
                                                      clip=_clip, q_hi=_qhi, fee=f, fits=_wfits, p_up=p_up,
                                                      p_age_s=p_age_s, limits=limits)
                _sd["heavy"]["applied"] = bool(_qs > q0[_hv])          # trace: changed the proposal or not
                _sd["heavy"]["q_before"] = str(q0[_hv])
                if _qs > q0[_hv]:
                    q0[_hv] = _qs
            else:
                _sd["heavy"] = {"why": "CLIP_NOT_PLACEABLE" if px[_hv] >= TICK else "NO_HEAVY_PRICE",
                                "clip": str(_clip), "q_hi": str(_qhi)}
            if qty[_ls] == ZERO and qty[_hv] > ZERO and q0[_ls] >= cfg["min_qty"] and _sp != INVALID \
                    and _sp["ff_raise"] == ONE:
                #: FIRST-FILL RECALCULATION: one leg filled, the other not -- the complement is risk-REDUCING
                _np, _sd["first_fill"] = first_fill_complement(side=_ls, qty=qty, cost=cost, book=book, fee=f,
                                                               px=px[_ls], q=q0[_ls], ceiling=wholepos_ceiling(),
                                                               pair_target=T)
                _sd["first_fill"]["action_class"] = "BOUNDED_RISK_REDUCTION"
                #: S03 first-fill taker fallback: OFFLINE candidate only (params ff_taker, default off); traced,
                #: never added to the order set here -- the executor's existing authorized fallback owns any send
                _tk, _sd["first_fill_taker"] = first_fill_taker(side=_ls, qty=qty, cost=cost, book=book, q=q0[_ls],
                                                                ceiling=wholepos_ceiling())
                if _tk is not None:
                    _sd["first_fill_taker"]["candidate"] = {"side": _tk["side"], "price": str(_tk["price"]),
                                                            "qty": str(_tk["qty"]), "post_only": False}
                if _np is not None and _np != px[_ls]:
                    px[_ls] = _np
                    if _ls in kept:
                        kept.remove(_ls)
            if _ls not in kept and q0[_ls] >= cfg["min_qty"] and px[_ls] >= TICK:
                _hadd = [(_hv, q0[_hv], px[_hv], q0[_hv] * f)] if q0[_hv] > ZERO and px[_hv] >= TICK else []
                _pin, _qin = px[_ls], q0[_ls]
                px[_ls], q0[_ls], _sd["complement"] = surplus_complement(
                    qty=qty, cost=cost, pending=list(pending) + _hadd, side=_ls, px=px[_ls], q=q0[_ls], fee=f,
                    min_qty=cfg["min_qty"])
                _sd["complement"] = dict(_sd["complement"], px_in=str(_pin), q_in=str(_qin),
                                         applied=bool((px[_ls], q0[_ls]) != (_pin, _qin)))
            else:
                _sd["complement"] = {"why": "NO_LIGHT_ORDER" if _ls not in kept else "LIGHT_ORDER_KEPT"}
            tr["wholepos_surplus"] = _sd
    # (3a) COMPLETION PAYOFF (default OFF): see the block comment at COMPLETION_PAYOFF_ENV
    _pc = {}
    if completion_payoff_on():
        for s in SIDES:
            o = DOWN if s == UP else UP
            if not (qty[o] > qty[s] and tot[o] > tot[s]) or q0[s] < cfg["min_qty"]:
                continue
            _px, _cls, tr["completion_payoff"] = payoff_completion_quote(
                side=s, qty=qty, cost=cost, g=q0[s], fee=f, T=T, budget=ZERO if est0 else completion_payoff_budget(),
                bid=b[s], base_px=px[s], base_cap=min(b[s], lim_px[s]), rest_px=rest.get(s),
                rest_age_s=(own_age or {}).get(s), locked=_completion_locked(
                    side=s, qty=qty, cost=cost, g=q0[s], fee=f, T=T,
                    budget=ZERO if est0 else completion_payoff_budget(), bid=b[s], rest_px=rest.get(s),
                    fills=fills, cfg=cfg, t=t))
            if _px is not None:
                px[s] = _px
                _pc[s] = _cls
    # (3a') RESEARCH SIZING (OPEN_WORSTCASE / PROFIT_INTERVAL; default unset: nothing runs)
    q0, _rs = research_sizing(qty=qty, cost=cost, pending=pending, fills=fills, px=px, q0=q0, fee=f,
                              flat=_flat, min_qty=cfg["min_qty"], limits=limits, cap_usd=cap_usd, cfg=cfg,
                              max_imbalance=cfg["max_imbalance_shares"])
    if _rs is not None:
        tr["research_sizing"] = _rs
    # (3b) INITIAL PAIR FIRST: until the initial pair is established from FILLED inventory, i.e.
    # matched = min(qty) >= add_qty (one opening lot) or (matched > 0 and |qty[UP] - qty[DOWN]| < min_qty),
    # the heavy side (more filled + pending, own excluded) is never quoted -- no averaging down before the
    # pair is locked; only the light side completes the gap. Balanced totals (flat open, equal partials)
    # have no heavy side and still quote both. Once established: unchanged full accumulation.
    m = min(qty[UP], qty[DOWN])
    est = opening_established(qty, cfg)
    tr["initial_pair"] = "ESTABLISHED" if est else "PENDING"
    held = [] if est else [s for s in SIDES if tot[s] > tot[DOWN if s == UP else UP]]
    if held:
        tr["refused"] = {s: "INITIAL_PAIR_FIRST" for s in held}
    ok_side = [s for s in SIDES if px[s] >= TICK and px[s] + f < ONE and q0[s] >= cfg["min_qty"]
               and s not in held]
    tr["quotes"] = {s: {"price": str(px[s]), "qty": str(q0[s])} for s in SIDES}
    # SIZE-AWARE STRICT (request above 10, or OPEN_QTY_STRICT_ENV): the flat opening is exactly the request on
    # both sides or nothing -- never a clipped or one-sided opening
    _strict = _sa is not None and _flat and open_qty_strict()
    if _strict:
        tr["size_aware"]["strict"] = True
        _rq = _q(_pg[0] if _pg else open_qty())
        _short = [s for s in SIDES if q0[s] != _rq]
        if _short or len(ok_side) != 2:
            tr["size_aware"]["refused"] = {
                "bound": ["MAX_IMBALANCE_SHARES"] if _short else ["NO_TWO_SIDED_QUOTE"],
                "requested": str(_rq), "quotes": {s: str(q0[s]) for s in SIDES}}
            SIZE_STATE["open_target"] = None
            tr["size_aware"]["admitted_open_qty"] = None
            tr["why"] = OPEN_QTY_NOT_CONFIGURED if _short else "OPEN_QTY_STRICT_NO_TWO_SIDED_QUOTE"
            tr["tries"] = []
            return [], tr
    light = [s for s in SIDES if tot[s] < tot[DOWN if s == UP else UP]]
    singles = sorted(ok_side, key=lambda s: (0 if s in light else 1, px[s]))
    sets = ([tuple(SIDES)] if len(ok_side) == 2 else []) + [(s,) for s in singles]
    committed = cost[UP] + cost[DOWN] + sum(q * p + fe for _, q, p, fe in pending)
    tries = []

    _mnq = venue_min_qty(cfg, book) if adaptive_open_on() else cfg["min_qty"]

    def _check(sset, k, log=True):
        orders = [(s, _q(q0[s] * k), px[s]) for s in sset]
        if any(q < _mnq for _, q, _ in orders):
            return None, None
        notional = sum(q * (p + f) for _, q, p in orders)
        if cap_usd is not None and committed + notional > D(str(cap_usd)):
            if log:
                tries.append({"set": list(sset), "scale": str(k), "why": "CAP_ROOM"})
            return None, None
        allo = list(pending) + [(s, q, p, q * f) for s, q, p in orders]
        rk = subset_risk(qty, cost, allo, limits)
        if not rk["ok"]:
            if log:
                tries.append({"set": list(sset), "scale": str(k), "why": "SUBSET_RISK", "breach": rk["breach"]})
            return None, None
        _xr = expand_reserve_required(qty, cost, fills) if _xp and len(sset) == 2 else None
        if (not set_reserve_ok(qty=qty, cost=cost, pending=allo, fills=fills, cfg=cfg) if _xr is None
                else min(reserved(qty, cost, allo).values()) < _xr):
            if log:
                tries.append({"set": list(sset), "scale": str(k), "why": "RESERVE"})
            return None, None
        return orders, rk

    def _largest(sset):
        # largest admissible scale on the 0.01-share grid (bisection; the result is always re-verified)
        n = int(max(q0[s] for s in sset) / D("0.01"))
        lo, hi, best = 1, n - 1, None
        if _mnq != cfg["min_qty"]:
            # venue minimum above the config minimum (adaptive only): start the search at it so the
            # bisection stays monotone (below it every scale is refused)
            lo = max(1, int((_mnq / D("0.01")).to_integral_value(rounding="ROUND_CEILING")))
        while lo <= hi:
            mid = (lo + hi) // 2
            k = D(mid) / D(n)
            o_, r_ = _check(sset, k, log=False)
            if o_ is not None:
                best, lo = (k, o_, r_), mid + 1
            else:
                hi = mid - 1
        if best is not None:
            tries.append({"set": list(sset), "scale": str(round(best[0], 4)), "why": "LARGEST_ADMISSIBLE"})
        return best

    # POST-PAIR ACCUMULATION (established pair only): the full set first; if it is not admissible, the
    # light-side COMPLETE alone at the full gap (completing an additional pair beats shrinking both sides),
    # then the largest admissible size of each candidate instead of a fixed 1 / 0.5 / 0.25 ladder. Before the
    # initial pair is established the original ladder is unchanged.
    if est and postpair_ladder():
        tr["postpair_sizing"] = "LADDER"
        plan = [(ss, k) for ss in sets for k in (ONE, D("0.5"), D("0.25"))]
    elif est:
        plan = [(sets[0], ONE)] if sets else []
        plan += [((s,), ONE) for s in light if s in ok_side]
        plan += [(ss, None) for ss in sets]
    else:
        plan = [(ss, k) for ss in sets for k in (ONE, D("0.5"), D("0.25"))]
    if _strict:
        plan = [(tuple(SIDES), ONE)]
    if _xp:
        plan = [(tuple(SIDES), ONE), (tuple(SIDES), None)] if len(ok_side) == 2 else []
    if _pc and len(ok_side) == 2:
        # COMPLETION PAYOFF: the full set first, then the payoff completion ALONE at the whole gap, before any
        # scaled-down set (a ladder scale would shrink the completion while still extending the heavy side)
        plan = plan[:1] + [((s,), ONE) for s in SIDES if s in _pc and s in ok_side] + plan[1:]
    for sset, k in plan:
        if k is None:
            got = _largest(sset)
            orders, rk = (None, None) if got is None else (got[1], got[2])
        else:
            orders, rk = _check(sset, k)
        if orders is not None:
            if tot[UP] == 0 and tot[DOWN] == 0:
                _note_open(tries, orders)
            _note_open_target(_sa, _flat, _est_sa, tot, qty, tries, orders, tr)
            if _pg and _flat and len(orders) == 2:
                #: PROGRESSIVE: the first stage is the adaptive opening (expansion follows when paired)
                ADAPTIVE_STATE.update(q=max(q for _, q, _ in orders), stranded=False)
                tr["size_aware"]["progressive"]["opened_qty"] = str(ADAPTIVE_STATE["q"])
            tr["subset_risk"] = rk
            tr["tries"] = tries
            tr["why"] = "OK"
            out = []
            for s, q, p in orders:
                o = DOWN if s == UP else UP
                kind = ("OPEN_2S" if tot[UP] == 0 and tot[DOWN] == 0 else
                        "COMPLEMENT" if tot[s] < tot[o] else "EXTEND" if tot[s] > tot[o] else "ACCUM_2S")
                out.append({"side": s, "price": p, "qty": q, "post_only": True, "kind": kind, "state": st,
                            "phase": ph})
                if _xp and expand_fill_on():
                    out[-1]["expand"] = True
                if s in _pc:
                    out[-1]["payoff_completion"] = _pc[s]
            return out, tr
    if _strict and adaptive_open_on() and len(ok_side) == 2 and tries:
        _bd = {b_ for t_ in tries for b_ in (t_.get("breach") or [t_.get("why")])}
        if all(t_.get("why") == "SUBSET_RISK" for t_ in tries) and _bd and _bd <= ADAPTIVE_QTY_BOUNDS:
            got = _largest(tuple(SIDES))
            if got is not None and (min(q for _, q, _ in got[1]) < venue_min_qty(cfg, book)
                                    or any(q % VENUE_QTY_STEP for _, q, _ in got[1])):
                tr.setdefault("size_aware", {})["adaptive"] = {"refused": "BELOW_VENUE_MIN_OR_OFF_GRID"}
                got = None
            if got is not None:
                orders, rk = got[1], got[2]
                ADAPTIVE_STATE.update(q=max(q for _, q, _ in orders), stranded=False)
                _note_open(tries, orders)
                _note_open_target(_sa, _flat, _est_sa, tot, qty, tries, orders, tr)
                tr["size_aware"]["adaptive"] = {"requested": str(_q(open_qty())), "full_refused": sorted(_bd),
                                                "opened_qty": str(ADAPTIVE_STATE["q"])}
                tr["subset_risk"] = rk
                tr["tries"] = tries
                tr["why"] = "OK"
                return [{"side": s, "price": p, "qty": q, "post_only": True, "kind": "OPEN_2S", "state": st,
                         "phase": ph} for s, q, p in orders], tr
    tr["tries"] = tries
    if tot[UP] == 0 and tot[DOWN] == 0:
        _note_open(tries, [])
    _note_open_target(_sa, _flat, _est_sa, tot, qty, tries, [], tr)
    tr["why"] = OPEN_QTY_NOT_CONFIGURED if _strict else "NO_ADMISSIBLE_SET"
    if _strict:
        tr["size_aware"]["refused"] = {"bound": sorted({b_ for t_ in tries
                                                        for b_ in (t_.get("breach") or [t_.get("why")])}),
                                       "requested": str(_q(open_qty()))}
    return [], tr


PREPAIR_ACCUM_ENV = "L5_BTC5M_WW_PREPAIR_ACCUM"
# Offline research assumptions, independent of any taker loss allowance.
PREPAIR_INCREMENT_USD = D("0.04")
PREPAIR_CLIP = D("0.12")
PREPAIR_OFFSET = 6 * TICK


POSITION_BUILD_ENV = "L5_BTC5M_WW_POSITION_BUILD"


def position_build_on():
    return os.environ.get(POSITION_BUILD_ENV) == "ON"


def _build_depth(side, book):
    """Same-side displayed bid depth. DOWN bids are the UP asks."""
    if bid_of(side, book) is None:
        return ZERO
    age = _d(book.get("age_s"))
    if age is None or not ZERO <= age <= wholepos_stale_s():
        return ZERO
    return _d(book.get("bid_shares" if side == UP else "ask_shares")) or ZERO


def position_bid(*, orders, qty, cost, fills, pending, own, own_age, book, fee, cfg,
                 cap_usd, limits, completion, t):
    """Re-price only the full missing opening leg. Return a proposal, never a fill.
    Keep the controller's existing accumulation cap including its margin and locks.
    No directional prediction or unconfirmed quantity contributes to the floor.
    """
    if (not position_build_on() or not completion_payoff_on() or not wholepos_sizing_on()
            or not two_sided(cfg) or opening_established(qty, cfg) or pending
            or len(orders) != 1 or len(own) > 1 or not 0 <= t < cfg["complete_until_s"]
            or not fills or limits is None or _d(cap_usd) is None or fee < ZERO):
        return None, {"why": "INELIGIBLE"}
    w = orders[0]
    h, l = (UP, DOWN) if qty[UP] > qty[DOWN] else (DOWN, UP)
    g = qty[h] - qty[l]
    before = floor(qty, cost)
    tr = {"side": l, "gap": str(g), "floor": str(before)}
    if (g < venue_min_qty(cfg, book) or g != _q(g) or w["side"] != l or w["qty"] != g
            or w.get("kind") != "COMPLEMENT" or w.get("post_only") is not True
            or w.get("src") != "BASE" or before > ZERO or completion.get("side") != l
            or _d(completion.get("qty")) != g):
        return None, dict(tr, why="NO_BASE_GAP")
    if (any(s not in SIDES or q <= ZERO or c < ZERO for s, q, c in fills)
            or any(sum(q for sd, q, c in fills if sd == s) != qty[s] or
                   sum(c for sd, q, c in fills if sd == s) != cost[s] for s in SIDES)):
        return None, dict(tr, why="LEDGER_MISMATCH")
    bid, limit = bid_of(l, book), _d(completion.get("cap_accumulation"))
    ceiling = wholepos_ceiling()
    if (bid is None or limit is None or ceiling is None or _build_depth(l, book) < g
            or bid != _cent(bid)):
        return None, dict(tr, why="NO_DEPTH_OR_CAP")
    px = _cent(min(bid, limit, ceiling - cost[h] / qty[h] - fee))
    tr.update(bid=str(bid), target=str(px), original=str(w["price"]))
    if own:
        side, left, old = own[0]
        age = _d((own_age or {}).get(l))
        if (side != l or not ZERO < left <= g or old is None or age is None or age < D("10")
                or px - old < 2 * TICK):
            return None, dict(tr, why="KEEP_QUEUE")
    if px < TICK or px < w["price"] or (px == w["price"] and not own):
        return None, dict(tr, why="NO_IMPROVEMENT")
    legs = [(l, g, px, g * fee)]
    after = min(all_fill(qty, cost, legs).values())
    if (after < PAYOFF_MIN_IMPROVE or after <= before
            or sum(cost.values()) + g * (px + fee) > _d(cap_usd)
            or not subset_risk(qty, cost, legs, limits)["ok"]
            or not set_reserve_ok(qty=qty, cost=cost, pending=legs, fills=fills, cfg=cfg)):
        return None, dict(tr, why="RISK_OR_FLOOR")
    return dict(w, price=px, position_bid=True), dict(
        tr, why="MISSING_SIDE", floor_if_filled=str(after))


def _build_clip(qty, cost, h, l, gap, book, fee, px, q_max, cfg, lots):
    """One discounted clip only when it can repair the whole position at
    the current opposite bid. Repricing is not another risk allowance.
    The bid is a conditional scenario and may disappear before either fill.
    """
    bid = bid_of(l, book)
    if (not completion_payoff_on() or len(lots) != 1 or qty[h] > open_threshold(cfg)
            or floor(qty, cost) > ZERO or bid is None or bid != _cent(bid)):
        return None, "NO_FRESH_CLIP"
    original = qty[h] - sum(cost.values()) - gap * (bid + fee)
    if original >= ZERO:
        return None, "COMPLETE_WITHOUT_ADD"
    edge = ONE - px - bid - 2 * fee
    if edge <= ZERO:
        return None, "NO_PAIR_EDGE"
    step = VENUE_QTY_STEP
    units = (PAYOFF_MIN_IMPROVE - original) / edge / step
    q = max(venue_min_qty(cfg, book), units.to_integral_value(rounding="ROUND_CEILING") * step)
    if q > q_max or original + q * edge < PAYOFF_MIN_IMPROVE:
        return None, "CANNOT_REPAIR_FULL_GAP"
    if _build_depth(l, book) < gap + q:
        return None, "FULL_GAP_DEPTH"
    return q, "CONDITIONAL_FULL_GAP"


def prepair_coverage(*, orders, qty, cfg, confirmed):
    """Finish-gap mode before the opening pair is established. Only trim
    existing proposals. A strict opening lot bounds each maker clip here.
    Any remainder is recalculated from fills, never treated as paired.
    """
    heavy, light = (UP, DOWN) if qty[UP] > qty[DOWN] else (DOWN, UP)
    gap = qty[heavy] - qty[light]
    limit = min(gap, open_threshold(cfg)) if open_qty_strict() else gap
    cover = [o for o in orders if o["side"] == light and o.get("post_only") is True]
    tr = {"side": light, "gap": str(gap), "clip_limit": str(limit)}
    if len(cover) != 1:
        return [], dict(tr, why="NO_UNIQUE_COMPLEMENT")
    leg = cover[0]
    size = min(limit, leg["qty"])
    if size < cfg["min_qty"]:
        return [], dict(tr, why="BELOW_MINIMUM")
    out = [dict(leg, qty=size, prepair_cover=True)]
    tr.update(quoted=str(size), residual=str(gap - size))
    if size < gap:
        return out, dict(tr, why="FINISH_REMAINDER_FIRST")
    # Only a confirmed resting partner can back a new or retained add.
    # Reconsider on the next normal poll after a submit or replacement.
    if (light, gap, leg["price"]) not in confirmed:
        return out, dict(tr, why="AWAIT_CONFIRMED_COMPLEMENT")
    if len(orders) == 2 and leg.get("kind") == "COMPLEMENT":
        add = next((o for o in orders if o["side"] == heavy
                    and o.get("class") == "PREPAIR" and o.get("post_only") is True), None)
        if add is not None:
            out.append(dict(add, prepair_add=True))
    return out, dict(tr, why="FULL_GAP_PROPOSED")


def prepair_add(*, want, qty, cost, fills, pending, own, book, cfg, limits, cap_usd, t):
    """Optional maker extension *after* the ordinary complement. No fill credit
    for either leg. Budget is cumulative per side across reprices/restarts,
    using the same ordered, fee-inclusive ledger rows as high_water().
    This is additional risk, never a guarantee of a profitable reversal.
    """
    if os.getenv(PREPAIR_ACCUM_ENV) != "ON" or not wholepos_sizing_on():
        return None, "OFF"
    if (not two_sided(cfg) or opening_established(qty, cfg) or qty[UP] == qty[DOWN]
            or _d(t) is None or not ZERO <= _d(t) < cfg["last_add_s"]
            or phase_of(_d(t), cfg) not in (EARLY, MIDDLE)):
        return None, "OUTSIDE_OPENING"
    h, l = (UP, DOWN) if qty[UP] > qty[DOWN] else (DOWN, UP)
    gap = qty[h] - qty[l]
    if (pending or limits is None or _d(cap_usd) is None or not fills
            or len(want) != 1 or want[0].get("kind") != "COMPLEMENT"
            or want[0]["side"] != l or want[0].get("post_only") is not True
            or want[0]["qty"] != gap):
        return None, "NEED_FULL_COMPLEMENT"
    if any(sum(q for side, q, _ in fills if side == s) != qty[s]
           or sum(c for side, _, c in fills if side == s) != cost[s] for s in SIDES):
        return None, "LEDGER_MISMATCH"
    lots = [(q, c) for side, q, c in fills if side == h]
    if not lots or any(q <= ZERO or c <= ZERO for q, c in lots):
        return None, "UNKNOWN_COST"
    fee, ceiling = cfg["maker_fee_per_share"], wholepos_ceiling()
    bid, opposite = bid_of(h, book), ask_of(l, book)
    if bid is None or ceiling is None or fee < ZERO:
        return None, "NO_PRICE"
    # Require the incremental lot to fit even at the visible opposite ask.
    # A maker plan is still indicative, and no taker permission is implied.
    px = _cent(min(bid - PREPAIR_OFFSET, min(c/q for q, c in lots) - fee - TICK,
                   ceiling - opposite - 2 * fee, ONE - pair_margin(_d(t), cfg)
                   - want[0]["price"] - 2 * fee))
    if px < TICK:
        return None, "NO_DISCOUNT"
    remaining = PREPAIR_INCREMENT_USD - sum(c for _, c in lots[1:])
    budget = open_worstcase_usd()
    if budget is INVALID:
        return None, "INVALID_OPEN_BUDGET"
    if budget is not None:
        remaining = min(remaining, budget + floor(qty, cost))
    q = _q(min(PREPAIR_CLIP, accum_lot(cfg), gap, cfg["max_imbalance_shares"] - gap,
               remaining / (px + fee)))
    if q < max(cfg["min_qty"], venue_min_qty(cfg, book)):
        return None, "BUDGET_EXHAUSTED"
    building = position_build_on()
    if building:
        q, why = _build_clip(qty, cost, h, l, gap, book, fee, px, q, cfg, lots)
        if q is None:
            return None, why
    add = dict(side=h, qty=q, price=px, kind="EXTEND", post_only=True,
               phase=want[0]["phase"], state=want[0]["state"], prepair=True)
    # No new heavy bid while replacing another one. A resting partial may
    # only survive if its price and remaining size still qualify.
    for side, rem, p in own:
        w = add if side == h else want[0]
        if side not in SIDES or rem <= ZERO or rem > w["qty"] or p != w["price"]:
            return None, "RECONCILE_RESTING"
    if len({s for s, _, _ in own}) != len(own):
        return None, "MULTIPLE_RESTING"

    def fits(orders):
        legs = [(w["side"], w["qty"], w["price"], fee*w["qty"]) for w in orders]
        risk = subset_risk(qty, cost, legs, limits)
        return (sum(cost.values()) + sum(n*p+f for _, n, p, f in legs) <= _d(cap_usd)
                and risk["ok"] and (budget is None or D(risk["worst"]["loss"]) <= budget)
                and set_reserve_ok(qty=qty, cost=cost, pending=legs, fills=fills, cfg=cfg))

    if building:
        # Test the entire conditional maker completion, not just the new clip.
        # It is never submitted here. Recompute from ledger after every fill.
        # The bid used for screening can exceed the actual maker limit.
        # Price the real conditional leg under both existing caps. Require
        # at least one additional affordable tick vs the unextended position.
        future_qty = dict(qty, **{h: qty[h] + q})
        future_cost = dict(cost, **{h: cost[h] + q * (px + fee)})

        def affordable(qs, cs):
            cap, _ = payoff_completion_cap(
                side=l, qty=qs, cost=cs, g=qs[h] - qs[l], fee=fee,
                T=ONE - pair_margin(_d(t), cfg), budget=ZERO, locked=high_water(fills))
            lot = _cent(ceiling - cs[h] / qs[h] - fee)
            return min(cap or ZERO, lot, bid_of(l, book))

        current, future = affordable(qty, cost), affordable(future_qty, future_cost)
        if current < TICK or future < current + TICK:
            return None, "NO_NEW_AFFORDABLE_TICK"
        comp = dict(want[0], qty=gap + q, price=future)
        if not fits([add, comp]):
            return None, "CONDITIONAL_FULL_GAP_RISK"
        add["build"] = {
            "floor_no_completion": str(floor(qty, cost) - q * (px + fee)),
            "floor_if_paired": str(qty[h] + q - sum(cost.values()) - q * (px + fee)
                                   - (gap + q) * (comp["price"] + fee)),
            "old_cap": str(current), "opposite_bid": str(bid_of(l, book)),
            "conditional_bid": str(comp["price"]), "conditional_qty": str(gap + q)}
    if not fits([want[0], add]):
        return None, "SET_RISK"
    ok, why = _wholepos_add_ok(qty=qty, cost=cost, pending=[], side=h, px=px,
                               q=q, fee=fee, book=book, fits=fits, others=want,
                               ceiling=ceiling, stale_s=wholepos_stale_s())
    return (add if ok else None), why


#: WINWIN_SURPLUS_REENTRY_V1 (position cycle, opt-in). The executor's
#: constants of the same names are the source; a test holds the two equal.
REENTRY_UNREADABLE = "REENTRY_UNREADABLE"
REENTRY_QTY = D("0.01")
REENTRY_NEW_RISK_SENDS, REENTRY_LAST_SENT, REENTRY_ABORT_LIMIT = 4, 7, 6
REENTRY_WINDOW_USD = D("0.02")
REENTRY_MAX_CEILING = D("0.98")
REENTRY_MIN_RETAIN = D("0.5")
#: the executor's CYCLE_UNFILLED_REPLACE_LIMIT: a re-entry is refused unless
#: one re-send of an unfilled cancelled order is left for its cover
REENTRY_REPLACE_LIMIT = 2


def reentry_fault(*, n, sent, cap, new_risk_sent, reentry_sent, reentry_stake, aborted,
                  working, qty, cost_incl_fees, crossing_filled, fee_state, t, add_stop_s,
                  replaced, replaces, maker_fee_unstated, side=None, x=None, price=None, fee=None, retain_frac=None,
                  other_ask=None, ceiling=None):
    """None when ONE re-entry may be sent, else the first failing name.

    A re-entry is one new-risk maker order of exactly 0.01 sent after the
    fourth send of the window. It is allowed only from CONFIRMED inventory
    (nothing of ours working) that is balanced and whose fee-inclusive
    settlement floor F = matched quantity - all cost is above zero, priced
    under its own side's average cost and under the all-in pair ceiling,
    and staked at most half of F and 0.02 a window. No reward or rebate is
    read anywhere. `side=None` checks the state only (every row before the
    order's own, and the time). Anything unreadable, and any exception:
    REENTRY_UNREADABLE.

    `replaced` is the window's count of re-sends of an unfilled cancelled
    maker order and `replaces[side]` whether the next maker order on that
    side would be one. The re-entry and the first send of its cover spend
    `replaces[UP] + replaces[DOWN]` of them whichever side the re-entry is
    on; one more must be left to re-send the cover (REENTRY_REPLACE_RESERVE).
    `maker_fee_unstated` is the number of filled maker orders of the window
    whose commission no terminal venue read has stated: the floor is not
    confirmed while it is not zero (REENTRY_FEE_UNVERIFIED)."""
    try:
        def whole(v):
            if type(v) is not int or v < 0:
                raise ValueError(v)
            return v
        n, sent, cap, new_risk_sent, reentry_sent, aborted, working = map(
            whole, (n, sent, cap, new_risk_sent, reentry_sent, aborted, working))
        replaced, maker_fee_unstated = whole(replaced), whole(maker_fee_unstated)
        if any(type(replaces[s]) is not bool for s in SIDES):
            return REENTRY_UNREADABLE
        resends = replaced + sum(1 for s in SIDES if replaces[s])
        used, t, stop = _d(reentry_stake), _d(t), _d(add_stop_s)
        q = {s: _d(qty[s]) for s in SIDES}
        c = {s: _d(cost_incl_fees[s]) for s in SIDES}
        if (None in (used, t, stop) or used < ZERO or type(crossing_filled) is not bool
                or not isinstance(fee_state, str) or None in q.values() or None in c.values()
                or min(q.values()) < ZERO or min(c.values()) < ZERO):
            return REENTRY_UNREADABLE
        order = None
        if side is not None:
            order = [_d(v) for v in (x, price, fee, retain_frac, other_ask, ceiling)]
            if side not in SIDES or None in order or order[2] < ZERO or order[0] <= ZERO:
                return REENTRY_UNREADABLE
        if n not in (1, 2):
            return "REENTRY_SETTING_INVALID"
        if cap != 4 or sent < cap:
            return "REENTRY_NOT_PAST_FOURTH"
        if sent > REENTRY_LAST_SENT:
            return "REENTRY_SEND_RESERVE"
        if reentry_sent >= n:
            return "REENTRY_LIMIT"
        if new_risk_sent >= REENTRY_NEW_RISK_SENDS:
            return "REENTRY_NEW_RISK_LIMIT"
        if aborted >= REENTRY_ABORT_LIMIT:
            return "REENTRY_ABORT_LIMIT"
        if resends >= REENTRY_REPLACE_LIMIT:
            return "REENTRY_REPLACE_RESERVE"
        if working != 0:
            return "REENTRY_WORKING_ORDER"
        if crossing_filled is not False:
            return "REENTRY_AFTER_CROSSING"
        if fee_state not in ("NONE", "VERIFIED") or maker_fee_unstated != 0:
            return "REENTRY_FEE_UNVERIFIED"
        if not q[UP] == q[DOWN] > ZERO:
            return "REENTRY_NOT_BALANCED"
        surplus = q[UP] - (c[UP] + c[DOWN])
        if not surplus > ZERO:
            return "REENTRY_NOT_WINWIN"
        if order is not None:
            x, price, fee, retain_frac, other_ask, ceiling = order
            if x != REENTRY_QTY:
                return "REENTRY_QTY"
            if (not ZERO < price < ONE or price != _cent(price)
                    or price > c[side] / q[side] - TICK - fee / x):
                return "REENTRY_PRICE"
            if (not ZERO < other_ask < ONE or ceiling > REENTRY_MAX_CEILING
                    or price + other_ask + 2 * fee / x > ceiling):
                return "REENTRY_PAIR_CEILING"
            stake = x * price + fee
            if stake > (ONE - max(retain_frac, REENTRY_MIN_RETAIN)) * surplus:
                return "REENTRY_STAKE"
            if used + stake > REENTRY_WINDOW_USD:
                return "REENTRY_WINDOW_BUDGET"
        if not ZERO <= t < stop:
            return "REENTRY_LATE"
        return None
    except Exception:                                          # noqa: BLE001
        return REENTRY_UNREADABLE


def position_cycle(*, qty, cost, pending, own, confirmed, fills, book, t, cfg, limits,
                   cap, peak, fees, slots, unsettled, stable, recovered=False,
                   reduce_left=None, replace_left=None, replaces=(), no_new_risk=False,
                   reentry=None):
    """Reprice and replenish the existing two-sided maker set after a fill.

    Only the actual open quantity is backed. A posted hedge has zero
    guaranteed payout. No initial pair or reconstructed lot is required.

    `reentry` (None = absent, the code below exactly as without it): the
    executor found the window past its fourth send and the confirmed position
    eligible for ONE re-entry (`reentry_fault`). Then at most one order of
    `reentry["qty"]` is proposed, from a balanced position with nothing
    resting, staked within `reentry["floor"]` and `reentry["stake_left"]`.
    """
    from src import l5_btc5m_inventory_first as IF
    t = _d(t)
    tr = {"policy": "POSITION_CYCLE", "floor": str(floor(qty, cost)),
          "confirmed_payoffs": {s: str(v) for s, v in payoffs(qty, cost).items()}}

    def result(orders, why, **extra):
        return orders, dict(tr, why=why, **extra)

    if not stable or not book or bid_of(UP, book) is None:
        return result([], "FRESH_STABLE_BOOK_REQUIRED")
    if any(bid_of(s, book) != _cent(bid_of(s, book)) for s in SIDES):
        return result([], "OFF_TICK_BOOK")
    if unsettled or pending:
        return result([], "OTHER_OR_UNCONFIRMED_ORDER")
    # 270 is the runner's existing stop (30 s before the end), not a setting.
    if t is None or t < ZERO or t >= min(cfg["complete_until_s"], D(270)):
        return result([], "CUTOFF")
    if (not two_sided(cfg) or cfg["mode"] != "PCT" or cfg["retain_frac"] < D(".5")
            or not limits or cap is None or cap <= 0 or len(own) != len({o[0] for o in own})
            or any(sum(q for side, q, _ in fills if side == s) != qty[s]
                   or sum(c for side, _, c in fills if side == s) != cost[s]
                   or min(cost[s], qty[s]) < 0 for s in SIDES)):
        return result([], "INVALID_LEDGER_OR_CONFIG")
    ceiling = IF.complement_ceiling(cfg, lot_complement_ceiling())
    if ceiling is None:
        return result([], "NO_CEILING")
    lim = bound_limits(limits)
    cash = min(cap, lim["exposure_usd"]) - sum(cost.values())
    clip = min(cfg["add_qty"], cfg["max_imbalance_shares"], D(".50"))
    # The existing cutoff for new risk: the earlier of the two parameters.
    late = t >= min(cfg["last_add_s"], cfg["late_from_s"])
    # None (a direct caller) leaves both budgets to the executor's checks.
    # `replaces`: sides whose latest order was cancelled without a fill, so
    # that a new bid there is a re-send and spends the replacement budget.
    no_replace = replace_left is not None and replace_left <= 0
    no_reduce = reduce_left is not None and reduce_left <= 0
    now_floor = floor(qty, cost)
    anchor = max(peak, high_water(fills) or ZERO, ZERO)
    required = max(-min(lim["window_loss_usd"], lim["unmatched_usd"], cfg["seed_downside_usd"]),
                   min(now_floor, anchor * cfg["retain_frac"]) if anchor > 0 else -ONE)
    # S03/S08. The opening IOC's loss allowance never funds maker risk.
    # Following any confirmed IOC fill, even a partial, protect the current
    # floor until surplus exists. A gap reduction may still improve it.
    if recovered and now_floor <= ZERO:
        required = max(required, now_floor)
    tr["recovered"] = recovered
    tr.update(retained=str(required), peak=str(anchor), room=str(cash), slots=slots)
    rest = {s: (q,p) for s,q,p in own}
    if any(s not in SIDES or q <= 0 or p is None or not 0 < p < 1 for s,q,p in own):
        return result([], "BAD_RESTING_ORDER")

    def fee(q):
        return IF.order_fee(q, *fees)

    def cover_fee_ceiling(q):
        # The entire stated commission can be charged on the first 0.01.
        return ONE - fee(q) / TICK

    def order(s, q, px, kind, **kw):
        return dict(side=s, qty=q, price=px, kind=kind, post_only=True, **kw)

    def safe(want):
        # A first partial can carry the entire fee. Check both outcomes
        # against the least favourable simultaneous combination of fills.
        legs = [(w["side"], w["qty"], w["price"], fee(w["qty"])) for w in want]
        if len({s for s, *_ in legs}) != len(legs) or sum(q*p+a for _,q,p,a in legs) > cash:
            return False
        worst = payoffs(qty, cost)
        for s,q,p,a in legs:
            other = DOWN if s == UP else UP
            if (not max(cfg["min_qty"], TICK) <= q <= clip or _q(q) != q
                    or p != _cent(p) or not ZERO < p < ONE or q + qty[s] - qty[other] >
                    cfg["max_imbalance_shares"] or q*(ONE-p) <= a):
                return False
            worst[s] += min(ZERO, TICK * (ONE-p) - a)
            worst[other] -= q*p + a
        if min(worst.values()) < required:
            return False
        if not set_reserve_ok(qty=qty, cost=cost, pending=legs, fills=fills, cfg=cfg):
            return False
        return subset_risk(qty, cost, legs, limits)["ok"]

    # Even the cheapest legal bid fails the minimum-fill check for every
    # cover size if the smallest fee exceeds 0.01 * 0.99. Check before an
    # opening or replenishment, including newly reported commission.
    if qty[UP] == qty[DOWN] and cover_fee_ceiling(max(cfg["min_qty"], TICK)) < TICK:
        return result([], "NO_MAKER_COVER_AFTER_FEE")

    re_floor = re_left = re_keep = None
    if reentry is not None:
        try:
            re_floor, re_left = _d(reentry["floor"]), _d(reentry["stake_left"])
            re_keep = max(cfg["retain_frac"], _d(reentry.get("retain", REENTRY_MIN_RETAIN)),
                          REENTRY_MIN_RETAIN)
            readable = (_d(reentry["qty"]) == REENTRY_QTY and re_floor is not None
                        and re_left is not None)
        except Exception:                                      # noqa: BLE001
            readable = False
        if not readable:
            return result([], REENTRY_UNREADABLE)
        if qty[UP] != qty[DOWN] or qty[UP] <= ZERO or own:
            return result([], "REENTRY_NOT_BALANCED")
        if now_floor <= ZERO or re_floor <= ZERO:
            return result([], "REENTRY_NOT_WINWIN")
        re_floor = min(re_floor, now_floor)

    if not any(qty.values()):
        if late or t >= cfg["seed_until_s"] or (not own and slots < 2):
            return result([], "OPENING_CLOSED")
        # S01: the cycle's opening goes through the same OPEN_2S executor
        # and coordinated pre-validation, but never shades deeply away
        # from the touch. The dynamic pair margin remains the preference;
        # the existing fee-inclusive seed/completion ceiling remains the
        # absolute price bound. This is a cycle-only policy change, not a
        # change to a safety limit or to any other selector.
        q = open_qty()
        if (not isinstance(q, D) or q != _q(q) or not cfg["min_qty"] <= q <= clip
                or not open_qty_strict()):
            return result([], "OPENING_SIZE_INVALID")
        target = min(ceiling, ONE - pair_margin(t, cfg))
        bids = {s: bid_of(s, book) for s in SIDES}
        asks = {s: ask_of(s, book) for s in SIDES}
        depth = {UP: _d(book.get("bid_shares")), DOWN: _d(book.get("ask_shares"))}
        choices = {s: [p for p in (bids[s]-TICK, bids[s], bids[s]+TICK)
                       if ZERO < p < asks[s] and
                       (p <= bids[s] or (depth[s] is not None and depth[s] > ZERO))]
                   for s in SIDES}
        if replace_left is not None and replace_left < max(1, len(rest)):
            # Not enough re-pricing budget for the resting set: a resting
            # opening bid stays where it is or is withdrawn, never re-sent.
            choices = {s: ([rest[s][1]] if s in rest and rest[s][0] == q
                           and ZERO < rest[s][1] < asks[s] else choices[s])
                       for s in SIDES}
        ranked = []
        ph = phase_of(t, cfg)
        for up in choices[UP]:
            for down in choices[DOWN]:
                px = {UP: up, DOWN: down}
                pair = up + down + 2*fee(q)/q
                if pair > ceiling:
                    continue
                opening = [order(s, q, px[s], "OPEN_2S", state=SEEDING, phase=ph) for s in SIDES]
                kept = sum(rest.get(s) == (q, px[s]) for s in SIDES)
                resend = sum(1 for s in SIDES if rest.get(s) != (q, px[s])
                             and (s in rest or s in replaces))
                if (2-kept > slots or not safe(opening)
                        or (replace_left is not None and resend > replace_left)):
                    continue
                offsets = {s: (px[s]-bids[s])/TICK for s in SIDES}
                # A still-admissible resting bid preserves queue position.
                # Within the preferred margin, maximize the worse side's
                # competitiveness, then total competitiveness; use actual
                # visible queue as a tie-break only, not a fill forecast.
                # If the preferred margin cannot be achieved competitively,
                # minimize pair cost, rather than paying up to the ceiling.
                fit = pair <= target
                queue = sum(offsets[s]*max(depth[s] or ZERO, ZERO) for s in SIDES)
                rank = (fit, kept, ZERO if fit else -pair,
                        min(offsets.values()), sum(offsets.values()),
                        -max(px.values()), queue, -pair)
                ranked.append((rank, opening, pair, offsets))
        if not ranked:
            return result([], "NO_COMPETITIVE_OPENING_WITHIN_LIMITS",
                          opening_target=str(target), opening_ceiling=str(ceiling))
        _, opening, pair, offsets = max(ranked, key=lambda r: r[0])
        return result(opening, "OK", phase=ph, two_sided=True, pair_target=str(target),
                      opening_competitive={
                          "placement": {s: ("INSIDE" if offsets[s] > 0 else
                                            "AT_BID" if offsets[s] == 0 else "BELOW_BID")
                                        for s in SIDES},
                          "all_in_pair": str(pair), "ceiling": str(ceiling),
                          "preferred_margin_met": pair <= target,
                          "queue_proxy": {s: None if depth[s] is None else str(depth[s])
                                          for s in SIDES}})

    heavy, light = (UP, DOWN) if qty[UP] >= qty[DOWN] else (DOWN, UP)
    gap = qty[heavy] - qty[light]
    tr.update(gap=str(gap), heavy=heavy if gap else None)
    wanted = []
    if gap:
        # Never quote above the all-in ceiling. A lower-priced hedge
        # working far behind a rising book is replaced by exact ID.
        target = None
        current = rest.get(light)
        for lots in range(int(min(gap, clip) / TICK), 0, -1):
            n = lots * TICK
            allowed = _cent(min(ceiling - cost[heavy]/qty[heavy] - fee(n)/n,
                                (cash-fee(n))/n, cover_fee_ceiling(n)))
            if allowed < TICK or n < cfg["min_qty"] or TICK*(ONE-allowed) < fee(n):
                continue
            best = min(bid_of(light,book), allowed)
            if current and current[0] == n and current[1] <= allowed:
                # Never cancel a possibly marketable bid to send a lower one.
                best = max(best, current[1])
                if no_replace or no_reduce:
                    best = current[1]      # no budget to re-price: it stays
            elif no_reduce or (no_replace and (current or light in replaces)):
                continue                   # nothing new can be sent
            if best < TICK:
                continue
            cover = order(light, n, best, "COMPLEMENT", position_bid=True, prepair_cover=True)
            if not safe([cover]):
                continue
            wanted.append(cover)
            target = allowed
            tr.update(working=str(current[1]) if current else None, hedge_limit=str(best),
                      hedge_ceiling=str(allowed), hedge_qty=str(n),
                      floor_if_hedged=str(now_floor + n*(ONE-best) - fee(n)))
            break
        if not wanted:
            return result([], "REDUCING_BUDGET_SPENT" if no_reduce
                          else "REPLACEMENT_BUDGET_SPENT" if no_replace
                          else "NO_ADMISSIBLE_REDUCTION")
        if recovered and now_floor <= ZERO:
            return result(wanted, "RECOVERY_REDUCE_ONLY")
        if late or n < gap or (light, n, best) not in confirmed:
            return result(wanted, "REDUCE_ONLY" if late else "AWAIT_CONFIRMED_COVER")
        if gap >= cfg["max_imbalance_shares"]:
            return result(wanted, "IMBALANCE_LIMIT")
    elif late or now_floor <= ZERO:
        return result([], "NO_SPENDABLE_SURPLUS")
    if no_new_risk:
        # The crossing order's commission is unverified or above its
        # reserve: only the cover (if any) stays wanted, so a resting bid
        # that adds risk is withdrawn and none is sent.
        return result(wanted, "RECOVERY_FEE_STOP")

    def keeps_cover_profit(x, px, charge):
        # A cover can fill before a pending add can be cancelled. Include
        # every cent-share prefix of both orders at their reserved prices.
        # At any prefix with a positive floor, the remaining add alone
        # must leave the retained fraction, even if the cover stops there.
        if not gap:
            return True
        for step in range(1, int(gap/TICK)+1):
            covered = now_floor + step*TICK*(ONE-best) - fee(n)
            if covered <= 0:
                continue
            if covered - (x*px+charge) < covered * cfg["retain_frac"]:
                return False
        return True

    # A balanced position can fund a new bid on either side. With a
    # deficit, require confirmed backing and a better full-gap price.
    candidates = []
    # A new bid can need a cover later. Keep reducing sends for it.
    if reduce_left is not None and reduce_left < 2:
        return result(wanted, "WORK_COVER" if gap else "RETAIN_SURPLUS",
                      reducing_budget_low=True)
    for side in ([heavy] if gap else SIDES):
        other = DOWN if side == UP else UP
        held = rest.get(side)
        free = cfg["max_imbalance_shares"] - gap
        if qty[side] <= 0 or (slots < 1 and not held):
            continue
        if not held and no_replace and side in replaces:
            continue
        max_add = min(free, clip/5, held[0] if held else clip)
        if reentry is not None:
            max_add = min(max_add, REENTRY_QTY)        # exactly one lot
        for lots in range(int(max_add/TICK), 0, -1):
            x = lots*TICK
            charge = fee(x)
            # Do not underwrite a new speculative clip from an imagined
            # reversal. The opposite quote is a price bound only.
            price_limit = _cent(min(cost[side]/qty[side] - TICK - charge/x,
                                    ceiling - ask_of(other,book) - (charge+fee(x))/x))
            px = min(bid_of(side,book), price_limit)
            if held:
                if held[0] != x or held[1] > price_limit:
                    continue
                px = held[1]
            if px < TICK or x < cfg["min_qty"]:
                continue
            paid = px*x + charge
            if reentry is not None and (x != REENTRY_QTY or paid > (ONE - re_keep) * re_floor
                                        or paid > re_left):
                # the executor's own stake test (`reentry_fault`), so the
                # two cannot disagree where the observed peak lags the floor
                continue
            if not keeps_cover_profit(x, px, charge):
                continue
            future_gap = gap+x
            avg = (cost[side]+paid)/(qty[side]+x)
            affordable = _cent(min(ceiling-avg-fee(future_gap)/future_gap,
                                   (cash-paid-fee(future_gap))/future_gap))
            if affordable < TICK or (gap and affordable <= target):
                continue
            if gap and affordable < best:
                continue
            w = order(side,x,px,"EXTEND", **{"class": "PREPAIR" if gap else "SURPLUS",
                                             "prepair_add": bool(gap)})
            if reentry is not None:
                w["reentry"] = True
            if safe(wanted + [w]):
                candidates.append((bool(held), x, cost[side]/qty[side]-px, side, w, affordable))
                break
    if reentry is not None:
        # One order only: never the two-sided surplus set.
        if not candidates:
            return result([], "RETAIN_SURPLUS")
        _, _, _, side, extra, improved = max(candidates, key=lambda a: a[:4])
        return result([extra], "WINWIN_REENTRY", add_side=side, next_ceiling=str(improved))
    if not gap and len(candidates) == 2:
        # The two orders share inventory but either can fill alone. Keep a
        # matched quantity so a complete execution cannot flip the imbalance.
        legs = [c[4] for c in candidates]
        needed = sum(w["side"] not in rest for w in legs)
        # Avoid spending a scarce send on a second quote further from
        # the touch than the whole initial pair discount. Preserve existing
        # queue positions and leave capacity to cover and replenish.
        competitive = all(w["side"] in rest or
                          bid_of(w["side"], book)-w["price"] <= cfg["pair_margin_early"]
                          for w in legs)
        # A fresh two-sided extension consumes two tickets even if only
        # one leg fills. Before the final minute keep two tickets for
        # a cover/replenish cycle, if available. A still-valid resting
        # set costs no new tickets; never block a proven reduction.
        # This changes priority, not the approved send or exposure caps.
        budget_for_pair = (needed <= slots and
                           (needed == 0 or slots-needed >= 2))
        if (budget_for_pair and competitive and legs[0]["qty"] == legs[1]["qty"]
                and sum(w["price"] + fee(w["qty"])/w["qty"] for w in legs) <= ceiling
                and safe(legs)):
            return result(legs, "SURPLUS_BOTH")
    if candidates:
        _, _, _, side, extra, improved = max(candidates, key=lambda a: a[:4])
        return result(wanted + [extra], "COVERED_ADD" if gap else "SURPLUS_ADD",
                      add_side=side, next_ceiling=str(improved))
    return result(wanted, "WORK_COVER" if gap else "RETAIN_SURPLUS")
