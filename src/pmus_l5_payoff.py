"""L5 PAYOFF: two-outcome inventory economics for the L5 brain (pure).

Engine flag PMUS_L5_PAYOFF=1 (default OFF). Issue #251, 3 Dec 2026.

WHAT IT ANSWERS. For one market holding YES and NO inventory, what is the
P&L if YES settles and if NO settles, and how many more contracts of a side
is it worth buying at a given price, counting what the position already
holds? The existing controller judges a bid in isolation (conservative fair
- price >= min edge) and pairs on `price + held-side average <= PAIR_CAP`;
neither sees the two settlement outcomes, so it can average down blindly,
keep hedging a position that is already locked in profit, or buy an
expensive hedge that gives up more expected value than it removes risk.

ACCOUNTING (exact, the engine's own book). The engine keeps, per side, the
contracts held `pos[s]` and the net cash paid `cost[s]`; a SELL fill takes
its proceeds off `cost[s]` (Engine._record_fill), so realized exits are
already inside `cost`. With C = cost[YES] + cost[NO] + fees:

    P&L if YES settles = pos[YES] - C          P&L if NO settles = pos[NO] - C

PMUS NETTING. The venue nets YES against NO in one market (its position is
signed), so holding y YES and n NO is venue position y - n plus cash. The
two outcome numbers above are identical under netting: a contract pair
pays $1 either way, whether the venue nets it now or at settlement. Buying
NO at p while net long YES is, at the venue, selling YES at 1 - p; the
payoff, the fee formula (theta * p * (1 - p), symmetric) and these
functions agree. So a "realized exit" of the over-weight side is expressed
as a BUY of the other side; nothing here needs (or sends) a SELL.

THE OBJECTIVE. For a BUY of q contracts of side s at price p, conservative
per-contract edge e (the engine's `best_bid_admit` net: conservative fair
- p - fee - adverse-selection haircut + VERIFIED reward only, minus the
extra payoff haircut) and the outcomes after the trade O_yes(q), O_no(q):

    J(q) = q * e  +  risk * min(O_yes(q), O_no(q))

i.e. conservative expected value plus a weight on the WORST settled
outcome (mean / worst-case). With risk = 0 it is pure conservative EV.
Consequences (all tested):
  - buying the SHORT side (the outcome currently worse) up to equalisation
    raises the worst outcome at rate (1 - p) per contract, so an
    inexpensive hedge / lock passes even at a small negative edge, and at
    zero edge the plan equalises the outcomes; beyond equalisation it only
    adds exposure;
  - adding to the HEAVY side lowers the worst outcome by p per contract
    and must out-earn risk * p -- no blind averaging down, no concentration
    for a sliver of edge. The OPENING clip of a flat market is judged at
    open_risk (default 0: the engine's own admission decides it), so the
    weight manages inventory and does not simply stop trading;
  - a hedge whose conservative edge is below -hedge_max_cost per contract
    is refused whatever risk it removes (no unnecessary hedging), and a
    negative-edge buy is never sized past equalisation;
  - PROFIT PROTECTION: once both outcomes are >= 0 (locked), a buy may not
    take the worse outcome below keep * the locked amount;
  - reward enters ONLY through e, i.e. as the engine's verified incremental
    reward (0 today). Projected / pending / skipped rewards never count.

J is concave in q (linear EV plus a minimum of linear functions) and the profit floor
is an interval in q, so the optimum is at 0, the size cap or one of the
breakpoints (equalisation, zero crossing, the floor); those are evaluated
exactly, fee included. The caller can only use the answer to SHRINK or
DROP an order the engine already admitted: every cap, clip, pair-cost
ceiling, loss stop and gate stays above this module.

No fair (edge unknown) -> {"qty": None, "why": "no_fair"}: the caller keeps
its own decision (fail closed is the engine's: new exposure without a fair
is already refused there).

RELEASE SUBSET (release/pmus-sports-hybrid-shadow-rc): only the functions
src/l5_hybrid_shadow.py and its replay need; the engine never calls this
module directly on this branch."""
from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal as D
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

