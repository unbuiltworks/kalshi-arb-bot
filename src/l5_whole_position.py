"""Whole-position completion for the BTC5m straddle controller (DEV, flag-gated).

WHY. Payoff-aware sizing accumulates a whole, asymmetric position, but the
legacy completion rules still price each completing leg as if it closed ONE
pair against the held leg's average (or dearest lot): `straddle_max_completed
_pair_cost` caps the maker price at `0.96 - held_avg`, `_completion_cross`
refuses when `held_avg + allin > pair_target`, `trajectory_quantity` refuses
when `k + partner > 0.96`, and the executor's `completion_taker_fault`
refuses when `dearest_basis + worst + fee > 1 - margin`. None of them ask the
question that settles the window: after this order, what does the WHOLE
position pay if UP wins and if DOWN wins, fees included?

Window 1505z (2026-12-04): UP 0.38 / DOWN 0.32, total cost 0.3298. Buying
0.06 DOWN at the 0.76 offer is a 0.30 + 0.76 = 1.06 "pair", refused by every
legacy rule, yet it leaves the position +0.0046 / +0.0046 before fees (about
+0.0035 after an estimated 0.095*p*(1-p) taker fee). The controller rested at
the capped 0.71 instead and the window settled -0.0098.

MODES (env `L5_BTC5M_WHOLE_POSITION_MODE`; absent/unknown = OFF):
  OFF         variant A: production behaviour, byte-for-byte.
  STRICT      variant B: whole-position completion; once both outcomes are
              > 0, no buy whose ANY fill subset (with every resting order)
              takes the worst outcome below 0.
  TRAJECTORY  variant C: whole-position completion; extends may dip within
              the EXISTING `straddle_trajectory_dip_usd` allowance only if a
              recovery is credible NOW: a taker completion priced on the
              recorded executable offer and displayed depth (haircut),
              fees and slippage, under the $ taker notional cap, would
              restore worst >= margin from the WORST fill subset, and
              enough window time remains.
  COMPLETION_ONLY   variant D: legacy accumulation untouched; only the
              completion economics are whole-position.
  RECOVERY_GUARD    variant E: D plus a recovery-cost guard on adds.
  COMPLETION_REPLAN variant D' (corrected D): D, plus cancel-confirm-
              reconcile-replan when the light side's own resting order is
              the only reason a profitable completion fails, and the
              completion priced at the executor's fee floor.

Nothing here sends anything or raises any limit: it only removes orders the
legacy plan proposed, or proposes a STRADDLE_COMPLETION that the executor's
existing gates (notional cap, depth, staleness, envelope, ownership,
reconciliation, watchdog) still re-verify.
"""
from __future__ import annotations

import os
from decimal import ROUND_FLOOR, Decimal as D, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
ZERO, ONE = D("0"), D("1")

MODE_ENV = "L5_BTC5M_WHOLE_POSITION_MODE"
MIN_MARGIN_ENV = "L5_BTC5M_WHOLE_POSITION_MIN_MARGIN_USD"
END_S_ENV = "L5_BTC5M_WHOLE_POSITION_END_S"
OFF, STRICT, TRAJECTORY = "OFF", "STRICT", "TRAJECTORY"
#: variant D: production accumulation untouched; ONLY completion economics
#: become whole-position
COMPLETION_ONLY = "COMPLETION_ONLY"
#: variant E: D + a recovery-cost-aware guard on every additional purchase
RECOVERY_GUARD = "RECOVERY_GUARD"
#: variant D' ("corrected D"): D plus cancel-confirm-reconcile-replan of a
#: conflicting light-side resting order, and the completion priced at the
#: executor's fee floor
COMPLETION_REPLAN = "COMPLETION_REPLAN"
MODES = (OFF, STRICT, TRAJECTORY, COMPLETION_ONLY, RECOVERY_GUARD,
         COMPLETION_REPLAN)
#: same env and default as `l5_btc5m_execution.taker_fee_coef_floor` /
#: `completion_taker_fault` (0.11 when unset); read here because this
#: module must not import the executor
EXEC_FEE_FLOOR_ENV = "L5_BTC5M_TAKER_FEE_COEF_FLOOR"
EXEC_FEE_FLOOR_DEFAULT = D("0.11")


EXEC_SLIPPAGE_ENV = "L5_BTC5M_TAKER_SLIPPAGE_TICKS"
EXEC_SLIPPAGE_DEFAULT = 1
EXEC_SLIPPAGE_CEILING = 5


