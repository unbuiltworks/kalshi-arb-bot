"""RN1 ADAPTIVE SIZE (engine PMUS_RN1_ADAPTIVE_SIZE=1, default OFF).

Chooses the quantity (2-5 contracts by default) of ONE opening, extension
or ladder level. Pure: the engine supplies the callbacks.

    ev_at(q)      conservative TRADING EV in dollars of the bid at its final
                  quantity q (fair_conservative - px - required edge at the
                  inventory q creates, reward credit excluded) or None when
                  the trading gate refuses q
    fits(q)       True when q fits every reservation-aware cap / stop
    reward_at(q)  THEORETICAL, competition-adjusted reward rate ($/h) of the
                  side's resting ladder with this bid at q (0 when the side
                  does not reach the programme's qualifying target depth),
                  or None when the reward inputs are missing / stale

Rules (owner 29 Nov):
  - a size is ELIGIBLE only if it fits, its trading EV is > 0 and every
    one-contract step up to it has trading EV gain >= 0 (marginal EV);
  - the chosen size maximizes trading EV; reward only breaks a tie (equal
    trading EV within EPS) or picks a LARGER size whose marginal trading EV
    is >= 0 -- projected reward never rescues negative trading EV and is
    never booked as realized;
  - stale / missing reward inputs -> the fallback size (2) when it fits and
    is eligible, else the caller's base quantity unchanged;
  - no eligible size -> the base quantity unchanged (every existing gate
    then decides exactly as with the flag off)."""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Callable, Dict, Iterable, Optional

EPS = D("0.0001")
LABEL = "THEORETICAL sizing; projected reward is not realized"


def parse_sizes(raw: str, lo: int = 2, hi: int = 5) -> list:
    out = []
    for p in str(raw or "").replace(" ", "").split(","):
        if p.isdigit() and int(p) > 0:
            out.append(int(p))
    out = sorted(set(out)) or list(range(lo, hi + 1))
    return out


def choose(sizes: Iterable[int], base: Any,
           ev_at: Callable[[int], Optional[D]],
           fits: Callable[[int], bool],
           reward_at: Callable[[int], Optional[float]],
           fallback: int = 2, min_qty: Any = 1) -> Dict[str, Any]:
    """{"qty": D, "why": str, "rows": [...]} (see the module docstring)."""
    mq = max(1, int(D(str(min_qty or 1))))
    szs = sorted({int(s) for s in sizes if int(s) >= mq})
    base_d = D(str(base))
    rows, elig = [], []
    prev_ev = D(0)
    prev_q = 0
    mono = True
    for q in szs:
        ok_fit = bool(fits(q))
        ev = ev_at(q) if ok_fit else None
        ev = None if ev is None else D(str(ev))
        marg = None
        if ev is not None:
            marg = ev - prev_ev
            if prev_q and marg < 0:
                mono = False
        row = {"qty": q, "fits": ok_fit,
               "trading_ev": None if ev is None else str(ev),
               "marginal_ev": None if marg is None else str(marg)}
        if ev is None or ev <= 0 or not mono:
            row["eligible"] = False
            rows.append(row)
            if ev is None:
                mono = False      # a refused size ends the ladder of sizes
            continue
        row["eligible"] = True
        rows.append(row)
        elig.append((q, ev, marg))
        prev_ev, prev_q = ev, q
    if not elig:
        return {"qty": base_d, "why": "no_ev_positive_size", "rows": rows,
                "label": LABEL}
    rw = {}
    stale = False
    for q, _ev, _m in elig:
        r = reward_at(q)
        if r is None:
            stale = True
            break
        rw[q] = max(0.0, float(r))
    if stale:
        if any(q == fallback for q, _e, _m in elig):
            return {"qty": D(fallback), "why": "reward_inputs_stale",
                    "rows": rows, "label": LABEL}
        return {"qty": base_d, "why": "reward_inputs_stale_base",
                "rows": rows, "label": LABEL}
    best_ev = max(ev for _q, ev, _m in elig)
    # trading EV first; reward breaks ties / picks a larger size whose
    # marginal trading EV is >= 0 (every eligible size has that by
    # construction, so reward can only move WITHIN the EV-positive set)
    tied = [(q, ev) for q, ev, _m in elig if best_ev - ev <= EPS]
    q_ev = max(q for q, _ev in tied)
    larger = [q for q, ev, m in elig if q >= q_ev and m >= 0]
    pick = max(larger, key=lambda q: (rw.get(q, 0.0), q))
    if rw.get(pick, 0.0) <= rw.get(q_ev, 0.0):
        pick = q_ev
    for r_ in rows:
        if r_["qty"] in rw:
            r_["reward_usd_h_theoretical"] = round(rw[r_["qty"]], 6)
    return {"qty": D(pick), "why": "ev" if pick == q_ev else "reward_larger",
            "rows": rows, "label": LABEL}


