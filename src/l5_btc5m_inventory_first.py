"""Inventory-first research policy. One maker order, no pair/lot identity.

Confirmed settlement payoffs and the existing all-in reservation limits are
authoritative. An opportunity is not a fill or a profit prediction.
"""
from decimal import Decimal as D

from src import l5_btc5m_winwin_seed as WW

ENV = "L5_BTC5M_INVENTORY_FIRST"
ZERO, ONE, Q = D("0"), D("1"), D(".01")


def propose(*, qty, cost, pending, fills, book, t_in_window_s, cfg,
            cap_usd, limits, observed_peak=ZERO, fee_per_share=ZERO):
    """Return at most one post-only BUY; wait while another order is pending.

    Once positive, retain half (or the configured stricter fraction) of the
    greatest confirmed floor. Before that, use the bounded seed loss budget.
    Never enlarge inventory late unless the worst settlement improves.
    """
    t = WW._d(t_in_window_s)
    if (not isinstance(cfg, dict) or cfg["mode"] != "PCT"
            or cfg["retain_frac"] < D(".5") or WW.two_sided(cfg)):
        return None, {"why": "CONFIG_CONFLICT"}
    if t is None or t < ZERO or t >= cfg["complete_until_s"]:
        return None, {"why": "TIME"}
    if WW.bid_of(WW.UP, book) is None:
        return None, {"why": "BOOK_UNREADABLE"}
    if pending:
        return None, {"why": "OTHER_PENDING"}
    if any(not isinstance(v, D) or not v.is_finite() or v < ZERO
           for v in [*qty.values(), *cost.values(), observed_peak, fee_per_share]):
        return None, {"why": "INVALID_STATE"}
    p = WW.payoffs(qty, cost)
    floor = min(p.values())
    peak = max(ZERO, floor, WW.high_water(fills) or ZERO, observed_peak)
    lim = WW.bound_limits(limits)
    threshold = (peak * cfg["retain_frac"] if peak > ZERO else
                 -min(cfg["seed_downside_usd"], lim["window_loss_usd"], lim["unmatched_usd"]))
    fee = max(cfg["maker_fee_per_share"], fee_per_share)
    total = sum(cost.values())
    cap = min(lim["exposure_usd"], cap_usd) if cap_usd is not None else lim["exposure_usd"]
    tr = {"policy": "INVENTORY_FIRST", "payoffs": {s: str(p[s]) for s in WW.SIDES},
          "floor": str(floor), "high_water": str(peak), "threshold": str(threshold)}
    if floor < threshold:
        # Do not hide an already-breached reservation by assuming a fill.
        return None, dict(tr, why="FLOOR_ALREADY_BREACHED")
    candidates = []
    for s in WW.SIDES:
        opposite = WW.DOWN if s == WW.UP else WW.UP
        px = WW._cent(WW.bid_of(s, book))
        unit = px + fee
        if px < Q or unit >= ONE:
            continue
        gap = qty[opposite] - qty[s]
        if gap > ZERO:
            kind = "IMPROVE_FLOOR"
            size = min(gap, cfg["add_qty"])
        elif t >= cfg["late_from_s"]:
            continue
        elif not any(qty.values()):
            if t >= cfg["seed_until_s"]:
                continue
            kind, size = "START", min(cfg["seed_qty"], cfg["add_qty"])
        elif qty[s] > ZERO and unit <= cost[s] / qty[s] - cfg["swing"]:
            kind, size = "ACCUMULATE", cfg["add_qty"]
        else:
            continue
        size = WW._q(min(size, max(ZERO, cap - total) / unit,
                         WW.max_qty(s, px, fee, p, threshold),
                         max(ZERO, lim["side_usd"] - cost[s]) / unit))
        # Risk is monotonic in the set of possible partial fills. Search the
        # cent grid for the largest admissible clip; use existing hard limits.
        lo, hi = 0, int(size / Q)
        while lo < hi:
            m = (lo + hi + 1) // 2
            q = D(m) * Q
            if WW.subset_risk(qty, cost, [(s, q, px, q * fee)], limits)["ok"]:
                lo = m
            else:
                hi = m - 1
        q = D(lo) * Q
        if q < cfg["min_qty"] or q <= ZERO:
            continue
        order = (s, q, px, q * fee)
        reserved_floor = min(WW.reserved(qty, cost, [order]).values())
        after = WW.all_fill(qty, cost, [order])
        gain = min(after.values()) - floor
        if reserved_floor < threshold or (kind == "IMPROVE_FLOOR" and gain <= ZERO):
            continue
        # Prefer a route that would establish nonnegative settlement.
        # Before the late phase a discounted add can outrank an expensive
        # complement that would merely lock in a loss. All clips stay bounded.
        priority = (3 if kind == "IMPROVE_FLOOR" and
                    (min(after.values()) >= ZERO or t >= cfg["late_from_s"])
                    else 2 if kind == "ACCUMULATE" else 1)
        rank = (priority, gain if kind == "IMPROVE_FLOOR" else -unit, q)
        candidates.append((rank, {"side": s, "price": px, "qty": q,
                                 "post_only": True, "kind": kind, "state": "INVENTORY_FIRST"},
                           {"if_filled": {o: str(after[o]) for o in WW.SIDES},
                            "reserved_floor": str(reserved_floor)}))
    if not candidates:
        return None, dict(tr, why="NO_BOUNDED_OPPORTUNITY")
    _, order, details = max(candidates, key=lambda x: x[0])
    return order, dict(tr, **details, why="OK")
