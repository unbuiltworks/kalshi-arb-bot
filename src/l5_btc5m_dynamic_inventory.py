"""BTC5m Win-Win DYNAMIC INVENTORY mode (pure; stdlib only; no I/O). DEFAULT OFF.

Only `L5_BTC5M_DYNAMIC_INVENTORY=ON` (exact) together with the two-sided Win-Win mode
(`L5_BTC5M_WINWIN_SEED=ON`, params phased=2 + two_sided_open) makes the executor use this module; with the
flag unset or any other value the executor never imports it and the Win-Win path is byte-identical.

It replaces only the PAIR-FIRST placement policy of `propose_set` (pair-target shading, averaging-down-only,
gap-only light side, INITIAL_PAIR_FIRST, fixed 0.5 seed, 210 s late cutoff, COMPLEMENT-only solo/rollback
exception) with a per-candidate ADMISSION RULE on the whole inventory. Every executor guard is unchanged:
`_place` (post-only guard, exposure cap, shared reservation, arming chain), slots 8/9, ONE_OUTSTANDING_ORDER,
exact-order cancel with cancel-confirmed-before-replace (a cancel_requested order stays OPEN and reserved),
the profit lock and every preflight. There is NO taker path: every proposal is a post-only maker BUY at the
side's current bid, which is strictly below that side's ask, so it never crosses.

ADMISSION RULE (owner-corrected). A single-side buy raises one settlement payoff and lowers the other; it never
improves both. For each candidate (side, price, qty):
  payoffs      both settlement payoffs of the filled inventory before and after the candidate fills
  EV           q * (p_hat(side) - haircut - price - fee); p_hat from a pluggable estimator (default: the
               side's book mid), lowered by the adverse-selection haircut. Admit only if the per-share edge
               p_hat - haircut - price - fee > ev_margin (never justified by an uncredited reward/rebate).
  worst case   over EVERY subset and partial fill of ALL outstanding orders plus the candidate (vertices for the
               floor, which is linear; the clip grid for the non-linear metrics): floor >= -window_loss (0.50),
               unmatched <= unmatched_usd (0.40) CHECKED SEPARATELY, per-side and exposure caps.
  inventory    existing qty / average all-in cost per side, remaining capacity per limit (logged).
  retention    one of RETENTION below.
  cap_usd      committed + new notional <= the executor's exposure cap.
Sizes come from bisection on the admission rule between [seed_min, seed_max] (flat) or [clip_min, clip_max]
(otherwise); the upper bound is the configured seed/clip, never the unused capacity.

RETENTION (`retention`), only once a profitable pair exists (high water > 0, both sides filled), as in
`WW.set_reserve_ok`:
  STRICT              reserved worst floor >= min(retain_frac * high_water, filled floor)  (current rule)
  EXEMPT_MIN_RAISING  as STRICT, but outstanding buys on the currently lower-payoff side that (cumulatively)
                      raise the minimum settlement payoff are left out of the retention computation (they still
                      count fully in every hard limit)
  SPLIT_BUDGET        the protected part min(retain_frac*hw, floor) less a separately accounted inventory-risk
                      budget (`inventory_risk_budget`, capped so protected - budget >= -window_loss)
No accumulation rule is established by settled evidence; this is offline/shadow development only.
"""
import itertools
import json
import os
from decimal import Decimal as D, InvalidOperation

from src import l5_btc5m_winwin_seed as WW

ENV = "L5_BTC5M_DYNAMIC_INVENTORY"
PARAMS_ENV = "L5_BTC5M_DYNAMIC_INVENTORY_PARAMS"
INVALID = "INVALID"
UP, DOWN, SIDES = WW.UP, WW.DOWN, WW.SIDES
ZERO, ONE, TICK, Q01 = D("0"), D("1"), D("0.01"), D("0.01")
STRICT, EXEMPT, SPLIT = "STRICT", "EXEMPT_MIN_RAISING", "SPLIT_BUDGET"
RETENTION = (STRICT, EXEMPT, SPLIT)

DEFAULTS = {"ev_margin": D("0.01"), "adverse_haircut": D("0.02"), "seed_min": D("0.5"), "seed_max": D("0.86"),
            "clip_min": D("0.05"), "clip_max": D("0.15"), "add_cutoff_s": D("285"), "retention": STRICT,
            "retain_frac": D("0.5"), "inventory_risk_budget": D("0.10"), "speculative": "OFF",
            "estimator": "mid"}
BOUNDS = {"ev_margin": (ZERO, D("0.5")), "adverse_haircut": (ZERO, D("0.5")), "seed_min": (Q01, D("2")),
          "seed_max": (Q01, D("2")), "clip_min": (Q01, D("0.5")), "clip_max": (Q01, D("0.5")),
          "add_cutoff_s": (ZERO, D("295")), "retain_frac": (ZERO, ONE),
          "inventory_risk_budget": (ZERO, D("0.5"))}


def on(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENV) or "").strip() == "ON"


def config(env=None):
    env = os.environ if env is None else env
    raw = (env.get(PARAMS_ENV) or "").strip()
    out = dict(DEFAULTS)
    if raw:
        try:
            doc = json.loads(raw)
            if not isinstance(doc, dict):
                return INVALID
            for k, v in doc.items():
                if k not in DEFAULTS or isinstance(v, bool):
                    return INVALID
                if k in ENUMS:
                    if v not in ENUMS[k]:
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
    if out["seed_min"] > out["seed_max"] or out["clip_min"] > out["clip_max"]:
        return INVALID
    return out


# ------------------------------------------------------------------ estimator
def mid_estimator(side, book):
    """default probability estimator: the side's book mid (no forecast)."""
    if not isinstance(book, dict):
        return None
    b, a = WW._d(book.get("bid")), WW._d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None
    m = (b + a) / 2
    return m if side == UP else ONE - m


def bid_estimator(side, book):
    """conservative estimator: the side's own bid (the price a buyer is already paid to wait at)."""
    return WW.bid_of(side, book)


