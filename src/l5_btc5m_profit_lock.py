"""BTC5m profit lock: a retained-floor guard on adds (pure; stdlib only; no I/O).

DEFAULT OFF. Only `L5_BTC5M_PROFIT_LOCK=ON` makes the executor call `gate()`; unset or any other value and the
executor never imports this module: every decision, order and report is byte-identical to before.

It never creates an order, never changes a price or size and never relaxes a cap. It can only REFUSE a PLACE the
unchanged baseline controller already decided (opening, extend and completion logic are untouched). Cancels are
never gated.

STATE (all side prices in [0, 1]; a share pays 1 if its side wins):

    payoff_o   = qty_o - (cost_UP + cost_DOWN + fees)           settlement P&L if outcome o wins, filled inventory
    reserve_o  = sum over outstanding orders k of min(0, v_k,o)  v_k,o = q_k*[side_k == o] - q_k*px_k - fee_k
    floor      = min_o (payoff_o + reserve_o)

  The reservation takes, per outcome, the worst of each outstanding order filling or not (every order whose fill
  would hurt outcome o is assumed filled at once): resting, cancel-in-flight (a cancel can lose the race) and
  UNCERTAIN orders all count, so budget held by a resting order is never spent twice.

HIGH-WATER. hw = max(0, max over the fill-ordered prefixes of our own filled orders of the filled floor).  It is
derived only from the durable ledger, so a restart rebuilds exactly the same value. Since every reserved floor is
<= the filled floor at the same instant, this is never below the high-water of the reserved floor (stricter).

RULE (only once hw > 0, i.e. a positive locked net was reached; before that the gate passes everything, so a
window that never locks behaves exactly like the baseline):

  1. floor_after >= retain_frac * hw (else PROFIT_LOCK_FLOOR), floor_after = the candidate FILLED, every other
     outstanding order at its worst case. A partial fill lies between floor_before and floor_after (linear), and
     once placed the candidate is itself reserved at its worst case for every later add.
  2. marginal justification: either the candidate raises the reserved floor (a complementary add), or its expected
     value at the book mid is positive net of fees: q*(mid_s - px) - fee > q*min_edge   (else PROFIT_LOCK_NO_EDGE)

FAIL CLOSED: unreadable params, unreadable/halted ledger, an UNCERTAIN order in the market, unreadable inventory
or a candidate that cannot be valued -> the add is refused (PROFIT_LOCK_STATE_UNKNOWN / _PARAMS_INVALID).

No accumulation rule is established by settled evidence; this is a guard under test, not a validated rule.
"""
import json
import os
from decimal import Decimal as D, InvalidOperation

ENV = "L5_BTC5M_PROFIT_LOCK"
PARAMS_ENV = "L5_BTC5M_PROFIT_LOCK_PARAMS"
UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
ZERO, ONE = D("0"), D("1")
INVALID = "INVALID"
DEFAULTS = {"retain_frac": D("1.0"), "min_edge_per_share": D("0"),
            "maker_fee_per_share": D("0"), "taker_fee_coef": D("0.11")}
BOUNDS = {"retain_frac": (ZERO, ONE), "min_edge_per_share": (ZERO, D("0.2")),
          "maker_fee_per_share": (ZERO, D("0.05")), "taker_fee_coef": (ZERO, D("0.5"))}
#: the retain fractions under test; no live selection is made automatically
TEST_RETAIN_FRACS = (D("0.5"), D("0.75"), D("0.9"), D("1.0"))

R_FLOOR = "PROFIT_LOCK_FLOOR"
R_EDGE = "PROFIT_LOCK_NO_EDGE"
R_STATE = "PROFIT_LOCK_STATE_UNKNOWN"
R_PARAMS = "PROFIT_LOCK_PARAMS_INVALID"


def on(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENV) or "").strip() == "ON"


