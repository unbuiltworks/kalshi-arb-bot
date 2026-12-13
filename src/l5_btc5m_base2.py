"""BASE2 pair-first schedule for the BTC5m two-sided Win-Win set (Campaign 6 candidate "Option 2").

Default OFF (`L5_BTC5M_BASE2` != "ON"): nothing here is called and the executor uses `WW.propose_set`
exactly as before. Only reachable on the existing two-sided path (L5_BTC5M_WINWIN_SEED=ON with
{"phased": 2, "two_sided_open": true}); every order it proposes still goes through the executor's set
pre-check, subset risk, reserve check, `_place` (post-only, exposure cap, arming, reservation) and the
exact-order cancel path.

Configuration (analysis/recorder/c123/REPORT4_FINAL.md, "BASE2" on origin/research/recorder-c123-analysis):

* seed: both sides join the best bid, the dearer leg shaded tick by tick until pair <= 0.96; 0.86 shares a
  side requested, cut so one full side alone costs <= unmatched 0.40;
* no adds, no clip, no single-side accumulation, no averaging down;
* after a one-sided (or unequal) fill the light leg is the completion, priced
  min(light bid, 1 - d(t) - heavy average all-in cost, light mid), d(t) = 0.20 until 120 s, linear to 0.02
  at 210 s; the heavy remainder keeps resting at its seed price;
* new exposure (seed and heavy remainder) only before 240 s; completion until 295 s; nothing at/after 295 s
  (the executor then cancels every order of this mode by exact id).

Opening-quality filters (each default OFF, env unset): L5_BTC5M_BASE2_SKIP_FAST=<x> -- do not post or refresh
the opening pair while |mid(t) - mid(t - 15 s)| > x (the report's winner used 0.07, chosen on TUNE);
L5_BTC5M_BASE2_SKIP_ONESIDED=<x> -- do not open into a one-sided book move: over the last 15 s one side of
the book (bid or ask) moved by >= x while the other moved by less than one tick (UNCALIBRATED: its value must
come from TUNE data or prospective shadow evidence, never from the C1-C3 FINAL holdout).

Loss-cap completion (L5_BTC5M_LOSSCAP_COMPLETION, default OFF) composes through `payoff_completion`: a pure
function of the portfolio payoff vector and the light side's book. A quote is not a fill; no reward or rebate
enters any decision.
"""
from __future__ import annotations

import os
from decimal import Decimal as D

from src import l5_btc5m_be_completion as BE
from src import l5_btc5m_winwin_seed as WW

ENV = "L5_BTC5M_BASE2"
UP, DOWN, SIDES = WW.UP, WW.DOWN, WW.SIDES
ZERO, ONE, TICK = WW.ZERO, WW.ONE, WW.TICK

SEED_QTY = D("0.86")
UNMATCHED_USD = D("0.40")
PAIR_CEILING = D("0.96")
D_EARLY, D_LATE = D("0.20"), D("0.02")
D_EARLY_UNTIL_S, D_LATE_FROM_S = D("120"), D("210")
NEW_EXPOSURE_CUTOFF_S = D("240")
COMPLETE_UNTIL_S = D("295")
HAIRCUT_DEFAULT = D("0.028")
MIN_QTY = D("0.01")


FAST_ENV = "L5_BTC5M_BASE2_SKIP_FAST"
ONESIDED_ENV = "L5_BTC5M_BASE2_SKIP_ONESIDED"
LOOKBACK_S = D("15")


def filter_config(env=None):
    """{"fast": x or None, "onesided": x or None}; unset/unparseable/out of (0, 0.5] -> that filter OFF."""
    env = os.environ if env is None else env
    out = {}
    for k, e in (("fast", FAST_ENV), ("onesided", ONESIDED_ENV)):
        x = WW._d((env.get(e) or "").strip() or None)
        out[k] = x if x is not None and ZERO < x <= D("0.5") else None
    return out


def opening_filter(hist, t, book, filt):
    """(ok, trace). PURE. `hist` = [(t, bid, ask)] of earlier steps (UP terms). Compares the current book with
    the latest observation at or before t - 15 s; with no such observation the filter cannot judge and the
    opening is refused while a filter is ON (fail closed)."""
    if not filt or not (filt.get("fast") or filt.get("onesided")):
        return True, {"why": "FILTERS_OFF"}
    t = D(str(t))
    b, a = WW._d(book.get("bid")), WW._d(book.get("ask"))
    old = [h for h in (hist or []) if D(str(h[0])) <= t - LOOKBACK_S]
    if b is None or a is None or not old:
        return False, {"why": "NO_LOOKBACK"}
    _, b0, a0 = old[-1]
    b0, a0 = D(str(b0)), D(str(a0))
    dm = abs((b + a) / 2 - (b0 + a0) / 2)
    db, da = abs(b - b0), abs(a - a0)
    tr = {"d_mid": str(dm), "d_bid": str(db), "d_ask": str(da)}
    if filt.get("fast") and dm > filt["fast"]:
        tr["why"] = "FAST_MOVE"
        return False, tr
    x = filt.get("onesided")
    if x and ((db >= x and da < TICK) or (da >= x and db < TICK)):
        tr["why"] = "ONE_SIDED_MOVE"
        return False, tr
    tr["why"] = "OK"
    return True, tr


