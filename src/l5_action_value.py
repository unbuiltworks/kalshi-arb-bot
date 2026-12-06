"""ONE DECISION SURFACE FOR THE L5 INVENTORY CONTROLLERS (evaluation only).

At a decision point, given the WHOLE position, the book, every order that can
still fill and the clock, enumerate the actions that are executable now --

    HOLD;
    MAKER BUY of either side at the touch, one tick inside a wide spread, or
        k ticks below the bid, over a quantity grid;
    TAKER BUY of either side at the ask plus slippage, up to displayed depth;
    REDUCE: sell the unmatched excess at the bid (reported, never chosen
        unless the caller says selling is supported) --

and value each one the same way, whatever the market:

    EV = P(fill) x qty x (fair - price - fee - adverse_selection + reward)

reported BY SOURCE -- trading (fill-time edge less fees), calibrated reward,
maker rebate, and measured sequence continuation -- beside the naive
placement-time figure (fair at placement minus price), whose gap is the
adverse selection a fill carries. Risk is reported SEPARATELY and never added
to EV: the change in the guaranteed (worst-outcome) payoff if the order fills
and its fill-weighted expectation, expected shortfall, settlement variance,
capital committed and unmatched quantity. `best_guarantee` names the buy that
most raises the guaranteed payoff at EV >= -tolerance, with its EV cost.

`fair` is the side's fair value (the market mid by default: on the live
BTC5m windows the mid out-predicts the controller's own index model from
minute 1 on, `scripts/l5_btc5m_eval/dynamic/p_model_vs_mid.py`), the fill
probability and adverse selection come from a calibrated table, and the
reward is a CALIBRATED per-share estimate (never an assumed programme payout).

Each candidate's whole-position settlement payoffs are computed at EVERY fill
state of the orders already working (the same vertex method as the payoff
engine), so a candidate is judged on the worst outcome it can produce, not on
its own leg. HARD limits (side cap, unmatched cap, window-loss cap) decide
feasibility; the STATIC rules (pair cap, lock-and-grow floor, last-fill
guard, extension cutoff, fixed clip) are only REPORTED as blocking or not, so
the step log shows which positive-EV actions a static rule prevents and what
they were worth.

Pure and side-effect free: Decimal in, plain dicts out. It places nothing,
cancels nothing and changes no decision; the caller logs it.
"""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Optional, Tuple

UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
ZERO, ONE = D("0"), D("1")
TICK = D("0.01")
MAX_VERTICES_ORDERS = 8

#: Calibrated on the current build's live STEP log (1,348 maker orders at the
#: bid, 47% filled, +60 s markout -0.0c; deeper orders fill mostly when the
#: price runs through them; fill_by_depth.py). With no evidence of an edge
#: anywhere, the DEFAULT says so: a maker fill is worth its price-to-fair gap
#: minus an adverse selection that cancels it. A market with a measured edge
#: or a calibrated reward supplies its own table.
DEFAULT_MODEL: Dict[str, Any] = {
    "fair": "MID",                        # MID | MODEL (blend with p_model)
    "model_weight": "0",                  # weight on p_model when fair=MODEL
    #: ticks below the side's bid -> probability the order fills in its life
    "fill_prob": {0: "0.47", 1: "0.45", 2: "0.40", 5: "0.35", 10: "0.30"},
    #: ticks below the side's bid -> adverse selection per filled share; None
    #: means "equal to the price-to-fair gap" (zero net maker edge)
    "adverse_selection": None,
    #: ticks below the side's bid -> MEASURED net edge per filled share
    #: (e.g. the +60 s markout of our own maker fills). When given it
    #: replaces fair - price - adverse_selection.
    "maker_edge": None,
    "taker_fee_coef": "0.11",
    "taker_slippage_ticks": 1,
    "depth_haircut": "0.75",
    "reward_per_share": {UP: "0", DOWN: "0"},
    #: maker rebate per filled share, kept apart from rewards and trading
    "rebate_per_share": {UP: "0", DOWN: "0"},
    #: SEQUENCE value of a buy that adds excess: {"<minute>:<cheap|mid|rich>":
    #: {"p_complete": P(the excess is later completed, measured), "edge":
    #: fill-time edge per completed share (measured)}}. None: no
    #: continuation is credited (a probability is never invented).
    "continuation": None,
    #: MEASURED fill-time edge per share of a buy that COMPLETES (reduces
    #: the other side's excess); None: the depth table applies to it too
    "completion_edge": None,
    #: when no action has positive EV, choose the action that most raises
    #: the guaranteed payoff at EV >= -tolerance. Reported as RISK, never
    #: counted as profit. Off by default.
    "risk_tiebreak": False,
    "guarantee_ev_tolerance": "0",
    "qty_grid": ["0.01", "0.02", "0.05", "0.10", "0.20"],
    "maker_depths": [0, 1, 2, 5, 10],
    "allow_sell": False,
}


