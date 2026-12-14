"""BTC5m C7: initial acquisition + continuous replenishment, scored on PAIR ECONOMICS (pure; no I/O). DEFAULT OFF.

`L5_BTC5M_C7_PARAMS` unset/empty: `config()` returns None and the C6 engine never calls this module (byte-identical
behaviour). Unparseable or out-of-bounds params: INVALID, and the engine treats C7 as OFF (fail closed: no new
candidate source). Only used under L5_BTC5M_C6_INTEGRATED=ON.

DIAGNOSIS (why C6 `replenish: ON` produced zero incremental fills, E_D_rep == D on 24 windows): every non-BASE
engine candidate must pass `choose()`'s gate EV > ev_margin * q with
    EV = P_fill * q * (mid - adverse_haircut(0.02) - fill_adverse_ticks(1)*0.01 - bid - fee).
At the bid, mid - bid is half the spread (0.005-0.01 on a 1-2 tick book), so edge_if_filled is about -0.02 on
every step: the gate is a DIRECTIONAL-edge test and can never pass for a maker bid at the touch. In addition the
replenish proposer (`DI.propose`, speculative OFF) only admits RISK_REDUCING single-side buys, so on balanced
post-pair inventory every candidate is SPECULATIVE_OFF (and often RETENTION). The C6 break-even completion
candidate dies at the same EV gate. Measured in tests/test_l5_btc5m_c7.py::test_c6_replenish_gate_never_passes.

C7 values these actions by what they lock, never by a BTC direction forecast:

INITIAL ACQUISITION (`acq_complete`: "BE", default "OFF"): while the initial pair is incomplete (exactly one side
  has ever filled), the light side gets a post-only maker COMPLETE at
      px = min(floor_cent(1 - heavy_avg - fee - acq_margin), light_ask - 1 tick)
  for the whole gap, re-evaluated every step (no one-tick ladder), as src/l5_btc5m_be_completion.price.
  Evidence: c4 ONE_SIDED_7 (1335/1350/1400/1435: complement rested 0.07-0.11 below an executable break-even
  price). Value = locked pair profit of the gap (>= 0 by construction), so it is admitted without a directional
  edge; the executor's every limit/subset/reserve check still runs.
  `acq_first_leg_max` (shares, default None): caps the opening two-sided SET's per-leg size until a complement
  has filled (bounded first leg).

CONTINUOUS REPLENISHMENT (`replenish`: "PAIR", default "OFF"): only after the initial pair exists (both sides
  filled) and before `rep_cutoff_s`:
    balanced (|imbalance| < min_qty): a two-sided pair add, `rep_qty` at BOTH bids, iff
        bid_up + bid_down + 2*fee <= 1 - rep_margin   (fee-safe pair below $1)
      the two legs are ATOMIC: never placed as a lone leg (a lone leg is speculative);
    imbalanced: a light-side top-up for the gap (capped at rep_qty) at
        min(floor_cent(1 - heavy_avg - fee - rep_margin), light_ask - 1 tick).
  Value = locked pair profit if filled.
Every candidate still passes the engine's any-subset limits and retention (unchanged limits), and the executor's
post-only / cap / reservation / cancel-confirmed-before-replace checks. No taker path, no reward/rebate.
No accumulation rule is established by settled evidence; offline development only.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal as D, InvalidOperation

ENV = "L5_BTC5M_C7_PARAMS"
INVALID = "INVALID"
UP, DOWN, SIDES = "UP", "DOWN", ("UP", "DOWN")
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")
ACQ_SRC, REP_SRC, PRE_SRC = "C7_ACQ", "C7_REP", "C7_PRE"

DEFAULTS = {"acq_complete": "OFF", "acq_margin": D("0.00"), "acq_first_leg_max": None,
            "replenish": "OFF", "rep_margin": D("0.02"), "rep_qty": D("0.15"), "rep_cutoff_s": D("270"),
            "rep_min_qty": D("0.01"), "rep_adverse": D("0.02"), "rep_min_improve": D("0.002"),
            "rep_ticks": D("3"), "rep_queue": D("1"), "prepair": "OFF", "pre_adverse": D("0.035"),
            "pre_pairsafe": "OFF", "pre_pcomp": D("0.45"), "pre_resid": D("0.37"),
            "pre_stable_vel": None, "pre_taper_k": None}
ENUMS = {"acq_complete": ("OFF", "BE", "TOUCH"), "replenish": ("OFF", "PAIR", "MARGINAL", "SEED"),
         "prepair": ("OFF", "EV"), "pre_pairsafe": ("OFF", "ON")}
BOUNDS = {"acq_margin": (ZERO, D("0.10")), "acq_first_leg_max": (TICK, D("2")),
          "rep_margin": (ZERO, D("0.20")), "rep_qty": (TICK, D("0.5")), "rep_cutoff_s": (ZERO, D("295")),
          "rep_min_qty": (TICK, D("0.5")), "rep_adverse": (ZERO, D("0.20")), "rep_min_improve": (ZERO, D("0.05")),
          "rep_ticks": (ZERO, D("10")), "rep_queue": (ZERO, ONE), "pre_adverse": (ZERO, D("0.20")),
          "pre_pcomp": (ZERO, ONE), "pre_resid": (ZERO, ONE),
          "pre_stable_vel": (ZERO, D("0.20")), "pre_taper_k": (ZERO, D("10"))}

#: REPLENISHMENT REFUSAL CODES (replenish MARGINAL; one per side-or-pair decision per step, traced as
#: tr["c7"]["rep_why"] and counted by the ablation harness as a per-arm histogram)
REP_CODES = ("REP_PLACE", "REP_KEEP_RESTING", "REP_CUTOFF", "REP_BOOK", "REP_PAIR_NOT_FEE_SAFE",
             "REP_TOPUP_NOT_PAIR_SAFE", "REP_NO_FILL_PROB", "REP_EV_NONPOS", "REP_BELOW_MIN_QTY",
             "REP_RISK_RETENTION", "REP_RISK_WINDOW_LOSS", "REP_RISK_UNMATCHED", "REP_RISK_PER_SIDE",
             "REP_RISK_EXPOSURE", "REP_RISK_SUBSET", "REP_SET_REFUSED",
             # replenish SEED (C7c): placed adds split into paired (reduces imbalance) vs one-sided (adds it)
             "REP_PLACE_PAIRED", "REP_PLACE_ONESIDED", "REP_HOLD_BEST")
#: PRE-PAIR ADDS (`prepair`: "EV", default "OFF"; owner #251 01:23Z: accumulation does not require the initial pair
#: to complete). While exactly ONE side has ever filled, the SAME seed_replenish scorer (no second controller) is
#: run on either side: a light-side add is valued as a paired (locked) part, a heavy-side add as one-sided with
#: the fill-conditioned adverse allowance A = max(rep_adverse, pre_adverse) charged on every branch:
#: per share max_p[p*(1 - px - C_p - 2fee)] - A (offline: ~ -0.035/share fill-conditioned edge).
#: Placed only if marginal fill-conditioned EV vs HOLD > 0; every limit / subset / retention check unchanged.
#: Trace: tr["pre_why"], tr["pre"]. Codes are the REP_* codes above.


def config(env=None):
    """None (OFF), INVALID, or the params dict."""
    env = os.environ if env is None else env
    raw = (env.get(ENV) or "").strip()
    if not raw:
        return None
    out = dict(DEFAULTS)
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
    return out


def _d(x):
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def _floor_cent(x):
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def _q(x):
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def quote(side, book):
    if not isinstance(book, dict):
        return None, None
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None, None
    return (b, a) if side == UP else (ONE - a, ONE - b)


def complete_price(light, book, heavy_avg, fee, margin):
    """min(floor_cent(1 - heavy_avg - fee - margin), light_ask - 1 tick); None if unpriceable / < 1 tick."""
    bid, ask = quote(light, book)
    if bid is None or heavy_avg is None:
        return None
    px = min(_floor_cent(ONE - heavy_avg - fee - margin), _floor_cent(ask - TICK))
    return px if TICK <= px < ask else None


def sides_ever_filled(fills):
    out = set()
    for f in fills or []:
        s = f.get("side") if isinstance(f, dict) else (f[0] if isinstance(f, (list, tuple)) and f else None)
        if s in SIDES:
            out.add(s)
    return out


def candidates(*, qty, cost, pending, fills, book, t_in_window_s, fee, c7, min_qty=D("0.01"), own=None,
               fits=None, pre_exclude=(), move=None):
    """(cands, trace). Each cand: {side, price, qty, kind, state, src, ev, atomic?}. ev = locked pair profit if
    every share of the candidate fills (>= 0 by construction; never a directional estimate)."""
    tr = {"c7": True}
    t = _d(t_in_window_s)
    if t is None or quote(UP, book)[0] is None:
        tr["why"] = "BOOK_OR_TIME_UNREADABLE"
        return [], tr
    fee = _d(fee) or ZERO
    q = {s: _d(qty.get(s)) or ZERO for s in SIDES}
    c = {s: _d(cost.get(s)) or ZERO for s in SIDES}
    pend = {s: sum((_d(p[1]) or ZERO) for p in (pending or []) if p[0] == s) for s in SIDES}
    ever = sides_ever_filled(fills) | {s for s in SIDES if q[s] > 0}
    out = []
    if len(ever) == 1:
        # ------------------------------------------------ INITIAL ACQUISITION: complete the first pair
        tr["stage"] = "ACQUISITION"
        if c7["acq_complete"] == "TOUCH":
            # DEFENSIVE COMPLETION (C7c): peg the light side to its own touch (bid) ONLY when that completes a
            # fee-safe pair (bid + heavy_avg + fee <= 1 - acq_margin); otherwise no candidate (D unchanged)
            h = next(iter(ever))
            lt = DOWN if h == UP else UP
            gap = _q(q[h] - q[lt] - pend[lt])
            avg = c[h] / q[h] if q[h] > 0 else None
            lb, la = quote(lt, book)
            ok = avg is not None and lb is not None and lb + avg + fee <= ONE - c7["acq_margin"]
            tr["acq"] = {"mode": "TOUCH", "heavy": h, "gap": str(gap), "touch": None if lb is None else str(lb),
                         "heavy_avg": None if avg is None else str(avg), "fee_safe": ok}
            if ok and gap >= min_qty:
                out.append({"side": lt, "price": lb, "qty": gap, "post_only": True, "kind": "COMPLEMENT",
                            "state": "C7_ACQ_TOUCH", "phase": "C7", "class": ACQ_SRC, "src": ACQ_SRC,
                            "ev": gap * (ONE - avg - lb - fee)})
        elif c7["acq_complete"] == "BE":
            h = next(iter(ever))
            lt = DOWN if h == UP else UP
            gap = _q(q[h] - q[lt] - pend[lt])
            avg = c[h] / q[h] if q[h] > 0 else None
            px = complete_price(lt, book, avg, fee, c7["acq_margin"])
            tr["acq"] = {"heavy": h, "gap": str(gap), "heavy_avg": None if avg is None else str(avg),
                         "price": None if px is None else str(px)}
            if px is not None and gap >= min_qty:
                out.append({"side": lt, "price": px, "qty": gap, "post_only": True, "kind": "COMPLEMENT",
                            "state": "C7_ACQ_COMPLETE", "phase": "C7", "class": ACQ_SRC, "src": ACQ_SRC,
                            "ev": gap * (ONE - avg - px - fee)})
        if c7.get("prepair", "OFF") == "EV":
            pc = dict(c7, rep_adverse=max(c7["rep_adverse"], c7["pre_adverse"]), _adv_all=True)
            # C8 acquisition quality (default OFF): (b) STABLE -- no pre-pair add on a side whose signed mid move
            # over the engine's fast-move lookback is below -pre_stable_vel (falling: adverse fills); an add
            # resting there is not kept (the engine cancels a side with no candidate). Never touches arm D's
            # seed or complement. (c) TAPER -- clip / (1 + k * same-side excess over the first lot).
            mv = _d((move or {}).get("signed_move")) if c7.get("pre_stable_vel") is not None else None
            if mv is not None:
                pre_exclude = set(pre_exclude) | {sd for sd in SIDES
                                                  if (mv if sd == UP else -mv) < -c7["pre_stable_vel"]}
            if c7.get("pre_taper_k") is not None:
                lot = D("0.5")                       # arm D's opening lot (the seed)
                ex = max(ZERO, max(q.values()) - lot) / lot
                pc["rep_qty"] = max(TICK, _q(c7["rep_qty"] / (ONE + c7["pre_taper_k"] * ex)))
            pre, tr["pre_why"], tr["pre"] = seed_replenish(q, c, pend, book, t, fee, pc, min_qty, own or [], fits,
                                                           skip=tuple(pre_exclude))
            taken = {o["side"] for o in out} | set(pre_exclude)
            if c7.get("pre_pairsafe") == "ON":
                # PAIR-SAFE vs the resting complement: an add on side s is kept only if it forms a fee-safe pair
                # (<= 1 - rep_margin) with the CHEAPEST resting/pending order on the other side, so every add
                # share is locked if that complement fills (no blind averaging down)
                def _cpx(o_side):
                    ps = [_d(p[2]) for p in (pending or []) if p[0] == o_side and len(p) > 2 and _d(p[2])]
                    return min(ps) if ps else None
                pre = [o for o in pre if _cpx(DOWN if o["side"] == UP else UP) is not None
                       and o["price"] + _cpx(DOWN if o["side"] == UP else UP) + 2 * fee <= ONE - c7["rep_margin"]]
                if not pre:
                    tr["pre_why"] = list(tr["pre_why"]) + ["REP_TOPUP_NOT_PAIR_SAFE"]
            out += [{**o, "state": "C7_PREPAIR", "class": PRE_SRC, "src": PRE_SRC} for o in pre
                    if o["side"] not in taken]
    elif len(ever) == 2:
        # ------------------------------------------------ CONTINUOUS REPLENISHMENT (after the initial pair)
        tr["stage"] = "REPLENISHMENT"
        if c7["replenish"] == "SEED":
            out, tr["rep_why"], tr["rep"] = seed_replenish(q, c, pend, book, t, fee, c7, min_qty, own or [], fits)
        elif c7["replenish"] == "MARGINAL":
            out, tr["rep_why"], tr["rep"] = marginal(q, c, pend, book, t, fee, c7, min_qty, own or [], fits)
        elif c7["replenish"] == "PAIR" and t < c7["rep_cutoff_s"]:
            Q = {s: q[s] + pend[s] for s in SIDES}
            imb = Q[UP] - Q[DOWN]
            rq = c7["rep_qty"]
            if abs(imb) < min_qty:
                b = {s: quote(s, book)[0] for s in SIDES}
                pair = b[UP] + b[DOWN] + 2 * fee
                tr["rep"] = {"mode": "PAIR_ADD", "pair_cost": str(pair), "max": str(ONE - c7["rep_margin"])}
                if pair <= ONE - c7["rep_margin"]:
                    for s in SIDES:
                        out.append({"side": s, "price": b[s], "qty": rq, "post_only": True,
                                    "kind": "C7_REPLENISH_PAIR", "state": "C7_REPLENISH", "phase": "C7",
                                    "class": REP_SRC, "src": REP_SRC, "atomic": True,
                                    "ev": rq * (ONE - pair) / 2})
            else:
                h = UP if imb > 0 else DOWN
                lt = DOWN if h == UP else UP
                gap = _q(min(abs(imb), rq))
                avg = c[h] / q[h] if q[h] > 0 else None
                px = complete_price(lt, book, avg, fee, c7["rep_margin"])
                tr["rep"] = {"mode": "TOP_UP", "light": lt, "gap": str(gap),
                             "price": None if px is None else str(px)}
                if px is not None and gap >= min_qty:
                    out.append({"side": lt, "price": px, "qty": gap, "post_only": True, "kind": "COMPLEMENT",
                                "state": "C7_REPLENISH_TOPUP", "phase": "C7", "class": REP_SRC, "src": REP_SRC,
                                "ev": gap * (ONE - avg - px - fee)})
    else:
        tr["stage"] = "FLAT"
    tr["n"] = len(out)
    return out, tr


def cap_opening(orders, fills, c7):
    """bounded first leg: while flat (no fill yet), cap every opening leg's qty at acq_first_leg_max."""
    m = c7.get("acq_first_leg_max") if c7 else None
    if m is None or fills:
        return orders
    return [dict(o, qty=min(o["qty"], m)) for o in orders]


