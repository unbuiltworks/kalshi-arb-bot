"""Inventory-first policy. One maker order, no pair/lot identity.

Confirmed settlement payoffs and the existing all-in reservation limits are
authoritative. An opportunity is not a fill or a profit prediction.

Selected only by L5_BTC5M_INVENTORY_FIRST exactly "ON". Pure: this module
reads no environment, no clock and no ledger; the executor hands it the
confirmed state, the step's fresh book and the EXISTING configured bounds
(`ceiling`, `limits`, fees). It introduces no parameter of its own.
"""
from decimal import Decimal as D

from src import l5_btc5m_winwin_seed as WW

ENV = "L5_BTC5M_INVENTORY_FIRST"
ZERO, ONE, Q = D("0"), D("1"), D(".01")

START, ACCUMULATE, IMPROVE = "START", "ACCUMULATE", "IMPROVE_FLOOR"


def complement_ceiling(cfg, lot_ceiling=None):
    """The all-in pair-cost ceiling a complement is held to: the smallest
    of the bounds the package ALREADY carries for maker completion --

      * `seed_max_pair` of L5_BTC5M_WINWIN_SEED_PARAMS (the seed's maker
        pair ceiling; module default 0.98),
      * L5_BTC5M_WW_LOT_COMPLEMENT_CEILING when set (`lot_ceiling`),
      * WW.COMPLETION_CAP_MAX (0.98: near-$1 completion stays locked).

    None (no complement at all) when a configured value is unreadable."""
    vals = [WW.COMPLETION_CAP_MAX, cfg.get("seed_max_pair")]
    if lot_ceiling is not None:
        vals.append(lot_ceiling)
    if any(not isinstance(v, D) or not v.is_finite() or v <= ZERO
           for v in vals):
        return None
    return min(vals)


def complement_verdict(*, late, unit, other_unit, worst_after, ceiling):
    """THE ONE PLACE a complement (a buy of the light side) is admitted.

    `unit` is the complement's all-in price a share (bid + fee),
    `other_unit` the all-in average cost a share of the heavy side it sets
    against, `worst_after` the worst settlement if it fills whole.

      EARLY (before late_from_s): only when the worst settlement after the
            fill is NON-NEGATIVE, fee-inclusive -- and inside the ceiling.
      LATE  (from late_from_s): risk reduction; a negative worst settlement
            is accepted, but the all-in pair cost unit + other_unit must be
            at or under the EXISTING ceiling (`complement_ceiling`).

    Returns None (admitted) or the reason."""
    if ceiling is None:
        return "NO_CEILING"
    if unit + other_unit > ceiling:
        return "ABOVE_CEILING"
    if not late and worst_after < ZERO:
        return "EARLY_NEGATIVE"
    return None


def order_fee(q, fee_per_share, fee_per_order, fee_rate):
    """The conservative commission reserved for one order of `q` shares:
    the larger of the configured per-share fee, the largest commission the
    venue has stated for one of our maker orders, and the largest stated
    commission a share."""
    return max(q * fee_per_share, fee_per_order, q * fee_rate)


def least_fill_payoff(s, q, px, fee, qty, cost):
    """The settlement on the BOUGHT side when the order (s, q, px) fills only
    its smallest quantity and the venue charges the whole reserved commission
    on that one fill. A whole fill pays that side q*(1-px) - fee, which the
    whole-fill checks reserve as 0 when positive; the smallest fill pays
    only Q*(1-px) against the same fee, so it is the worst point of that
    outcome over every partial fill. The other outcome, and the exposure,
    per-side and unmatched measures, are worst at the whole fill."""
    return (WW.payoffs(qty, cost)[s]
            + min(ZERO, min(q, Q) * (ONE - px) - fee))


def _state(qty, cost, fills, cfg, limits, observed_peak):
    p = WW.payoffs(qty, cost)
    floor = min(p.values())
    peak = max(ZERO, floor, WW.high_water(fills) or ZERO, observed_peak)
    lim = WW.bound_limits(limits)
    threshold = (peak * cfg["retain_frac"] if peak > ZERO else
                 -min(cfg["seed_downside_usd"], lim["window_loss_usd"],
                      lim["unmatched_usd"]))
    return p, floor, peak, lim, threshold


