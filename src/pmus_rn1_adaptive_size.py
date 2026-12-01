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
    "brain",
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
    if ctx.get("sweep"):
        # SWEEP RISK (brain score only): the extra expected loss of the
        # plan's levels being filled TOGETHER by one price jump
        cost += D(str(ctx["sweep"](plan)))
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


# ------------------------------------------- brain: CANDIDATES (default off)
# PMUS_L5_BRAIN_CANDIDATES (issue #251, 1 Dec 2026). act_plans() can only
# drop or shrink the additions the engine's greedy pass admitted. The two
# pure helpers below let the engine offer the brain a WIDER set to choose
# from: every price within the configured depths that passes the SAME
# economic admission on its own, at any whole size up to the existing size
# limit, on either side. The joint rules the greedy pass applied in order
# (levels per side, pair cap between the two sides) are then checked on the
# WHOLE plan. Nothing here admits, sends or cancels: the caller supplies
# the admission and the caps, and every order still goes through place().
def candidate_universe(sides: Iterable[str], touch: Any, tick: Any,
                       depths: Iterable[int], kept: Any, admit: Any,
                       max_qty: Any, min_qty: Any = 1, seed: Iterable = (),
                       max_items: int = 8) -> list:
    """[(side, px, max whole qty)]: `seed` (the additions the engine already
    admitted, kept first so a bound never drops them), then every
    touch - k x tick for k in `depths` on each of `sides` that is not
    already resting (`kept[side]`), for which admit(side, px) is True and
    max_qty(side, px) >= min_qty. Never more than `max_items` (<= 8, the
    plan bound of choose_plan). Any doubt about an item leaves it out."""
    out, seen = [], set()
    cap = max(0, min(int(max_items), 8))
    mq = max(D(1), D(str(min_qty or 1))).to_integral_value(
        rounding="ROUND_CEILING")
    for s, p, q in seed or ():
        k = (s, D(str(p)))
        if k not in seen and len(out) < cap:
            seen.add(k)
            out.append((s, k[1], D(str(q))))
    tk = D(str(tick))
    try:
        ks = sorted({int(k) for k in depths if int(k) >= 0})
    except (TypeError, ValueError):
        ks = []
    for k in ks:
        for s in sides:
            if len(out) >= cap:
                return out
            try:
                if s not in ("YES", "NO"):
                    continue
                px = D(str(touch[s])) - k * tk
                if (s, px) in seen or not px.is_finite() or \
                        not 0 < px < 1 or \
                        px in {D(str(x)) for x in (kept or {}).get(s, ())}:
                    continue
                if admit(s, px) is not True:
                    continue
                q = D(str(max_qty(s, px))).to_integral_value(
                    rounding="ROUND_FLOOR")
                if not q.is_finite() or q < mq:
                    continue
            except Exception:                             # noqa: BLE001
                continue                  # any doubt: not offered
            seen.add((s, px))
            out.append((s, px, q))
    return out


def candidate_joint_ok(plan: Iterable, partners: Any, pair_cap: Any,
                       free: Any) -> bool:
    """The joint rules of the engine's ladder, on a whole plan:

      * at most free[side] new levels on a side;
      * a bid plus the DEAREST price it could pair with stays inside the
        pair cap. It could pair with partners[side] (the other side's
        resting bids, and its held average when that side holds more) and
        with the plan's own bids on the other side.

    False on any doubt."""
    try:
        plan = [(s, D(str(p))) for s, p, _q in plan]
        cap = D(str(pair_cap)) + D("0.0000001")
        for side in ("YES", "NO"):
            if sum(1 for s, _p in plan if s == side) > int(free[side]):
                return False
        for s, p in plan:
            opp = [D(str(x)) for x in (partners or {}).get(s, ())] + [
                p2 for s2, p2 in plan if s2 != s]
            if opp and p + max(opp) > cap:
                return False
        return True
    except (ArithmeticError, ValueError, TypeError, KeyError):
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