#: LIVE A/B/C ROTATION (default OFF). `L5_BTC5M_PROFIT_ABC=ROTATE` picks the arm per window from the slot alone
#: (5-minute index since 00:00Z, from the slug), so a restart recovers the same arm:
#:   index % 3 == 0 -> A  baseline: no veto, no accumulation (whatever L5_BTC5M_PROFIT_LOCK/_ACCUM say)
#:   index % 3 == 1 -> B  veto at retain_frac 1.0
#:   index % 3 == 2 -> C  veto at retain_frac 1.0 + accumulation with upside_spend 0 (FLOOR_RAISING only)
#: An unparseable slug -> A. Under ROTATE, retain_frac is FORCED to 1.0 and UPSIDE_SPEND is refused in code in
#: every arm (not only through params). Any other value -> OFF: nothing reported, byte-identical.
ABC_ENV = "L5_BTC5M_PROFIT_ABC"
ABC_RETAIN = ONE
ABC_ARMS = ("A", "B", "C")


def abc_mode(env=None) -> str:
    env = os.environ if env is None else env
    return "ROTATE" if (env.get(ABC_ENV) or "").strip() == "ROTATE" else "OFF"


def abc_arm(market_index, env=None):
    """{"mode", "arm", "lock", "accum", ...}: a pure function of the window index (and the env flag)."""
    if abc_mode(env) != "ROTATE":
        return {"mode": "OFF", "arm": None, "lock": False, "accum": False}
    if not isinstance(market_index, int) or isinstance(market_index, bool) or market_index < 0:
        return {"mode": "ROTATE", "arm": "A", "lock": False, "accum": False, "why": "SLUG_UNPARSEABLE"}
    a = ABC_ARMS[market_index % 3]
    return {"mode": "ROTATE", "arm": a, "lock": a in ("B", "C"), "accum": a == "C",
            "window_index": market_index, "retain_frac": str(ABC_RETAIN), "upside_spend": "0"}


def abc_lock_cfg(cfg):
    """The lock config under ROTATE: retain_frac forced to 1.0 (INVALID stays INVALID: fail closed)."""
    if cfg == INVALID or not isinstance(cfg, dict):
        return INVALID
    return dict(cfg, retain_frac=ABC_RETAIN)


def config(env=None):
    """dict of Decimals, or INVALID (fail closed). Unset params -> DEFAULTS."""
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


def payoff(qty, cost):
    """{o: qty_o - total cost} ; cost already includes fees."""
    tot = cost[UP] + cost[DOWN]
    return {o: qty[o] - tot for o in SIDES}


def contrib(side, q, px, fee):
    """settlement value per outcome of one order filling completely"""
    return {o: (q if side == o else ZERO) - q * px - fee for o in SIDES}


def floor(qty, cost, pending=()):
    """min over outcomes of filled payoff plus the worst-case reservation of `pending` [(side, q, px, fee)]."""
    p = payoff(qty, cost)
    for side, q, px, fee in pending:
        c = contrib(side, q, px, fee)
        for o in SIDES:
            p[o] += min(ZERO, c[o])
    return min(p.values())


def high_water(fills):
    """fills: [(side, qty, cost_incl_fee)] in fill order -> max(0, max prefix filled floor)."""
    qty = {UP: ZERO, DOWN: ZERO}
    cost = {UP: ZERO, DOWN: ZERO}
    hw = ZERO
    for side, q, c in fills:
        qty[side] += q
        cost[side] += c
        hw = max(hw, floor(qty, cost))
    return hw


def order_fee(q, px, post_only, cfg):
    if post_only is False:
        return cfg["taker_fee_coef"] * q * px * (ONE - px)
    return cfg["maker_fee_per_share"] * q


def mid(side, book):
    if not isinstance(book, dict):
        try:
            book = dict(book)
        except Exception:                                          # noqa: BLE001
            return None
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None
    m = (b + a) / 2
    return m if side == UP else ONE - m


TICK = D("0.01")


def outcome_payoffs(qty, cost, pending=()):
    """{o: filled payoff + worst-case reservation} -- the per-outcome vector whose min is `floor`."""
    p = payoff(qty, cost)
    for side, q, px, fee in pending:
        c = contrib(side, q, px, fee)
        for o in SIDES:
            p[o] += min(ZERO, c[o])
    return p


def bid_of(side, book):
    """The executable maker price on `side` (its best bid): UP bid, or 1 - UP ask for DOWN."""
    if not isinstance(book, dict):
        return None
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None
    return b if side == UP else ONE - a


