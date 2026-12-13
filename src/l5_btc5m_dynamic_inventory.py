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
        return {"ok": True, "mode": mode, "why": "NOT_PROTECTED"}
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