def on(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENV) or "").strip() == "ON"


def d_of(t):
    """required completion discount d(t)."""
    t = D(str(t))
    if t <= D_EARLY_UNTIL_S:
        return D_EARLY
    if t >= D_LATE_FROM_S:
        return D_LATE
    return D_EARLY + (D_LATE - D_EARLY) * (t - D_EARLY_UNTIL_S) / (D_LATE_FROM_S - D_EARLY_UNTIL_S)


def seed_prices(book, fee=ZERO):
    """join both bids; shade the dearer leg one tick at a time until both prices + fees <= PAIR_CEILING."""
    px = {s: WW.bid_of(s, book) for s in SIDES}
    if any(p is None for p in px.values()):
        return None
    while px[UP] + px[DOWN] + 2 * fee > PAIR_CEILING:
        s = UP if px[UP] >= px[DOWN] else DOWN
        px[s] -= TICK
        if px[s] < TICK:
            return None
    return px


def seed_qty(px, fee=ZERO, req=SEED_QTY, unmatched=UNMATCHED_USD):
    """requested seed cut so that either side filling alone costs <= the unmatched limit."""
    worst = max(px.values()) + fee
    return WW._q(min(req, unmatched / worst)) if worst > 0 else ZERO


def completion_price(side, book, t, heavy_avg, fee=ZERO):
    b = WW.bid_of(side, book)
    if b is None:
        return None
    return WW._cent(min(b, ONE - d_of(t) - heavy_avg - fee, WW.mid_of(side, book)))


def payoff_completion(*, qty, cost, side, book, base_px, fee=ZERO, haircut=HAIRCUT_DEFAULT):
    """BREAK-EVEN COMPLETION as a pure function of the settlement payoff vector. Returns (price or None, trace).

    Fires only when the missing side moved away (the schedule price `base_px` is below its bid) and completing
    the filled gap g at the CURRENT executable maker bid (post-only; never crosses)
      1. raises the minimum settlement payoff min_o(Q_o - C), and
      2. has higher EV than holding under the light side's mid-implied probability less an adverse-selection
         haircut: EV(complete) - EV(hold) = g * (mid - haircut - bid - fee) > 0.
    Rule 2 is the economic justification: a maker fill at the bid is conditionally worth about mid - haircut,
    so with a narrow spread the rule usually HOLDS. No reward or rebate enters."""
    o = DOWN if side == UP else UP
    tr = {"side": side, "base_px": str(base_px), "haircut": str(haircut)}
    bid = WW.bid_of(side, book)
    if bid is None:
        tr["why"] = "BOOK_UNREADABLE"
        return None, tr
    tr["bid"] = str(bid)
    if base_px is not None and base_px >= bid:
        tr["why"] = "NOT_MOVED_AWAY"
        return None, tr
    g = qty[o] - qty[side]
    if g <= 0:
        tr["why"] = "NO_GAP"
        return None, tr
    before = min(WW.payoffs(qty, cost).values())
    q2, c2 = dict(qty), dict(cost)
    q2[side] += g
    c2[side] += g * (bid + fee)
    after = min(WW.payoffs(q2, c2).values())
    p = WW.mid_of(side, book) - haircut
    dev = g * (p - bid - fee)
    tr.update(gap=str(g), min_payoff_before=str(before), min_payoff_after=str(after), p_adj=str(p),
              ev_complete_minus_hold=str(dev))
    if not after > before:
        tr["why"] = "MIN_PAYOFF_NOT_IMPROVED"
        return None, tr
    if not dev > 0:
        tr["why"] = "HOLD_PREFERRED"
        return None, tr
    tr["why"] = "PAYOFF_COMPLETE"
    return bid, tr