def exec_slippage_ticks() -> int:
    """The slippage allowance the executor prices a crossing order at
    (`l5_btc5m_execution.taker_slippage_ticks`, default 1 tick)."""
    try:
        v = int(str(os.environ.get(EXEC_SLIPPAGE_ENV,
                                   EXEC_SLIPPAGE_DEFAULT)).strip())
    except (TypeError, ValueError):
        return EXEC_SLIPPAGE_DEFAULT
    if v < 0:
        return EXEC_SLIPPAGE_DEFAULT
    return min(v, EXEC_SLIPPAGE_CEILING)


def exec_fee_floor() -> D:
    """The fee coefficient the executor's whole-position re-check uses."""
    raw = _dec(os.environ.get(EXEC_FEE_FLOOR_ENV))
    if raw is None or not (D("0.095") <= raw <= D("0.25")):
        return EXEC_FEE_FLOOR_DEFAULT
    return raw
#: recovery liquidity is discounted linearly as the window runs out: with
#: RECOVERY_FULL_S or more left the haircut depth counts in full
RECOVERY_FULL_S = 120.0

#: worst-outcome margin a completion must leave, in USD per window
DEFAULT_MIN_MARGIN = D("0.0005")
#: inside the last END_S seconds extends stop unless they hold the worst
#: outcome; completions keep going
DEFAULT_END_S = 60.0
#: an extend's credible recovery must be executable with at least this
#: much window left
RECOVERY_MIN_S = 30.0
#: displayed depth believed for a counterfactual/real cross (same as the
#: executor's TAKER_DEPTH_HAIRCUT)
DEPTH_HAIRCUT = D("0.25")
MAX_RESTING = 8


def mode() -> str:
    m = str(os.environ.get(MODE_ENV, "") or "").strip().upper()
    return m if m in MODES else OFF


def _dec(x: Any) -> Optional[D]:
    try:
        return None if x is None else D(str(x))
    except (InvalidOperation, ValueError, TypeError):
        return None


def min_margin() -> D:
    v = _dec(os.environ.get(MIN_MARGIN_ENV))
    return v if v is not None and v >= ZERO else DEFAULT_MIN_MARGIN


def end_s() -> float:
    v = _dec(os.environ.get(END_S_ENV))
    return float(v) if v is not None and v >= 0 else DEFAULT_END_S


def taker_fee(p: D, coef: D) -> D:
    return coef * p * (ONE - p)


def payoffs(inv: Dict[str, Tuple[D, D]],
            extra: Iterable[Tuple[str, D, D]] = ()) -> Tuple[D, D]:
    """(UP wins, DOWN wins) settlement P&L. `inv` is {side: (qty, cost)}
    where cost already carries fees paid; each extra is (side, all-in
    price per share, qty)."""
    q = {UP: inv[UP][0], DOWN: inv[DOWN][0]}
    c = inv[UP][1] + inv[DOWN][1]
    for s, px, x in extra:
        q[s] += x
        c += px * x
    return q[UP] - c, q[DOWN] - c


def worst_over_subsets(inv, resting: Sequence[Tuple[str, D, D]],
                       extra: Sequence[Tuple[str, D, D]] = ()) -> Optional[D]:
    """min over every fill subset of `resting` (each filled or not -- the
    outcomes are linear in each fill fraction, so vertices bound partial
    fills) of the worse outcome, with `extra` always applied. None when
    the resting set is too large to enumerate (callers fail closed)."""
    rest = list(resting)
    if len(rest) > MAX_RESTING:
        return None
    w = None
    for m in range(1 << len(rest)):
        sub = [r for j, r in enumerate(rest) if m >> j & 1]
        v = min(payoffs(inv, list(extra) + sub))
        w = v if w is None or v < w else w
    return w


def own_offer(side: str, book: Dict[str, Any]) -> Tuple[Optional[D], Optional[D]]:
    """(own ask, displayed shares) on `side`. The venue quotes YES; DOWN's
    own ask is 1 - YES bid and its size is the YES bid size."""
    if side == UP:
        return _dec(book.get("ask")), _dec(book.get("ask_shares"))
    b = _dec(book.get("bid"))
    return (None if b is None else ONE - b), _dec(book.get("bid_shares"))


def own_bid(side: str, book: Dict[str, Any]) -> Optional[D]:
    if side == UP:
        return _dec(book.get("bid"))
    a = _dec(book.get("ask"))
    return None if a is None else ONE - a