def _admit(kind, s, q, px, *, qty, cost, floor, threshold, lim, cap,
           limits, late, ceiling, swing, fees):
    """None, or why (side, q, px) is not an order this policy may have
    resting now. Used for a new proposal and for an order already resting."""
    opposite = WW.DOWN if s == WW.UP else WW.UP
    if q <= ZERO or px < Q:
        return "PRICE"
    fee = order_fee(q, *fees)
    unit = px + fee / q
    if unit >= ONE:
        return "PRICE"
    order = (s, q, px, fee)
    total = sum(cost.values())
    if total + q * px + fee > cap or cost[s] + q * px + fee > lim["side_usd"]:
        return "CAP"
    if not WW.subset_risk(qty, cost, [order], limits)["ok"]:
        return "SUBSET_RISK"
    if min(WW.reserved(qty, cost, [order]).values()) < threshold:
        return "RESERVED_FLOOR"
    if least_fill_payoff(s, q, px, fee, qty, cost) < threshold:
        # the threshold is never looser than the window-loss and unmatched
        # limits (`_state`), so this one comparison covers them as well
        return "PARTIAL_FILL_FLOOR"
    after = WW.all_fill(qty, cost, [order])
    if kind == IMPROVE:
        if q > qty[opposite] - qty[s] or min(after.values()) <= floor:
            return "NO_IMPROVEMENT"
        return complement_verdict(
            late=late, unit=unit, other_unit=cost[opposite] / qty[opposite],
            worst_after=min(after.values()), ceiling=ceiling)
    if late:
        return "LATE"
    if kind == ACCUMULATE and not (
            qty[s] > ZERO and unit <= cost[s] / qty[s] - swing):
        return "NOT_DISCOUNTED"
    return None