def complement_target(*, qty, cost, pending, book, cfg, need=ZERO, max_downside_usd=None):
    """REPORTING ONLY: the complementary add implied by the ACTUAL state (no midpoint, no 50c, no ladder).

    The light side is the outcome with the LOWER reserved payoff (not the favourite, not the cheaper side).
    Buying q = gap = p_heavy - p_light shares of it at px (fee f/share) equalizes the two outcomes at
    p_heavy - gap*(px + f); so the highest price that still leaves floor > need is
        px_max = (p_heavy - need) / gap - f            (derived from lot costs, fees and the reservation)
    price  = min(px_max - (tick if equality), executable bid on the light side)   maker, never crosses
    qty    = min(gap, max_downside_usd / (price + f))    sized by dollar downside (the light outcome losing)
    None-valued `price` with why=NO_PROFITABLE_COMPLEMENT when px_max < 0.01 (or no readable bid)."""
    if cfg == INVALID or not isinstance(cfg, dict):
        return {"why": R_PARAMS}
    p = outcome_payoffs(qty, cost, pending)
    light = UP if p[UP] < p[DOWN] else DOWN if p[DOWN] < p[UP] else None
    if light is None:
        return {"why": "BALANCED", "payoffs": {o: str(v) for o, v in p.items()}}
    heavy = DOWN if light == UP else UP
    gap = p[heavy] - p[light]
    f = cfg["maker_fee_per_share"]
    px_max = (p[heavy] - need) / gap - f
    out = {"light": light, "gap_shares": str(gap), "px_max": str(px_max),
           "payoffs": {o: str(v) for o, v in p.items()}}
    bid = bid_of(light, book)
    if bid is None:
        out["why"] = "BOOK_UNREADABLE"
        return out
    px = min(px_max, bid, ONE - TICK)
    px = (px / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK
    if p[heavy] - gap * (px + f) <= need:
        px -= TICK
    if px < TICK:
        out["why"] = "NO_PROFITABLE_COMPLEMENT"
        return out
    q = gap
    if max_downside_usd is not None:
        q = min(q, max(ZERO, D(str(max_downside_usd))) / (px + f))
    after = dict(p)
    after[light] += q * (ONE - px - f)
    after[heavy] -= q * (px + f)
    m = mid(light, book)
    out.update(why="OK", price=str(px), qty=str(q), floor_after=str(min(after.values())),
               ev=None if m is None else str(q * (m - px) - q * f))
    return out


def gate(*, qty, cost, fills, pending, candidate, book, cfg):
    """(ok, reason or None, detail). qty/cost: {side: Decimal} filled inventory with fees in cost.
    fills: fill-ordered [(side, qty, cost)]. pending: [(side, q, px, fee)] every outstanding order.
    candidate: (side, q, px, fee)."""
    if cfg == INVALID or not isinstance(cfg, dict):
        return False, R_PARAMS, {}
    side, q, px, fee = candidate
    if side not in SIDES or q is None or px is None or fee is None or q <= 0 or not ZERO < px < ONE:
        return False, R_STATE, {"why": "CANDIDATE_UNREADABLE"}
    hw = high_water(fills)
    f0 = floor(qty, cost, pending)
    #: the candidate is valued FILLED (outstanding orders still at their worst case). Settlement value is linear
    #: in the filled fraction, so the floor over any partial fill is >= min(f0, f1): f1 bounds the add.
    c = contrib(side, q, px, fee)
    p = payoff(qty, cost)
    for ps, pq, ppx, pf in pending:
        pc = contrib(ps, pq, ppx, pf)
        for o in SIDES:
            p[o] += min(ZERO, pc[o])
    f1 = min(p[o] + c[o] for o in SIDES)
    det = {"hw": str(hw), "floor_before": str(f0), "floor_after": str(f1),
           "retain_frac": str(cfg["retain_frac"]), "locked": hw > 0}
    if hw <= 0:
        return True, None, det                 # never locked: baseline behaviour exactly
    need = cfg["retain_frac"] * hw
    det["required_floor"] = str(need)
    if f1 < need:
        return False, R_FLOOR, det
    if f1 > f0:
        det["justified"] = "RAISES_FLOOR"
        return True, None, det
    m = mid(side, book)
    if m is None:
        det["why"] = "MID_UNREADABLE"
        return False, R_EDGE, det
    ev = q * (m - px) - fee
    det["ev"] = str(ev)
    if ev <= q * cfg["min_edge_per_share"]:
        return False, R_EDGE, det
    det["justified"] = "POSITIVE_EV"
    return True, None, det
