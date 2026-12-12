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
            "maker_fee_per_share": D("0"), "min_qty": D("0.01")}
BOUNDS = {"seed_qty": (ZERO, D("10")), "seed_offset_ticks": (ZERO, D("20")), "seed_max_pair": (D("0.5"), ONE),
          "seed_until_s": (ZERO, D("300")), "seed_downside_usd": (ZERO, D("2")), "swing": (ZERO, D("0.5")),
          "add_qty": (ZERO, D("10")), "retain_frac": (ZERO, ONE), "downside_usd": (ZERO, D("2")),
          "last_add_s": (ZERO, D("300")), "maker_fee_per_share": (ZERO, D("0.05")), "min_qty": (ZERO, ONE)}


def on(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENV) or "").strip() == "ON"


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
            if k not in DEFAULTS or isinstance(v, bool):
                return INVALID
            if k == "mode":
                if v not in MODES:
                    return INVALID
                out[k] = v
                continue
            x = D(str(v))
            lo, hi = BOUNDS[k]
            if not x.is_finite() or not lo <= x <= hi:
                return INVALID
            out[k] = x
    except (ValueError, InvalidOperation, TypeError):
        return INVALID
    return out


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
    if t >= cfg["last_add_s"]:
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
            "n_reserved": len(pending), "max_qty": mq, "mode": cfg["mode"]}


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