# ERA-AWARE estimates. The stored history mixes controllers: fills of the
# CURRENT strategy count fully, fills of an EARLIER controller count with
# the weight `w` (a small discount). A bucket keeps the weighted effective
# n (`n`), the part of it that came from the current strategy (`n_cur`) and
# the RAW counts (`raw`, `raw_old`). An estimate may fall BELOW its prior
# (the loosening direction of a cost) only on `down_min_n` effective
# observations of the CURRENT strategy: earlier-era data alone never
# loosens. Recency: when a new observation arrives, the evidence already in
# the bucket is halved per `half_life_s` of time between them (nothing
# decays while no observation arrives: low activity changes nothing).
def learn_clean_era(b: Any, prior: float, lo: float, hi: float,
                    down_min_n: Optional[float] = None) -> dict:
    c = learn_clean(b, prior, lo, hi, None)
    b = b if isinstance(b, dict) else {}
    n_cur = max(0.0, min(c["n"], _fnum(b.get("n_cur"), 0.0)))
    raw = max(0.0, min(1e9, _fnum(b.get("raw"), 0.0)))
    raw_old = max(0.0, min(raw, _fnum(b.get("raw_old"), 0.0)))
    est = c["est"]
    if down_min_n is not None and est < prior and n_cur < down_min_n:
        est = max(lo, min(hi, prior))
    return {"n": c["n"], "mean": c["mean"], "est": est, "n_cur": n_cur,
            "raw": raw, "raw_old": raw_old,
            "t": max(0.0, _fnum(b.get("t"), 0.0))}


def learn_update_era(b: Any, x: float, prior: float, *, w: float,
                     current: bool, t: float, half_life_s: float, k: float,
                     min_n: float, step: float, lo: float, hi: float,
                     down_min_n: Optional[float] = None) -> dict:
    """One observation `x` of weight `w` (1 = current strategy) seen at
    time `t` into bucket `b`. Returns the new bucket (with "w", the
    shrinkage weight on the data)."""
    c = learn_clean_era(b, prior, lo, hi, down_min_n)
    x, t = float(x), _fnum(t, c["t"])
    w = max(0.0, min(1.0, _fnum(w, 0.0)))
    if x != x or abs(x) == float("inf"):
        return dict(c, w=0.0)
    n, n_cur = c["n"], c["n_cur"]
    if half_life_s and half_life_s > 0 and c["t"] > 0 and t > c["t"]:
        f = 0.5 ** ((t - c["t"]) / float(half_life_s))
        n, n_cur = n * f, n_cur * f
    out = dict(c, raw=c["raw"] + 1.0,
               raw_old=c["raw_old"] + (0.0 if current else 1.0),
               t=max(c["t"], t), w=0.0)
    if w <= 0:
        return out
    n2 = n + w
    mean = c["mean"] + w * (x - c["mean"]) / n2 if n > 0 else x
    n_cur2 = n_cur + (w if current else 0.0)
    target, wt = prior, 0.0
    if n2 >= min_n:
        wt = n2 / (n2 + k)
        target = (k * prior + n2 * mean) / (k + n2)
        if down_min_n is not None and target < prior and \
                n_cur2 < down_min_n:
            target, wt = prior, 0.0
    est = max(c["est"] - step, min(c["est"] + step, target))
    out.update(n=n2, mean=mean, est=max(lo, min(hi, est)), w=wt,
               n_cur=n_cur2)
    return out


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