ZERO = D(0)
ONE = D(1)
SIDES = ("YES", "NO")
LABEL = ("payoff under each settlement outcome from the book's own pos / "
         "cost; not realized until settlement")


def _d(v: Any, default: Any = ZERO) -> D:
    if v.__class__ is D and v.is_finite():
        return v                     # hot path: already a finite Decimal
    try:
        if v is None or isinstance(v, bool):
            return D(str(default))
        x = D(str(v))
        return x if x.is_finite() else D(str(default))
    except (ArithmeticError, ValueError, TypeError):
        return D(str(default))


def other(side: str) -> str:
    return "NO" if side == "YES" else "YES"


def outcomes(pos: Mapping[str, Any], cost: Mapping[str, Any],
             fees: Any = 0) -> Dict[str, D]:
    """P&L under each settlement: {"YES": pos_yes - C, "NO": pos_no - C}."""
    c = _d(cost.get("YES")) + _d(cost.get("NO")) + _d(fees)
    return {s: _d(pos.get(s)) - c for s in SIDES}


def state(pos: Mapping[str, Any], cost: Mapping[str, Any],
          fees: Any = 0) -> Dict[str, Any]:
    """Both outcomes, the worst / best, whether the position is LOCKED
    (no settlement loses), the short side (worse outcome) and the gap
    (contracts of the short side that equalise the outcomes)."""
    o = outcomes(pos, cost, fees)
    worst, best = min(o.values()), max(o.values())
    short = None if o["YES"] == o["NO"] else (
        "YES" if o["YES"] < o["NO"] else "NO")
    held = any(_d(pos.get(s)) > 0 for s in SIDES)
    # LOCKED: inventory held and no settlement loses (a flat market is not)
    return {"pnl_yes": o["YES"], "pnl_no": o["NO"], "worst": worst,
            "best": best, "locked": bool(held and worst >= 0),
            "short": short,
            "gap": best - worst,
            "held": {s: _d(pos.get(s)) for s in SIDES}}


def after_buy(pos: Mapping[str, Any], cost: Mapping[str, Any], side: str,
              px: Any, qty: Any, fee: Any = 0) -> tuple:
    """(pos, cost) after buying `qty` of `side` at `px` (fee added to the
    side's cost, so it lowers both outcomes)."""
    p = {s: _d(pos.get(s)) for s in SIDES}
    c = {s: _d(cost.get(s)) for s in SIDES}
    q = _d(qty)
    p[side] += q
    c[side] += q * _d(px) + _d(fee)
    return p, c


def objective(o: Mapping[str, D], ev: D, risk: D) -> D:
    return ev + risk * min(o["YES"], o["NO"])


def _floor_q(x: D, step: D) -> D:
    if x <= 0:
        return ZERO
    return (x / step).to_integral_value(rounding=ROUND_DOWN) * step


def config(env: Mapping[str, str]) -> Dict[str, D]:
    """The payoff knobs from the environment (every value bounded)."""
    def g(name: str, default: str, lo: str, hi: str) -> D:
        v = _d(env.get(name), default) if (env.get(name) or "").strip() \
            else D(default)
        return min(D(hi), max(D(lo), v))
    return {"risk": g("PMUS_L5_PAYOFF_RISK", "0.25", "0", "5"),
            "open_risk": g("PMUS_L5_PAYOFF_OPEN_RISK", "0", "0", "5"),
            "keep": g("PMUS_L5_PAYOFF_KEEP", "0.5", "0", "1"),
            "hedge_max_cost": g("PMUS_L5_PAYOFF_HEDGE_MAX_COST", "0.02",
                                "0", "0.5"),
            "min_gain": g("PMUS_L5_PAYOFF_MIN_GAIN", "0", "0", "0.5"),
            "as_usd": g("PMUS_L5_PAYOFF_AS_USD", "0", "0", "0.5")}