# ====================================================================== MARGINAL REPLENISHMENT
def _fill_p(side, px, book, t):
    from src import l5_btc5m_dynamic_inventory as DI
    b, _ = quote(side, book)
    return DI.fill_prob(b - px, D("300") - t)


def _largest(lo, hi, test):
    a, b, best = int(lo / TICK), int(hi / TICK), None
    while a <= b:
        m = (a + b) // 2
        if test(D(m) * TICK):
            best, a = D(m) * TICK, m + 1
        else:
            b = m - 1
    return best


def _risk_code(breach, subset_ok):
    if not subset_ok:
        return "REP_RISK_SUBSET"
    for k in ("RETENTION", "WINDOW_LOSS", "UNMATCHED", "PER_SIDE", "EXPOSURE"):
        if k in (breach or []):
            return "REP_RISK_" + k
    return "REP_RISK_SUBSET"


def marginal(q, c, pend, book, t, fee, c7, min_qty, own, fits):
    """(cands, reason codes, trace). Replenishment after the initial pair, each add scored by its MARGINAL net
    versus holding (no add), with an adverse-selection allowance on any leg that can fill alone:
      pair add (balanced)  q*(Pu*Pd*(1 - pair - 2 fee) - (Pu + Pd - 2 Pu Pd)*adverse)
      top-up (imbalanced)  Pl*q*(1 - heavy_avg - px - fee - adverse)
    P = maker fill probability at that offset and time left (training table, WW.PAIR_DROP). Size: the LARGEST q
    in [max(venue min, rep_min_qty), rep_qty] for which `fits(orders)` holds -- the engine's any-subset hard limits
    AND retention over every partial fill of every outstanding order, uncertain orders (a resting order this
    step would replace) included. QUEUE: a resting own order on that side that is still pair-safe is KEPT unless
    the replacement's marginal value beats keeping it by rep_min_improve. Retention / limits are never relaxed."""
    why, rtr = [], {"mode": "MARGINAL"}
    if t >= c7["rep_cutoff_s"]:
        return [], ["REP_CUTOFF"], rtr
    b = {s: quote(s, book)[0] for s in SIDES}
    if b[UP] is None or b[DOWN] is None:
        return [], ["REP_BOOK"], rtr
    lo = max(min_qty, c7["rep_min_qty"])
    hi = c7["rep_qty"]
    adv = c7["rep_adverse"]
    ownd = {sd: (qq, pp) for sd, qq, pp in own if pp is not None and qq and qq > 0}
    Q = {s: q[s] + pend[s] for s in SIDES}
    imb = Q[UP] - Q[DOWN]
    if abs(imb) < min_qty:
        pair = b[UP] + b[DOWN] + 2 * fee
        rtr.update(kind="PAIR_ADD", pair_cost=str(pair))
        if pair > ONE - c7["rep_margin"]:
            # SEQUENTIAL PAIR (one leg now, the complement later at an achievable price): the simultaneous pair
            # costs 1 - spread, so on a tight book replenishment can only be sequential
            return _leg(q, c, b, book, t, fee, c7, lo, hi, adv, ownd, fits, rtr)
        pu, pd = _fill_p(UP, b[UP], book, t), _fill_p(DOWN, b[DOWN], book, t)
        per = pu * pd * (ONE - pair) - (pu + pd - 2 * pu * pd) * adv
        rtr.update(p_fill={"UP": str(pu), "DOWN": str(pd)}, marginal_per_share=str(per))
        if pu == 0 or pd == 0:
            return [], ["REP_NO_FILL_PROB"], rtr
        if per <= 0:
            return [], ["REP_EV_NONPOS"], rtr
        # queue: both sides already resting pair-safe -> keep
        if all(s in ownd for s in SIDES) and ownd[UP][1] + ownd[DOWN][1] + 2 * fee <= ONE - c7["rep_margin"]:
            return [{"side": s, "price": ownd[s][1], "qty": ownd[s][0], "post_only": True,
                     "kind": "C7_REPLENISH_PAIR", "state": "C7_REPLENISH", "phase": "C7", "class": REP_SRC,
                     "src": REP_SRC, "atomic": True, "ev": ZERO, "kept": True} for s in SIDES], \
                ["REP_KEEP_RESTING"], rtr

        def legs(x):
            return [{"side": s, "price": b[s], "qty": x} for s in SIDES]
        qx = _largest(lo, hi, lambda x: fits(legs(x))[0]) if fits else hi
        if qx is None:
            ok, br, sub = fits(legs(lo))
            return [], [_risk_code(br, sub)], rtr
        rtr["qty"] = str(qx)
        return [{"side": s, "price": b[s], "qty": qx, "post_only": True, "kind": "C7_REPLENISH_PAIR",
                 "state": "C7_REPLENISH", "phase": "C7", "class": REP_SRC, "src": REP_SRC, "atomic": True,
                 "ev": qx * per / 2} for s in SIDES], ["REP_PLACE"], rtr
    h = UP if imb > 0 else DOWN
    lt = DOWN if h == UP else UP
    avg = c[h] / q[h] if q[h] > 0 else None
    px = complete_price(lt, book, avg, fee, c7["rep_margin"])
    rtr.update(kind="TOP_UP", light=lt, price=None if px is None else str(px))
    if px is None:
        return [], ["REP_TOPUP_NOT_PAIR_SAFE"], rtr
    pl = _fill_p(lt, px, book, t)
    per = pl * (ONE - avg - px - fee - adv)
    rtr.update(p_fill=str(pl), marginal_per_share=str(per))
    if pl == 0:
        return [], ["REP_NO_FILL_PROB"], rtr
    if per <= 0:
        return [], ["REP_EV_NONPOS"], rtr
    gap = _q(min(abs(imb), hi))
    if gap < lo:
        return [], ["REP_BELOW_MIN_QTY"], rtr
    r = ownd.get(lt)
    if r is not None and r[1] is not None and r[1] + avg + fee <= ONE - c7["rep_margin"]:
        keep = _fill_p(lt, r[1], book, t) * (ONE - avg - r[1] - fee - adv) * min(r[0], gap)
        if per * gap - keep <= c7["rep_min_improve"]:
            rtr["kept"] = {"price": str(r[1]), "keep_value": str(keep)}
            return [{"side": lt, "price": r[1], "qty": r[0], "post_only": True, "kind": "COMPLEMENT",
                     "state": "C7_REPLENISH_TOPUP", "phase": "C7", "class": REP_SRC, "src": REP_SRC,
                     "ev": keep, "kept": True}], ["REP_KEEP_RESTING"], rtr
    qx = _largest(lo, gap, lambda x: fits([{"side": lt, "price": px, "qty": x}])[0]) if fits else gap
    if qx is None:
        ok, br, sub = fits([{"side": lt, "price": px, "qty": lo}])
        return [], [_risk_code(br, sub)], rtr
    rtr["qty"] = str(qx)
    return [{"side": lt, "price": px, "qty": qx, "post_only": True, "kind": "COMPLEMENT",
             "state": "C7_REPLENISH_TOPUP", "phase": "C7", "class": REP_SRC, "src": REP_SRC,
             "ev": qx * per}], ["REP_PLACE"], rtr