# --------------------------------------- brain: market allocation (pure)
# PMUS_L5_BRAIN_ALLOC. Which markets deserve the quoting slots. Everything
# here ranks markets the selection already found ELIGIBLE; nothing here
# knows a gate, a venue or a clock. All amounts are USD per slot-hour.
def alloc_market_score(inp: dict) -> dict:
    """Marginal economics of giving ONE quoting slot to a market, reward
    excluded (the reward is a property of the SET of markets held: see
    alloc_values).

      trading   = sum over the ladder levels the admission inequality
                  admits of qty x fill rate (per contract-hour) x edge
      adverse   = the same sum with the learned adverse-selection cost
      execution = expected mandatory cancels per hour x requests per
                  cancel-and-replace x request cost
      inventory = risk cost x worst-case unpaired dollars (the inventory
                  already held in the market included)
      learned   = the sport's settled record (0 until the sample is met)

    `inp`: {"levels": [{"qty", "edge", "as", "fill_h"}], "churn_per_h",
    "req_cost_usd", "reqs_per_churn", "risk_unpaired_usd",
    "risk_cost_per_usd_h", "econ_usd_h", "capital_usd"}. A value that is
    missing or not a finite number makes the score unknown (None): an
    unknown market is never preferred."""
    out = {"known": False, "base_usd_h": None}
    try:
        tr = adv = 0.0
        for lv in inp.get("levels") or ():
            q, e, a, f = (float(lv["qty"]), float(lv["edge"]),
                          float(lv["as"]), float(lv["fill_h"]))
            if not all(x == x and abs(x) != float("inf")
                       for x in (q, e, a, f)) or q < 0 or f < 0:
                return out
            tr += q * f * e
            adv += q * f * a
        churn = max(0.0, float(inp.get("churn_per_h") or 0.0))
        ex = churn * max(0.0, float(inp.get("reqs_per_churn") or 0.0)) * \
            max(0.0, float(inp.get("req_cost_usd") or 0.0))
        inv = max(0.0, float(inp.get("risk_unpaired_usd") or 0.0)) * \
            max(0.0, float(inp.get("risk_cost_per_usd_h") or 0.0))
        econ = float(inp.get("econ_usd_h") or 0.0)
        cap = max(0.0, float(inp.get("capital_usd") or 0.0))
        base = tr - adv - ex - inv + econ
        if base != base or abs(base) == float("inf"):
            return out
        out.update(known=True, trading_usd_h=round(tr, 6),
                   adverse_usd_h=round(adv, 6), exec_cost_usd_h=round(ex, 6),
                   inventory_cost_usd_h=round(inv, 6),
                   learned_usd_h=round(econ, 6), base_usd_h=round(base, 6),
                   capital_usd=round(cap, 4))
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return {"known": False, "base_usd_h": None}
    return out


def alloc_set_value(held: Iterable[str], base: dict, deltas: dict,
                    payable: Callable[[list], float], horizon_h: float
                    ) -> tuple:
    """(value, payable reward) in USD/h of holding the set `held`: the sum
    of its members' known base scores plus the payable reward of the SET
    (see alloc_values)."""
    held = list(held)
    d = [x for s in held for x in (deltas.get(s) or ())]
    rw = max(0.0, float(payable(d))) / max(1e-9, float(horizon_h)) \
        if d else 0.0
    return sum(float(base[s]) for s in held
               if base.get(s) is not None) + rw, rw


def alloc_values(held: Iterable[str], base: dict, deltas: dict,
                 payable: Callable[[list], float], horizon_h: float
                 ) -> dict:
    """Value of holding the set `held`, and what each member adds to it.

    `base` {slug: USD/h without reward}; `deltas` {slug: [(minimum-payout
    group, USD the market adds to that group's projection)]}; `payable`
    turns the summed additions of a SET into payable USD (the ledger's
    minimum scope and calibration: 0 below the minimum, 0 uncalibrated).
    The reward of a member is the set's payable reward minus the set's
    without it, so a group that only crosses the minimum because two
    markets of it are held together is credited to that pair, once."""
    held = list(held)
    val, tot = alloc_set_value(held, base, deltas, payable, horizon_h)
    rw = {s: round(tot - alloc_set_value(
        [x for x in held if x != s], base, deltas, payable, horizon_h)[1],
        6) if deltas.get(s) else 0.0 for s in held}
    return {"reward_usd_h": rw,
            "value_usd_h": {s: None if base.get(s) is None
                            else round(float(base[s]) + rw[s], 6)
                            for s in held},
            "set_reward_usd_h": round(tot, 6),
            "set_value_usd_h": round(val, 6)}


def alloc_fill(held: Iterable[str], cands: Iterable[str], free: int,
               base: dict, deltas: dict, payable: Callable[[list], float],
               horizon_h: float, max_cands: int = 8, max_sets: int = 256
               ) -> list:
    """The order in which candidates should take `free` slots: the subset
    of that size (among the first `max_cands` candidates by stand-alone
    value, unknown scores excluded) that adds the most to the held set,
    its members first (best first), then every other candidate by what it
    alone would add. Searching SETS is what lets two markets of one
    programme-period group be preferred together where each alone stays
    under the payout minimum. Candidates with an unknown score keep their
    given order, after the known ones."""
    from itertools import combinations
    held = list(held)
    cands = list(dict.fromkeys(cands))
    known = [c for c in cands if base.get(c) is not None]

    def value(ss: list) -> float:
        return alloc_set_value(ss, base, deltas, payable, horizon_h)[0]
    v0 = value(held)
    alone = {c: value(held + [c]) - v0 for c in known}
    idx = {c: i for i, c in enumerate(cands)}
    rank = sorted(known, key=lambda c: (-alone[c], idx[c]))
    top = rank[:max(0, int(max_cands))]
    best: tuple = ()
    k = max(0, min(int(free), len(top)))
    if k >= 2 and any(deltas.get(c) for c in top):
        best_v, n = value(held + top[:k]), 0
        for sub in combinations(top, k):
            n += 1
            if n > max_sets:
                break
            v = value(held + list(sub))
            # a set is preferred to the k best stand-alone picks only
            # when it is worth more than they are together
            if v > best_v + 1e-12:
                best, best_v = sub, v
    first = sorted(best, key=lambda c: (-alone[c], idx[c]))
    rest = [c for c in rank if c not in first]
    return first + rest + [c for c in cands if c not in known]