def _fl(x: D, step: D) -> D:
    return (x / step).to_integral_value(rounding=ROUND_FLOOR) * step


def _walk(side, book, want, haircut):
    """VWAP for `want` via l5_inventory_decision.walk_own_side over the
    book's own-side rungs when given, else the single touch."""
    from src import l5_inventory_decision as INV
    rungs = book.get("rungs_" + side.lower()) or book.get("rungs")
    if rungs:
        rr = [(D(str(p)), D(str(s))) for p, s in rungs]
    else:
        a, sh = own_offer(side, book)
        if a is None or sh is None:
            return None
        rr = [(a, sh)]
    w = INV.walk_own_side(rr, want, haircut=haircut)
    if not w.get("ok") or not w.get("clears_in_full"):
        return None
    return D(str(w["vwap"]))


def taker_completion(inv, resting, book, *, fee_coef: D, tick: D,
                     min_qty: D, step: D, slippage_ticks: int,
                     max_usd: D, margin: D,
                     haircut: D = DEPTH_HAIRCUT) -> Dict[str, Any]:
    """The taker BUY on the side that wins less which maximises the worst
    outcome over every resting fill subset, priced at the executable
    offer walked through displayed depth (haircut), plus slippage, with
    the taker fee at its worst point over [ask, limit]. Admitted only if
    that worst >= margin AND it improves the current worst. Returns
    {"ok", "why", ...}; prices are own-side."""
    up, dn = payoffs(inv)
    side = DOWN if dn < up else UP
    out = {"ok": False, "side": side, "before": [str(up), str(dn)]}
    ask, shares = own_offer(side, book)
    if ask is None or not (ZERO < ask < ONE) or shares is None or shares <= 0:
        out["why"] = "NO_EXECUTABLE_OFFER"
        return out
    limit = ask + tick * int(slippage_ticks)
    if limit >= ONE:
        out["why"] = "LIMIT_OFF_GRID"
        return out
    pts = [ask, limit] + ([D("0.5")] if ask <= D("0.5") <= limit else [])
    fee = max(taker_fee(p, fee_coef) for p in pts)
    k = limit + fee
    rest = [(o["side"], o["price"], o["qty"]) for o in resting]
    w0 = worst_over_subsets(inv, rest)
    if w0 is None:
        out["why"] = "RESTING_COUNT_UNSUPPORTED"
        return out
    qmax = min(_fl(max_usd / limit, step), _fl(shares * haircut, step))
    best = None
    n = int(qmax / step) if qmax > 0 else 0
    for i in range(1, n + 1):
        x = step * i
        if x < min_qty:
            continue
        w = worst_over_subsets(inv, rest, [(side, k, x)])
        if best is None or w > best[1]:
            best = (x, w)
    if best is None:
        out["why"] = "NO_QTY_UNDER_CAP_OR_DEPTH"
        return out
    x, w = best
    if _walk(side, book, x, haircut) is None:
        out["why"] = "DEPTH_SHORT"
        return out
    pu, pd = payoffs(inv, [(side, k, x)])
    out.update(qty=x, limit=limit, ask=ask, fee_per_share=fee,
               worst_before=w0, worst_after=w, after=[str(pu), str(pd)])
    if w < margin:
        out["why"] = "WORST_BELOW_MARGIN"
        return out
    if w <= w0:
        out["why"] = "NO_IMPROVEMENT"
        return out
    out.update(ok=True, why="WHOLE_POSITION_TAKER")
    return out


def maker_completion(inv, resting, book, *, tick: D, min_qty: D, step: D,
                     max_usd: D, margin: D) -> Dict[str, Any]:
    """A post-only buy on the lagging side at its OWN bid (rests, never
    crosses) whose worst outcome over every resting subset is >= margin
    and improves the current worst. No fill is assumed."""
    up, dn = payoffs(inv)
    side = DOWN if dn < up else UP
    out = {"ok": False, "side": side}
    px = own_bid(side, book)
    ask, _ = own_offer(side, book)
    if px is None or ask is None or not (ZERO < px < ask < ONE):
        out["why"] = "NO_MAKER_PRICE"
        return out
    rest = [(o["side"], o["price"], o["qty"]) for o in resting]
    w0 = worst_over_subsets(inv, rest)
    if w0 is None:
        out["why"] = "RESTING_COUNT_UNSUPPORTED"
        return out
    qmax = _fl(max_usd / px, step)
    best = None
    for i in range(1, int(qmax / step) + 1 if qmax > 0 else 1):
        x = step * i
        if x < min_qty:
            continue
        w = worst_over_subsets(inv, rest, [(side, px, x)])
        if best is None or w > best[1]:
            best = (x, w)
    if best is None:
        out["why"] = "NO_QTY"
        return out
    x, w = best
    out.update(qty=x, price=px, worst_before=w0, worst_after=w)
    if w < margin or w <= w0:
        out["why"] = "WORST_BELOW_MARGIN" if w < margin else "NO_IMPROVEMENT"
        return out
    out.update(ok=True, why="WHOLE_POSITION_MAKER")
    return out


