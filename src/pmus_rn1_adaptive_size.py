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


# ------------------------------------------------ brain: visibility (log)
# Pure helpers for the L5_BRAIN_DECISION line. They rank and explain what
# the engine evaluated; they select nothing that is executed.
#: gate reasons that are TACTICAL ECONOMIC (a cost the brain should see and
#: price). Every other reason, known or unknown, is HARD SAFETY: fail closed.
TACTICAL_REASONS = (
    "bb_negative_edge", "bb_admission", "bb_price_band", "max_markets",
    "net_not_positive", "open_ev_gate", "level_excess", "not_selected",
    "rank", "not_priced_yet")
# HARD by decision of the owner (30 Nov), although economic in nature: any
# pause (vol / jump), the pair cap (final_gate enforces it), pace, caps.


def gate_class(why: Any) -> str:
    """"TACTICAL_ECONOMIC" or "HARD_SAFETY" for a gate's refusal reason.
    A reason this list does not know is HARD_SAFETY."""
    w = str(why or "")
    for pre in ("safety:", "economic:"):
        if w.startswith(pre):
            w = w[len(pre):]
    return "TACTICAL_ECONOMIC" if any(
        w == t or w.startswith(t + ":") for t in TACTICAL_REASONS) \
        else "HARD_SAFETY"


def decide(options: Iterable[dict], chosen: Iterable, max_options: int = 64
           ) -> dict:
    """Explain a decision over EVALUATED options. Pure; executes nothing.

    Each option: {"id", "kind", "plan" ((side, px, qty), ...) or None,
    "executable" (admitted by every existing gate), "refused_by" [reasons],
    "trading" (USD, all-fill edge proxy; None unknown), "reward_payable",
    "reward_theoretical" (USD over the ledger's horizon; None unknown),
    "cost" (USD), "fits_caps" (bool)}. ``chosen`` is the plan the existing
    chooser picked (the ONLY thing executed).

    score = trading + reward_payable - cost; an option with unknown or
    non-positive trading never scores on reward alone. Returns the score
    of every option, why each one that was not chosen was not, and the
    best option a wider mandate would see (`best_seen`), which is
    information only."""
    def key(plan):
        return tuple(sorted((str(s), str(D(str(p))), str(D(str(q))))
                            for s, p, q in (plan or ())))
    ck = key(chosen)
    rows, best = [], None
    for o in list(options)[:max(0, min(int(max_options), 64))]:
        try:
            tr = None if o.get("trading") is None else D(str(o["trading"]))
            rw = D(str(o.get("reward_payable") or 0))
            cost = D(str(o.get("cost") or 0))
        except (ArithmeticError, ValueError, TypeError):
            tr, rw, cost = None, D(0), D(0)
        cls = sorted({gate_class(w) for w in o.get("refused_by") or ()})
        hard = "HARD_SAFETY" in cls
        score = None
        if tr is not None and tr.is_finite():
            score = tr - cost + (rw if tr > 0 else D(0))
        is_chosen = bool(o.get("executable")) and o.get("plan") is not None \
            and key(o["plan"]) == ck and bool(ck)
        if is_chosen:
            why = "chosen"
        elif o.get("executable"):
            why = "not_positive" if (score is None or score <= 0) \
                else "lower_score_or_not_selected"
        elif hard:
            why = "hard_safety_gate"
        elif o.get("fits_caps") is False:
            why = "exceeds_caps"
        else:
            why = "tactical_gate_brain_act_off"
        r = {"id": o.get("id"), "kind": o.get("kind"),
             "plan": [list(map(str, x)) for x in (o.get("plan") or ())],
             "executable": bool(o.get("executable")),
             "refused_by": list(o.get("refused_by") or ()),
             "gate_class": cls,
             "trading_usd": None if tr is None else str(tr),
             "reward_payable_usd": str(rw),
             "reward_theoretical_usd": o.get("reward_theoretical"),
             "cost_usd": str(cost), "fits_caps": o.get("fits_caps"),
             "score_usd": None if score is None else str(score),
             "verdict": why}
        rows.append(r)
        if score is not None and score > 0 and not hard and \
                o.get("fits_caps") is not False and \
                (best is None or score > D(best["score_usd"])):
            best = r
    chosen_row = next((r for r in rows if r["verdict"] == "chosen"), None)
    return {"chosen": chosen_row,
            "rejected": [r for r in rows if r["verdict"] != "chosen"],
            "best_seen": None if best is None else
            {k: best[k] for k in ("id", "kind", "plan", "score_usd",
                                  "executable", "refused_by")},
            "best_seen_differs": best is not None and (
                chosen_row is None or best["id"] != chosen_row["id"]),
            "options": len(rows),
            "label": "evaluated options; only `chosen` is executed"}