def alloc_switch(holder: Optional[dict], cand: Optional[dict], *,
                 gain_usd_h: Optional[float], switch_cost_usd_h: float,
                 margin_usd_h: float, now: float, dwell_s: float,
                 switch_times: Iterable[float], max_per_hour: int,
                 gap_s: float, persist_since: Optional[float],
                 persist_s: float) -> dict:
    """Should the slot of `holder` go to `cand`? Pure; the caller executes
    nothing unless "switch" is True. Refusals, in this order:

      no_candidate / no_releasable_holder / score_unknown
      holder_blocked:<why>      the holder may not be released
      min_dwell                 the holder has not had its slot long enough
      max_switches_per_hour     the hourly switch budget is spent
      switch_gap                too soon after the last switch
      below_switching_cost      gain < cost of the switch + margin
      not_persistent            the advantage has not lasted persist_s

    `gain_usd_h` is the value of the held set with the candidate in the
    holder's place minus its value now."""
    out = {"switch": False, "why": None,
           "out": (holder or {}).get("slug"), "into": (cand or {}).get("slug"),
           "gain_usd_h": None if gain_usd_h is None else round(gain_usd_h, 6),
           "switch_cost_usd_h": round(float(switch_cost_usd_h), 6),
           "margin_usd_h": round(float(margin_usd_h), 6),
           "needed_usd_h": round(float(switch_cost_usd_h) +
                                 float(margin_usd_h), 6)}
    recent = [t for t in switch_times
              if isinstance(t, (int, float)) and 0 <= now - t < 3600.0]
    out["switches_last_hour"] = len(recent)
    if cand is None:
        out["why"] = "no_candidate"
    elif holder is None:
        out["why"] = "no_releasable_holder"
    elif gain_usd_h is None or gain_usd_h != gain_usd_h:
        out["why"] = "score_unknown"
    elif holder.get("blocked"):
        out["why"] = "holder_blocked:%s" % holder["blocked"]
    elif now - _fnum(holder.get("since"), now) < dwell_s:
        out["why"] = "min_dwell"
        out["held_s"] = round(now - _fnum(holder.get("since"), now), 1)
    elif len(recent) >= max(0, int(max_per_hour)):
        out["why"] = "max_switches_per_hour"
    elif recent and now - max(recent) < gap_s:
        out["why"] = "switch_gap"
    elif gain_usd_h < float(switch_cost_usd_h) + float(margin_usd_h):
        out["why"] = "below_switching_cost"
    elif persist_since is None or now - float(persist_since) < persist_s:
        out["why"] = "not_persistent"
    else:
        out.update(switch=True, why="better_candidate_after_costs")
    return out