#: pluggable estimators by name (param `estimator`); a caller may also pass prob_fn directly
ESTIMATORS = {"mid": mid_estimator, "bid": bid_estimator}
ENUMS = {"retention": RETENTION, "speculative": ("ON", "OFF"), "estimator": tuple(ESTIMATORS)}
RISK_REDUCING, SPECULATIVE = "RISK_REDUCING", "SPECULATIVE"


def ask_of(side, book):
    b, a = WW._d(book.get("bid")), WW._d(book.get("ask"))
    return a if side == UP else ONE - b


# ------------------------------------------------------------------ risk
def risk(qty, cost, orders, limits, gran=Q01):
    """worst case of the filled inventory plus EVERY subset / partial fill of `orders` [(side, q, px, fee)].
    Floor = min over outcomes of payoff (linear in the fill fractions: exact on the 2^n vertices, which the grid
    contains); unmatched / per-side / exposure on the clip grid. The floor is checked against window_loss and
    the unmatched cost against unmatched_usd, SEPARATELY."""
    lim = WW.bound_limits(limits)
    orders = [(s, WW._d(q) or ZERO, WW._d(px) or ZERO, WW._d(fe) or ZERO) for s, q, px, fe in orders]
    grids = [WW._levels(q, gran) for _, q, _, _ in orders]
    worst = {"floor": None, "unmatched": None, "side": None, "exposure": None}
    for combo in itertools.product(*grids):
        Q, Cs = dict(qty), dict(cost)
        for (s, q, px, fe), x in zip(orders, combo):
            if x > 0:
                Q[s] += x
                Cs[s] += x * px + (fe * x / q if q > 0 else ZERO)
        C = Cs[UP] + Cs[DOWN]
        h = UP if Q[UP] >= Q[DOWN] else DOWN
        l_ = DOWN if h == UP else UP
        m = {"floor": min(Q[UP], Q[DOWN]) - C,
             "unmatched": (Q[h] - Q[l_]) * Cs[h] / Q[h] if Q[h] > 0 else ZERO,
             "side": max(Cs[UP], Cs[DOWN]), "exposure": C}
        for k, v in m.items():
            if worst[k] is None or (v < worst[k] if k == "floor" else v > worst[k]):
                worst[k] = v
    breach = []
    if worst["floor"] < -lim["window_loss_usd"]:
        breach.append("WINDOW_LOSS")
    if worst["unmatched"] > lim["unmatched_usd"]:
        breach.append("UNMATCHED")
    if worst["side"] > lim["side_usd"]:
        breach.append("PER_SIDE")
    if worst["exposure"] > lim["exposure_usd"]:
        breach.append("EXPOSURE")
    room = {"window_loss": lim["window_loss_usd"] + worst["floor"],
            "unmatched": lim["unmatched_usd"] - worst["unmatched"],
            "side": lim["side_usd"] - worst["side"], "exposure": lim["exposure_usd"] - worst["exposure"]}
    return {"ok": not breach, "breach": breach, "worst": worst, "room": room, "limits": lim,
            "n_orders": len(orders), "n_vertices": 2 ** len(orders)}


# ------------------------------------------------------------------ retention
def _min_raising(qty, cost, orders):
    """indices of outstanding buys on the currently lower-payoff side that, filled cumulatively in order,
    keep raising the minimum settlement payoff of the filled inventory."""
    p = WW.payoffs(qty, cost)
    if p[UP] == p[DOWN]:
        return set()
    low = UP if p[UP] < p[DOWN] else DOWN
    cur = min(p.values())
    out = set()
    for i, (s, q, px, fe) in enumerate(orders):
        if s != low:
            continue
        c = WW.contrib(s, q, px, fe)
        nxt = {o: p[o] + c[o] for o in SIDES}
        if min(nxt.values()) > cur:
            out.add(i)
            p, cur = nxt, min(nxt.values())
    return out


def retention(qty, cost, orders, fills, dcfg, limits=None):
    """retention verdict on the whole outstanding set `orders` (filled inventory + every order)."""
    hw = WW.high_water(fills)
    mode = dcfg["retention"]
    if hw is None or hw <= 0 or not all(qty[s] > 0 for s in SIDES):
        req = WW.loss_open_required(qty, cost, fills)
        if req is None:
            return {"ok": True, "mode": mode, "why": "NOT_PROTECTED"}
        #: RETENTION AFTER A NON-PROFITABLE OPENING (WW.LOSS_OPEN_RETAIN_ENV; default unset = the line above)
        worst = min(WW.reserved(qty, cost, [(s, WW._d(q) or ZERO, WW._d(px) or ZERO, WW._d(fe) or ZERO)
                                            for s, q, px, fe in orders]).values())
        return {"ok": worst >= req, "mode": "LOSS_OPEN_BUDGET", "high_water": str(hw), "required": str(req),
                "worst_reserved": str(worst), "budget": str(WW.loss_open_retain_budget())}
    thr = dcfg["retain_frac"] * hw
    base = min(thr, WW.floor(qty, cost))
    orders = [(s, WW._d(q) or ZERO, WW._d(px) or ZERO, WW._d(fe) or ZERO) for s, q, px, fe in orders]
    out = {"mode": mode, "high_water": str(hw), "threshold": str(thr), "protected": str(base)}
    if mode == EXEMPT:
        ex = _min_raising(qty, cost, orders)
        counted = [o for i, o in enumerate(orders) if i not in ex]
        out["exempt"] = sorted(ex)
    else:
        counted = orders
    worst = min(WW.reserved(qty, cost, counted).values())
    out["worst_reserved"] = str(worst)
    req = base
    if mode == SPLIT:
        wl = WW.bound_limits(limits)["window_loss_usd"]
        budget = max(ZERO, min(dcfg["inventory_risk_budget"], base + wl))
        req = base - budget
        out["inventory_risk_budget"] = str(budget)
        out["inventory_risk_used"] = str(max(ZERO, base - worst))
    out["required"] = str(req)
    out["ok"] = worst >= req
    return out