def choose_plan(plans, evaluate, fits, max_plans=256):
    """Bounded, pure advisory for mutually exclusive joint quote plans.

    Each plan is a tuple of (side, price, whole quantity) additions.
    The caller supplies a coherent snapshot including held, resting and
    uncertain inventory. fits(plan) must check the entire joint plan.
    evaluate(plan) returns (trading_net_lower, payable_reward_increment,
    capital_cost), all USD over the SAME horizon. Trading net includes
    fill-conditioned adverse selection and fees. Unknown reward is None;
    unknown trading economics or capital cost refuses the plan.
    No order submission, cancellation, network access or state mutation.
    Empty plan is the zero-increment baseline. Never rescue negative
    trading economics with projected rewards in this initial policy.
    """
    from itertools import islice
    best, best_score = (), D(0)
    for raw in islice(plans, max(0, min(int(max_plans), 256))):
        try:
            plan = tuple((s, D(str(p)), D(str(q))) for s, p, q in raw)
            if not plan or len(plan) > 8:
                continue
            if any(s not in ("YES", "NO") or not p.is_finite()
                   or not q.is_finite() or not 0 < p < 1
                   or q < 1 or q != q.to_integral_value()
                   for s, p, q in plan):
                continue
            if len({(s, p) for s, p, q in plan}) != len(plan):
                continue
            if not fits(plan):
                continue
            trading, reward, capital = evaluate(plan)
            trading, capital = D(str(trading)), D(str(capital))
            reward = D(0) if reward is None else D(str(reward))
            if not all(v.is_finite() for v in (trading, reward, capital)):
                continue
            if trading <= 0 or capital < 0 or trading - capital <= 0:
                continue
            score = trading + reward - capital
            if score > best_score:
                best, best_score = plan, score
        except (ArithmeticError, ValueError, TypeError, KeyError):
            continue
    return {"plan": best, "net_lower": best_score,
            "label": "advisory only; modeled incremental economics"}


def supervise(state):
    """Pure supervisory policy. Missing safety evidence blocks additions.
    Actions are requests to existing execution, never authorization.
    No clock, IO, persistent state or configuration mutation.
    """
    def result(action, reason, levels=(), qty=0):
        return {"action": action, "reason": reason,
                "levels": levels, "qty_cap": qty}
    for gate in ("authorized", "reconciled", "watchdog_ok", "risk_ok",
                 "ownership_ok", "market_allowed", "settlement_valid"):
        if state.get(gate) is not True:
            return result("block_new", gate)
    return strategy_action(state)


def strategy_action(state):
    """Strategy preferences only. Caller retains all execution gates.
    Never use this function as proof of authorization or safety.
    """
    def result(action, reason, levels=(), qty=0):
        return {"action": action, "reason": reason,
                "levels": levels, "qty_cap": qty}
    if state.get("fair_fresh") is not True:
        return result("refresh_or_rotate", "fair_unavailable")
    if state.get("request_pressure") is True:
        return result("retain_valid", "request_budget")
    if state.get("jump_pause") is True:
        return result("retain_valid", "volatility")
    if state.get("marginal_positive") is not True:
        return result("stop_add", "marginal_economics")
    if state.get("inventory_room") is not True:
        return result("rotate", "inventory_capacity")
    if state.get("negative_markouts") is True:
        return result("reduce", "adverse_selection", (1, 2, 3), 1)
    if state.get("churn") is True:
        return result("retain_valid", "churn")
    if state.get("eligible_candidates") is not True:
        return result("discover", "no_candidates")
    if state.get("reward_increment_verified") is True:
        return result("prioritize_reward", "payable_increment", (0, 1, 2, 3), 2)
    if state.get("strong_edge_verified") is True:
        return result("accumulate", "strong_edge", (0, 1, 2, 3), 2)
    if state.get("low_fill_flow") is True:
        return result("test_competitive", "low_flow", (0, 1), 1)
    return result("baseline", "normal", (0, 1, 2, 3), 2)


def fill_economics(fills, minimum=20):
    """Bounded empirical adverse-selection estimate from mature markouts.
    Input: most recent same-regime per-contract markouts in USD, net of
    acquisition price. Unknown or insufficient observations -> None.
    This is descriptive, not a settlement EV or independent fair model.
    """
    from collections import deque
    rows = []
    for raw in deque(fills, maxlen=128):
        try:
            v = D(str(raw))
            if v.is_finite() and -1 <= v <= 1:
                rows.append(v)
        except (ArithmeticError, ValueError, TypeError):
            continue
    if len(rows) < max(20, minimum):
        return None
    mean = sum(rows, D(0)) / len(rows)
    variance = sum(((v - mean) ** 2 for v in rows), D(0)) / (len(rows) - 1)
    lower = mean - D("2") * (variance / len(rows)).sqrt()
    return {"n": len(rows), "mean": mean, "lower_diagnostic": lower,
            "negative_markouts": mean < 0,
            "label": "descriptive markouts; correlated fills limit inference"}