def extend_verdict(md: str, inv, resting, order, book, t_s: float,
                   window_s: float, *, dip: D, fee_coef: D, tick: D,
                   min_qty: D, step: D, slippage_ticks: int, max_usd: D,
                   margin: D, protect: bool = False) -> Dict[str, Any]:
    """May this non-completion BUY (side, price, qty) be placed?

    Judged at EVERY fill subset of (resting + this order). Both modes:
      * inside the last END_S seconds an order that lowers the worst
        outcome is refused (prefer completion near the close);
      * flat or one-sided (OPENING): legacy rules govern unchanged;
      * paired with worst < 0: only legs that hold or raise the worst
        (no heavy-side deepening; the legacy one-dip rule).
    Paired with worst >= 0 (or a completion planned this step):
      STRICT      worst over subsets must stay >= 0 (or not fall);
      TRAJECTORY  worst over subsets >= -dip (the existing allowance) and,
                  when below 0, a taker recovery priced on the CURRENT
                  executable offer/depth, fee and $ cap must restore the
                  worst subset to >= 0 with RECOVERY_MIN_S left."""
    rest = [(o["side"], o["price"], o["qty"]) for o in resting]
    cur = min(payoffs(inv))
    w_all = worst_over_subsets(inv, rest + [(order["side"], order["price"],
                                             order["qty"])])
    if w_all is None:
        return {"ok": False, "why": "RESTING_COUNT_UNSUPPORTED"}
    w_rest = worst_over_subsets(inv, rest)
    lowers = w_all < (w_rest if w_rest is not None else cur)
    left = window_s - t_s
    base = {"worst_now": str(cur), "worst_with_order": str(w_all)}
    if lowers and left < end_s():
        return dict(base, ok=False, why="END_OF_WINDOW_NO_EXTEND")
    paired = inv[UP][0] > ZERO and inv[DOWN][0] > ZERO
    if not (paired or protect):
        #: OPENING (flat or one-sided): the legacy accumulation rules
        #: (unmatched, side, window-loss caps) govern unchanged, so this
        #: layer cannot recreate the "stops after the first pair" failure
        #: by refusing the opening legs every position starts from.
        return dict(base, ok=True, why="OPENING_LEGACY")
    if cur < ZERO and not protect:
        #: PAIRED BUT NOT WIN/WIN, both modes: only legs that hold or raise
        #: the worst outcome over every fill subset. Closes the resting-
        #: quote bypass that let a heavy-side add deepen the losing side
        #: (1505z UP 0.30 rung) -- and is the legacy one-dip rule: a dip
        #: is never re-spent while below zero.
        if lowers:
            return dict(base, ok=False, why="PAIRED_LOSING_NO_DEEPEN")
        return dict(base, ok=True, why="PAIRED_REPAIRING")
    if md == STRICT:
        if w_all < ZERO and (w_rest is None or w_all < w_rest):
            return dict(base, ok=False, why="WIN_WIN_PROTECT")
        return dict(base, ok=True, why="STRICT_OK")
    # TRAJECTORY: the existing one-dip allowance below a lock of >= 0
    floor = -dip
    if w_all < floor:
        return dict(base, ok=False, why="TRAJECTORY_DIP_EXCEEDED")
    if w_all >= ZERO or not lowers:
        return dict(base, ok=True, why="TRAJECTORY_OK")
    if left < RECOVERY_MIN_S:
        return dict(base, ok=False, why="NO_TIME_TO_RECOVER")
    # the worst subset: order filled, plus whichever resting fills hurt
    rr = rest + [(order["side"], order["price"], order["qty"])]
    worst_inv, wv = None, None
    for m in range(1 << len(rr)):
        sub = [r for j, r in enumerate(rr) if m >> j & 1]
        if not any(r is rr[-1] for r in sub):
            continue
        pu, pd = payoffs(inv, sub)
        if wv is None or min(pu, pd) < wv:
            wv = min(pu, pd)
            q = {UP: inv[UP][0], DOWN: inv[DOWN][0]}
            c = {UP: inv[UP][1], DOWN: inv[DOWN][1]}
            for s, p, x in sub:
                q[s] += x
                c[s] += p * x
            worst_inv = {s: (q[s], c[s]) for s in SIDES}
    rec = taker_completion(worst_inv, [], book, fee_coef=fee_coef, tick=tick,
                           min_qty=min_qty, step=step,
                           slippage_ticks=slippage_ticks, max_usd=max_usd,
                           margin=ZERO)
    if not rec.get("ok"):
        return dict(base, ok=False, why="RECOVERY_NOT_CREDIBLE:%s"
                    % rec.get("why"))
    return dict(base, ok=True, why="TRAJECTORY_RECOVERABLE",
                recovery_worst=str(rec["worst_after"]))