def propose_base2(*, qty, cost, pending, book, t_in_window_s, own=None, limits=None, cap_usd=None,
                  fee=ZERO, losscap=None, hist=None, filt=None):
    """BASE2 set: (orders, trace), orders in `WW.propose_set`'s format. `own` = this mode's resting set
    [(side, q_left, px)]; `pending` = every other outstanding order [(side, q_left, px, fee)]."""
    tr = {"base2": True}
    t = WW._d(t_in_window_s)
    if t is None:
        tr["why"] = "TIME_UNREADABLE"
        return [], tr
    if WW.bid_of(UP, book) is None:
        tr["why"] = "BOOK_UNREADABLE"
        return [], tr
    if t >= COMPLETE_UNTIL_S:
        tr["why"] = "COMPLETE_CUTOFF"
        return [], tr
    own = [(s, WW._d(q) or ZERO, WW._d(p)) for s, q, p in (own or [])]
    rest = {s: (q, p) for s, q, p in own if q > 0 and p is not None}
    new_ok = t < NEW_EXPOSURE_CUTOFF_S
    out = []

    if qty[UP] == 0 and qty[DOWN] == 0:
        # SEED (no fill yet)
        if not new_ok:
            tr["why"] = "NEW_EXPOSURE_CUTOFF"
            return [], tr
        ok, tr["opening_filter"] = opening_filter(hist, t, book, filt)
        if not ok:
            # resting seed orders are not refreshed either: none is proposed, the executor cancels them
            tr["why"] = "OPENING_FILTER:%s" % tr["opening_filter"]["why"]
            return [], tr
        px = seed_prices(book, fee)
        if px is None:
            tr["why"] = "SEED_UNPRICEABLE"
            return [], tr
        q = seed_qty(px, fee)
        tr["seed"] = {"qty": str(q), "price": {s: str(px[s]) for s in SIDES}}
        if q < MIN_QTY:
            tr["why"] = "SEED_TOO_SMALL"
            return [], tr
        out = [{"side": s, "price": px[s], "qty": q, "post_only": True, "kind": "OPEN_2S",
                "state": "BASE2_SEED", "phase": "BASE2"} for s in SIDES]
    elif qty[UP] == qty[DOWN]:
        # matched: no adds; an equal partial seed keeps resting until the cutoff
        if new_ok:
            out = [{"side": s, "price": rest[s][1], "qty": rest[s][0], "post_only": True, "kind": "ACCUM_2S",
                    "state": "BASE2_SEED_REST", "phase": "BASE2"} for s in SIDES if s in rest]
        tr["why_matched"] = "NO_ADDS"
    else:
        h = UP if qty[UP] > qty[DOWN] else DOWN
        lt = DOWN if h == UP else UP
        h_avg = cost[h] / qty[h]
        if new_ok and h in rest:
            out.append({"side": h, "price": rest[h][1], "qty": rest[h][0], "post_only": True,
                        "kind": "EXTEND", "state": "BASE2_HEAVY_REST", "phase": "BASE2"})
        h_tot = qty[h] + (rest[h][0] if (new_ok and h in rest) else ZERO)
        gap = WW._q(h_tot - qty[lt])
        px = completion_price(lt, book, t, h_avg, fee)
        tr["completion"] = {"side": lt, "d": str(d_of(t)), "heavy_avg": str(h_avg),
                            "price": None if px is None else str(px), "qty": str(gap)}
        if BE.on():
            # BREAK-EVEN COMPLETION (default OFF): min(BE_cap, ask - 1 tick) replaces the d(t) schedule price,
            # at once and every step; never crosses, never above BE_cap
            bp, tr["be_completion"] = BE.price(side=lt, book=book, heavy_avg=h_avg, fee=fee, m=BE.margin())
            if bp is not None:
                px = bp
                tr["completion"]["price"] = str(px)
        if losscap:
            lp, tr["losscap"] = payoff_completion(
                qty=qty, cost=cost, side=lt, book=book, base_px=px, fee=fee,
                haircut=losscap.get("haircut", HAIRCUT_DEFAULT))
            if lp is not None:
                px = lp
                tr["completion"]["price"] = str(px)
        if px is not None and px >= TICK and px + fee < ONE and gap >= MIN_QTY:
            out.append({"side": lt, "price": px, "qty": gap, "post_only": True, "kind": "COMPLEMENT",
                        "state": "BASE2_COMPLETE", "phase": "BASE2"})
    if not out:
        tr["why"] = "NOTHING_TO_QUOTE"
        return [], tr
    allo = list(pending) + [(o["side"], o["qty"], o["price"], o["qty"] * fee) for o in out]
    rk = WW.subset_risk(qty, cost, allo, limits)
    tr["subset_risk"] = rk
    if not rk["ok"]:
        # the completion alone reduces risk; keep it if it passes on its own
        solo = [o for o in out if o["kind"] == "COMPLEMENT"]
        if solo and WW.subset_risk(qty, cost, list(pending) + [(solo[0]["side"], solo[0]["qty"],
                                                                 solo[0]["price"], solo[0]["qty"] * fee)],
                                   limits)["ok"]:
            out = solo
        else:
            tr["why"] = "SUBSET_RISK_REFUSED"
            return [], tr
    if cap_usd is not None:
        committed = cost[UP] + cost[DOWN] + sum(q * p + fe for _, q, p, fe in pending)
        if committed + sum(o["qty"] * (o["price"] + fee) for o in out) > D(str(cap_usd)):
            tr["why"] = "CAP_ROOM"
            return [], tr
    tr["why"] = "OK"
    tr["quotes"] = {o["side"]: {"price": str(o["price"]), "qty": str(o["qty"]), "kind": o["kind"]} for o in out}
    return out, tr