def _as_buy(o: Mapping[str, Any]) -> tuple:
    """(side, px, qty) of a fillable order as a BUY: PMUS netting makes a
    SELL of s at p a BUY of the other side at 1 - p (module docstring)."""
    s = "YES" if str(o.get("side")).upper() == "YES" else "NO"
    p, q = _d(o.get("px")), max(ZERO, _d(o.get("qty")))
    if str(o.get("action") or "BUY").upper() == "SELL":
        return other(s), ONE - p, q
    return s, p, q


# ---------------------------------------------------------------------------
# FEE-AWARE COMPLETION PRICE AND WHOLE-POSITION ACTION COMPARISON (offline).
# Issue #251 (2026-12-06). Pure functions; nothing here is called by the
# engine. Fees come from src/pmus_fees (theta * C * p * (1 - p), banker's
# rounding to the cent, per fill with the whole-order cap). The hard floor
# is ALWAYS computed with the GROSS taker fee; the 70% API taker rebate is
# published program terms (docs.polymarket.us/fees) and is reported only on
# separately labelled "modeled_rebate" lines, never inside a floor. Maker
# rebate: this account is below maker Tier 1 (venue: no rebate), so maker
# fills are counted at fee 0 and rebate 0. Liquidity rewards never enter.
# ---------------------------------------------------------------------------

def _gross_taker_fee(fills: Iterable, theta: Any) -> D:
    from src import pmus_fees as FEES
    return sum(FEES.taker_fee_order(list(fills), theta=_d(theta)), ZERO)


def settlement_floor(pos: Mapping[str, Any], cost: Mapping[str, Any],
                     fees: Any = 0) -> D:
    """min(pos_yes, pos_no) - (cost_yes + cost_no + fees): the guaranteed
    settled P&L (the minimum of both outcomes)."""
    return min(outcomes(pos, cost, fees).values())


def max_completion_price(pos: Mapping[str, Any], cost: Mapping[str, Any],
                         target_floor: Any, qty: Any = None,
                         theta: Any = "0.0695", tick: Any = "0.01",
                         taker: bool = True, rebate_pct: Any = 0,
                         fees: Any = 0) -> Dict[str, Any]:
    """Highest price on the `tick` grid at which buying `qty` of the DEFICIT
    side (default: the whole gap) leaves the settlement floor >= target.

    Buying the deficit side raises only that side's quantity; total cost
    rises by q*p + fee. Floor after = min(n_def + q, n_heavy) - C - q*p - fee.
    The tick grid is enumerated exactly with the shared banker's-rounded
    fee (one fill). This is the ONE completion-price implementation shared
    by sports and crypto: src/l5_hybrid_completion.max_completion_price
    delegates here.

    Returns the gross (hard) answer and, labelled, the rebate-adjusted
    model (gross fee minus banker's-rounded rebate) -- NOT cash, never for
    the hard floor. `continuous_*` solve the unrounded equality
    (reference only)."""
    st = state(pos, cost, fees)
    t = _d(tick, "0.01")
    th = _d(theta) if taker else ZERO
    if st["short"] is None:
        return {"side": None, "why": "no_deficit"}
    side = st["short"]
    q = _d(st["gap"] if qty is None else qty)
    rp = min(ONE, max(ZERO, _d(rebate_pct)))
    base_cost = sum((_d(cost.get(s)) for s in SIDES), ZERO) + _d(fees)
    p_def, p_heavy = _d(pos.get(side)), _d(pos.get(other(side)))
    target = _d(target_floor)
    if q <= 0:
        return {"side": side, "qty": q, "why": "no_qty"}

    def floor_at(p: D, rebate: bool) -> tuple:
        fee = _gross_taker_fee([(p, q)], th) if th > 0 else ZERO
        reb = (fee * rp).quantize(D("0.01"), rounding=ROUND_HALF_EVEN) \
            if rebate else ZERO
        fl = min(p_def + q, p_heavy) - base_cost - q * p - fee + reb
        return fl, fee, reb

    def search(rebate: bool) -> Optional[D]:
        # exact enumeration from the top tick down (the method of the
        # hybrid branch's original): no monotonicity assumed across the
        # fee's banker's-rounding steps
        n_ticks = int((ONE / t).to_integral_value(rounding=ROUND_DOWN))
        if n_ticks > 10000:
            raise ValueError("tick grid too large")
        for i in range(n_ticks, 0, -1):
            p = i * t
            if p < ONE and floor_at(p, rebate)[0] >= target:
                return p
        return None

    def continuous(eff: D) -> Optional[D]:
        # q*p + eff*q*p*(1-p) = K  ->  eff*q*p^2 - q(1+eff)p + K = 0
        k = min(p_def + q, p_heavy) - base_cost - target
        if k <= 0:
            return None
        if eff == 0:
            return k / q
        a, b = eff * q, -q * (ONE + eff)
        disc = b * b - 4 * a * k
        if disc < 0:
            return None
        return (-b - disc.sqrt()) / (2 * a)

    out: Dict[str, Any] = {"side": side, "qty": q, "target_floor": target,
                           "theta": th, "floor_now": st["worst"]}
    g = search(False)
    out["max_price_gross"] = g
    out["continuous_gross"] = continuous(th)
    if g is not None:
        fl, fee, _r = floor_at(g, False)
        out.update(floor_at_max_gross=fl, fee_at_max_gross=fee)
    if rp > 0 and th > 0:
        out["modeled_rebate"] = {
            "label": "MODEL ONLY: program-terms rebate, not credited cash",
            "rebate_pct": rp, "max_price": search(True),
            "continuous": continuous(th * (ONE - rp))}
    out["why"] = "ok" if g is not None else "target_unreachable"
    return out