# ------------------------------------------------- brain: ACT (default off)
# PMUS_L5_BRAIN_ACT. The candidates are ONLY sub-plans of the additions the
# existing gates admitted: each admitted level left out, or kept at any
# whole size from the minimum to its admitted size. A sub-plan can
# therefore never contain a price or a size the gates did not admit; the
# engine still sends every order through place() / final_gate.
def act_plans(admitted: Iterable, min_qty: Any = 1, max_plans: int = 256
              ) -> list:
    """Sub-plans of `admitted` [(side, px, qty)], largest total size first
    (so a tie keeps the larger plan, i.e. the admitted set)."""
    from itertools import product
    adm = [(s, D(str(p)), int(D(str(q)))) for s, p, q in admitted][:8]
    mq = max(1, int(D(str(min_qty or 1)).to_integral_value(
        rounding="ROUND_CEILING")))
    opts = [[0] + list(range(mq, q + 1)) for _s, _p, q in adm]
    n = 1
    for o in opts:
        n *= len(o)
    if n > max_plans:                      # all-or-nothing per level
        opts = [[0, q] if q >= mq else [0] for _s, _p, q in adm]
    out = []
    for qs in product(*opts):
        pl = tuple((s, p, D(q)) for (s, p, _q), q in zip(adm, qs) if q > 0)
        if pl:
            out.append(pl)
    out.sort(key=lambda pl: -sum(q for _s, _p, q in pl))
    return out[:max(0, int(max_plans))]


def act_evaluate(plan: Iterable, ctx: dict) -> tuple:
    """(trading, reward, cost) in USD for one sub-plan, for choose_plan.

      trading = sum q x fill_prob x (edge - adverse_selection)
                edge = conservative fair - price - fee (per contract);
                adverse_selection = measured markout cost for the sport and
                phase where enough fills exist, else the configured
                allowance; fill_prob = fill-rate proxy at that level
      reward  = marginal PAYABLE reward of the whole plan (the ledger;
                0 until calibrated)
      cost    = risk cost of the worst-case unpaired exposure the plan adds
                + request cost of its orders (sends and expected cancels)

    ctx: {"edge", "as", "fill": {(side, px): USD or prob},
          "reward": plan -> USD or None, "risk": plan -> USD,
          "req_cost_per_order": USD}. A missing edge / fill / AS for any
    order raises KeyError (choose_plan then refuses the plan)."""
    plan = tuple(plan)
    tr = D(0)
    for s, p, q in plan:
        k = (s, D(str(p)))
        tr += D(str(q)) * D(str(ctx["fill"][k])) * (
            D(str(ctx["edge"][k])) - D(str(ctx["as"][k])))
    rw = ctx["reward"](plan) if ctx.get("reward") else None
    cost = D(str(ctx["risk"](plan))) if ctx.get("risk") else D(0)
    cost += D(str(ctx.get("req_cost_per_order") or 0)) * len(plan)
    return tr, rw, cost


def act_valid(plan: Iterable, admitted: Iterable, min_qty: Any = 1,
              max_qty: Any = None) -> bool:
    """True only when `plan` is a sub-plan of `admitted`: same side and
    price, whole size between the minimum and the admitted size (and
    max_qty), no level twice. The engine drops a plan that is not."""
    try:
        adm = {(s, D(str(p))): D(str(q)) for s, p, q in admitted}
        seen = set()
        for s, p, q in plan:
            k, q = (s, D(str(p))), D(str(q))
            if k not in adm or k in seen or q != q.to_integral_value() \
                    or q < max(D(1), D(str(min_qty or 1))) or q > adm[k] \
                    or (max_qty is not None and q > D(str(max_qty))):
                return False
            seen.add(k)
        return True
    except (ArithmeticError, ValueError, TypeError):
        return False