def _own_mid(side, book):
    a, _ = own_offer(side, book)
    b = own_bid(side, book)
    if a is None or b is None:
        return None
    return (a + b) / 2


def recovery_verdict(inv, resting, order, book, t_s: float, window_s: float,
                     *, fee_coef: D, tick: D, slippage_ticks: int,
                     max_usd: D, haircut: D = DEPTH_HAIRCUT) -> Dict[str, Any]:
    """Variant E: may this ADDITIONAL purchase (side, price, qty) be made?

    g0 = the guaranteed settlement profit now (worst outcome over every
    fill subset of what is outstanding); w1 = the same with this order.
      * w1 >= g0: it costs no guarantee -> allowed (KEEPS_GUARANTEE).
      * flat or one-sided: opening legs follow the legacy rules
        (OPENING_LEGACY), so accumulation never stops at one pair.
      * otherwise the purchase CREATES a recovery need. In its worst fill
        subset the best executable recovery is a taker buy x of the side
        whose outcome fell (x equalises the outcomes), at the executable
        offer + slippage + worst-point fee. It must fit the $ cap and the
        displayed depth x haircut, discounted linearly by time left (full
        at >= RECOVERY_FULL_S, none below RECOVERY_MIN_S); nothing
        assumes it fills. g_rec = the guarantee after that recovery; a
        positive guarantee may never be traded for g_rec < 0.
      * then allowed only if the purchase's own edge against the mid,
        q*(mid - price - fee), covers the guarantee it spends,
        g0 - g_rec (PAYS_FOR_RECOVERY)."""
    rest = [(o["side"], o["price"], o["qty"]) for o in resting]
    s_, p_, q_ = order["side"], order["price"], order["qty"]
    fee_o = ZERO if order.get("post_only", True) else taker_fee(p_, fee_coef)
    me = (s_, p_ + fee_o, q_)
    g0 = worst_over_subsets(inv, rest)
    w1 = worst_over_subsets(inv, rest + [me])
    if g0 is None or w1 is None:
        return {"ok": False, "why": "RESTING_COUNT_UNSUPPORTED"}
    base = {"g0": str(g0), "w1": str(w1)}
    if w1 >= g0:
        return dict(base, ok=True, why="KEEPS_GUARANTEE")
    if not (inv[UP][0] > ZERO and inv[DOWN][0] > ZERO):
        return dict(base, ok=True, why="OPENING_LEGACY")
    left = window_s - t_s
    if left < RECOVERY_MIN_S:
        return dict(base, ok=False, why="NO_TIME_TO_RECOVER")
    # the worst fill state that includes this order
    rr = rest + [me]
    wv, winv = None, None
    for m in range(1 << len(rr)):
        if not (m >> (len(rr) - 1) & 1):
            continue
        sub = [r for j, r in enumerate(rr) if m >> j & 1]
        v = min(payoffs(inv, sub))
        if wv is None or v < wv:
            q = {UP: inv[UP][0], DOWN: inv[DOWN][0]}
            c = {UP: inv[UP][1], DOWN: inv[DOWN][1]}
            for a_, b_, x_ in sub:
                q[a_] += x_
                c[a_] += b_ * x_
            wv, winv = v, {k: (q[k], c[k]) for k in SIDES}
    pu, pd = payoffs(winv)
    r = UP if pu < pd else DOWN
    lo, hi = (pu, pd) if r == UP else (pd, pu)
    a, sh = own_offer(r, book)
    if a is None or sh is None or not (ZERO < a < ONE):
        return dict(base, ok=False, why="NO_RECOVERY_OFFER")
    limit = a + tick * int(slippage_ticks)
    pts = [a, limit] + ([D("0.5")] if a <= D("0.5") <= limit else [])
    k = limit + max(taker_fee(x, fee_coef) for x in pts)
    if k >= ONE:
        return dict(base, ok=False, why="RECOVERY_UNPRICEABLE")
    #: BEST EXECUTABLE RECOVERY: equalise the outcomes with x of side r at
    #: k all-in (x = hi - lo); g_rec is the guarantee that leaves. A pair
    #: bought at a bid and recovered across the spread costs > $1, so g_rec
    #: is usually below g0: that shortfall is the guarantee this purchase
    #: spends, and it must be paid for by the purchase's own edge.
    x = hi - lo
    g_rec = lo + (ONE - k) * x
    frac = D(str(min(1.0, max(0.0, (left - RECOVERY_MIN_S)
                               / (RECOVERY_FULL_S - RECOVERY_MIN_S)))))
    avail = sh * haircut * frac
    if x > avail:
        return dict(base, ok=False, why="RECOVERY_ILLIQUID",
                    need=str(x), avail=str(avail))
    if x * limit > max_usd:
        return dict(base, ok=False, why="RECOVERY_OVER_TAKER_CAP")
    if g_rec < ZERO and g0 >= ZERO:
        #: never trade a guaranteed profit for a guaranteed loss
        return dict(base, ok=False, why="RECOVERY_BELOW_ZERO",
                    g_rec=str(g_rec))
    m_r, m_s = _own_mid(r, book), _own_mid(s_, book)
    if m_r is None or m_s is None:
        return dict(base, ok=False, why="NO_MID")
    cost = max(ZERO, g0 - g_rec)
    value = q_ * (m_s - p_ - fee_o)
    base.update(recovery_qty=str(x), g_rec=str(g_rec),
                recovery_cost=str(cost), value=str(value),
                recovery_ev_cost=str(x * (k - m_r)))
    if value >= cost:
        return dict(base, ok=True, why="PAYS_FOR_RECOVERY")
    return dict(base, ok=False, why="RECOVERY_COST_EXCEEDS_VALUE")