def _apply(pos, cost, side, action, fills, fee):
    """BUY adds contracts and cost; SELL removes contracts and takes the
    proceeds off cost (Engine._record_fill). The fee always adds to cost."""
    p = {s: _d(pos.get(s)) for s in SIDES}
    c = {s: _d(cost.get(s)) for s in SIDES}
    for px, q in fills:
        if action == "SELL":
            p[side] -= q
            c[side] -= q * px
        else:
            p[side] += q
            c[side] += q * px
    c[side] += fee
    return p, c


def _pending_states(pending: list) -> list:
    """Fill states of outstanding orders that bound the floor. Outcomes are
    linear in each order's filled fraction, so the extremes are 0/1 per
    order: every subset for <= 8 orders, else none / all / all of one
    side's BUY-equivalents (the 2-vertex reduction of whole_floor)."""
    n = len(pending)
    if n <= 8:
        return [[pending[i] for i in range(n) if m >> i & 1]
                for m in range(1 << n)]
    ys = [o for o in pending if _as_buy(o)[0] == "YES"]
    ns = [o for o in pending if _as_buy(o)[0] == "NO"]
    return [[], list(pending), ys, ns]


def compare_actions(pos: Mapping[str, Any], cost: Mapping[str, Any],
                    pending: Iterable = (), *, side: Optional[str] = None,
                    qty: Any = None, rest_px: Any = None,
                    ask_levels: Iterable = (), take_limit: Any = None,
                    bid_levels: Iterable = (), reduce_qty: Any = None,
                    theta: Any = "0.0695", rebate_pct: Any = 0,
                    partial: Iterable = ("0.5",), fees: Any = 0,
                    prob_yes: Any = None, step: Any = "0.01"
                    ) -> Dict[str, Any]:
    """WHOLE-POSITION comparison of HOLD / REST (post-only bid on the
    deficit side, maker: fee 0, no rebate) / TAKE (marketable limit BUY at
    `take_limit`, only visible depth at or below it) / REDUCE (taker SELL
    of the heavy side into `bid_levels`).

    Every action is judged on the SAME joint scenarios: the new order fills
    0, each `partial` fraction, or fully (no atomicity; latency can leave a
    marketable order unfilled), crossed with every fill state of the
    already-outstanding `pending` orders (resting, cancel-pending, reserved;
    {side, px, qty, action}; maker, fee 0). Per action: `floor_full` (new
    order full, no pending fill), `floor_worst` over all scenarios, gross
    fee at full fill and -- only with prob_yes -- `ev_full_model`, kept apart
    from floors. The modeled API rebate is a separate labelled line and
    never changes a floor or the ranking; rewards never enter. Ranking:
    highest floor_worst, then floor_full (a floor ranking, not EV)."""
    st = state(pos, cost, fees)
    stp = _d(step, "0.01")
    deficit = (side or st["short"] or "YES").upper()
    heavy = other(deficit)
    q = _d(st["gap"] if qty is None else qty)
    th, rp = _d(theta), min(ONE, max(ZERO, _d(rebate_pct)))
    fr = [ZERO] + [_d(f) for f in partial if ZERO < _d(f) < ONE] + [ONE]
    pend = [o for o in (pending or ()) if _d(o.get("qty")) > 0]
    pstates = _pending_states(pend)

    def walk(levels, limit, want, buy=True):
        fills, left = [], want
        for p, avail in levels:
            p, avail = _d(p), _d(avail)
            if left <= 0:
                break
            if avail <= 0:
                continue
            if limit is not None and (p > limit if buy else p < limit):
                break
            t_ = min(left, avail)
            fills.append((p, t_))
            left -= t_
        return fills

    def scale(fills, f):
        tot = _floor_q(sum((t_ for _p, t_ in fills), ZERO) * f, stp)
        out_, left = [], tot
        for p, t_ in fills:
            if left <= 0:
                break
            u = min(t_, left)
            out_.append((p, u))
            left -= u
        return out_

    def evaluate(name, act_side, action, full_fills, taker):
        rows = []
        for f in fr:
            fills = scale(full_fills, f)
            fee = _gross_taker_fee(fills, th) if taker and fills else ZERO
            p1, c1 = _apply(pos, cost, act_side, action, fills, fee)
            for ps in pstates:
                pp, cc = p1, c1
                for o in ps:
                    s_, px_, q_ = _as_buy(o)
                    pp, cc = after_buy(pp, cc, s_, px_, q_)
                rows.append(settlement_floor(pp, cc, fees))
        fee_full = (_gross_taker_fee(full_fills, th)
                    if taker and full_fills else ZERO)
        pf, cf = _apply(pos, cost, act_side, action, full_fills, fee_full)
        o_full = outcomes(pf, cf, fees)
        res = {"action": name, "side": act_side, "order_action": action,
               "fills_full": full_fills,
               "qty_full": sum((t_ for _p, t_ in full_fills), ZERO),
               "fee_gross_full": fee_full,
               "floor_full": min(o_full.values()),
               "floor_worst": min(rows), "scenarios": len(rows)}
        if taker and rp > 0 and fee_full > 0:
            res["modeled_rebate"] = {
                "label": "MODEL ONLY: not credited cash; excluded from floors",
                "amount": (fee_full * rp).quantize(
                    D("0.01"), rounding=ROUND_HALF_EVEN)}
        if prob_yes is not None:
            py = _d(prob_yes)
            res["ev_full_model"] = py * o_full["YES"] + \
                (ONE - py) * o_full["NO"]
        return res

    acts = [evaluate("HOLD", deficit, "BUY", [], False)]
    if rest_px is not None and q > 0:
        acts.append(evaluate("REST", deficit, "BUY",
                             [(_d(rest_px), q)], False))
    if take_limit is not None and q > 0:
        fl = walk(ask_levels, _d(take_limit), q, True)
        if fl:
            acts.append(evaluate("TAKE", deficit, "BUY", fl, True))
    rq = min(_d(reduce_qty), _d(pos.get(heavy))) \
        if reduce_qty is not None else ZERO
    if rq > 0:
        fl = walk(bid_levels, None, rq, False)
        if fl:
            acts.append(evaluate("REDUCE", heavy, "SELL", fl, True))
    ranked = sorted(acts, key=lambda a: (a["floor_worst"], a["floor_full"]),
                    reverse=True)
    return {"actions": acts, "best_by_floor": ranked[0]["action"],
            "deficit_side": deficit, "pending_orders": len(pend),
            "note": ("floors use gross taker fees; fills are never assumed; "
                     "no reward or rebate in any floor")}