def propose(*, qty, cost, pending, fills, book, t_in_window_s, cfg,
            cap_usd, limits, observed_peak=ZERO, fee_per_share=ZERO,
            fee_per_order=ZERO, fee_rate=ZERO, lot_ceiling=None,
            strict_open=False, resting=None):
    """Return at most one post-only BUY; wait while another order is pending.

    Once positive, retain half (or the configured stricter fraction) of the
    greatest confirmed floor. Before that, use the bounded seed loss budget.
    Never enlarge inventory late unless the worst settlement improves, and
    never complement above the existing ceiling (`complement_verdict`).

    The complement's ceiling is `complement_ceiling(cfg, lot_ceiling)`:
    existing bounds only; `lot_ceiling` is the package's
    L5_BTC5M_WW_LOT_COMPLEMENT_CEILING when set.

    `book` must be the step's FRESH book: the caller passes None for a
    stale or unknown one and nothing is proposed.

    `resting` (side, remaining, price) is this policy's own order already at
    the venue. The trace then says under "resting" whether that exact order
    is still one the policy admits now (None) or why not; the proposal
    itself is made as if it were not there.
    """
    t = WW._d(t_in_window_s)
    if (not isinstance(cfg, dict) or cfg["mode"] != "PCT"
            or cfg["retain_frac"] < D(".5") or WW.two_sided(cfg)):
        return None, {"why": "CONFIG_CONFLICT"}
    if t is None or t < ZERO or t >= cfg["complete_until_s"]:
        return None, {"why": "TIME"}
    if WW.bid_of(WW.UP, book) is None:
        return None, {"why": "BOOK_UNREADABLE"}
    for s_ in WW.SIDES:
        # A quote off the cent grid, or one that floors below a cent, is not
        # a book this policy prices from: no order at all, rather than an
        # order on the other side alone.
        b_ = WW.bid_of(s_, book)
        if b_ is None or WW._cent(b_) != b_ or b_ < Q:
            return None, {"why": "BOOK_OFF_GRID"}
    if pending:
        return None, {"why": "OTHER_PENDING"}
    if any(not isinstance(v, D) or not v.is_finite() or v < ZERO
           for v in [*qty.values(), *cost.values(), observed_peak,
                     fee_per_share, fee_per_order, fee_rate]):
        return None, {"why": "INVALID_STATE"}
    p, floor, peak, lim, threshold = _state(qty, cost, fills, cfg, limits,
                                            observed_peak)
    fees = (max(cfg["maker_fee_per_share"], fee_per_share), fee_per_order,
            fee_rate)
    cap = min(lim["exposure_usd"], cap_usd) if cap_usd is not None else lim["exposure_usd"]
    late = t >= cfg["late_from_s"]
    ceiling = complement_ceiling(cfg, lot_ceiling)
    tr = {"policy": "INVENTORY_FIRST", "payoffs": {s: str(p[s]) for s in WW.SIDES},
          "floor": str(floor), "high_water": str(peak), "threshold": str(threshold),
          "ceiling": None if ceiling is None else str(ceiling),
          "phase": "LATE" if late else "EARLY",
          "fee_basis": {"per_share": str(fees[0]), "per_order": str(fees[1]),
                        "rate": str(fees[2])}}
    if floor < threshold:
        # Do not hide an already-breached reservation by assuming a fill.
        return None, dict(tr, why="FLOOR_ALREADY_BREACHED")
    if cfg.get("independent_v1"):
        return independent(qty=qty, cost=cost, fills=fills, book=book, t=t, cfg=cfg,
                           cap=cap, fees=fees, ceiling=ceiling, limits=limits, lim=lim,
                           floor=floor, threshold=threshold, resting=resting, tr=tr, strict=strict_open)
    common = dict(qty=qty, cost=cost, floor=floor, threshold=threshold,
                  lim=lim, cap=cap, limits=limits, late=late, ceiling=ceiling,
                  swing=cfg["swing"], fees=fees)

    def kind_of(s):
        opposite = WW.DOWN if s == WW.UP else WW.UP
        if qty[opposite] - qty[s] > ZERO:
            return IMPROVE
        if not any(qty.values()):
            return START if t < cfg["seed_until_s"] else None
        return ACCUMULATE if qty[s] > ZERO else None

    if resting is not None:
        r_side, r_q, r_px = resting
        r_kind = kind_of(r_side)
        tr["resting"] = ("KIND" if r_kind is None else _admit(
            r_kind, r_side, r_q, r_px, **common))
    candidates, skipped = [], {}
    total = sum(cost.values())
    for s in WW.SIDES:
        opposite = WW.DOWN if s == WW.UP else WW.UP
        px = WW._cent(WW.bid_of(s, book))
        kind = kind_of(s)
        if kind is None or px < Q:
            continue
        gap = qty[opposite] - qty[s]
        if kind == IMPROVE:
            want = min(gap, cfg["add_qty"])
        elif kind == START:
            want = min(cfg["seed_qty"], cfg["add_qty"])
        else:
            want = cfg["add_qty"]
        unit0 = px + fees[0]
        if unit0 >= ONE:
            continue
        size = WW._q(min(want, max(ZERO, cap - total) / unit0,
                         WW.max_qty(s, px, fees[0], p, threshold),
                         max(ZERO, lim["side_usd"] - cost[s]) / unit0))
        # Risk is monotonic in the set of possible partial fills. Search the
        # cent grid for the largest clip every existing hard limit admits,
        # with the conservative commission of the whole order reserved.
        lo, hi = 0, int(size / Q)
        while lo < hi:
            m = (lo + hi + 1) // 2
            q = D(m) * Q
            o_ = (s, q, px, order_fee(q, *fees))
            if (WW.subset_risk(qty, cost, [o_], limits)["ok"]
                    and min(WW.reserved(qty, cost, [o_]).values()) >= threshold
                    and least_fill_payoff(*o_, qty, cost) >= threshold):
                lo = m
            else:
                hi = m - 1
        q = D(lo) * Q
        if q < WW.venue_min_qty(cfg, book) or q <= ZERO:
            skipped[s] = "SIZE"
            continue
        if kind == START and strict_open and q < want:
            skipped[s] = "OPEN_QTY_STRICT"
            continue
        why = _admit(kind, s, q, px, **common)
        if why is not None:
            skipped[s] = why
            continue
        order = (s, q, px, order_fee(q, *fees))
        reserved_floor = min(WW.reserved(qty, cost, [order]).values())
        after = WW.all_fill(qty, cost, [order])
        gain = min(after.values()) - floor
        # Prefer a route that would establish nonnegative settlement.
        # Before the late phase a complement is only ever such a route
        # (`complement_verdict`); a discounted add ranks next. Late, only
        # risk reduction inside the ceiling remains. All clips stay bounded.
        priority = 3 if kind == IMPROVE else 2 if kind == ACCUMULATE else 1
        rank = (priority, gain if kind == IMPROVE else -(px + order[3] / q), q)
        candidates.append((rank, {"side": s, "price": px, "qty": q,
                                 "post_only": True, "kind": kind, "state": "INVENTORY_FIRST"},
                           {"if_filled": {o: str(after[o]) for o in WW.SIDES},
                            "reserved_floor": str(reserved_floor),
                            "reserved_fee": str(order[3])}))
    if skipped:
        tr["skipped"] = skipped
    if not candidates:
        return None, dict(tr, why="NO_BOUNDED_OPPORTUNITY")
    _, order, details = max(candidates, key=lambda x: x[0])
    return order, dict(tr, **details, why="OK")