def apply(result: Dict[str, Any], *, md: str, inv, resting, pend, book,
          t_s: float, params) -> Dict[str, Any]:
    """Post-process a legacy decision under STRICT/TRAJECTORY. Pure.

    ORDER OF WORK. (1) The whole-position completion is planned first,
    against everything that can still fill (live resting, pending cancels,
    and cancels sent this step) but NOT against this step's own proposals
    on the lagging side, which it replaces. (2) Every other proposed BUY
    is then judged with the completion counted as resting, so a STRICT
    extend cannot spend the win/win the completion is buying, and a
    TRAJECTORY extend's recovery is priced with all outstanding orders."""
    if md == OFF or not isinstance(result, dict):
        return result
    try:
        tick, mq = D(str(params.tick)), D(str(params.min_qty))
        step = _dec(getattr(params, "qty_step", None)) or D("0.01")
        coef = D(str(params.taker_fee_coef))
        dip = _dec(getattr(params, "straddle_trajectory_dip_usd", ZERO)) or ZERO
        slip = int(getattr(params, "completion_cross_slippage_ticks", 0) or 0)
        max_usd = _dec(getattr(params, "whole_position_taker_max_usd",
                               None)) or D("0.10")
    except (InvalidOperation, TypeError, ValueError):
        return result
    margin = min_margin()
    if md == COMPLETION_REPLAN:
        #: plan at the coefficient and slippage the executor will re-check
        #: with, so a borderline completion is not planned only to be
        #: refused there
        coef = max(coef, exec_fee_floor())
        slip = max(slip, exec_slippage_ticks())
    orders = list(result.get("orders") or [])
    rec: Dict[str, Any] = {"mode": md, "dropped": [], "completion": None}
    cx = {o.get("id") for o in orders if o.get("op") == "CANCEL"}
    live = list(resting) + list(pend)          # cancels sent can still fill
    up, dn = payoffs(inv)
    lag = DOWN if dn < up else UP
    comp_order = None
    #: COMPLETION ONLY REPAIRS. A position already win/win by the margin is
    #: left to the legacy accumulation path: paying a taker fee to nudge an
    #: already-positive floor is churn, not completion.
    if inv[UP][0] + inv[DOWN][0] > 0 and min(up, dn) < margin:
        taker_ok = bool(getattr(params, "taker_allowed", False)
                        or getattr(params, "taker_completion_only", False))
        tc = taker_completion(inv, live, book, fee_coef=coef, tick=tick,
                              min_qty=mq, step=step, slippage_ticks=slip,
                              max_usd=max_usd, margin=margin) if taker_ok \
            else {"ok": False, "why": "TAKER_NOT_GRANTED"}
        rec["taker"] = {k: str(v) for k, v in tc.items()}
        if md == COMPLETION_REPLAN and taker_ok and not tc.get("ok"):
            held = _replan_hold(result, orders, rec, inv=inv, live=live,
                                pend=pend, cx=cx, lag=lag, book=book,
                                kw=dict(fee_coef=coef, tick=tick, min_qty=mq,
                                        step=step, slippage_ticks=slip,
                                        max_usd=max_usd, margin=margin))
            if held is not None:
                return held
        plan = None
        if tc.get("ok"):
            plan = ("TAKER", tc["side"], tc["limit"], tc["qty"], tc)
        else:
            mc = maker_completion(inv, live, book, tick=tick, min_qty=mq,
                                  step=step, max_usd=max_usd, margin=margin)
            rec["maker"] = {k: str(v) for k, v in mc.items()}
            if mc.get("ok"):
                plan = ("MAKER", mc["side"], mc["price"], mc["qty"], mc)
        if plan is not None:
            kind, side, px, qty, info = plan
            #: a working maker completion on that side at or above the
            #: planned maker price already does the job: leave it be
            working = any(o["side"] == side and o["id"] not in cx
                          and o.get("reason") == "STRADDLE_COMPLETION"
                          and o["price"] >= px for o in resting)
            if not (kind == "MAKER" and working):
                comp_order = {"op": "PLACE", "side": side, "price": px,
                              "qty": qty, "post_only": kind == "MAKER",
                              "intent": "BUY",
                              "reason": "STRADDLE_COMPLETION", "slot": 0}
                if kind == "TAKER":
                    a, sh = own_offer(side, book)
                    comp_order["book"] = {"ask": a, "ask_shares": sh,
                                          "age_s": book.get("age_s")}
                rec["completion"] = {
                    "kind": kind, "side": side, "price": str(px),
                    "qty": str(qty), "worst_before": str(info["worst_before"]),
                    "worst_after": str(info["worst_after"])}
    kept: List[Dict[str, Any]] = []
    placed: List[Dict[str, Any]] = [comp_order] if comp_order else []
    for o in orders:
        if o.get("op") != "PLACE" or o.get("intent", "BUY") != "BUY":
            kept.append(o)
            continue
        if md == RECOVERY_GUARD and not (
                comp_order is not None and o.get("side") == comp_order["side"]):
            #: E: D's completion, plus the recovery-cost guard on every
            #: other purchase (legacy completions improve the worst and
            #: pass it as KEEPS_GUARANTEE)
            v = recovery_verdict(inv, live + placed, o, book, t_s,
                                 float(params.window_s), fee_coef=coef,
                                 tick=tick, slippage_ticks=slip,
                                 max_usd=max_usd)
            if v["ok"]:
                kept.append(o)
                placed.append(o)
            else:
                rec["dropped"].append({"side": o["side"],
                                       "price": str(o["price"]),
                                       "qty": str(o["qty"]), "why": v["why"]})
            continue
        if md in (COMPLETION_ONLY, COMPLETION_REPLAN) and not (
                comp_order is not None and o.get("side") == comp_order["side"]):
            #: D: every legacy order is kept exactly, except this step's
            #: legacy orders on the side the whole-position completion now
            #: prices (in unified mode the light-side leg IS the per-pair
            #: capped maker completion, RESTS_AT_CAP)
            kept.append(o)
            if o.get("op") == "PLACE":
                placed.append(o)
            continue
        if comp_order is not None and o.get("side") == comp_order["side"]:
            rec["dropped"].append({"side": o["side"], "price": str(o["price"]),
                                   "qty": str(o["qty"]),
                                   "why": "REPLACED_BY_WHOLE_POSITION"})
            continue
        if o.get("reason") == "STRADDLE_COMPLETION":
            kept.append(o)
            placed.append(o)
            continue
        v = extend_verdict(md, inv, live + placed, o, book, t_s,
                           float(params.window_s), dip=dip, fee_coef=coef,
                           tick=tick, min_qty=mq, step=step,
                           slippage_ticks=slip, max_usd=max_usd,
                           margin=margin,
                           protect=comp_order is not None)
        if v["ok"]:
            kept.append(o)
            placed.append(o)
        else:
            rec["dropped"].append({"side": o["side"], "price": str(o["price"]),
                                   "qty": str(o["qty"]), "why": v["why"]})
    if comp_order is not None:
        kept.append(comp_order)
    out = dict(result)
    out["orders"] = kept
    out["whole_position"] = rec
    if rec["completion"] is not None:
        out["why"] = "WHOLE_POSITION_COMPLETION_%s" % rec["completion"]["kind"]
    return out