# ------------------------------------------------ brain: sweep risk (pure)
# A resting ladder is not n independent bids. In a market whose price moves
# several ticks at a time (jump pauses), one move fills every level it
# passes in the same second (production 30 Nov: four levels filled within
# one second, 5-minute markouts -8.5c .. -11.5c). The brain therefore
# scores a level's adverse selection as a MIXTURE of two ways of filling:
#   normal flow   -> the level's adverse-selection cost (learned / allowance)
#   a jump (sweep)-> the mean size of the jumps that reach the level, in
#                    ticks x tick (the fair moves with the jump; the depth
#                    of the level is already in its edge), x (1 + level_k x
#                    (levels on the side that the same jump fills - 1)):
#                    the fills of one event are ONE position taken with no
#                    reassessment in between
# with the share of jump fills = competing rates: (jumps/h against the side
# that reach the level) / (that + the level's normal fill rate per hour).
# Everything is an observation the engine had BEFORE the decision (the
# market's own jump record, its sport/phase record, the learned fill rate).
# It enters the brain's SCORE only: no gate, no admission, no cap reads it.
def sweep_adverse(k: int, as_usd: Any, fill_rate_h: Any, jump_rate_h: Any,
                  jump_sizes: Iterable, tick: Any, *, prior_ticks: float = 2.0,
                  n_side: int = 1, level_k: float = 0.0,
                  max_usd: float = 0.15) -> dict:
    """Adverse-selection cost per contract (USD) of a level `k` ticks
    behind the best bid, sweep risk included. Never below `as_usd`.
    `jump_sizes`: sizes in ticks of the jumps observed (any direction);
    one pseudo-observation of `prior_ticks` is added so a single jump does
    not define the distribution. No jumps observed (rate 0) -> `as_usd`."""
    a0 = max(0.0, _fnum(as_usd, 0.0))
    out = {"as_usd": a0, "share": 0.0, "jump_ticks": None, "p_reach": 0.0,
           "n_side": int(max(1, n_side))}
    lam = max(0.0, _fnum(jump_rate_h, 0.0))
    tk = _fnum(tick, 0.0)
    if lam <= 0 or tk <= 0:
        return out
    sizes = [float(x) for x in jump_sizes
             if isinstance(x, (int, float)) and not isinstance(x, bool)
             and 1 <= x <= 99][-64:]
    sizes.append(max(1.0, _fnum(prior_ticks, 2.0)))
    reach = max(1, int(k))
    hit = [x for x in sizes if x >= reach]
    if not hit:
        return out
    p = len(hit) / len(sizes)
    jbar = sum(hit) / len(hit)
    lam_adv = 0.5 * lam * p
    r = max(0.0, _fnum(fill_rate_h, 0.0))
    share = lam_adv / (lam_adv + r) if lam_adv + r > 0 else 0.0
    n = max(1, int(n_side))
    loss = jbar * tk * (1.0 + max(0.0, _fnum(level_k, 0.0)) * (n - 1))
    a = (1.0 - share) * a0 + share * max(a0, loss)
    out.update(as_usd=max(a0, min(max(a0, _fnum(max_usd, 0.15)), a)),
               share=round(share, 4), jump_ticks=round(jbar, 3),
               p_reach=round(p, 4))
    return out