def _leg(q, c, b, book, t, fee, c7, lo, hi, adv, ownd, fits, rtr):
    """balanced inventory, one leg of a SEQUENTIAL pair add at a side's bid. The complement is valued at the
    achievable price C(p) = other bid - WW.PAIR_DROP[p][time bucket] (training table: a maker bid that far below
    filled before the close in >= p of training samples), reached with probability p; otherwise the leg is a
    residual worth -adverse per share (no directional edge assumed):
        marginal/share = P_fill(leg) * (p*(1 - leg_px - C(p) - 2 fee) - (1 - p)*adverse)      best p of .75/.5/.25
    admitted only if p*(...) uses a pair cost <= 1 - rep_margin and the marginal value is > 0; sized by `fits`."""
    from src import l5_btc5m_winwin_seed as WW
    i = min(len(WW.PAIR_DROP[D("0.25")]) - 1, int((D("300") - t) // WW.PAIR_BUCKET_S))
    best = None
    for s in SIDES:
        o = DOWN if s == UP else UP
        pf = _fill_p(s, b[s], book, t)
        for p in (D("0.75"), D("0.5"), D("0.25")):
            e = WW.PAIR_DROP[p][i]
            if e is None:
                continue
            ct = b[o] - e
            if b[s] + ct + 2 * fee > ONE - c7["rep_margin"]:
                continue
            per = pf * (p * (ONE - b[s] - ct - 2 * fee) - (ONE - p) * adv)
            if best is None or per > best[0]:
                best = (per, s, p, ct, pf)
    rtr["kind"] = "SEQ_LEG"
    if best is None:
        return [], ["REP_PAIR_NOT_FEE_SAFE"], rtr
    per, s, p, ct, pf = best
    rtr.update(side=s, p_complete=str(p), c_target=str(ct), p_fill=str(pf), marginal_per_share=str(per))
    if pf == 0:
        return [], ["REP_NO_FILL_PROB"], rtr
    if per <= 0:
        return [], ["REP_EV_NONPOS"], rtr
    r = ownd.get(s)
    if r is not None and r[1] is not None and r[1] <= b[s]:
        keep = _fill_p(s, r[1], book, t) * (p * (ONE - r[1] - ct - 2 * fee) - (ONE - p) * adv) * r[0]
        if per * min(hi, r[0]) - keep <= c7["rep_min_improve"]:
            rtr["kept"] = {"price": str(r[1]), "keep_value": str(keep)}
            return [{"side": s, "price": r[1], "qty": r[0], "post_only": True, "kind": "C7_REPLENISH_LEG",
                     "state": "C7_REPLENISH", "phase": "C7", "class": REP_SRC, "src": REP_SRC,
                     "ev": keep, "kept": True}], ["REP_KEEP_RESTING"], rtr
    qx = _largest(lo, hi, lambda x: fits([{"side": s, "price": b[s], "qty": x}])[0]) if fits else hi
    if qx is None:
        ok, br, sub = fits([{"side": s, "price": b[s], "qty": lo}])
        return [], [_risk_code(br, sub)], rtr
    rtr["qty"] = str(qx)
    return [{"side": s, "price": b[s], "qty": qx, "post_only": True, "kind": "C7_REPLENISH_LEG",
             "state": "C7_REPLENISH", "phase": "C7", "class": REP_SRC, "src": REP_SRC,
             "ev": qx * per}], ["REP_PLACE"], rtr


# ====================================================================== C7c SEED-AND-REPLENISH
def _seq_value(s, px, b, t, fee, c7):
    """per-share value, if filled, of a share that ADDS one-sided exposure on `s` at `px`: the complement is
    reached at C(p) = other bid - WW.PAIR_DROP[p][bucket] with probability p (fee-safe pairs only), otherwise a
    residual worth -rep_adverse (fill-conditioned adverse selection; no directional edge assumed). Best p."""
    from src import l5_btc5m_winwin_seed as WW
    o = DOWN if s == UP else UP
    i = min(len(WW.PAIR_DROP[D("0.25")]) - 1, int((D("300") - t) // WW.PAIR_BUCKET_S))
    best = -c7["rep_adverse"]
    for p in (D("0.75"), D("0.5"), D("0.25")):
        e = WW.PAIR_DROP[p][i]
        if e is None:
            continue
        ct = b[o] - e
        if px + ct + 2 * fee > ONE - c7["rep_margin"]:
            continue
        # pre-pair (`_adv_all`): the fill-conditioned adverse allowance is charged on EVERY branch (the add is
        # adversely selected whether or not its complement later fills), not only on the residual branch
        if c7.get("_adv_all"):
            # pre-pair, FILL-CONDITIONED (train Nov 17-18 tape): given the add filled, the complement completes
            # with probability <= pre_pcomp (0.45-0.51 measured, vs 0.75 in the unconditional table), and an
            # uncompleted residual share settles at -pre_resid (D's one-sided residual: -0.37/share), not at
            # its price; plus the adverse allowance on every branch
            pe = min(p, c7["pre_pcomp"])
            best = max(best, pe * (ONE - px - ct - 2 * fee) - (ONE - pe) * c7["pre_resid"] - c7["rep_adverse"])
            continue
        best = max(best, p * (ONE - px - ct - 2 * fee) - (ONE - p) * c7["rep_adverse"])
    return best


def seed_replenish(q, c, pend, book, t, fee, c7, min_qty, own, fits, skip=()):
    """(cands, reason codes, trace). SEED-AND-REPLENISH after the initial pair (the 0.50/side seed is arm D's
    opening, untouched). Every step, ENUMERATE executable post-only maker candidates -- each side, prices bid,
    bid-1 .. bid-rep_ticks, sizes {venue/rep minimum, the imbalance gap, rep_qty clip} -- plus HOLD (0), and score
    each by its INCREMENTAL EXPECTED NET in dollars (consistent units, no oracle fills):
        EV = P_fill(offset, t_left) * queue(offset) * (m * (1 - other_avg - px - fee) + e * seq_value(px))
    m = the part of the clip that pairs existing imbalance (PAIRED add, locked once filled), e = the remainder,
    which adds one-sided exposure (ONE-SIDED add, valued with the fill-conditioned adverse allowance).
    queue = rep_queue at the touch (joining the back of the visible queue), 1 below it. Maker fee = `fee` (0).
    A paired part must be fee-safe (px + other_avg + fee <= 1 - rep_margin). Size is capped by the MAXIMUM
    FEASIBLE size under the engine's existing retention + all-subset pending-fill + venue-minimum rules (`fits`),
    which is logged for every decision (trace max_feasible), separately from the EV verdict. A price drop alone
    never forces a buy, and there is no capital-utilisation target. A resting own order is KEPT unless the best
    candidate beats it by rep_min_improve. Limits are never relaxed."""
    rtr = {"mode": "SEED"}
    if t >= c7["rep_cutoff_s"]:
        return [], ["REP_CUTOFF"], rtr
    b = {s: quote(s, book)[0] for s in SIDES}
    if b[UP] is None or b[DOWN] is None:
        return [], ["REP_BOOK"], rtr
    lo = max(min_qty, c7["rep_min_qty"])
    hi = c7["rep_qty"]
    Q = {s: q[s] + pend[s] for s in SIDES}
    avg = {s: (c[s] / q[s] if q[s] > 0 else None) for s in SIDES}
    ownd = {sd: (qq, pp) for sd, qq, pp in own if pp is not None and qq and qq > 0}
    mf_cache = {}

    def maxf(s, px):
        k = (s, px)
        if k not in mf_cache:
            mf_cache[k] = (_largest(lo, hi, lambda x: fits([{"side": s, "price": px, "qty": x}])[0])
                           if fits else hi)
        return mf_cache[k]

    def value(s, px, x):
        o = DOWN if s == UP else UP
        gap = max(ZERO, Q[o] - Q[s])
        m = min(x, gap)
        e = x - m
        if m > 0 and (avg[o] is None or px + avg[o] + fee > ONE - c7["rep_margin"]):
            return None, m, e
        v = (m * (ONE - avg[o] - px - fee) if m > 0 else ZERO) + (e * _seq_value(s, px, b, t, fee, c7) if e > 0
                                                                   else ZERO)
        pf = _fill_p(s, px, book, t) * (c7["rep_queue"] if px >= b[s] else ONE)
        return pf * v, m, e

    best, n_cand, maxfeas, scored = None, 0, {}, []
    for s in SIDES:
        if s in skip:            # pre-pair: a side arm D already quotes is not scored (never displaced)
            continue
        o = DOWN if s == UP else UP
        gap = _q(max(ZERO, Q[o] - Q[s]))
        maxfeas[s] = maxf(s, b[s])
        for k in range(int(c7["rep_ticks"]) + 1):
            px = b[s] - k * TICK
            if px < TICK:
                break
            mx = maxf(s, px)
            if mx is None:
                continue
            sizes = {lo, hi} | ({gap} if lo <= gap <= hi else set())
            if c7.get("_adv_all"):       # pre-pair: dynamic size grid incl. the max feasible size itself
                sizes |= {x for x in (_q(hi / 4), _q(hi / 2), mx) if lo <= x <= hi}
            for x in sorted(sizes):
                if x > mx:
                    continue
                ev, m, e = value(s, px, x)
                n_cand += 1
                if c7.get("_adv_all"):
                    # whole-portfolio settlement P&L if UP / DOWN wins after this candidate fills, and the
                    # remaining budget headroom (max feasible size under the existing limits) -- traced
                    tc = c[UP] + c[DOWN] + x * px
                    pu = q[UP] + (x if s == UP else ZERO) - tc
                    pdn = q[DOWN] + (x if s == DOWN else ZERO) - tc
                    scored.append({"side": s, "price": str(px), "qty": str(x), "ev": None if ev is None else
                                   str(ev), "pnl_if_up": str(pu), "pnl_if_down": str(pdn),
                                   "adverse_usd": str(x * c7["rep_adverse"]), "headroom": str(mx - x)})
                if ev is None:
                    continue
                if best is None or ev > best[0]:
                    best = (ev, s, px, x, m, e)
    rtr.update(n_candidates=n_cand, max_feasible={s: (None if maxfeas[s] is None else str(maxfeas[s]))
                                                  for s in maxfeas},
               imbalance=str(Q[UP] - Q[DOWN]))
    if scored:
        rtr["scored"] = scored + [{"side": None, "qty": "0", "ev": "0", "hold": True,
                                   "pnl_if_up": str(q[UP] - c[UP] - c[DOWN]),
                                   "pnl_if_down": str(q[DOWN] - c[UP] - c[DOWN])}]
    mfv = max([v for v in maxfeas.values() if v is not None], default=ZERO)
    if not maxfeas:
        return [], ["REP_HOLD_BEST"], rtr
    rtr["max_feasible_any"] = str(mfv)
    if best is None:
        if all(v is None for v in maxfeas.values()):
            ok, br, sub = fits([{"side": UP, "price": b[UP], "qty": lo}]) if fits else (True, [], True)
            return [], [_risk_code(br, sub)], rtr
        return [], ["REP_TOPUP_NOT_PAIR_SAFE"], rtr
    ev, s, px, x, m, e = best
    rtr.update(best={"side": s, "price": str(px), "qty": str(x), "paired": str(m), "one_sided": str(e),
                     "ev": str(ev)})
    if ev <= 0:
        return [], ["REP_HOLD_BEST" if _fill_p(s, px, book, t) > 0 else "REP_NO_FILL_PROB"], rtr
    r = ownd.get(s)
    if r is not None:
        kev, _, _ = value(s, r[1], min(r[0], hi))
        if kev is not None and kev > 0 and ev - kev <= c7["rep_min_improve"]:
            rtr["kept"] = {"price": str(r[1]), "keep_value": str(kev)}
            return [{"side": s, "price": r[1], "qty": r[0], "post_only": True, "kind": "C7_SEED_REPLENISH",
                     "state": "C7_REPLENISH", "phase": "C7", "class": REP_SRC, "src": REP_SRC, "ev": kev,
                     "kept": True}], ["REP_KEEP_RESTING"], rtr
    code = "REP_PLACE_PAIRED" if m > 0 and e == 0 else "REP_PLACE_ONESIDED" if m == 0 else "REP_PLACE"
    return [{"side": s, "price": px, "qty": x, "post_only": True,
             "kind": "COMPLEMENT" if m > 0 else "C7_SEED_REPLENISH", "state": "C7_REPLENISH", "phase": "C7",
             "class": REP_SRC, "src": REP_SRC, "ev": ev}], [code], rtr
