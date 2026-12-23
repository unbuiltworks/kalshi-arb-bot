"""BTC5m TAKER OPENING PAIR (maker/taker hybrid Win-Win). DEFAULT OFF; pure, no I/O.

`L5_BTC5M_TAKER_OPEN` (exact "YES" enables; anything else, or unset, is OFF and nothing here is read by the
executor) + `L5_BTC5M_TAKER_OPEN_PARAMS` JSON:

    pair_cap          Decimal, REQUIRED, 0.90..1.06 (code ceiling 1.06): the most the two LIMIT prices may sum to,
                      before fees. The opening never sweeps beyond it.
    max_open_loss_usd Decimal, REQUIRED, > 0 and <= 0.10 (code ceiling): the opening may never be PRICED to lose
                      more than this, fees included (qty * all-in per pair - qty). It is also bounded by the
                      window's remaining loss room.
    fee_coef_floor    Decimal, default 0.11, 0.0695..0.11: the cost check's coefficient floor (the venue's own
                      feeCoefficient still raises it). Lower only with the owner's approval.
    deadline_s        int, default 20, 0..60: seconds after the window opens during which an opening (or a
                      light-side re-attempt) may be sent.
    retries           int, default 2, 0..3: re-attempts after the first send (a light-side top-up after an
                      asymmetric fill, or a fresh pair after an opening that filled nothing).
    max_qty           Decimal, default 0.50, 0.01..2.00: shares per leg the planner starts from; it reduces the
                      quantity until every check passes, or skips.
    h2_completion     bool, default false: H2 only. After the opening, an imbalance may be completed by the
                      EXISTING taker completion (reason STRADDLE_COMPLETION, `completion_taker_fault`), under its
                      own three owner switches; nothing else changes.

Anything malformed or out of range is INVALID: the executor then sends no taker opening and the lane runs its
maker path, logged REFUSED:PARAMS_INVALID.

The economics here never assume a rebate or reward. Every leg is charged coef * q * p * (1 - p) rounded UP to the
cent, coef = max(fee_coef_floor (default 0.11), L5_BTC5M_TAKER_FEE_COEF_FLOOR when set, the market object's own
feeCoefficient when the step book carries it). Which coefficient the venue actually charges is NOT assumed: the
TAKER_OPEN line logs the market coefficient, the formula fee at it and at the check coefficient, the venue's
gross fee and every fee/rebate field the venue returns, separately.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal as D, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

ENV = "L5_BTC5M_TAKER_OPEN"
PARAMS_ENV = "L5_BTC5M_TAKER_OPEN_PARAMS"
REASON = "TAKER_OPEN_PAIR"
INVALID = "INVALID"
UP, DOWN, SIDES = "UP", "DOWN", ("UP", "DOWN")
ZERO, ONE, CENT = D("0"), D("1"), D("0.01")

PAIR_CAP_MIN, PAIR_CAP_MAX = D("0.90"), D("1.06")
MAX_OPEN_LOSS_CEILING = D("0.10")
DEADLINE_DEFAULT, DEADLINE_MAX = 20, 60
RETRIES_DEFAULT, RETRIES_MAX = 2, 3
MAX_QTY_DEFAULT, MAX_QTY_MIN, MAX_QTY_MAX = D("0.50"), D("0.01"), D("2.00")
KEYS = ("pair_cap", "max_open_loss_usd", "deadline_s", "retries", "max_qty", "h2_completion", "fee_coef_floor")
#: the cost check's fee coefficient floor: default 0.11 (conservative); an owner-approved value may lower it to
#: no less than 0.0695 without a code change. The venue's own feeCoefficient still raises it when higher.
FEE_COEF_FLOOR_MIN, FEE_COEF_FLOOR_MAX = D("0.0695"), D("0.11")

#: outcomes of one attempt (the TAKER_OPEN line)
BOTH, ASYM, NONE = "BOTH", "ASYM", "NONE"


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENV) or "") == "YES"


def _dec(x: Any) -> Optional[D]:
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def config(env: Optional[Mapping[str, str]] = None) -> Any:
    """None when the flag is not exactly YES; INVALID; or the params dict."""
    env = os.environ if env is None else env
    if not on(env):
        return None
    raw = (env.get(PARAMS_ENV) or "").strip()
    if not raw:
        return INVALID
    try:
        doc = json.loads(raw)
    except ValueError:
        return INVALID
    if not isinstance(doc, dict) or set(doc) - set(KEYS):
        return INVALID
    if "pair_cap" not in doc or "max_open_loss_usd" not in doc:
        return INVALID
    cap, loss = _dec(doc["pair_cap"]), _dec(doc["max_open_loss_usd"])
    if cap is None or not PAIR_CAP_MIN <= cap <= PAIR_CAP_MAX or cap % CENT != 0:
        return INVALID
    if loss is None or not ZERO < loss <= MAX_OPEN_LOSS_CEILING:
        return INVALID
    out: Dict[str, Any] = {"pair_cap": cap, "max_open_loss_usd": loss}
    for k, dflt, hi in (("deadline_s", DEADLINE_DEFAULT, DEADLINE_MAX), ("retries", RETRIES_DEFAULT, RETRIES_MAX)):
        v = doc.get(k, dflt)
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= hi:
            return INVALID
        out[k] = v
    mq = _dec(doc.get("max_qty", MAX_QTY_DEFAULT))
    if mq is None or not MAX_QTY_MIN <= mq <= MAX_QTY_MAX or mq % CENT != 0:
        return INVALID
    out["max_qty"] = mq
    h2 = doc.get("h2_completion", False)
    if not isinstance(h2, bool):
        return INVALID
    out["h2_completion"] = h2
    fc = _dec(doc.get("fee_coef_floor", "0.11"))
    if fc is None or not FEE_COEF_FLOOR_MIN <= fc <= FEE_COEF_FLOOR_MAX:
        return INVALID
    out["fee_coef_floor"] = fc
    return out


def mode_label(cfg: Any) -> str:
    if cfg is None:
        return "OFF"
    if cfg == INVALID:
        return INVALID
    return "H2" if cfg.get("h2_completion") else "H1"


# ---------------------------------------------------------------- pricing

def offers(side: str, book: Any) -> Optional[List[Tuple[D, D]]]:
    """The offers a BUY of `side` would take, cheapest first, as (price, shares) in that side's own terms.
    UP takes the UP ask; DOWN takes 1 - UP bid (the single instrument's other side). Optional deeper levels:
    book["ask_rungs"] = {"UP": [[px, size], ...], "DOWN": [...]} in own terms. None when unreadable."""
    if not isinstance(book, Mapping):
        return None
    rungs = book.get("ask_rungs")
    if isinstance(rungs, Mapping) and rungs.get(side):
        out = []
        for r in rungs.get(side) or ():
            try:
                px, sz = _dec(r[0]), _dec(r[1])
            except (TypeError, IndexError, KeyError):
                return None
            if px is None or sz is None or not ZERO < px < ONE or sz < 0:
                return None
            out.append((px, sz))
        return sorted(out) or None
    if side == UP:
        px, sz = _dec(book.get("ask")), _dec(book.get("ask_shares"))
    elif side == DOWN:
        b = _dec(book.get("bid"))
        px, sz = (None if b is None else ONE - b), _dec(book.get("bid_shares"))
    else:
        return None
    if px is None or sz is None or not ZERO < px < ONE or sz < 0:
        return None
    return [(px, sz)]


def walk(levels: List[Tuple[D, D]], qty: D, haircut: D) -> Optional[Dict[str, D]]:
    """Walk haircut depth for `qty`: {vwap, top (the dearest level used)} or None when it cannot clear."""
    got, spend, top = ZERO, ZERO, None
    for px, sz in sorted(levels):
        if got >= qty:
            break
        use = sz * haircut
        if use <= 0:
            continue
        take = min(use, qty - got)
        got += take
        spend += take * px
        top = px
    if got < qty or got <= 0 or top is None:
        return None
    return {"vwap": spend / got, "top": top}


def leg_fee(px: D, qty: D, coef: D, venue_rounding: bool = False) -> D:
    """Charged taker fee for `qty` at `px` at the cost check's coefficient `coef`, rounded UP to the cent. At the
    default coefficient (0.11) this is never below the schedule fee of `pmus_q1_executor.taker_fee`; the
    coefficient alone decides, so an owner-approved `fee_coef_floor` takes effect without a code change.
    `venue_rounding` (default False: unchanged): the venue's own documented rule instead -- nearest cent, half to
    even (docs.polymarket.us/fees: an order's total commission never exceeds the banker's rounding of its
    cumulative exact fee), so it is still an upper bound on what the venue charges at that price."""
    return (coef * qty * px * (ONE - px)).quantize(CENT, rounding=ROUND_HALF_EVEN if venue_rounding
                                                   else ROUND_CEILING)


def worst_fee(lo: D, hi: D, qty: D, coef: D, venue_rounding: bool = False) -> D:
    """The fee at the price in [lo, hi] closest to 0.50 (p(1-p) is largest there): we may fill anywhere between
    the walk's vwap and our limit."""
    p = min(max(D("0.50"), lo), hi)
    return max(leg_fee(p, qty, coef, venue_rounding), leg_fee(lo, qty, coef, venue_rounding),
               leg_fee(hi, qty, coef, venue_rounding))


def floor_cent(x: D) -> D:
    return (x / CENT).to_integral_value(rounding=ROUND_FLOOR) * CENT


def plan_pair(*, book: Any, cfg: Mapping[str, Any], room_usd: D, coef: D, slip_ticks: int, haircut: D,
              min_qty: D, risk_ok: Callable[[List[Tuple[str, D, D, D]]], Tuple[bool, Any]]) -> Dict[str, Any]:
    """The largest qty (<= max_qty, 0.01 grid) whose opening pair passes EVERY check, or a refusal.

    For a qty: both sides' asks are walked over haircut depth; the dearest level used is each leg's base price;
    base_up + base_dn must be <= pair_cap; each limit is its base plus up to `slip_ticks` ticks, never letting
    the two limits sum above pair_cap. The all-in cost is charged at the LIMITS (the most we can pay) plus the
    worst fee in [vwap, limit] per leg; projected loss = all-in - qty must be <= max_open_loss_usd and <=
    room_usd; and `risk_ok(legs)` (the executor's any-subset window-loss / unmatched / per-side / exposure check
    over every partial fill of every outstanding order plus both legs) must pass. Every check is monotone in
    qty, so the grid is binary-searched."""
    cap, maxloss = cfg["pair_cap"], cfg["max_open_loss_usd"]
    lv = {s: offers(s, book) for s in SIDES}
    if lv[UP] is None or lv[DOWN] is None:
        return {"ok": False, "why": "BOOK_UNREADABLE"}
    last: Dict[str, Any] = {"ok": False, "why": "QTY_BELOW_MIN"}

    def at(q: D) -> Dict[str, Any]:
        w = {s: walk(lv[s], q, haircut) for s in SIDES}
        if w[UP] is None or w[DOWN] is None:
            return {"ok": False, "why": "INSUFFICIENT_HAIRCUT_DEPTH", "qty": str(q)}
        base = {s: w[s]["top"] for s in SIDES}
        if base[UP] + base[DOWN] > cap:
            return {"ok": False, "why": "PAIR_ABOVE_CAP", "qty": str(q),
                    "asks": {s: str(base[s]) for s in SIDES}, "pair_cap": str(cap)}
        head = int(((cap - base[UP] - base[DOWN]) / CENT).to_integral_value(rounding=ROUND_FLOOR))
        s_up = min(slip_ticks, head // 2 + head % 2)
        s_dn = min(slip_ticks, head - s_up)
        lim = {UP: min(base[UP] + CENT * s_up, D("0.99")), DOWN: min(base[DOWN] + CENT * s_dn, D("0.99"))}
        fee = {s: worst_fee(w[s]["vwap"], lim[s], q, coef) for s in SIDES}
        allin = q * (lim[UP] + lim[DOWN]) + fee[UP] + fee[DOWN]
        loss = allin - q
        doc = {"qty": str(q), "asks": {s: str(base[s]) for s in SIDES},
               "vwap": {s: str(w[s]["vwap"]) for s in SIDES},
               "limits": {s: str(lim[s]) for s in SIDES}, "fees": {s: str(fee[s]) for s in SIDES},
               "slip_ticks": {UP: s_up, DOWN: s_dn}, "all_in_usd": str(allin),
               "projected_loss_usd": str(loss), "pair_cap": str(cap),
               "max_open_loss_usd": str(maxloss), "room_usd": str(room_usd)}
        if lim[UP] + lim[DOWN] > cap:
            return dict(doc, ok=False, why="LIMITS_ABOVE_CAP")
        if loss > maxloss:
            return dict(doc, ok=False, why="LOSS_ABOVE_MAX")
        if loss > room_usd:
            return dict(doc, ok=False, why="LOSS_ABOVE_ROOM")
        rk, rdetail = risk_ok([(UP, q, lim[UP], fee[UP]), (DOWN, q, lim[DOWN], fee[DOWN])])
        if not rk:
            return dict(doc, ok=False, why="WINDOW_RISK", risk=rdetail)
        return dict(doc, ok=True, why=None, legs=[(UP, q, lim[UP], fee[UP]), (DOWN, q, lim[DOWN], fee[DOWN])])

    lo, hi = int(min_qty / CENT), int(cfg["max_qty"] / CENT)
    best = None
    while lo <= hi:
        mid = (lo + hi) // 2
        r = at(D(mid) * CENT)
        if r["ok"]:
            best, lo = r, mid + 1
        else:
            last, hi = r, mid - 1
    #: nothing passes: the refusal reported is the one at the smallest quantity tried
    return best if best is not None else last


#: SIZE-AWARE RECOVERY ECONOMICS (default unset: nothing changes). L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT =
#: x, (0, 0.20] on the half-cent grid: the opening priced on actual fills may lose no more than x PER MATCHED
#: CONTRACT (projected loss / matched_after), at any opening size. It is an additional bound and can only
#: refuse: the dollar allowance (max_open_loss_usd), the pair cap / all-in ceiling, the window room, the
#: any-subset risk check and the one-order limit are untouched and still bind. It never raises anything; a
#: larger opening does not get a larger dollar allowance from it. Unreadable = INVALID = ignored (dollar
#: allowance alone, i.e. unchanged).
PER_CONTRACT_LOSS_ENV = "L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT"
PER_CONTRACT_LOSS_MAX = D("0.20")


def per_contract_loss(env: Optional[Mapping[str, str]] = None) -> Any:
    env = os.environ if env is None else env
    raw = (env.get(PER_CONTRACT_LOSS_ENV) or "").strip()
    if not raw:
        #: STAGE LIMITS (l5_btc5m_stage_limits; default unset: None, unchanged): the per-contract allowance
        #: the configured stage states in the campaign document is the per-contract bound. Explicit in the
        #: approval package, never derived from a quantity.
        from src import l5_btc5m_stage_limits as _STAGE
        return _STAGE.ceiling("taker_allowance_per_contract_usd", None, env=env)
    v = _dec(raw)
    if v is None or v % D("0.005") or not ZERO < v <= PER_CONTRACT_LOSS_MAX:
        return INVALID
    return v


def allowance_for(cfg: Mapping[str, Any], matched_after: D, per_contract: Any = None) -> Dict[str, Any]:
    """SIZE-AWARE RECOVERY ALLOWANCE (pure): the effective loss allowance for an opening that will hold
    `matched_after` matched contracts: the DOLLAR cap `max_open_loss_usd` (always binding), lowered to
    per_contract x matched_after when a per-contract allowance is set. Reports which bound binds. Never
    raises the dollar cap: a larger opening gets no larger dollar allowance from here."""
    maxloss = D(str(cfg["max_open_loss_usd"]))
    pcl = per_contract_loss() if per_contract is None else per_contract
    out = {"dollar_cap_usd": str(maxloss), "effective_usd": str(maxloss), "binding": "DOLLAR",
           "per_contract_usd": None}
    if pcl in (None, INVALID) or matched_after <= 0:
        return out
    pc_total = pcl * matched_after
    out["per_contract_usd"] = str(pcl)
    if pc_total < maxloss:
        out.update(effective_usd=str(pc_total), binding="PER_CONTRACT")
    return out


def recovery_fee(q: D, px: D, coef: D = D("0.11"), venue_rounding: bool = False) -> D:
    """PER-SIZE FEE ROUNDING: the taker fee of recovering `q` contracts at `px`, rounded ONCE on the whole
    quantity (never per contract and summed, which rounds up q times). Same formula as `leg_fee`."""
    return leg_fee(px, q, coef, venue_rounding)


def allowance_needed(q: D, heavy_px: D, light_px: D, coef: D = D("0.11")) -> D:
    """The allowance a WHOLE-leg recovery of `q` at `light_px` needs when the heavy leg filled at
    `heavy_px` (maker, no fee): q x (pair - 1) + fee, floored at 0 (LIMITS_BY_SIZE.md section 5)."""
    loss = q * (heavy_px + light_px - ONE) + recovery_fee(q, light_px, coef)
    return max(ZERO, loss)


def plan_light(*, book: Any, cfg: Mapping[str, Any], light: str, gap: D, heavy_avg: D, held_cost_usd: D,
               matched_after: D, room_usd: D, coef: D, slip_ticks: int, haircut: D,
               risk_ok: Callable[[List[Tuple[str, D, D, D]]], Tuple[bool, Any]],
               venue_rounding: bool = False, per_contract: Any = None) -> Dict[str, Any]:
    """A capped taker top-up of the light side for exactly `gap` shares, or a refusal.

    Its limit may not exceed pair_cap - heavy_avg (the heavy side's ACTUAL average fill price), and the whole
    opening priced on ACTUAL fills -- `held_cost_usd` (both sides' filled cost incl. fees) plus this leg at its
    limit and worst fee, less the `matched_after` pairs it then holds -- must lose no more than
    max_open_loss_usd and the window's room."""
    cap, maxloss = cfg["pair_cap"], cfg["max_open_loss_usd"]
    lv = offers(light, book)
    if lv is None:
        return {"ok": False, "why": "BOOK_UNREADABLE"}
    w = walk(lv, gap, haircut)
    if w is None:
        return {"ok": False, "why": "INSUFFICIENT_HAIRCUT_DEPTH", "qty": str(gap)}
    cap_px = floor_cent(cap - heavy_avg)
    doc = {"side": light, "qty": str(gap), "ask": str(w["top"]), "vwap": str(w["vwap"]),
           "heavy_avg": str(heavy_avg), "cap_px": str(cap_px), "pair_cap": str(cap)}
    if w["top"] > cap_px:
        return dict(doc, ok=False, why="LIGHT_ABOVE_CAP")
    lim = min(w["top"] + CENT * slip_ticks, cap_px, D("0.99"))
    fee = worst_fee(w["vwap"], lim, gap, coef, venue_rounding)
    allin = held_cost_usd + gap * lim + fee
    loss = allin - matched_after
    doc.update(limit=str(lim), fee=str(fee), all_in_usd=str(allin), projected_loss_usd=str(loss),
               max_open_loss_usd=str(maxloss), room_usd=str(room_usd))
    if venue_rounding:
        doc["fee_rounding"] = "VENUE"
    pc = cfg.get("pair_ceiling_all_in")
    if pc is not None:
        #: ALL-IN PAIR CEILING (maker hybrid fallback only; absent for H1): heavy actual avg (incl. its fees)
        #: + this leg's limit + its worst taker fee per share
        pair_all_in = heavy_avg + lim + fee / gap
        doc.update(pair_all_in=str(pair_all_in.quantize(D("0.0001"))), pair_ceiling_all_in=str(pc))
        if pair_all_in > D(str(pc)):
            return dict(doc, ok=False, why="PAIR_ABOVE_CEILING_ALL_IN")
    pcl = per_contract_loss() if per_contract is None else per_contract
    if pcl not in (None, INVALID) and matched_after > 0:
        #: SIZE-AWARE economics (PER_CONTRACT_LOSS_ENV; unset: this block is skipped). An ADDITIONAL bound:
        #: the dollar allowance and the room below still bind exactly as configured.
        per = loss / matched_after
        doc.update(loss_per_contract=str(per.quantize(D("0.0001"))), max_loss_per_contract=str(pcl),
                   dollar_allowance_per_contract=str((maxloss / matched_after).quantize(D("0.0001"))),
                   binding_allowance=("PER_CONTRACT" if pcl * matched_after < maxloss else "DOLLAR"))
        if per > pcl:
            return dict(doc, ok=False, why="LOSS_ABOVE_PER_CONTRACT")
    if loss > maxloss:
        return dict(doc, ok=False, why="LOSS_ABOVE_MAX")
    if loss > room_usd:
        return dict(doc, ok=False, why="LOSS_ABOVE_ROOM")
    rk, rdetail = risk_ok([(light, gap, lim, fee)])
    if not rk:
        return dict(doc, ok=False, why="WINDOW_RISK", risk=rdetail)
    return dict(doc, ok=True, why=None, legs=[(light, gap, lim, fee)])


#: PARTIAL OPENING RECOVERY (size-scaled stage only; owner, issue #251, 2026-12-17 12:50Z). Exact "OFF"
#: disables it inside the scaled stage; outside the scaled stage it is never used (plan_light unchanged).
PARTIAL_RECOVERY_ENV = "L5_BTC5M_PARTIAL_RECOVERY"


def partial_recovery_on(env: Optional[Mapping[str, str]] = None) -> bool:
    """Whether partial recovery may be used by a caller that is ALREADY in the size-scaled stage."""
    env = os.environ if env is None else env
    return (env.get(PARTIAL_RECOVERY_ENV) or "").strip().upper() != "OFF"


def recovery_charge(q: D, heavy_avg: D, lim: D, coef: D, venue_rounding: bool = False) -> D:
    """The recovery allowance `q` light contracts at limit `lim` consume against a heavy leg averaging
    `heavy_avg`: q x (heavy_avg + lim - 1) + fee(q, lim) rounded ONCE on q (never below the exact fee),
    floored at 0 (a cheaper-than-$1 pair never gives allowance back)."""
    fee = max(recovery_fee(q, lim, coef, venue_rounding), coef * q * lim * (ONE - lim))
    return max(ZERO, q * (heavy_avg + lim - ONE) + fee)


def plan_light_partial(*, book: Any, cfg: Mapping[str, Any], light: str, gap: D, heavy_avg: D,
                       room_usd: D, coef: D, slip_ticks: int, haircut: D, min_qty: D,
                       risk_ok: Callable[[List[Tuple[str, D, D, D]]], Tuple[bool, Any]],
                       spent_usd: D = ZERO, working_light_qty: D = ZERO,
                       venue_rounding: bool = False, per_contract: Any = None,
                       clip_booking_slip: bool = False) -> Dict[str, Any]:
    """PARTIAL light-side recovery: the LARGEST q (0.01 grid, min_qty <= q <= gap - working_light_qty) that
    passes every check, or the refusal at the smallest quantity tried.

    Priced on the MARGINAL pair (the held heavy leg is sunk and is not charged again):
      * haircut depth walk for q; the dearest level used must be <= pair_cap - heavy_avg (LIGHT_ABOVE_CAP);
      * limit = top + slip ticks, never above that cap or 0.99; fee = worst fee in [vwap, limit] for q, rounded
        ONCE on q (venue rounding when asked);
      * pair_ceiling_all_in (when set): heavy_avg + limit + fee/q;
      * per contract (when set): heavy_avg + limit - 1 + fee/q <= per-contract allowance;
      * CUMULATIVE allowance: spent_usd (every earlier recovery order of this opening, filled or still
        possibly working, charged at its limit) + this charge <= max_open_loss_usd and <= room_usd;
      * risk_ok(legs) (any-subset window risk, worst-case settlement loss, gross caps).
    `working_light_qty` (light orders that may still fill, UNCERTAIN ones included, counted as filled) comes
    off the gap, so the light side is never over-completed."""
    cap, maxloss = cfg["pair_cap"], D(str(cfg["max_open_loss_usd"]))
    rem = (gap - max(ZERO, working_light_qty)).quantize(CENT, rounding=ROUND_FLOOR)
    base = {"side": light, "gap": str(gap), "working_light_qty": str(working_light_qty),
            "remaining_gap": str(rem), "spent_usd": str(spent_usd), "partial": True}
    if rem < min_qty:
        return dict(base, ok=False, why="NO_REMAINING_GAP")
    lv = offers(light, book)
    if lv is None:
        return dict(base, ok=False, why="BOOK_UNREADABLE")
    pcl = per_contract_loss() if per_contract is None else per_contract
    pc = cfg.get("pair_ceiling_all_in")
    cap_px = floor_cent(cap - heavy_avg)

    def at(q: D, *, slip=slip_ticks, venue=venue_rounding) -> Dict[str, Any]:
        w = walk(lv, q, haircut)
        if w is None:
            return dict(base, qty=str(q), ok=False, why="INSUFFICIENT_HAIRCUT_DEPTH")
        doc = dict(base, qty=str(q), ask=str(w["top"]), vwap=str(w["vwap"]), heavy_avg=str(heavy_avg),
                   cap_px=str(cap_px), pair_cap=str(cap))
        if w["top"] > cap_px:
            return dict(doc, ok=False, why="LIGHT_ABOVE_CAP")
        lim = min(w["top"] + CENT * slip, cap_px, D("0.99"))
        fee = worst_fee(w["vwap"], lim, q, coef, venue)
        #: the gates never charge less than the EXACT (unrounded) worst fee: rounding a small quantity's fee
        #: down to the cent must not turn a size that fails per contract into one that passes
        _pm = min(max(D("0.50"), w["vwap"]), lim)
        exact = max(coef * q * p_ * (ONE - p_) for p_ in (_pm, w["vwap"], lim))
        fee_g = max(fee, exact)
        marg = q * (heavy_avg + lim - ONE) + fee_g
        charge = max(ZERO, marg)
        cum = spent_usd + charge
        doc.update(limit=str(lim), fee=str(fee), fee_exact=str(exact), marginal_loss_usd=str(marg), charge_usd=str(charge),
                   cumulative_usd=str(cum), max_open_loss_usd=str(maxloss), room_usd=str(room_usd))
        if venue:
            doc["fee_rounding"] = "VENUE"
        if pc is not None:
            pair_all_in = heavy_avg + lim + fee_g / q
            doc.update(pair_all_in=str(pair_all_in.quantize(D("0.0001"))), pair_ceiling_all_in=str(pc))
            if pair_all_in > D(str(pc)):
                return dict(doc, ok=False, why="PAIR_ABOVE_CEILING_ALL_IN")
        if pcl not in (None, INVALID):
            per = marg / q
            doc.update(loss_per_contract=str(per.quantize(D("0.0001"))), max_loss_per_contract=str(pcl))
            if per > pcl:
                return dict(doc, ok=False, why="LOSS_ABOVE_PER_CONTRACT")
        if cum > maxloss:
            return dict(doc, ok=False, why="LOSS_ABOVE_MAX")
        if cum > room_usd:
            return dict(doc, ok=False, why="LOSS_ABOVE_ROOM")
        rk, rdetail = risk_ok([(light, q, lim, fee)])
        if not rk:
            return dict(doc, ok=False, why="WINDOW_RISK", risk=rdetail)
        return dict(doc, ok=True, why=None, legs=[(light, q, lim, fee)])

    #: linear descent from the whole remaining gap: the walk's price is a step function of q, so the checks are
    #: not strictly monotone and a bisection could skip a passing quantity
    n, lo = int(rem / CENT), int(min_qty / CENT)
    last = None
    for k in range(n, lo - 1, -1):
        q = D(k) * CENT
        r = at(q)
        # Only when venue rounding passed for the full gap, but applying
        # the booking floor would strand it, try dropping optional slip.
        # Reprice at walked depth with the floor and every risk check.
        if (clip_booking_slip and not venue_rounding and q == rem and slip_ticks > 0
                and r["why"] in ("PAIR_ABOVE_CEILING_ALL_IN", "LOSS_ABOVE_PER_CONTRACT",
                                 "LOSS_ABOVE_MAX", "LOSS_ABOVE_ROOM")
                and D(r["limit"]) > D(r["ask"]) and at(q, venue=True)["ok"]):
            clipped = at(q, slip=0)
            if clipped["ok"]:
                return dict(clipped, booking_floor_clipped_from=r["limit"])
        if r["ok"]:
            if k < n:
                r["partial_of_gap"] = True
            return r
        last = r
    return last if last is not None else dict(base, ok=False, why="QTY_BELOW_MIN")


def plan_light_wholepos(*, book: Any, cfg: Mapping[str, Any], light: str, gap: D, qty: Mapping[str, D],
                        cost: Mapping[str, D], heavy_avg: D, room_usd: D, coef: D, slip_ticks: int,
                        haircut: D, min_qty: D,
                        risk_ok: Callable[[List[Tuple[str, D, D, D]]], Tuple[bool, Any]],
                        spent_usd: D = ZERO, working_light_qty: D = ZERO,
                        venue_rounding: bool = False,
                        pending: Optional[List[Tuple[str, D, D]]] = None) -> Dict[str, Any]:
    """WHOLE-POSITION PARTIAL RECOVERY (L5_BTC5M_INV_RECOVERY=ON only; used when the per-pair plan fails):
    q* = argmax_q min(payoff_UP, payoff_DOWN) of the WHOLE filled inventory `qty`/`cost` (all-in, both
    sides) plus q light contracts at the walked limit and their worst taker fee, over the 0.01 grid
    min_qty..(gap - working_light_qty). A quantity is admissible only if it passes, unchanged, the
    LIGHT_ABOVE_CAP cap, the all-in pair ceiling, the CUMULATIVE opening allowance (spent_usd + charge <=
    max_open_loss_usd and <= room_usd) and risk_ok (window subset risk, reservation); the per-contract loss
    test is replaced by the whole-position test: the worst case must strictly RISE. No admissible q: refusal."""
    cap, maxloss = cfg["pair_cap"], D(str(cfg["max_open_loss_usd"]))
    pc = cfg.get("pair_ceiling_all_in")
    rem = (gap - max(ZERO, working_light_qty)).quantize(CENT, rounding=ROUND_FLOOR)
    base = {"side": light, "gap": str(gap), "remaining_gap": str(rem), "spent_usd": str(spent_usd),
            "partial": True, "whole_position": True}
    if rem < min_qty:
        return dict(base, ok=False, why="NO_REMAINING_GAP")
    lv = offers(light, book)
    if lv is None:
        return dict(base, ok=False, why="BOOK_UNREADABLE")
    other = "DOWN" if light == "UP" else "UP"
    q0 = {s: D(str(qty.get(s) or 0)) for s in (light, other)}
    c0 = sum((D(str(cost.get(s) or 0)) for s in (light, other)), ZERO)
    pend = [(str(sd), D(str(pq)), D(str(pp))) for sd, pq, pp in (pending or [])]

    def wc(ql: D, c: D) -> D:
        #: resting orders count: the worst of none of them / all of them filling (payoff is linear per order,
        #: so with one order per side these two plus each single order bound every subset)
        outs = []
        subsets = [[]] + [[x] for x in pend] + ([pend] if len(pend) > 1 else [])
        for sub in subsets:
            qa = {light: ql, other: q0[other]}
            ca = c
            for sd, pq, pp in sub:
                qa[sd] = qa.get(sd, ZERO) + pq
                ca += pq * pp
            outs.append(min(qa[light] - ca, qa[other] - ca))
        return min(outs)

    w0 = wc(q0[light], c0)
    cap_px = floor_cent(cap - heavy_avg)
    best: Optional[Dict[str, Any]] = None
    last: Dict[str, Any] = dict(base, ok=False, why="NO_WORST_CASE_GAIN", worst_before_usd=str(w0))
    for k in range(int(min_qty / CENT), int(rem / CENT) + 1):
        q = D(k) * CENT
        w = walk(lv, q, haircut)
        if w is None or w["top"] > cap_px:
            break
        lim = min(w["top"] + CENT * slip_ticks, cap_px, D("0.99"))
        fee = worst_fee(w["vwap"], lim, q, coef, venue_rounding)
        exact = coef * q * lim * (ONE - lim)
        fee_g = max(fee, exact)
        if pc is not None and heavy_avg + lim + fee_g / q > D(str(pc)):
            continue
        cum = spent_usd + max(ZERO, q * (heavy_avg + lim - ONE) + fee_g)
        if cum > maxloss or cum > room_usd:
            continue
        c1 = c0 + q * lim + fee
        w1 = wc(q0[light] + q, c1)
        if w1 <= w0 or (best is not None and w1 <= best["_w"]):
            continue
        best = {"_w": w1, "q": q, "lim": lim, "fee": fee, "fee_g": fee_g, "cum": cum, "top": w["top"],
                "vwap": w["vwap"]}
    if best is None:
        return last
    q, lim, fee = best["q"], best["lim"], best["fee"]
    doc = dict(base, qty=str(q), ask=str(best["top"]), vwap=str(best["vwap"]), limit=str(lim), fee=str(fee),
               heavy_avg=str(heavy_avg), cap_px=str(cap_px), cumulative_usd=str(best["cum"]),
               max_open_loss_usd=str(maxloss), room_usd=str(room_usd),
               pair_all_in=str((heavy_avg + lim + best["fee_g"] / q).quantize(D("0.0001"))),
               worst_before_usd=str(w0), worst_after_usd=str(best["_w"]))
    rk, rdetail = risk_ok([(light, q, lim, fee)])
    if not rk:
        return dict(doc, ok=False, why="WINDOW_RISK", risk=rdetail)
    return dict(doc, ok=True, why=None, legs=[(light, q, lim, fee)])


#: the coefficient floor the opening's checks charge (owner study 2026-12-14: the lane's submit evidence logs
#: feeCoefficient 0.11 on every line; the schedule module still says 0.095 for other paths and is not changed)
COEF_FLOOR = D("0.11")


def fee_coef(book: Any, configured_floor: Optional[D] = None, base: Optional[D] = None) -> D:
    """The CONSERVATIVE taker coefficient: max(base -- the params' fee_coef_floor, default 0.11 --,
    L5_BTC5M_TAKER_FEE_COEF_FLOOR when set, the venue-reported market fee coefficient when the step book carries
    one). Fees are then rounded UP to the cent."""
    c = COEF_FLOOR if base is None else D(str(base))
    if configured_floor is not None and configured_floor > c:
        c = configured_floor
    if isinstance(book, Mapping):
        v = _dec(book.get("fee_coefficient"))
        if v is not None and ZERO <= v <= D("0.25") and v > c:
            c = v
    return c


def with_ladder(book: Any, depth: Any) -> Any:
    """The step book plus `ask_rungs` (own terms) from the authenticated snapshot's kept levels, only when that
    snapshot's own touch is the book's touch (the same book); otherwise the book unchanged (top of book only)."""
    if not isinstance(book, Mapping) or not isinstance(depth, Mapping):
        return book
    try:
        bl = [(D(str(p)), D(str(q))) for p, q in depth.get("bid_levels") or ()]
        al = [(D(str(p)), D(str(q))) for p, q in depth.get("ask_levels") or ()]
    except (InvalidOperation, TypeError, ValueError):
        return book
    if not bl or not al:
        return book
    b, a = _dec(book.get("bid")), _dec(book.get("ask"))
    if b is None or a is None or max(p for p, _ in bl) != b or min(p for p, _ in al) != a:
        return book
    out = dict(book)
    out["ask_rungs"] = {UP: [[str(p), str(q)] for p, q in al],
                        DOWN: [[str(ONE - p), str(q)] for p, q in bl]}
    return out