# -------------------------------------- brain: one-sided inventory (pure)
# A market holding one side has three actions; none is forced and there is
# no timer. All three are judged on the SAME marginal economics, relative
# to holding (0):
#   COMPLETE  bid the other side: each contract that fills is worth its own
#             edge after adverse selection (conservative fair of that side
#             - price - fee: locking 1 - pair cost instead of carrying the
#             held contract at its fair) PLUS the risk cost of the unpaired
#             dollars it retires, minus the request cost
#   ADD       bid the held side again: edge after adverse selection MINUS
#             the risk cost of the unpaired dollars it adds, minus requests
#   HOLD      send nothing: the inventory settles; its own value
#             (conservative fair - cost - risk cost of the residual) is
#             reported, and is the baseline both others are measured from
# The best one wins; a tie or nothing positive is HOLD.
def inventory_action(inp: dict) -> dict:
    """{"action": "complete" | "add" | "hold" (| "both" with
    `independent_add`: each of the two is positive on its own), "values"}.

    `inp`: {"unpaired_qty", "avg_cost", "fair_c_held" (None unknown),
    "risk_rate" (USD per unpaired USD over the scoring horizon),
    "req_cost_per_order", "pair_cap" (optional),
    "complete": [{"qty", "px", "fill", "edge", "as"}], "add": [...],
    "reward_complete", "reward_add" (payable USD, default 0)}.
    A completion level whose price + average cost held is above `pair_cap`
    is not counted. Missing / non-finite numbers -> hold."""
    out = {"action": "hold", "why": "nothing_better_than_holding",
           "values": {"hold_usd": 0.0, "complete_gain_usd": None,
                      "add_gain_usd": None, "hold_ev_usd": None}}
    try:
        uq = max(0.0, float(inp.get("unpaired_qty") or 0.0))
        avg = float(inp.get("avg_cost") or 0.0)
        rr = max(0.0, float(inp.get("risk_rate") or 0.0))
        req = max(0.0, float(inp.get("req_cost_per_order") or 0.0))
        cap = inp.get("pair_cap")
        fair = inp.get("fair_c_held")
        if fair is not None:
            out["values"]["hold_ev_usd"] = round(
                uq * (float(fair) - avg) - rr * uq * avg, 6)

        def gain(rows: Any, completing: bool) -> Optional[float]:
            g, left, n = 0.0, uq, 0
            for r in rows or ():
                q, px, f = float(r["qty"]), float(r["px"]), float(r["fill"])
                e, a = float(r["edge"]), float(r["as"])
                if not all(x == x and abs(x) != float("inf")
                           for x in (q, px, f, e, a)) or q <= 0:
                    raise ValueError("level")
                if completing and cap is not None and \
                        px + avg > float(cap) + 1e-9:
                    continue
                n += 1
                g += q * f * (e - a)
                if completing:
                    pair = min(q, left)
                    left -= pair
                    g += pair * f * rr * avg      # unpaired dollars retired
                else:
                    g -= q * f * rr * px          # unpaired dollars added
            return None if n == 0 else g - req * n
        gc = gain(inp.get("complete"), True) if uq > 0 else None
        ga = gain(inp.get("add"), False)
        if gc is not None:
            gc += float(inp.get("reward_complete") or 0.0)
        if ga is not None:
            ga += float(inp.get("reward_add") or 0.0)
        out["values"].update(
            complete_gain_usd=None if gc is None else round(gc, 6),
            add_gain_usd=None if ga is None else round(ga, 6))
        best = max((v, k) for v, k in ((gc, "complete"), (ga, "add"))
                   if v is not None) if (gc is not None or ga is not None) \
            else None
        if inp.get("independent_add") is True and gc is not None and \
                ga is not None and gc > 1e-12 and ga > 1e-12:
            # ASYMMETRIC BUILD: adding to the side held is its own
            # decision; both bids are worth their cost, so both are sent
            out.update(action="both",
                       why="complete_and_add_each_positive_after_costs")
        elif best is not None and best[0] > 1e-12:
            out.update(action=best[1],
                       why="best_marginal_value_after_costs")
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return {"action": "hold", "why": "inputs_unknown",
                "values": {"hold_usd": 0.0, "complete_gain_usd": None,
                           "add_gain_usd": None, "hold_ev_usd": None}}
    return out


#: what PMUS_L5_BRAIN_ACT may do, by part (PMUS_L5_BRAIN_ACT_SCOPE)
ACT_SCOPES = ("plan", "cancel", "release", "alloc", "inventory")


def parse_act_scope(raw: Any) -> frozenset:
    """PMUS_L5_BRAIN_ACT_SCOPE: comma list of ACT_SCOPES. Empty / unset =
    all (the behaviour of PMUS_L5_BRAIN_ACT=1 before the scope existed).
    Unknown words are ignored; a list with no known word acts on NOTHING
    (fail closed: a typo never widens what the brain does)."""
    parts = [p.strip().lower() for p in str(raw or "").split(",")
             if p.strip()]
    if not parts:
        return frozenset(ACT_SCOPES)
    return frozenset(p for p in parts if p in ACT_SCOPES)


# ---------------------------------- brain: inventory selection (pure)
# Which inventory a resting bid would acquire. Three inputs to the brain's
# SCORE, none of them a gate and none of them a preference for a price:
#   price_bucket   the settled-results scorecard's key (sport x price range)
#   side_state     is the side this bid buys strengthening, stable or
#                  deteriorating, from the fair / venue-mid path the engine
#                  already read BEFORE the decision
#   state_cost     the learned adverse-selection bucket for (price range,
#                  side state); the prior is the same for every price range
PRICE_BUCKETS = ("lt35", "35to65", "gt65")
SIDE_STATES = ("strengthening", "stable", "deteriorating", "unknown")
#: horizons (seconds) a side's move is measured over
SIDE_HORIZONS_S = (30.0, 120.0, 600.0)


def price_bucket(px: Any) -> str:
    """"lt35" (< 0.35), "35to65", "gt65" (> 0.65) or "?"."""
    p = _fnum(px, float("nan"))
    if p != p or not 0.0 < p < 1.0:
        return "?"
    return "lt35" if p < 0.35 else "35to65" if p <= 0.65 else "gt65"


