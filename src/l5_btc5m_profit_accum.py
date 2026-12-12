"""BTC5m profit-funded active accumulation (pure; stdlib only; no I/O).

DEFAULT OFF. Only `L5_BTC5M_PROFIT_ACCUM=ON` makes the executor call `propose()`; unset or any other value and the
executor never imports this module. It works ALONGSIDE the profit-lock veto (src/l5_btc5m_profit_lock.py) and
never replaces it: every candidate it proposes is passed through `PL.gate()` here, and the executor then sends it
through `_place`, where every existing cap, the post-only guard and the arming chain still apply.

BUDGET (secured profit only). With the reserved floor F (every outstanding order -- resting, cancel in flight,
UNCERTAIN -- at its worst case) and the filled high-water hw:

    budget = F - retain_frac * hw          only once hw > 0; otherwise 0 (no lock -> no accumulation)

Because outstanding orders are inside F, budget already committed to a resting order is not available again.

CANDIDATES (maker only; prices from actual lot costs, fees, the executable book and marginal EV; no 50c, no
midpoint constant, no ladder):

  COMPLEMENT  the outcome with the lower reserved payoff (the light side, not "the favourite"): q = min(gap,
              budget/(px+f), cap/(px+f)) at px = min(lot-derived px_max, light-side bid). Raises the floor.
  SWING       a side whose executable bid has moved cheaply relative to the OTHER side's unmatched lot cost
              (bid + avg_other + f <= 1 - min_pair_margin) and whose marginal EV at the book mid is positive:
              q*(mid - px - f) > q*min_edge.  Sized so its downside (the side losing: q*(px+f)) <= budget.

CLASSES (logged on every decision as `class`):
  FLOOR_RAISING  the reserved floor (min over outcomes) goes UP. Needs no secured budget: sized by the light-side
                 gap, max_downside_usd and the existing cap.
  UPSIDE_SPEND   lowers the floor but keeps it >= retain_frac*hw, for positive EV at the book mid. Draws ONLY on
                 the secured budget: q*(px+f) <= budget. Disabled on its own with params {"upside_spend": 0}.
FLOOR_RAISING candidates are preferred (largest floor gain), then UPSIDE_SPEND (largest EV). A candidate is
returned only if `PL.gate()` accepts it. Unreadable params,
unreadable book, t >= no_add_after_s, or no budget -> no candidate. The executor adds the stale/uncertain-state
fail-closed checks (it reuses the profit-lock state reader).
No accumulation rule is established by settled evidence; this is a component under offline test.
"""
import json
import os
from decimal import Decimal as D, InvalidOperation

from src import l5_btc5m_profit_lock as PL

ENV = "L5_BTC5M_PROFIT_ACCUM"
PARAMS_ENV = "L5_BTC5M_PROFIT_ACCUM_PARAMS"
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")
REASON = "PROFIT_ACCUM"
INVALID = "INVALID"
FLOOR_RAISING, UPSIDE_SPEND = "FLOOR_RAISING", "UPSIDE_SPEND"
DEFAULTS = {"min_edge_per_share": D("0.01"), "min_pair_margin": D("0.02"), "max_downside_usd": D("0.20"),
            "min_qty": D("0.01"), "no_add_after_s": D("270"), "upside_spend": D("1")}
BOUNDS = {"min_edge_per_share": (ZERO, D("0.2")), "min_pair_margin": (ZERO, D("0.2")),
          "max_downside_usd": (ZERO, D("2")), "min_qty": (ZERO, D("1")), "no_add_after_s": (ZERO, D("300")),
          "upside_spend": (ZERO, ONE)}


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
            x = D(str(v))
            lo, hi = BOUNDS[k]
            if not x.is_finite() or not lo <= x <= hi:
                return INVALID
            out[k] = x
    except (ValueError, InvalidOperation, TypeError):
        return INVALID
    return out


def _cent_down(x):
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def _qdown(x):
    return x.quantize(D("0.01"), rounding="ROUND_FLOOR")


def budget(qty, cost, fills, pending, lock_cfg):
    hw = PL.high_water(fills)
    if hw <= 0:
        return ZERO, hw
    return max(ZERO, PL.floor(qty, cost, pending) - lock_cfg["retain_frac"] * hw), hw