def set_ok(qty, cost, orders, fills, dcfg, limits):
    """hard limits (any subset / partial fill) AND retention on the whole outstanding set."""
    rk = risk(qty, cost, orders, limits)
    rt = retention(qty, cost, orders, fills, dcfg, limits)
    breach = list(rk["breach"]) + ([] if rt["ok"] else ["RETENTION"])
    return {"ok": not breach, "breach": breach, "risk": _s(rk), "retention": rt}


def _s(rk):
    return {"ok": rk["ok"], "breach": rk["breach"], "worst": {k: str(v) for k, v in rk["worst"].items()},
            "room": {k: str(v) for k, v in rk["room"].items()}, "n_vertices": rk["n_vertices"]}


# ------------------------------------------------------------------ admission
def admit(*, qty, cost, pending, fills, side, price, q, book, fee, dcfg, limits, cap_usd=None, prob_fn=None):
    """full admission verdict for ONE candidate buy on top of `pending` (every other outstanding order).
    RISK_REDUCING buys are admitted on the portfolio payoff alone (no directional EV); SPECULATIVE buys need
    `speculative`=ON and an EV edge above ev_margin. Both need every hard limit, retention and cap room."""
    prob_fn = prob_fn or ESTIMATORS[dcfg["estimator"]]
    before = WW.payoffs(qty, cost)
    c = WW.contrib(side, q, price, q * fee)
    after = {k: before[k] + c[k] for k in SIDES}
    #: a single-side buy raises one payoff and lowers the other: RISK_REDUCING iff it raises the MINIMUM
    #: settlement payoff of the filled inventory at a fee-safe price, otherwise SPECULATIVE
    cls = RISK_REDUCING if (min(after.values()) > min(before.values()) and price + fee < ONE) else SPECULATIVE
    p = prob_fn(side, book)
    edge = None if p is None else p - dcfg["adverse_haircut"] - price - fee
    v = {"side": side, "price": str(price), "qty": str(q), "payoff_before": {k: str(x) for k, x in before.items()},
         "payoff_after": {k: str(x) for k, x in after.items()},
         "p_hat": None if p is None else str(p), "edge_per_share": None if edge is None else str(edge),
         "ev_after_fees": None if edge is None else str(edge * q),
         "avg_cost": {s: (str(cost[s] / qty[s]) if qty[s] > 0 else None) for s in SIDES},
         "qty_inv": {s: str(qty[s]) for s in SIDES}, "class": cls}
    why = []
    if not (TICK <= price and price + fee < ONE):
        why.append("PRICE")
    ask = ask_of(side, book)
    if ask is None or price >= ask:
        why.append("WOULD_CROSS")
    if cls == SPECULATIVE:
        if dcfg["speculative"] != "ON":
            why.append("SPECULATIVE_OFF")
        if edge is None or edge <= dcfg["ev_margin"]:
            why.append("EV")
    allo = list(pending) + [(side, q, price, q * fee)]
    if cap_usd is not None:
        committed = cost[UP] + cost[DOWN] + sum(qq * pp + fe for _, qq, pp, fe in allo)
        if committed > D(str(cap_usd)):
            why.append("CAP_ROOM")
    so = set_ok(qty, cost, allo, fills, dcfg, limits)
    why += so["breach"]
    v.update(risk=so["risk"], retention=so["retention"], ok=not why, why=why)
    return v


def seed_set_ok(qty, cost, fills, b, q, f, book, dcfg, limits, cap_usd=None):
    """admission of the flat two-sided seed set (q at each side's bid)."""
    why = []
    for s in SIDES:
        a = ask_of(s, book)
        if a is None or b[s] >= a or b[s] < TICK:
            why.append("WOULD_CROSS" if a is not None and b[s] >= a else "PRICE")
    if not b[UP] + b[DOWN] + 2 * f < ONE:
        why.append("PAIR_NOT_FEE_SAFE")
    allo = [(s, q, b[s], q * f) for s in SIDES]
    if cap_usd is not None and cost[UP] + cost[DOWN] + sum(qq * pp + fe for _, qq, pp, fe in allo) > D(str(cap_usd)):
        why.append("CAP_ROOM")
    so = set_ok(qty, cost, allo, fills, dcfg, limits)
    why += so["breach"]
    return {"ok": not why, "why": why, "qty": str(q), "class": RISK_REDUCING + "_SET", "risk": so["risk"]}


def _largest(lo, hi, test):
    """largest q on the 0.01 grid in [lo, hi] with test(q) true (admission is monotone in q: the EV edge is
    per share, every worst-case metric and the retention deficit grow with q); None if even lo fails."""
    a, b = int(lo / Q01), int(hi / Q01)
    best = None
    while a <= b:
        m = (a + b) // 2
        q = D(m) * Q01
        if test(q):
            best, a = q, m + 1
        else:
            b = m - 1
    return best