# ------------------------------------------------- brain: learning (pure)
# Outcome -> estimate, statistically disciplined. An estimate is the
# configured PRIOR until `min_n` EFFECTIVE observations exist (correlated
# fills are one observation: the caller clusters), then the shrunk mean
# (k * prior + n * mean) / (k + n), moved at most `step` per update and
# always inside [lo, hi]. With `down_min_n`, a value BELOW the prior (the
# loosening direction of a cost) is used only once n >= down_min_n; above
# the prior it may rise as soon as min_n is met. These estimates only enter
# the brain's SCORE inside the admissible set; no gate reads them.
def _fnum(v: Any, default: float) -> float:
    """float(v) for a finite number or numeric string, else `default`.
    Checks the type first: no exception is raised for None / lists."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str, D)):
        return default
    try:
        f = float(v)
    except ValueError:
        return default
    return f if f == f and abs(f) != float("inf") else default


def learn_clean(b: Any, prior: float, lo: float, hi: float,
                down_min_n: Optional[float] = None) -> dict:
    """A stored bucket made safe to use: non-finite, missing or out-of-range
    values are reset or clamped (a hand-edited state file cannot push an
    estimate outside [lo, hi] or below the prior without the sample)."""
    num = _fnum
    b = b if isinstance(b, dict) else {}
    n = max(0.0, min(1e6, num(b.get("n"), 0.0)))
    mean = max(-1e3, min(1e3, num(b.get("mean"), prior)))
    est = max(lo, min(hi, num(b.get("est"), prior)))
    if down_min_n is not None and est < prior and n < down_min_n:
        est = max(lo, min(hi, prior))
    return {"n": n, "mean": mean, "est": est}


def learn_update(b: Any, x: float, prior: float, *, k: float, min_n: float,
                 step: float, lo: float, hi: float,
                 down_min_n: Optional[float] = None) -> dict:
    """One new EFFECTIVE observation `x` into bucket `b`. Returns the new
    bucket {"n", "mean", "est", "w"} (w = shrinkage weight on the data)."""
    c = learn_clean(b, prior, lo, hi, down_min_n)
    x = float(x)
    if x != x or abs(x) == float("inf"):
        return dict(c, w=0.0)
    n = c["n"] + 1.0
    mean = c["mean"] + (x - c["mean"]) / n if c["n"] > 0 else x
    target, w = prior, 0.0
    if n >= min_n:
        w = n / (n + k)
        target = (k * prior + n * mean) / (k + n)
        if down_min_n is not None and target < prior and n < down_min_n:
            target, w = prior, 0.0
    est = max(c["est"] - step, min(c["est"] + step, target))
    return {"n": n, "mean": mean, "est": max(lo, min(hi, est)), "w": w}


def learn_weight(b: Any, *, k: float, min_n: float) -> float:
    n = _fnum(b.get("n") if isinstance(b, dict) else None, 0.0)
    return n / (n + k) if n >= min_n else 0.0


def rate_estimate(events: float, exposure: float, prior: float, *,
                  prior_exposure: float, min_exposure: float, lo: float,
                  hi: float) -> dict:
    """A rate (events per unit exposure) shrunk to its prior:
    (prior * prior_exposure + events) / (prior_exposure + exposure), the
    prior itself below `min_exposure`. Computed from cumulative counters,
    so reading it twice learns nothing twice. No events over a long
    exposure LOWERS the rate; it never raises anything."""
    ev, ex = max(0.0, _fnum(events, 0.0)), max(0.0, _fnum(exposure, 0.0))
    if ex < min_exposure:
        return {"est": max(lo, min(hi, prior)), "w": 0.0, "exposure": ex}
    est = (prior * prior_exposure + ev) / (prior_exposure + ex)
    return {"est": max(lo, min(hi, est)),
            "w": ex / (ex + prior_exposure), "exposure": ex}


def ring_add(ring: list, key: str, cap: int) -> bool:
    """Remember `key` in a bounded list. False if it was already there (the
    outcome was learned from before: never twice)."""
    if key in ring:
        return False
    ring.append(key)
    if len(ring) > cap:
        del ring[:len(ring) - cap]
    return True


#: a market whose quoting is unproductive is put on hold (strategy_action's
#: "churn" fact: nothing new is added) and returns to normal after hold_s.
#: Level and size changes come from strategy_action ("reduce" on learned
#: negative markouts), not from a second tactic table.
TACTICS = ("normal", "hold")


def tactic_verdict(rec: dict, now: float, *, min_orders: int, dwell_s: float,
                   rest_min_s: float, mandatory_share: float,
                   hold_s: float) -> dict:
    """Should this market's tactic change? `rec`: {"mode", "since", "n"
    (resolved orders since), "rest_s", "mand", "disc", "fills"}.
    Unproductive = at least `min_orders` resolved orders over at least
    `dwell_s`, none filled, mean rest under `rest_min_s` and at least
    `mandatory_share` of them cancelled for a mandatory reason. Then the
    next tactic in TACTICS; `hold` ends after `hold_s` (back to normal).
    Nothing changes before the dwell: no thrashing."""
    mode = rec.get("mode") if rec.get("mode") in TACTICS else "normal"
    age = now - _fnum(rec.get("since"), now)
    n = max(0, int(_fnum(rec.get("n"), 0.0)))
    out = {"mode": mode, "to": mode, "why": "dwell" if age < dwell_s
           else "not_enough_orders", "age_s": round(age, 1), "n": n}
    if mode == "hold":
        if age >= hold_s:
            out.update(to="normal", why="hold_elapsed")
        return out
    if age < dwell_s or n < min_orders:
        return out
    rest = _fnum(rec.get("rest_s"), 0.0) / n
    mand = _fnum(rec.get("mand"), 0.0) / n
    fills = int(_fnum(rec.get("fills"), 0.0))
    out.update(mean_rest_s=round(rest, 1), mandatory_share=round(mand, 3),
               fills=fills)
    if fills == 0 and rest < rest_min_s and \
            mand >= mandatory_share:
        out.update(to=TACTICS[TACTICS.index(mode) + 1],
                   why="unproductive:no_fill_short_rest_mandatory_churn")
    else:
        out["why"] = "productive_or_inconclusive"
    return out


def cancel_class(reason: Any) -> str:
    """mandatory_safety (fair guard / no fair / pause / lock / cap / stop /
    budget / anything unknown), mandatory_admission (the order's own price
    no longer passes the admission inequality: not admissible, so it can
    not be kept) or discretionary (brain or tactical economics)."""
    w = str(reason or "")
    if w.startswith("best_bid:"):
        w = w[len("best_bid:"):]
    if w.startswith("brain:") or w in ("level_excess",
                                       "economic:progressive_step"):
        return "discretionary"
    if w == "economic:admission_fails":
        return "mandatory_admission"
    return "mandatory_safety"