def propose(*, qty, cost, fills, pending, book, t_in_window_s, lock_cfg, cfg, cap_usd=None):
    """(order or None, trace). order = {side, price, qty, post_only=True, kind}."""
    tr = {}
    if lock_cfg == PL.INVALID or cfg == INVALID or not isinstance(cfg, dict) or not isinstance(lock_cfg, dict):
        return None, {"why": "PARAMS_INVALID"}
    try:
        t = D(str(t_in_window_s))
    except (InvalidOperation, TypeError, ValueError):
        return None, {"why": "TIME_UNREADABLE"}
    if not t.is_finite() or t >= cfg["no_add_after_s"]:
        return None, {"why": "LATE"}
    if not isinstance(book, dict) or PL.bid_of(PL.UP, book) is None:
        return None, {"why": "BOOK_UNREADABLE"}
    b, hw = budget(qty, cost, fills, pending, lock_cfg)
    tr.update(budget=str(b), hw=str(hw))
    if hw <= 0:
        tr["why"] = "NO_LOCK"
        return None, tr
    cap = cfg["max_downside_usd"] if cap_usd is None else min(cfg["max_downside_usd"], D(str(cap_usd)))
    lim = min(b, cap)                     # UPSIDE_SPEND: secured budget only
    f = lock_cfg["maker_fee_per_share"]
    p = PL.outcome_payoffs(qty, cost, pending)
    f0 = min(p.values())
    cands = []
    # COMPLEMENT (floor-raising by construction; no secured budget needed)
    ct = PL.complement_target(qty=qty, cost=cost, pending=pending, book=book, cfg=lock_cfg,
                              need=lock_cfg["retain_frac"] * hw)
    if ct.get("why") == "OK":
        px = D(ct["price"])
        q = _qdown(min(D(ct["gap_shares"]), cap / (px + f)))
        if q >= cfg["min_qty"]:
            cands.append(("COMPLEMENT", ct["light"], px, q))
    # SWING
    for s in PL.SIDES:
        o = PL.DOWN if s == PL.UP else PL.UP
        bid = PL.bid_of(s, book)
        m = PL.mid(s, book)
        if bid is None or m is None or not TICK <= bid <= ONE - TICK:
            continue
        unm = qty[o] - qty[s]
        if unm > 0:
            avg_o = cost[o] / qty[o] if qty[o] > 0 else None
            if avg_o is None or bid + avg_o + f > ONE - cfg["min_pair_margin"]:
                continue
        if m - bid - f <= cfg["min_edge_per_share"]:
            continue
        q = _qdown(lim / (bid + f))
        if q >= cfg["min_qty"]:
            cands.append(("SWING", s, bid, q))
    best = None
    for kind, s, px, q in cands:
        fee = PL.order_fee(q, px, True, lock_cfg)
        c = PL.contrib(s, q, px, fee)
        fa = min(p[o] + c[o] for o in PL.SIDES)
        klass = FLOOR_RAISING if fa > f0 else UPSIDE_SPEND
        rec = {"kind": kind, "class": klass, "side": s, "price": str(px), "qty": str(q)}
        if klass == UPSIDE_SPEND:
            if cfg["upside_spend"] < 1:
                tr.setdefault("skipped", []).append(dict(rec, reason="UPSIDE_SPEND_DISABLED"))
                continue
            if q * px + fee > b:
                tr.setdefault("skipped", []).append(dict(rec, reason="BUDGET_EXHAUSTED"))
                continue
        ok, why, det = PL.gate(qty=qty, cost=cost, fills=fills, pending=pending, candidate=(s, q, px, fee),
                               book=book, cfg=lock_cfg)
        if not ok:
            tr.setdefault("vetoed", []).append(dict(rec, reason=why))
            continue
        m = PL.mid(s, book)
        ev = q * (m - px) - fee if m is not None else ZERO
        key = (1 if klass == FLOOR_RAISING else 0, fa - f0 if klass == FLOOR_RAISING else ev)
        if best is None or key > best[0]:
            best = (key, {"side": s, "price": px, "qty": q, "post_only": True, "kind": kind, "class": klass,
                          "floor_before": str(f0), "floor_after": str(fa), "ev": str(ev),
                          "deployed_usd": str(q * px + fee)})
    if best is None:
        tr["why"] = "NO_OPPORTUNITY"
        return None, tr
    tr["why"] = "OK"
    tr["class"] = best[1]["class"]
    return best[1], tr