def _d(x: Any) -> Optional[D]:
    try:
        v = D(str(x))
    except Exception:                                   # noqa: BLE001
        return None
    return v if v.is_finite() else None


def _other(s: str) -> str:
    return DOWN if s == UP else UP


def payoffs(inv: Dict[str, Tuple[D, D]],
            extra: Iterable[Tuple[str, D, D]]) -> Tuple[D, D]:
    """(UP wins, DOWN wins) settlement P&L of inv plus (side, price, qty)
    buys; a negative qty is a sale at that price."""
    q = {UP: inv[UP][0], DOWN: inv[DOWN][0]}
    c = inv[UP][1] + inv[DOWN][1]
    for s, p, n in extra:
        q[s] += n
        c += p * n
    return q[UP] - c, q[DOWN] - c


def worst_over_fills(inv, working: List[Tuple[str, D, D]],
                     extra: List[Tuple[str, D, D]]) -> D:
    """Worst settlement outcome of inv + extra over every fill state of the
    working orders (each filled or not; outcomes are linear in each order's
    filled fraction, so the vertices suffice)."""
    n = len(working)
    worst = None
    for m in range(1 << n):
        sub = [working[j] for j in range(n) if m >> j & 1]
        w = min(payoffs(inv, sub + extra))
        worst = w if worst is None or w < worst else worst
    return worst


def worst_unmatched_by_side(inv, working):
    """Max average-cost unmatched exposure for each side, independently.

    For nonnegative buy quantities/prices, C * max(0, 1 - O/Q)
    increases with own-side cost C and quantity Q, and decreases with
    opposite quantity O. Thus all own buys filling and no opposite buys
    filling attain the maximum, including every possible partial fill.
    Working prices must include any reserved fees. These are separate
    stress scenarios, not simultaneous positions or expected losses.
    """
    result = {}
    for s in SIDES:
        q, c = inv[s]
        for side, px, qty in working:
            if side == s:
                q += qty
                c += px * qty
        opposite = inv[_other(s)][0]
        result[s] = c * max(ZERO, q - opposite) / q if q > ZERO else ZERO
    return result


def risk(inv, extra, fair_up: D) -> Tuple[D, D]:
    """(expected shortfall, variance) of the settlement payoff under the fair
    probability of UP. Risk measures only: they are never added to EV."""
    a, b = payoffs(inv, extra)
    es = fair_up * max(ZERO, -a) + (ONE - fair_up) * max(ZERO, -b)
    var = fair_up * (ONE - fair_up) * (a - b) * (a - b)
    return es, var


def _table(tab: Dict[Any, Any], depth: int) -> D:
    keys = sorted(int(k) for k in tab)
    k = max([x for x in keys if x <= depth] or [keys[0]])
    return _d(tab.get(k, tab.get(str(k)))) or ZERO