def propose(*, qty, cost, pending, fills, book, t_in_window_s, cfg, dcfg, limits=None, own=None, cap_usd=None,
            prob_fn=None):
    """(orders, trace): at most one post-only maker bid per side at that side's current bid. Either side may be
    accumulated; sides are tried best edge first and each later leg is admitted on top of the earlier ones, so
    the worst case holds over every subset / partial fill of all of them together."""
    t = WW._d(t_in_window_s)
    tr = {"dynamic_inventory": True, "params": {k: str(v) for k, v in dcfg.items()}}
    if t is None:
        tr["why"] = "TIME_UNREADABLE"
        return [], tr
    if t >= dcfg["add_cutoff_s"]:
        tr["why"] = "ADD_CUTOFF"
        return [], tr
    b = {s: WW.bid_of(s, book) for s in SIDES}
    if b[UP] is None:
        tr["why"] = "BOOK_UNREADABLE"
        return [], tr
    f = cfg.get("maker_fee_per_share") or ZERO
    flat = qty[UP] == 0 and qty[DOWN] == 0 and not pending and not fills
    lo, hi = (dcfg["seed_min"], dcfg["seed_max"]) if flat else (dcfg["clip_min"], dcfg["clip_max"])
    if not flat:
        lo, hi = WW.replenish_clip(lo, hi, cfg)      # SIZE_LOTS_ENV (default unset: unchanged)
    tr["sizing"] = {"stage": "SEED" if flat else "CLIP", "min": str(lo), "max": str(hi)}
    prob_fn = prob_fn or ESTIMATORS[dcfg["estimator"]]
    if flat and b[DOWN] is not None and b[UP] + b[DOWN] + 2 * f < ONE:
        #: SEED PAIR: equal q at both bids, admitted as a SET. Filled together they raise the minimum payoff
        #: (pair below $1 net of fees: RISK_REDUCING as a set); any single leg filling alone is covered by the
        #: worst-case check over every subset / partial fill of both legs.
        def stest(q):
            return seed_set_ok(qty, cost, fills, b, q, f, book, dcfg, limits, cap_usd)["ok"]
        q = _largest(lo, hi, stest)
        tr["seed_set"] = seed_set_ok(qty, cost, fills, b, q if q is not None else lo, f, book, dcfg, limits,
                                     cap_usd)
        if q is not None:
            tr["why"] = "OK"
            tr["admission"] = {"class": RISK_REDUCING + "_SET"}
            return [{"side": s, "price": b[s], "qty": q, "post_only": True, "kind": "SEED_DYN",
                     "state": "DYNAMIC_INVENTORY", "phase": "DYN", "class": RISK_REDUCING + "_SET"}
                    for s in SIDES], tr
    pe = {s: prob_fn(s, book) for s in SIDES}
    order = sorted(SIDES, key=lambda s: -(pe[s] - b[s]) if pe[s] is not None else 0)
    chosen, out, evals = [], [], {}
    for s in order:
        base = list(pending) + chosen

        def test(q, s=s, base=base):
            return admit(qty=qty, cost=cost, pending=base, fills=fills, side=s, price=b[s], q=q, book=book,
                         fee=f, dcfg=dcfg, limits=limits, cap_usd=cap_usd, prob_fn=prob_fn)["ok"]

        q = _largest(lo, hi, test)
        probe = q if q is not None else lo
        evals[s] = admit(qty=qty, cost=cost, pending=base, fills=fills, side=s, price=b[s], q=probe, book=book,
                         fee=f, dcfg=dcfg, limits=limits, cap_usd=cap_usd, prob_fn=prob_fn)
        if q is None:
            continue
        chosen.append((s, q, b[s], q * f))
        o = DOWN if s == UP else UP
        out.append({"side": s, "price": b[s], "qty": q, "post_only": True,
                    "kind": "SEED_DYN" if flat else ("COMPLEMENT" if qty[s] < qty[o] else "ACCUM_DYN"),
                    "state": "DYNAMIC_INVENTORY", "phase": "DYN", "class": evals[s]["class"]})
    tr["admission"] = evals
    tr["why"] = "OK" if out else "NO_ADMISSIBLE_BUY"
    return out, tr


# ====================================================================== C6 INTEGRATED DECISION ENGINE
# L5_BTC5M_C6_INTEGRATED=ON (exact; default OFF). One engine decides every action of the two-sided Win-Win set
# step; the executor's set step is the only code path that submits or cancels during a window (core step
# cancels/places are advisory under the flag). Candidates, at most one resting order per side:
#   HOLD        always a candidate, value 0 (keep what rests if it is still admissible; place nothing new)
#   BASE        the C5 policy's own proposals (WW.propose_set: opening set, cheap completion at the pair
#               target, post-pair adds), with the break-even override OFF; kept as the C5 behaviour
#   REPLENISH   either side at its bid, clip sized, admitted by `admit` (RISK_REDUCING / SPECULATIVE)
#   BE_COMPLETE the break-even completion candidate() of src/l5_btc5m_be_completion.py (only its output)
# Scoring is EXPECTED NET PROFIT under maker execution, kept separate from the guaranteed floor:
#   EV = P_fill(offset below bid, seconds left) * q * (p_hat - haircut - fill_adverse_ticks*tick - px - fee)
# P_fill comes from WW.PAIR_DROP (offline, TRAINING tapes only, simulated maker fills: touch-through by one
# tick, queue share 0.5, 2 s latency): the largest fill probability whose achievable offset covers ours. A fill
# means the book traded through our price, so the fill-conditional value is at least one tick lower
# (fill_adverse_ticks=1, from the same fill model; not fitted). The floor is a CONSTRAINT (every action passes
# the any-subset limits and retention), never the objective: a completion that only raises the floor with
# EV <= 0 loses to HOLD. BASE proposals are kept unless a feature candidate on the same side scores higher, so
# the engine with every feature OFF reproduces C5's placement policy.
# HYSTERESIS: a resting own order is kept instead of re-pegged when the chosen price is within
# `hysteresis_ticks` of it and its EV loss is below `min_improve_usd` (each cancel costs a confirmed-cancel step).
ENGINE_ENV = "L5_BTC5M_C6_INTEGRATED"
C7_SRCS = ("C7_ACQ", "C7_REP", "C7_PRE")
ENGINE_DEFAULTS = {"replenish": "OFF", "rest_scoring": "OFF", "momentum": D("0.5"), "model_gap": D("0.10"), "model_gap_gate": "OFF", "hysteresis_ticks": D("1"), "min_improve_usd": D("0.002"),
                   "fill_adverse_ticks": D("1")}


def engine_on(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENGINE_ENV) or "").strip() == "ON"


def engine_config(env=None):
    """the dynamic-inventory params plus the engine params (L5_BTC5M_C6_INTEGRATED_PARAMS JSON)."""
    env = os.environ if env is None else env
    base = config(env)
    if base == INVALID:
        return INVALID
    out = dict(base, **ENGINE_DEFAULTS)
    raw = (env.get(ENGINE_ENV + "_PARAMS") or "").strip()
    if raw:
        try:
            doc = json.loads(raw)
            if not isinstance(doc, dict):
                return INVALID
            for k, v in doc.items():
                if k not in ENGINE_DEFAULTS or isinstance(v, bool):
                    return INVALID
                if k in ("replenish", "rest_scoring", "model_gap_gate"):
                    if v not in ("ON", "OFF"):
                        return INVALID
                    out[k] = v
                    continue
                x = D(str(v))
                if not x.is_finite() or not ZERO <= x <= D("5"):
                    return INVALID
                out[k] = x
        except (ValueError, InvalidOperation, TypeError):
            return INVALID
    out["engine"] = True
    return out