def _replan_hold(result, orders, rec, *, inv, live, pend, cx, lag, book,
                 kw) -> Optional[Dict[str, Any]]:
    """CANCEL-CONFIRM-RECONCILE-REPLAN (variant D').

    The whole-position taker completion failed with every order that can
    still fill counted. If it passes once the LIGHT side's own resting
    orders are taken out -- i.e. they are the only reason (a taker and a
    light-side maker both filling over-buys the light side) -- then:
      * this step: CANCEL those orders that are not already being
        cancelled, and PLACE NOTHING (every proposed PLACE is withheld;
        legacy CANCELs are kept);
      * while any of them is cancel-pending: still place nothing. A
        pending cancel stays counted as possibly filling (it is in `live`),
        so nothing is computed as if it had gone;
      * once the venue confirms, it leaves `resting`, any late or partial
        fill is in `inv` from the reconciled ledger, and the next decision
        re-plans from scratch on the fresh book, depth and fees -- there is
        no carried-over intent, so a late fill that already completed the
        position yields no second completion.
    Returns the held decision, or None when this rule does not apply."""
    blockers = [o for o in live if o.get("side") == lag]
    if not blockers:
        return None
    others = [o for o in live if o.get("side") != lag]
    alt = taker_completion(inv, others, book, **kw)
    if not alt.get("ok"):
        return None
    pend_ids = {o.get("id") for o in pend}
    to_cancel = [o["id"] for o in blockers
                 if o.get("id") not in pend_ids and o.get("id") not in cx]
    kept = [o for o in orders if o.get("op") != "PLACE"]
    withheld = [o for o in orders if o.get("op") == "PLACE"]
    kept += [{"op": "CANCEL", "id": i} for i in to_cancel]
    rec["replan"] = {
        "state": "CANCEL_SENT" if to_cancel else "AWAIT_CANCEL_CONFIRM",
        "cancel": to_cancel,
        "awaiting": sorted(str(o.get("id")) for o in blockers
                           if o.get("id") in pend_ids or o.get("id") in cx),
        "would_place": {"side": alt["side"], "qty": str(alt["qty"]),
                        "limit": str(alt["limit"]),
                        "worst_after": str(alt["worst_after"])},
        "withheld": [{"side": o.get("side"), "price": str(o.get("price")),
                      "qty": str(o.get("qty"))} for o in withheld]}
    out = dict(result)
    out["orders"] = kept
    out["whole_position"] = rec
    out["why"] = "WHOLE_POSITION_REPLAN_%s" % rec["replan"]["state"]
    return out


def taker_fault(position, side: str, qty: D, worst_px: D, coef: D,
                margin: D) -> Optional[str]:
    """Executor-side whole-position check replacing the per-pair test:
    both outcomes after buying `qty` of `side` at `worst_px` plus the
    taker fee must be >= margin, and the worse outcome must improve."""
    try:
        inv = {s: (D(str(position[s]["qty"])), D(str(position[s]["cost"])))
               for s in SIDES}
    except (KeyError, TypeError, InvalidOperation, ValueError):
        return "WHOLE_POSITION_UNREADABLE"
    k = worst_px + taker_fee(worst_px, coef)
    before = min(payoffs(inv))
    after = min(payoffs(inv, [(side, k, qty)]))
    if after < margin:
        return "WHOLE_POSITION_NOT_PROFITABLE"
    if after <= before:
        return "WHOLE_POSITION_NO_IMPROVEMENT"
    return None
