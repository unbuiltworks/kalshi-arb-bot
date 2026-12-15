"""BTC5m WIN-WIN INVENTORY PLANNER for the maker-hybrid CYCLE controller. DEFAULT OFF; pure, no I/O.

`L5_BTC5M_WW_INVENTORY` (exact "ON" enables; anything else, or unset, is OFF and the executor reads nothing here:
its plans are byte-identical to the release before this module) + `L5_BTC5M_WW_INVENTORY_PARAMS` JSON (every key
optional; unknown keys, malformed or out-of-range values make the document INVALID: with the switch ON the
executor then places NO new accumulation at all -- no initiating pair, no add -- only completions of held
inventory; fail closed).

WHAT IT REPLACES. Once the opening (the CORE inventory) is balanced, the CYCLE controller starts independent
fixed-size two-sided initiating pairs (MH_INIT, cycle_qty a side). With this switch ON it never does. Instead, on
every step, it evaluates LONE post-only maker adds against the WHOLE window:

  payoff vector   V[o] = filled qty of o - every dollar paid (fees included), for o in UP, DOWN;
  worst vector    W[o] = V[o] with EVERY outstanding order that stays (other modes' orders, kept opening legs,
                  completion rungs) counted FILLED where that hurts and unfilled where it would help;
  locked          min(W). Win-Win is locked > 0.

  FALLING-SIDE ADD on side s (MH_WW_ADD), only when ALL hold:
    * s holds inventory (the core) and the window is past the opening (state ACCUMULATION);
    * time: before ladder_until_s (the existing add cutoff) and at least min_remaining_s left;
    * price p = min(best bid of s - add_ticks,
                    KEY - ladder_step ticks,                      KEY = min(avg all-in cost of s, cheapest open
                                                                  unmatched lot of s): each add is at a
                                                                  progressively lower price and lowers s's average;
                    pair_ceiling - 2 fee - best bid of the other side)   the marginal pair cost of the new share
                                                                  against the EXPECTED opposite (what a maker
                                                                  completion would rest at now) <= pair_ceiling;
      p must be within max_depth_ticks of s's best bid (else the side has not fallen to its ladder price:
      NOT_FALLEN) and >= 0.01, below s's ask;
      PATIENCE (hold_ticks, default 0 = re-priced every step, the add stays add_ticks or more under the touch
      and fills only on a fast move): our own resting add on s is kept at its price while that price is still
      <= the ladder price, below the ask and at most hold_ticks above p -- the market may then trade down INTO
      the bid. A held bid is filled when the opposite side has risen, so its marginal pair cost against the
      opposite best bid can then exceed pair_ceiling (reported as `held_pair_cost_now`); the floor, the limits
      and the sizing are evaluated at the held price all the same;
    * FLOOR POLICY: after the add fills adversely (with everything else outstanding filled adversely too) the
      worst case stays >= FLOOR = retain x MATCHED - risk_budget_usd, MATCHED = matched quantity x (1 - avg UP
      all-in - avg DOWN all-in), the profit locked by the pairs held (the extend-profit guard's own figure; when
      it is <= 0: FLOOR = MATCHED - risk_budget_usd). The floor is anchored on the matched pairs, not on the
      current worst case, so the budget is spent once per window, never re-granted after an add fills.
      Defaults retain 0 / risk_budget_usd 0: no add can take a window with profitable pairs below zero;
    * DYNAMIC SIZE: q = the largest cent-grid quantity <= clip_max_qty with q x (p + fee) <= clip_frac x (worst
      case - FLOOR); halved until the executor's own whole-outstanding-set check (`risk_fn`: window loss,
      unmatched, per side, exposure, retention -- the unchanged limits) and, when it is on, the existing
      extend-profit guard (`extend_guard`) pass; below the venue minimum: refused with the binding reason;
    * at most max_adds filled adds per window; one add per side; never more than the free order slots.
  While one side holds unmatched shares, only THAT side can be added to here (the falling side, a lower rung of
  its own ladder). The other side is REVERSAL CAPTURE: the existing completion rungs (`MH.cycle_plan`), unchanged,
  price it at <= 1 - unmatched avg - fee - margin under the pair / completion ceilings, i.e. only when the pair
  it completes is economically justified; they raise the worst outcome and are never sized or stopped here.
  Nothing forces a pairing and no order is ever marketable.

CORE vs INCREMENTAL. The core is the inventory at the moment the opening first balanced (a reference milestone
recorded by the executor); everything after is incremental. The core quantity is neither a quota nor a ceiling.

HONEST LIMITS. A falling-side add buys the side the market is selling; if there is no reversal it settles
worthless. Nothing here predicts reversals. The loss of a no-reversal path is bounded by the floor policy
(retain / risk_budget_usd) and by the unchanged window limits, not avoided. No reward or rebate is assumed.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal as D, InvalidOperation, ROUND_DOWN, ROUND_FLOOR
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

ENV = "L5_BTC5M_WW_INVENTORY"
PARAMS_ENV = "L5_BTC5M_WW_INVENTORY_PARAMS"
ON = "ON"
INVALID = "INVALID"
KIND_ADD = "MH_WW_ADD"
UP, DOWN, SIDES = "UP", "DOWN", ("UP", "DOWN")
ZERO, ONE, CENT = D("0"), D("1"), D("0.01")
MIN_QTY = D("0.01")

DEFAULTS: Dict[str, Any] = {
    "retain": D("0"), "risk_budget_usd": D("0"), "clip_frac": D("1"), "clip_max_qty": D("0.25"),
    "add_ticks": 2, "ladder_step": 3, "max_depth_ticks": 4, "hold_ticks": 0, "min_remaining_s": 150,
    "max_adds": 6}
_INTS = {"add_ticks": (0, 5), "ladder_step": (1, 20), "max_depth_ticks": (0, 30), "hold_ticks": (0, 10),
         "min_remaining_s": (0, 300), "max_adds": (1, 20)}
#: (lo, hi, lo exclusive, cent grid). clip_max_qty can never reach past the fixed cycle size (0.50);
#: risk_budget_usd can never reach past the S0 unmatched limit (0.40) -- and the limits themselves still bind.
_DECS = {"retain": (ZERO, ONE, False, False), "risk_budget_usd": (ZERO, D("0.40"), False, True),
         "clip_frac": (ZERO, ONE, True, False), "clip_max_qty": (D("0.01"), D("0.50"), False, True)}

RiskFn = Callable[[List[Dict[str, Any]]], Tuple[bool, Optional[D], Any]]
GuardFn = Callable[[Dict[str, Any]], Tuple[bool, Any]]


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    return ((os.environ if env is None else env).get(ENV) or "") == ON


def _dec(x: Any) -> Optional[D]:
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def config(env: Optional[Mapping[str, str]] = None) -> Any:
    """None when the switch is not exactly ON; INVALID; or the params dict (defaults filled)."""
    env = os.environ if env is None else env
    if not on(env):
        return None
    raw = (env.get(PARAMS_ENV) or "").strip()
    try:
        doc = json.loads(raw) if raw else {}
    except ValueError:
        return INVALID
    if not isinstance(doc, dict) or set(doc) - set(DEFAULTS):
        return INVALID
    out = dict(DEFAULTS)
    for k, (lo, hi) in _INTS.items():
        if k in doc:
            v = doc[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                return INVALID
            out[k] = v
    for k, (lo, hi, open_lo, grid) in _DECS.items():
        if k in doc:
            v = _dec(doc[k])
            if v is None or (grid and v % CENT != 0) or v > hi or v < lo or (open_lo and v <= lo):
                return INVALID
            out[k] = v
    return out


def _f(x: D) -> str:
    return format(x.quantize(D("0.000001")), "f")


def floor_cent(x: D) -> D:
    return x.quantize(CENT, rounding=ROUND_FLOOR)


def payoff(qty: Mapping[str, Any], cost: Mapping[str, Any]) -> Dict[str, D]:
    """Settlement payoff per outcome of the FILLED inventory, every dollar paid (fees included) subtracted."""
    tot = sum((D(str(cost[s])) for s in SIDES), ZERO)
    return {o: D(str(qty[o])) - tot for o in SIDES}


def worst_vector(qty: Mapping[str, Any], cost: Mapping[str, Any], stay: Sequence[Any]) -> Dict[str, D]:
    """`payoff` with every outstanding order (side, qty, price, fee) counted filled where that hurts and unfilled
    where it would help (the same convention as the cycle / extend profit guards). MODELED, not a fill."""
    out = payoff(qty, cost)
    for side, q, px, fee in stay:
        q, px, fee = D(str(q)), D(str(px)), D(str(fee))
        for o in SIDES:
            if side != o:
                out[o] -= q * px + fee
            else:
                gain = q - q * px - fee
                if gain < ZERO:
                    out[o] += gain
    return out


def matched_locked(qty: Mapping[str, Any], cost: Mapping[str, Any]) -> D:
    """Matched pairs x (1 - avg all-in UP - avg all-in DOWN); 0 when nothing is matched (the same figure as
    `l5_btc5m_completion_priority.locked_matched_profit`)."""
    qu, qd = D(str(qty[UP])), D(str(qty[DOWN]))
    m = min(qu, qd)
    if m <= 0:
        return ZERO
    return m * (ONE - D(str(cost[UP])) / qu - D(str(cost[DOWN])) / qd)


def floor_of(cfg: Mapping[str, Any], matched: D) -> D:
    """The worst case an add may leave: retain x matched - risk_budget_usd (matched - risk_budget_usd when the
    matched pairs are not profitable)."""
    return (cfg["retain"] * matched if matched > 0 else matched) - cfg["risk_budget_usd"]


def split(qty: Mapping[str, Any], cost: Mapping[str, Any], core: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """CORE (the inventory when the opening first balanced) vs INCREMENTAL (everything since), JSON-safe. The core
    is a milestone: `milestone_multiple` = matched quantity now / core matched quantity; nothing gates on it."""
    if not isinstance(core, Mapping):
        return {"core": None}
    try:
        cq = {s: D(str(core["qty"][s])) for s in SIDES}
        cc = {s: D(str(core["cost"][s])) for s in SIDES}
    except (KeyError, TypeError, InvalidOperation):
        return {"core": None}
    iq = {s: D(str(qty[s])) - cq[s] for s in SIDES}
    ic = {s: D(str(cost[s])) - cc[s] for s in SIDES}
    cm, m = min(cq.values()), min(D(str(qty[s])) for s in SIDES)
    return {"core": {"qty": {s: str(cq[s]) for s in SIDES}, "cost_all_in": {s: str(cc[s]) for s in SIDES},
                     "matched_qty": str(cm), "t_s": core.get("t_s")},
            "incremental": {"qty": {s: str(iq[s]) for s in SIDES}, "cost_all_in": {s: str(ic[s]) for s in SIDES}},
            "matched_qty": str(m),
            "milestone_multiple": None if cm <= 0 else str((m / cm).quantize(D("0.01"), rounding=ROUND_DOWN))}


def _quotes(book: Any) -> Optional[Dict[str, Dict[str, D]]]:
    if not isinstance(book, Mapping):
        return None
    b, a = _dec(book.get("bid")), _dec(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None
    return {UP: {"bid": b, "ask": a}, DOWN: {"bid": ONE - a, "ask": ONE - b}}


def _avg(qty: Mapping[str, Any], cost: Mapping[str, Any], s: str) -> Optional[D]:
    q = D(str(qty[s]))
    return D(str(cost[s])) / q if q > 0 else None


def plan(*, cfg: Mapping[str, Any], book: Any, qty: Mapping[str, Any], cost: Mapping[str, Any],
         stay: Sequence[Any], open_lots: Mapping[str, Sequence[Tuple[D, D]]], fee: D, pair_ceiling: D,
         remaining_s: Optional[D], before_cutoff: bool, slots: int, n_adds: int, risk_fn: RiskFn,
         stay_legs: Sequence[Dict[str, Any]] = (), extend_guard: Optional[GuardFn] = None,
         min_qty: D = MIN_QTY, resting: Optional[Mapping[str, D]] = None
         ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """The wanted lone maker adds (0, 1 or 2 legs of kind MH_WW_ADD) and the full per-candidate trace.

    `qty` / `cost`: filled inventory per side (cost all-in). `stay`: every outstanding order that stays whatever
    is decided here, as (side, remaining qty, price, fee) -- other modes' orders, kept legs and this step's
    completion rungs. `stay_legs`: the kept legs and rungs as leg dicts, for `risk_fn` (which adds the other
    modes' orders itself). `open_lots`: the pair ledger's open FIFO lots per side [(left qty, all-in unit)].
    `risk_fn(legs)` -> (ok, worst loss, breach): the executor's whole-outstanding-set limit check.
    `extend_guard(leg)` -> (ok, detail): the existing extend-profit guard on a heavy-side add (None: not on).
    `resting`: {side: price} of our own resting add on that side, if any (hold_ticks patience)."""
    tr: Dict[str, Any] = {"candidates": [], "admitted": []}
    qs = _quotes(book)
    v0 = payoff(qty, cost)
    w0 = worst_vector(qty, cost, stay)
    locked = min(w0.values())
    matched = matched_locked(qty, cost)
    floor = floor_of(cfg, matched)
    qd = {s: D(str(qty[s])) for s in SIDES}
    avg = {s: _avg(qty, cost, s) for s in SIDES}
    tr.update(payoff_before={o: _f(v0[o]) for o in SIDES}, worst_before={o: _f(w0[o]) for o in SIDES},
              locked=_f(locked), win_win=locked > 0, matched_locked=_f(matched), floor=_f(floor),
              retain=str(cfg["retain"]), risk_budget_usd=str(cfg["risk_budget_usd"]),
              avg_cost={s: None if avg[s] is None else str(avg[s].quantize(D("0.0001"))) for s in SIDES},
              blended_pair_cost=None if None in avg.values() else str((avg[UP] + avg[DOWN]).quantize(D("0.0001"))),
              n_adds=int(n_adds), max_adds=cfg["max_adds"])
    if qs is None:
        return [], dict(tr, why="BOOK_UNREADABLE")
    gap = qd[UP] - qd[DOWN]
    heavy = None if abs(gap) < min_qty else (UP if gap > 0 else DOWN)
    tr["state"] = "BALANCED" if heavy is None else "IMBALANCED"
    if heavy is not None:
        lt = DOWN if heavy == UP else UP
        tr.update(heavy=heavy, light=lt, unmatched_qty=str(abs(gap)))
        tr["candidates"].append({"side": lt, "action": "REVERSAL_CAPTURE", "admitted": False,
                                 "why": "LIGHT_SIDE:COMPLETION_RUNGS",
                                 "rungs": [{"price": str(l_["price"]), "qty": str(l_["qty"]),
                                            "pair_cost": l_.get("pair_cost")} for l_ in stay_legs
                                           if l_.get("side") == lt]})
    gate = None
    if not before_cutoff or remaining_s is None or remaining_s < D(cfg["min_remaining_s"]):
        gate = "CUTOFF_OR_REMAINING_TIME"
    elif n_adds >= cfg["max_adds"]:
        gate = "MAX_ADDS"
    legs: List[Dict[str, Any]] = []
    for s in ((heavy,) if heavy is not None else SIDES):
        o = DOWN if s == UP else UP
        c: Dict[str, Any] = {"side": s, "action": "FALLING_SIDE_ADD", "admitted": False}
        tr["candidates"].append(c)
        if gate:
            c["why"] = gate
            continue
        if avg[s] is None:
            c["why"] = "NO_INVENTORY_ON_SIDE"
            continue
        if slots - len(legs) < 1:
            c["why"] = "SLOTS"
            continue
        key = avg[s]
        lots = [u for left, u in (open_lots.get(s) or ()) if left >= min_qty]
        if lots:
            key = min(key, min(lots))
        bid, bid_o = qs[s]["bid"], qs[o]["bid"]
        p_touch = bid - CENT * cfg["add_ticks"]
        p_key = floor_cent(key - fee - CENT * cfg["ladder_step"])
        p_pair = floor_cent(pair_ceiling - 2 * fee - bid_o)
        p = min(p_touch, p_key, p_pair)
        c.update(best_bid=str(bid), ladder_key=str(key.quantize(D("0.0001"))), price_touch=str(p_touch),
                 price_ladder=str(p_key), price_pair_ceiling=str(p_pair), price=str(p),
                 binding_price="LADDER" if p == p_key else ("PAIR_CEILING" if p == p_pair else "TOUCH"))
        if p < CENT or p >= qs[s]["ask"]:
            c["why"] = "PRICE_INVALID"
            continue
        held = _dec((resting or {}).get(s))
        if (held is not None and cfg["hold_ticks"] > 0 and p < held <= p_key and held < qs[s]["ask"]
                and held - p <= CENT * cfg["hold_ticks"]):
            c.update(price=str(held), held=True, price_if_new=str(p),
                     held_pair_cost_now=str(held + fee + bid_o + fee))
            p = held
        if bid - p > CENT * cfg["max_depth_ticks"]:
            c["why"] = "NOT_FALLEN"
            continue
        unit = p + fee
        room = w0[o] - floor
        q = min(cfg["clip_max_qty"], (cfg["clip_frac"] * room / unit) if room > 0 else ZERO)
        q = q.quantize(CENT, rounding=ROUND_DOWN)
        c.update(marginal_pair_cost_vs_expected_opposite=str(unit + bid_o + fee), room_usd=_f(room),
                 clip_frac=str(cfg["clip_frac"]), qty_from_room=str(q))
        if q < min_qty:
            c["why"] = "FLOOR"
            continue
        why, best = None, None
        while q >= min_qty:
            leg = {"side": s, "price": p, "qty": q, "post_only": True, "kind": KIND_ADD,
                   "pair_cost": str(unit + bid_o + fee)}
            ok, _w, det = risk_fn(list(stay_legs) + legs + [leg])
            if not ok:
                why = "LIMIT:%s" % (det[0] if isinstance(det, (list, tuple)) and det else (det or "RISK"))
            elif heavy is not None and extend_guard is not None:
                gok, gdet = extend_guard(leg)
                if gok:
                    best = leg
                    break
                why = "EXTEND_PROFIT_GUARD"
                c["extend_guard"] = gdet
            else:
                best = leg
                break
            q = (q / 2).quantize(CENT, rounding=ROUND_DOWN)
        if best is None:
            c["why"] = why
            continue
        q = best["qty"]
        new_avg = (D(str(cost[s])) + q * unit) / (qd[s] + q)
        vf = dict(v0)
        vf[s] += q - q * unit
        vf[o] -= q * unit
        wa = dict(w0)
        wa[o] -= q * unit
        c.update(admitted=True, qty=str(q), why_size=why,
                 avg_cost_after=str(new_avg.quantize(D("0.0001"))),
                 blended_pair_cost_after=None if avg[o] is None else str((new_avg + avg[o]).quantize(D("0.0001"))),
                 payoff_if_filled={k: _f(v) for k, v in vf.items()},
                 worst_if_filled_adversely={k: _f(v) for k, v in wa.items()},
                 max_loss_if_no_reversal_usd=_f(q * unit))
        legs.append(best)
        tr["admitted"].append({"side": s, "price": str(p), "qty": str(q)})
    wv = worst_vector(qty, cost, list(stay) + [(l_["side"], l_["qty"], l_["price"], l_["qty"] * fee)
                                               for l_ in legs])
    tr["worst_after"] = {o: _f(wv[o]) for o in SIDES}
    return legs, tr