def fill_prob(offset, t_left):
    """maker fill probability of a bid `offset` below the side's bid with `t_left` seconds to go."""
    if t_left is None or t_left <= 0:
        return ZERO
    i = min(len(WW.PAIR_DROP[D("0.25")]) - 1, int(t_left // WW.PAIR_BUCKET_S))
    off = max(ZERO, offset)
    for p in (D("0.75"), D("0.5"), D("0.25")):
        e = WW.PAIR_DROP[p][i]
        if e is not None and off <= e:
            return p
    return ZERO


def action_ev(side, px, q, book, t, fee, dcfg, prob_fn=None):
    prob_fn = prob_fn or ESTIMATORS[dcfg["estimator"]]
    p = prob_fn(side, book)
    b = WW.bid_of(side, book)
    if p is None or b is None:
        return None, {}
    edge = p - dcfg["adverse_haircut"] - dcfg["fill_adverse_ticks"] * TICK - px - fee
    pf = fill_prob(b - px, D("300") - t)
    return pf * q * edge, {"p_hat": str(p), "edge_if_filled": str(edge), "p_fill": str(pf)}


def fill_prob_distance(offset, t_left):
    """COMPLETION PAYOFF (L5_BTC5M_WW_COMPLETION_PAYOFF set; TRACE ONLY): the same table as `fill_prob`, read
    CONTINUOUSLY in the distance from the touch instead of in three flat steps -- piecewise-linear through the
    table points of this time bucket (the model `WW.dynamic_completion_price` already uses), from the first
    available point down to 0 at twice the 0.25 offset, and never above the step value at or inside the first
    point. Strictly falling with distance beyond the first point."""
    if t_left is None or t_left <= 0:
        return ZERO
    i = min(len(WW.PAIR_DROP[D("0.25")]) - 1, int(t_left // WW.PAIR_BUCKET_S))
    pts = [(WW.PAIR_DROP[p][i], p) for p in (D("0.75"), D("0.5"), D("0.25")) if WW.PAIR_DROP[p][i] is not None]
    if not pts:
        return ZERO
    off = max(ZERO, offset)
    if off <= pts[0][0]:
        return pts[0][1]
    pts.append((max(pts[-1][0] * 2, pts[-1][0] + TICK), ZERO))
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if off <= x1:
            return y0 if x1 <= x0 else y0 + (y1 - y0) * (off - x0) / (x1 - x0)
    return ZERO


def rest_value(side, px, q, book, t, fee, dcfg, fast_move=None, prob_fn=None):
    """value of HOLDING a resting maker bid on `side` at `px` (CANCEL is worth 0; the queue position it would
    lose is the hold value itself, since a fresh order starts at the back of the queue).
      move_side  signed mid change of `side` over the filter lookback (UP move from the filter; DOWN = -UP)
      toward     a fall of the side's price moves the market TOWARD our bid: fills become likely and, given a
                 fill, the price has kept going: the fill-conditional value is lowered by momentum*|move|
                 (momentum 0.5: halfway between a random walk (0) and full continuation (1); not fitted)
      away       a rise moves the market away: fill probability falls (offset grows), no extra haircut, so
                 HOLD keeps its cheap queue position (a favourable fill, if it comes, is kept)
    HOLD value = P_fill(offset, seconds left) * q * (p_hat - haircut - fill_adverse - momentum*toward - px - fee).
    The floor is not scored; inventory enters through the limits each action must pass."""
    prob_fn = prob_fn or ESTIMATORS[dcfg["estimator"]]
    p, b = prob_fn(side, book), WW.bid_of(side, book)
    if p is None or b is None or px is None:
        return None, {"why": "UNREADABLE"}
    mv = WW._d((fast_move or {}).get("signed_move")) or ZERO
    ms = mv if side == UP else -mv
    toward = -ms if ms < 0 else ZERO
    edge = p - dcfg["adverse_haircut"] - dcfg["fill_adverse_ticks"] * TICK - dcfg["momentum"] * toward - px - fee
    pf = fill_prob(b - px, D("300") - t)
    if WW.completion_payoff_on():
        #: TRACE ONLY: the same table read continuously in the distance from the touch, next to the step value
        #: the hold value (and so the CANCEL threshold of rest scoring) keeps using, exactly as deployed
        hv = pf * q * edge
        return hv, {"price": str(px), "qty": str(q), "move_side": str(ms), "toward": str(toward),
                    "edge_if_filled": str(edge), "p_fill": str(pf),
                    "p_fill_distance": str(fill_prob_distance(b - px, D("300") - t)),
                    "ticks_from_touch": str((b - px) / TICK), "hold_value": str(hv)}
    hv = pf * q * edge
    return hv, {"price": str(px), "qty": str(q), "move_side": str(ms), "toward": str(toward),
                "edge_if_filled": str(edge), "p_fill": str(pf), "hold_value": str(hv)}


def choose(cands, own, dcfg):
    """per side: the best candidate by EV (BASE kept unless out-scored; feature candidates need EV >
    ev_margin*q, else HOLD), then hysteresis against the resting own order. Pure; returns (picks, trace)."""
    picks, tr = {}, {}
    for s in SIDES:
        best, why = None, "HOLD"
        for c in (c for c in cands if c["side"] == s):
            ok = c["src"] == "BASE" or (c["ev"] is not None and c["ev"] > dcfg["ev_margin"] * c["qty"])
            if c["src"] in C7_SRCS:
                #: C7 (L5_BTC5M_C7_PARAMS only): valued by locked pair economics, not a directional edge; it
                #: takes its side over every non-C7 candidate (the units of the two scores differ)
                if best is None or best["src"] not in C7_SRCS or c["ev"] > best["ev"]:
                    best = c
                continue
            if not ok or (best is not None and best["src"] in C7_SRCS):
                continue
            if best is None or (c["ev"] if c["ev"] is not None else D("-9")) > \
                    (best["ev"] if best["ev"] is not None else D("-9")):
                best = c
        if best is not None:
            why = best["kind"]
            r = own.get(s)
            if r is not None and r[1] != best["price"] and abs(r[1] - best["price"]) <= \
                    dcfg["hysteresis_ticks"] * TICK and best.get("ev_loss_keep") is not None \
                    and best["ev_loss_keep"] < dcfg["min_improve_usd"] and not best.get("payoff_completion"):
                best = dict(best, price=r[1], qty=r[0], hysteresis="KEPT_RESTING")
                why += ":KEPT"
            picks[s] = best
        tr[s] = why
    return picks, tr


def engine(*, qty, cost, pending, fills, book, t_in_window_s, cfg, dcfg, limits=None, own=None, cap_usd=None,
           prob_fn=None, fast_move=None, p_up=None, own_age=None, p_age_s=None, prepair=False):
    """(orders, trace): the single action list of the C6 integrated engine (see the block comment above).
    REST SCORING (param rest_scoring ON, default OFF): every resting own order is re-scored on each decision
    as HOLD vs CANCEL vs REPRICE, not by a blanket volatility rule. See `rest_value`. The move signal is the
    book's own mid change (the opening filter's reading), never p_up; fair value is the book mid (estimator
    "mid"). With rest_scoring OFF the same scoring still runs as a SHADOW: trace `would_cancel` only.
    MODEL GAP: when the model p_up differs from the book mid by more than model_gap (0.10) it is treated as
    model error, not edge: no NEW opening (flat) candidate is admitted on that step (trace OPEN_MODEL_GAP)."""
    from src import l5_btc5m_be_completion as BE
    t = WW._d(t_in_window_s)
    tr = {"engine": True, "dynamic_inventory": True}
    if t is None or WW.bid_of(UP, book) is None:
        tr["why"] = "BOOK_OR_TIME_UNREADABLE"
        return [], tr
    f = cfg.get("maker_fee_per_share") or ZERO
    own_l = [(sd, WW._d(q) or ZERO, WW._d(p)) for sd, q, p in (own or [])]
    own_d = {sd: (q, p) for sd, q, p in own_l if p is not None}
    cands = []
    # BASE: the C5 policy, with the unconditional break-even override switched off for this call
    _saved = WW._be_on
    WW._be_on = lambda: False
    try:
        base, btr = WW.propose_set(qty=qty, cost=cost, pending=pending, fills=fills, book=book,
                                   t_in_window_s=t, cfg=cfg, cap_usd=cap_usd, limits=limits, own=own_l,
                                   **({} if own_age is None else {"own_age": own_age}),
                                   #: WHOLEPOS_SURPLUS (default off): the step's p for the surplus-add economics
                                   **({"p_up": p_up, "p_age_s": p_age_s} if WW.wholepos_surplus_on() else {}))
    finally:
        WW._be_on = _saved
    tr["base"] = {"why": btr.get("why"), "n": len(base)}
    if "completion_payoff" in btr:
        tr["completion_payoff"] = btr["completion_payoff"]
    if "size_aware" in btr:                      # SIZE-AWARE opening evidence (WW.OPEN_QTY_ENV; unset: absent)
        tr["size_aware"] = btr["size_aware"]
    if WW.wholepos_surplus_on():
        #: WHOLEPOS_SURPLUS (default off): the base call's surplus / whole-position evidence (trace only)
        for _k in ("wholepos_surplus", "wholepos_sizing"):
            if _k in btr:
                tr["base_" + _k] = btr[_k]
    flat = qty[UP] == 0 and qty[DOWN] == 0 and not fills
    pu, bm = WW._d(p_up), mid_estimator(UP, book)
    gap_hit = (dcfg.get("model_gap_gate") == "ON" and pu is not None and bm is not None
               and abs(pu - bm) > dcfg["model_gap"])
    # MODEL GAP (default OFF, owner 2026-12-13): gates ONLY single-side speculative admission -- a flat
    # single-order opening and SPECULATIVE replenishment. Never a two-sided set, never a completion.
    if gap_hit and flat and len(base) == 1:
        tr["open_model_gap"] = {"p_up": str(pu), "book_mid": str(bm), "gap": str(abs(pu - bm))}
        tr["base"]["why"] = "OPEN_MODEL_GAP"
        base = []
    from src import l5_btc5m_c7 as C7
    c7 = C7.config()
    if c7 == C7.INVALID:
        tr["c7"] = "INVALID_OFF"
        c7 = None
    if c7 is not None and flat:
        base = C7.cap_opening(base, fills, c7)
    for o in base:
        ev, et = action_ev(o["side"], o["price"], o["qty"], book, t, f, dcfg, prob_fn)
        cands.append(dict(o, src="BASE", ev=ev, ev_detail=et))
    if dcfg.get("replenish") == "ON" and t < dcfg["add_cutoff_s"] and (qty[UP] > 0 or qty[DOWN] > 0):
        for o in propose(qty=qty, cost=cost, pending=pending, fills=fills, book=book, t_in_window_s=t, cfg=cfg,
                         dcfg=dcfg, limits=limits, own=own, cap_usd=cap_usd, prob_fn=prob_fn)[0]:
            if gap_hit and o.get("class") == "SPECULATIVE":
                tr.setdefault("model_gap_blocked", []).append({"side": o["side"], "price": str(o["price"])})
                continue
            ev, et = action_ev(o["side"], o["price"], o["qty"], book, t, f, dcfg, prob_fn)
            cands.append(dict(o, src="REPLENISH", kind="REPLENISH_" + o["class"], ev=ev, ev_detail=et))
    if BE.on():
        a, bt = BE.candidate(qty=qty, cost=cost, book=book, t_in_window_s=t,
                             complete_until_s=cfg["complete_until_s"], fee=f)
        tr["be_candidate"] = bt.get("why")
        if a is not None:
            tot = qty[a["side"]] + sum(q for sd, q, _, _ in pending if sd == a["side"])
            o_ = DOWN if a["side"] == UP else UP
            q = WW._q(min(a["qty"], qty[o_] - tot))
            if q >= cfg["min_qty"]:
                ev, et = action_ev(a["side"], a["price"], q, book, t, f, dcfg, prob_fn)
                cands.append({"side": a["side"], "price": a["price"], "qty": q, "post_only": True,
                              "kind": "BE_COMPLETE", "state": BE.STATE, "src": "BE", "ev": ev, "ev_detail": et})
    if c7 is not None:
        def _fits(orders, _own=own_l):
            #: every outstanding order + every own resting order on a side the add would replace (it may
            #: fill before its cancel lands: uncertain) + the add, over every subset / partial fill
            rep_sides = {o["side"] for o in orders}
            unc = [(sd, q_, p_, q_ * f) for sd, q_, p_ in _own if sd in rep_sides and p_ is not None and q_ > 0]
            allo = list(pending) + unc + [(o["side"], o["qty"], o["price"], o["qty"] * f) for o in orders]
            sub = WW.subset_risk(qty, cost, allo, limits)["ok"]
            so = set_ok(qty, cost, allo, fills, dcfg, limits)
            return sub and so["ok"], so["breach"], sub
        c7c, tr["c7"] = C7.candidates(qty=qty, cost=cost, pending=pending, fills=fills, book=book,
                                      t_in_window_s=t, fee=f, c7=c7, min_qty=cfg.get("min_qty") or Q01,
                                      own=own_l, fits=_fits, pre_exclude={c["side"] for c in cands},
                                      move=fast_move)
        #: PRE-PAIR adds (C7 prepair, default OFF) never displace an arm-D action: only on a side D left empty
        base_sides = {c["side"] for c in cands}
        c7c = [o for o in c7c if o.get("src") != "C7_PRE" or o["side"] not in base_sides]
        cands += [dict(o, ev_detail={"c7_locked_pair_usd": str(o["ev"])}) for o in c7c]
    for c in cands:      # EV given up by keeping the resting price instead (hysteresis input)
        r = own_d.get(c["side"])
        if r is not None and c["ev"] is not None:
            ev_k, _ = action_ev(c["side"], r[1], min(r[0], c["qty"]), book, t, f, dcfg, prob_fn)
            c["ev_loss_keep"] = None if ev_k is None else c["ev"] - ev_k
    picks, ctr = choose(cands, own_d, dcfg)
    if own_d:
        rs = {}
        live = dcfg.get("rest_scoring") == "ON"
        _kvr = live and WW.keep_valid_resting_ticks() is not None
        for s_, (rq, rp) in own_d.items():
            hv, d_ = rest_value(s_, rp, rq, book, t, f, dcfg, fast_move, prob_fn)
            rs[s_] = d_
            pk = picks.get(s_)
            keeping = pk is not None and pk["price"] == rp
            if keeping and pk.get("src") in C7_SRCS:
                d_["decision"] = "HOLD_C7_PAIR_ECONOMICS"      # not re-scored on a directional edge
                continue
            if keeping and pk.get("payoff_completion"):
                #: COMPLETION PAYOFF (default OFF): priced on the whole-inventory settlement payoff, so it is
                #: not withdrawn on the directional edge of the single order
                d_["decision"] = "HOLD_PAYOFF_COMPLETION"
                # Carry the existing maker hold through lot repricing only
                # for an established, profitable position. Never infer a
                # hold from a missing age, a different size or another side.
                cp = btr.get("completion_payoff") or {}
                age = WW._d((own_age or {}).get(s_))
                if (cp.get("why") == "KEEP_DWELL" and cp.get("side") == s_
                        and pk["payoff_completion"] == "ACCUMULATION" and pk["src"] == "BASE"
                        and WW._d(cp.get("price")) == rp and WW._d(cp.get("qty")) == rq == pk["qty"]
                        and age is not None and ZERO <= age < WW.completion_payoff_dwell()
                        and WW.opening_established(qty, cfg) and WW.floor(qty, cost) > ZERO
                        and t < cfg["last_add_s"] and WW.phase_of(t, cfg) in (WW.EARLY, WW.MIDDLE)):
                    pk["payoff_dwell"] = True
                continue
            if keeping and hv is not None and hv < -dcfg["min_improve_usd"] and _kvr \
                    and pk.get("src") == "BASE" and not pk.get("hysteresis") and rq <= pk["qty"] \
                    and pk.get("kind") in ("COMPLEMENT", "COMPLETE", "OPEN_2S") \
                    and WW._d(d_.get("toward")) == ZERO:
                #: KEEP VALID RESTING (default off): the proposer admits a BASE action whatever its score, so
                #: withdrawing this order only has the SAME order (price, at least this quantity) placed again
                #: on the next decision at the back of the queue, and withdrawn again after it. It stays.
                #: Only a completion or an opening leg, and only with no move running toward it: the
                #: withdrawal of the side a move runs toward (and of any extending / accumulating order) is
                #: unchanged.
                d_["would_cancel"] = True
                d_["decision"] = "HOLD_KEEP_VALID_RESTING"
                continue
            if keeping and hv is not None and hv < -dcfg["min_improve_usd"]:
                # HOLD is worth less than CANCEL (0) by more than the queue-reset margin: withdraw it
                d_["would_cancel"] = True
                if live:
                    del picks[s_]
                    ctr[s_] = "CANCEL_REST_SCORED"
                    d_["decision"] = "CANCEL"
                else:
                    d_["decision"] = "HOLD_SHADOW_WOULD_CANCEL"
            else:
                d_["decision"] = "HOLD" if keeping else ("REPRICE" if pk is not None else "CANCEL_NO_CANDIDATE")
        tr["rest_scoring" if live else "would_cancel"] = rs
    tr["choice"] = ctr
    tr["candidates"] = [{"side": c["side"], "kind": c["kind"], "src": c["src"], "price": str(c["price"]),
                         "qty": str(c["qty"]), "ev": None if c["ev"] is None else str(c["ev"]),
                         **c.get("ev_detail", {})} for c in cands]
    # every admitted action, alone and together, passes the any-subset limits (both the C5 metric and the
    # separate floor/unmatched metric) and retention, over every fill combination incl. partial fills
    out = [picks[s] for s in SIDES if s in picks]
    if WW.position_build_on() and btr.get("initial_pair") == "PENDING" and qty[UP] != qty[DOWN]:
        proposal, tr["position_build"] = WW.position_bid(
            orders=out, qty=qty, cost=cost, fills=fills, pending=pending, own=own_l,
            own_age=own_age, book=book, fee=f, cfg=cfg, cap_usd=cap_usd, limits=limits,
            completion=btr.get("completion_payoff") or {}, t=t)
        if proposal is not None:
            p, q, s = proposal["price"], proposal["qty"], proposal["side"]
            new = [(s, q, p, q*f)]
            if set_ok(qty, cost, new, fills, dcfg, limits)["ok"]:
                proposal["ev"], proposal["ev_detail"] = action_ev(s, p, q, book, t, f, dcfg, prob_fn)
                out = [proposal]
            else:
                tr["position_build"]["why"] = "SET_REFUSED"
    if (prepair and btr.get("initial_pair") == "PENDING" and not flat
            and not gap_hit and t < dcfg["add_cutoff_s"]):
        # Preserve the chosen complement. The extension may never win a
        # single-leg fallback or displace a normal order.
        extra, reason = WW.prepair_add(
            want=out, qty=qty, cost=cost, fills=fills, pending=pending, own=own_l,
            book=book, cfg=cfg, limits=limits, cap_usd=cap_usd, t=t)
        audit = tr["prepair"] = {"reason": reason, "admitted": False}
        if extra is not None:
            light = out[0]
            if "build" in extra:
                audit["build"] = extra["build"]
            verdict = admit(qty=qty, cost=cost, fills=fills, book=book, fee=f,
                            pending=[(light["side"], light["qty"], light["price"], light["qty"]*f)],
                            side=extra["side"], price=extra["price"], q=extra["qty"],
                            dcfg=dcfg, limits=limits, cap_usd=cap_usd, prob_fn=prob_fn)
            ev, detail = action_ev(extra["side"], extra["price"], extra["qty"],
                                   book, t, f, dcfg, prob_fn)
            audit.update(detail, price=str(extra["price"]), qty=str(extra["qty"]),
                         before=verdict["payoff_before"], after=verdict["payoff_after"])
            if not verdict["ok"]:
                audit["reason"] = verdict["why"]
            elif ev is None or ev <= dcfg["ev_margin"] * extra["qty"]:
                audit["reason"] = "FILL_ADJUSTED_EV"
            else:
                audit["admitted"] = True
                extra.update(src="PREPAIR", ev=ev, atomic=True)
                out.append(extra)
    sets = [out] + ([[o] for o in sorted(out, key=lambda o: -(o["ev"] or D("-9")))
                     if not o.get("atomic")] if len(out) > 1 else [])
    for ss in sets:
        allo = list(pending) + [(o["side"], o["qty"], o["price"], o["qty"] * f) for o in ss]
        if WW.subset_risk(qty, cost, allo, limits)["ok"] and set_ok(qty, cost, allo, fills, dcfg, limits)["ok"]:
            tr["why"] = "OK" if ss else "HOLD"
            return [{"side": o["side"], "price": o["price"], "qty": o["qty"], "post_only": True,
                     "kind": o["kind"], "state": o.get("state", "C6_ENGINE"), "phase": o.get("phase", "C6"),
                     **({"payoff_dwell": True} if o.get("payoff_dwell") else {}),
                     **({"position_bid": True} if o.get("position_bid") else {}),
                     **({"build_clip": True} if o.get("build") else {}),
                     "class": o.get("class", o["src"]), "ev": None if o["ev"] is None else str(o["ev"])}
                    for o in ss], tr
    if any(o.get("src") in C7_SRCS for o in out):
        #: C7 never displaces an admissible non-C7 action: diagnose the breach, then retry without C7
        allo = list(pending) + [(o["side"], o["qty"], o["price"], o["qty"] * f) for o in out]
        so = set_ok(qty, cost, allo, fills, dcfg, limits)
        c7tr = tr.get("c7") if isinstance(tr.get("c7"), dict) else {}
        if c7tr.get("rep_why"):
            c7tr["rep_why"] = list(c7tr["rep_why"]) + ["REP_SET_REFUSED"]
        c7tr["refused"] = {"breach": so["breach"], "subset_risk_ok": WW.subset_risk(qty, cost, allo, limits)["ok"],
                           "retention": so["retention"]}
        tr["c7"] = c7tr
        rest = [c for c in cands if c["src"] not in C7_SRCS]
        picks2, _ = choose(rest, own_d, dcfg)
        out = [picks2[s] for s in SIDES if s in picks2]
        for ss in [out] + ([[o] for o in out] if len(out) > 1 else []):
            allo = list(pending) + [(o["side"], o["qty"], o["price"], o["qty"] * f) for o in ss]
            if WW.subset_risk(qty, cost, allo, limits)["ok"] and set_ok(qty, cost, allo, fills, dcfg, limits)["ok"]:
                tr["why"] = ("OK" if ss else "HOLD") + ":C7_REFUSED"
                return [{"side": o["side"], "price": o["price"], "qty": o["qty"], "post_only": True,
                         "kind": o["kind"], "state": o.get("state", "C6_ENGINE"), "phase": o.get("phase", "C6"),
                         "class": o.get("class", o["src"]), "ev": None if o["ev"] is None else str(o["ev"])}
                        for o in ss], tr
    tr["why"] = "HOLD_RISK"
    return [], tr