def _path_at(path: list, t: float) -> Optional[tuple]:
    """Last (t, v) of the ascending `path` with time <= t, or None."""
    lo, hi = 0, len(path)
    while lo < hi:
        mid = (lo + hi) // 2
        if path[mid][0] <= t:
            lo = mid + 1
        else:
            hi = mid
    return path[lo - 1] if lo else None


def side_state(path: Iterable, now: float, side: str, tick: Any, *,
               horizons: Iterable[float] = SIDE_HORIZONS_S,
               min_ticks: float = 2.0, z: float = 1.5, grid_s: float = 10.0,
               stale_s: float = 30.0) -> dict:
    """Is `side` strengthening, stable or deteriorating at `now`?

    `path`: [(time, value of YES)], readings taken at or before `now`
    (later ones are ignored: nothing after the decision is used). For each
    horizon h whose start the path covers:
        move_h = (value now - value h ago) in ticks, signed for the side
        thr_h  = max(min_ticks, z x noise x sqrt(h / grid_s))
    where noise is the robust size (median absolute change / 0.6745, in
    ticks) of the path's changes on a `grid_s` grid: a move counts only
    when it is at least `min_ticks` (the engine's own jump size) AND larger
    than what the path's recent noise explains. Each horizon votes +1 / 0
    / -1; the state is the sign of the sum. No horizon covered, a last
    reading older than `stale_s`, or bad inputs -> "unknown" (the caller
    treats it exactly as it treats no information). Pure; never raises."""
    out = {"state": "unknown", "moves": {}, "thr": {}, "noise_ticks": None,
           "votes": 0, "horizons": 0}
    try:
        tk = _fnum(tick, 0.0)
        now = float(now)
        if tk <= 0 or side not in ("YES", "NO"):
            return out
        pts = []
        for it in path or ():
            t_, v_ = _fnum(it[0], float("nan")), _fnum(it[1], float("nan"))
            if t_ == t_ and v_ == v_ and t_ <= now and 0.0 <= v_ <= 1.0:
                pts.append((t_, v_))
        if len(pts) < 2:
            return out
        pts.sort(key=lambda x: x[0])
        hs = sorted({float(h) for h in horizons if float(h) > 0})
        cur = pts[-1]
        if not hs or now - cur[0] > stale_s:
            return out
        sgn = 1.0 if side == "YES" else -1.0
        # noise: changes on a regular grid over the longest horizon
        g = max(1.0, float(grid_s))
        t0 = max(pts[0][0], now - hs[-1])
        vals, t_ = [], now
        while t_ >= t0 and len(vals) < 256:
            p_ = _path_at(pts, t_)
            if p_ is None:
                break
            vals.append(p_[1])
            t_ -= g
        difs = sorted(abs(a - b) / tk for a, b in zip(vals, vals[1:]))
        noise = 0.0
        if len(difs) >= 3:
            m_ = len(difs) // 2
            med = difs[m_] if len(difs) % 2 else (difs[m_ - 1] +
                                                  difs[m_]) / 2.0
            noise = med / 0.6745
        votes = known = 0
        for h in hs:
            if pts[0][0] > now - h:
                continue                      # the path does not cover h
            ref = _path_at(pts, now - h)
            if ref is None:
                continue
            mv = sgn * (cur[1] - ref[1]) / tk
            thr = max(float(min_ticks), float(z) * noise * (h / g) ** 0.5)
            known += 1
            votes += 1 if mv >= thr else -1 if mv <= -thr else 0
            out["moves"]["%d" % h] = round(mv, 3)
            out["thr"]["%d" % h] = round(thr, 3)
        out.update(noise_ticks=round(noise, 4), votes=votes, horizons=known)
        if known:
            out["state"] = "strengthening" if votes > 0 else \
                "deteriorating" if votes < 0 else "stable"
    except (TypeError, ValueError, ArithmeticError, IndexError, KeyError):
        return {"state": "unknown", "moves": {}, "thr": {},
                "noise_ticks": None, "votes": 0, "horizons": 0}
    return out


def side_state_merge(*states: Any) -> str:
    """One state from several paths (fair, venue mid): deteriorating if any
    path says so and none says strengthening, strengthening likewise, a
    conflict or all stable -> stable, all unknown -> unknown."""
    ss = [s for s in states if s in SIDE_STATES and s != "unknown"]
    if not ss:
        return "unknown"
    det, stg = "deteriorating" in ss, "strengthening" in ss
    return "deteriorating" if det and not stg else \
        "strengthening" if stg and not det else "stable"