def independent(*, qty, cost, fills, book, t, cfg, cap, fees, ceiling,
                limits, lim, floor, threshold, resting, tr, strict):
    """One outstanding maker bid. Re-evaluate both directions after every fill.
    No pair identity. Prices and sizes are Decimal. Never credit future fills.
    """
    tr.update(policy="INDEPENDENT_V1")
    if t >= D(270) or ceiling is None:
        return None, dict(tr, why="CUTOFF_OR_CEILING")
    if (any(s not in WW.SIDES or q <= 0 or c < 0 for s, q, c in fills)
            or any(sum(q for s, q, c in fills if s == side) != qty[side]
                   or sum(c for s, q, c in fills if s == side) != cost[side]
                   for side in WW.SIDES)):
        return None, dict(tr, why="LEDGER_MISMATCH")
    threshold = max(threshold, -D(".10"))
    late = t >= min(cfg["last_add_s"], cfg["late_from_s"], D(260))
    tr.update(threshold=str(threshold), phase="LATE" if late else "EARLY")
    if floor < threshold:
        return None, dict(tr, why="FLOOR_ALREADY_BREACHED")
    minimum = WW.venue_min_qty(cfg, book)
    quotes = {s: WW.bid_of(s, book) - Q for s in WW.SIDES}
    candidates, skipped = [], {}
    if resting is not None:
        tr["resting"] = "REASSESS"
    for side in WW.SIDES:
        other = WW.DOWN if side == WW.UP else WW.UP
        gap = qty[other] - qty[side]
        px = quotes[side]
        improving = gap > ZERO
        kind = IMPROVE if improving else (START if not any(qty.values()) else ACCUMULATE)
        if px < Q or (not improving and (late or (kind == START and t >= cfg["seed_until_s"]))):
            skipped[side] = "TIME_OR_PRICE"
            continue
        # A reduction can use the entire gap within the configured clip.
        # Fresh risk halves in the final minute. At most two full clips
        # of imbalance, including all partial fills from prior steps.
        if improving:
            size = min(gap, cfg["add_qty"], D(".20"))
        else:
            size = min(cfg["add_qty"], D(".05") if t >= 240 else D(".10"),
                       min(cfg["max_imbalance_shares"], D(".20")) + gap)
            if kind == START:
                size = min(size, cfg["seed_qty"])
            if gap < 0:
                last = next(c/q for s, q, c in reversed(fills) if s == side)
                if px > last - max(cfg["swing"], D(".05")):
                    skipped[side] = "LADDER_STEP"
                    continue
        for ticks in range(int(size / Q), 0, -1):
            q = Q * ticks
            if q < minimum:
                break
            if strict and kind == START and q != D(".10"):
                skipped[side] = "OPEN_QTY_STRICT"
                break
            fee = order_fee(q, *fees)
            # The ceiling still applies to reductions. Allow a partial
            # reduction before a complete return to nonnegative settlement.
            why = _admit(kind, side, q, px, qty=qty, cost=cost, floor=floor,
                         threshold=threshold, lim=lim, cap=cap, limits=limits,
                         late=improving or late, ceiling=ceiling,
                         swing=max(cfg["swing"], D(".05")), fees=fees)
            if why:
                skipped[side] = why
                continue
            if improving and least_fill_payoff(side, q, px, fee, qty, cost) < floor:
                skipped[side] = "PARTIAL_FEE"
                continue
            if not improving:
                # Leave cash for the incremental complement even if the
                # posted maker never gets filled on the opposite side.
                need = q - gap
                room = cap - sum(cost.values()) - q * px - fee
                if room < need + order_fee(need, *fees):
                    skipped[side] = "COVER_ROOM"
                    continue
            leg = (side, q, px, fee)
            after = WW.all_fill(qty, cost, [leg])
            reserved = min(min(WW.reserved(qty, cost, [leg]).values()),
                           least_fill_payoff(*leg, qty, cost))
            rank = (improving, min(after.values()) if improving else -px, q)
            candidates.append((rank, dict(side=side, price=px, qty=q, kind=kind,
                                           state="INVENTORY_FIRST", post_only=True),
                               dict(reserved_floor=str(reserved), reserved_fee=str(fee),
                                    if_filled={s: str(v) for s, v in after.items()})))
            skipped.pop(side, None)
            if resting == (side, q, px):
                tr["resting"] = None
            break
    tr["skipped"] = skipped
    if not candidates:
        return None, dict(tr, why="NO_BOUNDED_OPPORTUNITY")
    _, order, evidence = max(candidates, key=lambda x: x[0])
    return order, dict(tr, why="OK", **evidence)