def side_book(book: Dict[str, Any], side: str):
    """(bid, ask, bid_shares, ask_shares) of `side` from the UP book."""
    bid, ask = _d(book.get("bid")), _d(book.get("ask"))
    bs, as_ = _d(book.get("bid_shares")), _d(book.get("ask_shares"))
    if bid is None or ask is None:
        return None
    if side == UP:
        return bid, ask, bs, as_
    return ONE - ask, ONE - bid, as_, bs


def evaluate(*, inv: Dict[str, Tuple[D, D]], book: Dict[str, Any],
             working: List[Dict[str, Any]], t: float,
             limits: Dict[str, Any], static: Optional[Dict[str, Any]] = None,
             p_model: Optional[D] = None,
             model: Optional[Dict[str, Any]] = None,
             top: int = 5) -> Dict[str, Any]:
    """Rank every executable action now. See the module docstring.

    inv      {side: (qty, cost)} with fees in cost
    book     UP book: bid, ask, bid_shares, ask_shares
    working  every order that can still fill: {side, price, qty}
    limits   HARD limits: side_cap_usd, unmatched_cap_usd, window_loss_usd
             (0 or missing = not enforced here; the controller still is)
    static   STATIC rules to report against: pair_cap, floor (lock-and-grow
             worst-case floor), anchors {side: last fill px} (guard),
             cutoff_s (extension cutoff), clip (fixed order quantity)
    """
    m = dict(DEFAULT_MODEL)
    m.update(model or {})
    static = static or {}
    out: Dict[str, Any] = {"t": t, "fair": None, "best": None, "top": [],
                           "n_candidates": 0, "n_positive": 0,
                           "blocked_positive": {}}
    sb = {s: side_book(book, s) for s in SIDES}
    if any(v is None for v in sb.values()):
        out["why"] = "BOOK_UNUSABLE"
        return out
    mid_up = (sb[UP][0] + sb[UP][1]) / 2
    fair_up = mid_up
    if m.get("fair") == "MODEL" and p_model is not None:
        w = _d(m.get("model_weight")) or ZERO
        fair_up = (ONE - w) * mid_up + w * _d(p_model)
    fair = {UP: fair_up, DOWN: ONE - fair_up}
    out["fair"] = {s: str(fair[s]) for s in SIDES}
    wk = [(o["side"], _d(o["price"]), _d(o["qty"])) for o in working
          if o.get("side") in SIDES]
    if len(wk) > MAX_VERTICES_ORDERS:
        out["why"] = "WORKING_COUNT_UNSUPPORTED"
        return out
    # The evaluator assumes pending buys; an unknown or malformed order
    # must not silently disappear from risk reporting.
    if len(wk) != len(working) or any(
            p is None or q is None or p < ZERO or q <= ZERO
            for _, p, q in wk):
        out["why"] = "WORKING_ORDER_UNUSABLE"
        return out
    w0 = worst_over_fills(inv, wk, [])
    unmatched_before = worst_unmatched_by_side(inv, wk)
    out["worst_unmatched_before"] = {s: str(v) for s, v in unmatched_before.items()}
    ev_hold = ZERO
    out["worst_before"] = str(w0)
    side_cap = _d(limits.get("side_cap_usd")) or ZERO
    unm_cap = _d(limits.get("unmatched_cap_usd")) or ZERO
    wl_cap = _d(limits.get("window_loss_usd")) or ZERO
    fee_k = _d(m["taker_fee_coef"]) or ZERO
    rew = {s: _d((m.get("reward_per_share") or {}).get(s, "0")) or ZERO
           for s in SIDES}
    cands: List[Dict[str, Any]] = []

    reb = {s: _d((m.get("rebate_per_share") or {}).get(s, "0")) or ZERO
           for s in SIDES}
    cont = m.get("continuation") or {}
    minute = min(4, int(t // 60)) if t is not None and t >= 0 else 0
    g0 = min(payoffs(inv, []))
    r0 = risk(inv, [], fair[UP])

    def committed(s):
        return inv[s][1] + sum((p * q for s_, p, q in wk if s_ == s), ZERO)

    def judge(kind, s, px, q, pf, edge_ps, fee_ps):
        ex = [(s, px + fee_ps, q)]
        # Separate execution-conditioned growth from the unconditional risk
        # floor. Maker orders and IOC takers can both miss or partially fill.
        w_filled = worst_over_fills(inv, wk, ex)
        w1 = min(w_filled, w0)
        o = _other(s)
        # Split at the current deficit. A single buy can both complete
        # existing inventory and open new excess on the opposite side.
        # Completion estimates must never subsidize the excess portion.
        completed_qty = min(q, max(ZERO, inv[o][0] - inv[s][0]))
        excess_qty = q - completed_qty
        # Confirmed-inventory decomposition remains the EV baseline until
        # joint execution probabilities are calibrated. Expose the range
        # of completion quantities if outstanding orders execute first.
        own_pending = sum((n for x, _, n in wk if x == s), ZERO)
        opp_pending = sum((n for x, _, n in wk if x == o), ZERO)
        completion_min = min(q, max(ZERO, inv[o][0] - inv[s][0] - own_pending))
        completion_max = min(q, max(ZERO, inv[o][0] + opp_pending - inv[s][0]))
        opening_edge_ps = edge_ps
        completion_edge_ps = edge_ps
        if kind == "MAKER" and m.get("completion_edge") is not None:
            completion_edge_ps = _d(m["completion_edge"]) or ZERO
        if completed_qty > ZERO and q > ZERO:
            edge_ps = (completed_qty * completion_edge_ps
                       + excess_qty * opening_edge_ps) / q
        #: ---- EXPECTED PROFIT, by source (P(fill)-weighted, $) ----------
        ev_trade = pf * (completed_qty * completion_edge_ps
                         + excess_qty * opening_edge_ps - q * fee_ps)
        ev_rew = pf * q * rew[s]
        ev_reb = pf * q * reb[s] if kind == "MAKER" else ZERO
        #: the naive standalone figure: placement-time fair minus price.
        #: The gap to ev_trade is the adverse selection a fill carries.
        ev_naive = pf * q * (fair[s] - px - fee_ps)
        #: sequence: the excess this buy adds may later be completed; only a
        #: MEASURED completion probability and edge are credited
        add_x = excess_qty
        cls = "cheap" if px < D("0.4") else ("rich" if px > D("0.6")
                                              else "mid")
        cc = cont.get("%d:%s" % (minute, cls)) if add_x > 0 else None
        p_c = _d((cc or {}).get("p_complete")) or ZERO
        e_c = _d((cc or {}).get("edge")) or ZERO
        ev_cont = pf * add_x * p_c * e_c
        ev = ev_trade + ev_rew + ev_reb + ev_cont
        #: ---- RISK, conditional on this order filling (never profit) ----
        r1 = risk(inv, ex, fair[UP])
        g1 = min(payoffs(inv, ex))
        c = {"kind": kind, "side": s, "price": str(px), "qty": str(q),
             "fill_prob": str(pf), "edge_per_share": str(edge_ps),
             "reward_per_share": str(rew[s]), "fee_per_share": str(fee_ps),
             "ev": ev, "worst_after": w1,
             "worst_if_filled": w_filled,
             # This is a conditional opportunity, not locked-in profit yet.
             "lock_growing": bool(w_filled > w0 and w_filled >= ZERO),
             "floor_preserved_if_no_fill_or_fill": bool(w1 >= w0),
             "value": {
                 "ev_trading": str(ev_trade), "ev_reward": str(ev_rew),
                 "completed_qty": str(completed_qty),
                 "new_excess_qty": str(excess_qty),
                 "completion_qty_min_pending": str(completion_min),
                 "completion_qty_max_pending": str(completion_max),
                 "completion_edge_per_share": str(completion_edge_ps),
                 "opening_edge_per_share": str(opening_edge_ps),
                 "ev_rebate": str(ev_reb), "ev_continuation": str(ev_cont),
                 "ev_total": str(ev), "ev_naive_at_placement_mid":
                     str(ev_naive),
                 "continuation": ({"excess_added": str(add_x),
                                   "p_complete": str(p_c),
                                   "edge": str(e_c), "cell":
                                   "%d:%s" % (minute, cls)}
                                  if cc else None)},
             "risk_if_filled": {
                 "d_guaranteed": str(g1 - g0),
                 "guaranteed_after": str(g1),
                 "d_expected_shortfall": str(r1[0] - r0[0]),
                 "d_variance": str(r1[1] - r0[1]),
                 "capital": str(q * (px + fee_ps)),
                 "d_unmatched_qty": str(abs(inv[s][0] + q - inv[o][0])
                                        - abs(inv[s][0] - inv[o][0]))},
             "_dg": g1 - g0, "_edg": pf * (g1 - g0)}
        #: expected over the fill: a deeper rung guarantees more IF it fills
        #: but fills less often (and, measured, with worse selection)
        c["risk_if_filled"]["expected_d_guaranteed"] = str(c["_edg"])
        hard = []
        if side_cap > 0 and committed(s) + (px + fee_ps) * q > side_cap:
            hard.append("SIDE_CAP")
        # Pending buys can consume the same deficit before this candidate
        # fills. Never credit a pending opposite order as guaranteed cover.
        unmatched_after = worst_unmatched_by_side(inv, wk + ex)
        c["worst_unmatched_after"] = {x: str(v) for x, v in unmatched_after.items()}
        if (unm_cap > ZERO and unmatched_after[s] > unm_cap
                and unmatched_after[s] > unmatched_before[s]):
            hard.append("UNMATCHED_CAP")
        if wl_cap > 0 and -w1 > wl_cap and w1 < w0:
            hard.append("WINDOW_LOSS_CAP")
        c["hard_blocks"] = hard
        soft = []
        pc = _d(static.get("pair_cap"))
        o = _other(s)
        if pc is not None and inv[o][0] > 0 and inv[s][0] < inv[o][0]:
            if inv[o][1] / inv[o][0] + px + fee_ps > pc:
                soft.append("PAIR_CAP")
        fl = _d(static.get("floor"))
        if fl is not None and w1 < fl:
            soft.append("TRAJECTORY_FLOOR")
        a = (static.get("anchors") or {}).get(s)
        if a is not None and px < _d(a) and inv[s][0] >= inv[o][0]:
            soft.append("LAST_FILL_GUARD")
        cut = static.get("cutoff_s")
        if cut is not None and t >= float(cut) and inv[s][0] + q > inv[o][0]:
            soft.append("EXTEND_CUTOFF")
        clip = _d(static.get("clip"))
        if clip is not None and q > clip:
            soft.append("FIXED_CLIP")
        c["static_blocks"] = soft
        cands.append(c)

    grid = [_d(x) for x in m["qty_grid"]]
    for s in SIDES:
        bid, ask, bsh, ash = sb[s]
        # MAKER: one tick inside a spread of >= 2 ticks, the touch, deeper
        prices = []
        if ask - bid >= 2 * TICK:
            prices.append((bid + TICK, -1))
        for k in m["maker_depths"]:
            px = bid - k * TICK
            if px >= TICK:
                prices.append((px, int(k)))
        for px, k in prices:
            pf = _table(m["fill_prob"], max(k, 0))
            if m.get("maker_edge") is not None:
                edge = _table(m["maker_edge"], max(k, 0))
            elif m.get("adverse_selection") is None:
                edge = ZERO                     # no measured maker edge
            else:
                edge = fair[s] - px - _table(m["adverse_selection"], max(k, 0))
            for q in grid:
                judge("MAKER", s, px, q, pf, edge, ZERO)
        # TAKER at the ask plus slippage, within the depth haircut
        px = ask + int(m["taker_slippage_ticks"]) * TICK
        if px < ONE:
            fee = fee_k * px * (ONE - px)
            dep = (ash or ZERO) * (_d(m["depth_haircut"]) or ZERO)
            for q in grid:
                if q <= dep:
                    judge("TAKER", s, px, q, ONE, fair[s] - px, fee)
        # REDUCE: sell the excess at the bid (reported; chosen only if allowed)
        ex_q = inv[s][0] - inv[_other(s)][0]
        if ex_q > 0 and bid > 0:
            q = ex_q
            fee = fee_k * bid * (ONE - bid)
            w1 = min(payoffs(inv, [(s, bid - fee, -q)]))
            cands.append({"kind": "REDUCE", "side": s, "price": str(bid),
                          "qty": str(q), "fill_prob": "1",
                          "edge_per_share": str(bid - fee - fair[s]),
                          "ev": q * (bid - fee - fair[s]), "worst_after": w1,
                          "lock_growing": bool(w1 > w0 and w1 >= ZERO),
                          "hard_blocks": [] if m.get("allow_sell")
                          else ["SELL_NOT_SUPPORTED"],
                          "static_blocks": []})
    out["n_candidates"] = len(cands)
    feas = [c for c in cands if not c["hard_blocks"]]
    pos = [c for c in feas if c["ev"] > 0]
    out["n_positive"] = len(pos)
    for c in pos:
        for b in c["static_blocks"] or ["NONE"]:
            out["blocked_positive"][b] = out["blocked_positive"].get(b, 0) + 1
    ranked = sorted(feas, key=lambda c: (c["ev"], c["worst_after"]),
                    reverse=True)

    def show(c):
        d = {k: v for k, v in c.items() if not k.startswith("_")}
        if "worst_if_filled" in d:
            d["worst_if_filled"] = str(d["worst_if_filled"])
        return dict(d, ev=str(c["ev"]), worst_after=str(c["worst_after"]))
    best = ranked[0] if ranked and ranked[0]["ev"] > ev_hold else None
    out["best"] = show(best) if best else {"kind": "HOLD", "ev": "0"}
    #: THE BEST GUARANTEE: the feasible buy that most raises the guaranteed
    #: (worst-outcome) payoff if it fills, at EV >= -tolerance. Its EV is
    #: reported beside it, so buying certainty is never booked as profit.
    tol = _d(m.get("guarantee_ev_tolerance")) or ZERO
    gc = [c for c in feas if c["kind"] != "REDUCE"
          and c.get("_dg", ZERO) > 0 and c["ev"] >= -tol]
    bg = (max(gc, key=lambda c: (c["_edg"], c["ev"], -_d(c["qty"])))
          if gc else None)
    out["best_guarantee"] = show(bg) if bg else None
    hb = [c for c in cands if c["hard_blocks"] and c.get("_dg", ZERO) > 0]
    out["hard_blocked_guarantee"] = {}
    for c in hb:
        for b in c["hard_blocks"]:
            out["hard_blocked_guarantee"][b] = (
                out["hard_blocked_guarantee"].get(b, 0) + 1)
    if best is None and bg is not None and m.get("risk_tiebreak") is True:
        out["best"] = dict(show(bg), chosen_for="RISK_AT_NON_NEGATIVE_EV"
                           if bg["ev"] >= 0 else "RISK_WITHIN_EV_TOLERANCE")
    out["top"] = [show(c) for c in ranked[:top]]
    # Conditional growth is not an EV recommendation; a negative EV
    # candidate can still appear here. Never rank unsupported reductions.
    lg = [c for c in feas if c["kind"] != "REDUCE" and c["lock_growing"]]
    out["lock_growing"] = (show(max(lg, key=lambda c: (c["worst_if_filled"],
                                                        c["ev"])))
                           if lg else None)
    return out
