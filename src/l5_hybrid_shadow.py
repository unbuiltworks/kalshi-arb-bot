"""L5 HYBRID SHADOW: what the shared payoff engine WOULD do (logging only).

One evaluation API for every lane (sports two-sided, crypto/commodity
btc5m completion). It reads a position, the visible book, the lane's own
outstanding orders and optional learned markouts, asks the shared payoff
engine (src/pmus_l5_payoff.compare_actions / max_completion_price; fees via
src/pmus_fees, banker's rounding, API taker theta 0.0695) and returns ONE
record of kind "L5_HYBRID_SHADOW".

SAFETY. This module has no order path: it imports no venue / transport /
order module and calls nothing that places, cancels or amends. A test
(tests/test_l5_hybrid_shadow.py) checks that by AST. Callers log the
returned record; nothing reads it back into a decision.

ALTERNATIVES (each evaluated on the same joint fill scenarios):
  HOLD            do nothing
  MAKER_COMPLETE  post-only bid on the deficit side at X (fee 0, no rebate)
  TAKER_COMPLETE  marketable BUY of the deficit side, limit =
                  max_completion_price(target floor), visible depth only
  SELL            taker SELL of the heavy side into visible bids
  GROW            post-only bid on the heavy side (asymmetric grow; when the
                  position is locked this is lock-and-grow), size grow_qty
Per alternative: executable visible depth at the price, partial-fill
quantities, outstanding own orders and their worst case if they fill,
gross fee, adverse selection (learned markout where enough fills, else the
configured allowance; charged to MAKER fills, which fill when the market
moves through them), marginal rewards (ZERO unless a verified paid-rate is
supplied), expected net value and the worst-case settlement payoff. Fills
are never assumed: each leg carries its own fill probability, and
`worst_one_leg` is the floor with only ONE of {the new order, the
outstanding orders} filled.

TRIGGERS. `Trigger` debounces per market: a market is evaluated on its own
events (mid / BBO move, top-of-book depth change, game-state change,
reward-program change, inventory change) at most once per min interval,
and change thresholds keep noise out. Fill / decision causes bypass the
thresholds but not a (shorter) hard interval. Every record names its cause.
"""
from __future__ import annotations

import os
import time
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Mapping, Optional

from src import pmus_l5_payoff as PO

KIND = "L5_HYBRID_SHADOW"
ZERO, ONE = D(0), D(1)
FORCED_CAUSES = frozenset({"fill", "decision"})


def _d(v: Any, default: Any = None) -> Optional[D]:
    if v.__class__ is D:
        return v                     # hot path: already a Decimal
    if v is None:
        return None if default is None else D(str(default))
    try:
        return D(str(v))
    except Exception:                                     # noqa: BLE001
        return None if default is None else D(str(default))


def _env_flag(env: Mapping[str, str], name: str) -> bool:
    return str(env.get(name, "0")).strip().lower() in ("1", "true", "on")


def sports_on(env: Mapping[str, str] = os.environ) -> bool:
    """PMUS_L5_HYBRID_SHADOW=1 (default OFF): sports shadow records."""
    return _env_flag(env, "PMUS_L5_HYBRID_SHADOW")


def btc5m_on(env: Mapping[str, str] = os.environ) -> bool:
    """PMUS_L5_HYBRID_SHADOW_BTC5M=1 (default OFF): crypto/commodity."""
    return _env_flag(env, "PMUS_L5_HYBRID_SHADOW_BTC5M")


def config(env: Mapping[str, str] = os.environ) -> Dict[str, D]:
    g = lambda k, dflt: _d(env.get(k), dflt)              # noqa: E731
    return {
        "min_interval_s": g("PMUS_L5_HYBRID_MIN_INTERVAL_S", "5"),
        "forced_interval_s": g("PMUS_L5_HYBRID_FORCED_INTERVAL_S", "0.5"),
        "mid_move": g("PMUS_L5_HYBRID_MID_MOVE", "0.01"),
        "depth_rel": g("PMUS_L5_HYBRID_DEPTH_REL", "0.25"),
        "adverse_allowance": g("PMUS_L5_HYBRID_ADVERSE", "0.01"),
        "maker_fill_prob": g("PMUS_L5_HYBRID_MAKER_FILL_P", "0.3"),
        "target_floor": g("PMUS_L5_HYBRID_TARGET_FLOOR", "0"),
        "theta": g("PMUS_L5_HYBRID_THETA", "0.0695"),
        "markout_min_n": g("PMUS_L5_HYBRID_MARKOUT_MIN_N", "5"),
        "max_bbo_age_s": g("PMUS_L5_HYBRID_MAX_BBO_AGE_S", "30"),
        # ENTRY alternatives (OPEN_PAIR, GROW_*) add exposure by design:
        # admissible when their one-leg worst case is no more than this
        # many USD below HOLD's worst case (the completion rule -- never
        # below HOLD -- would make every entry from flat inadmissible)
        "entry_max_loss": g("PMUS_L5_HYBRID_ENTRY_MAX_LOSS", "1.00"),
        "pair_cap": g("PMUS_L5_HYBRID_PAIR_CAP", "0.98"),
        # same knob as the payoff engine (PMUS_L5_PAYOFF_RISK, bounded)
        "risk": PO.config(env)["risk"],
        # RC4 (PMUS_RC4_CALIBRATED_ADVERSE=1, default OFF): replace the
        # flat allowance by the measured markout for the lane (below)
        "adverse_model": D(1) if str(env.get(
            "PMUS_RC4_CALIBRATED_ADVERSE", "0")).strip().lower() in
        ("1", "true", "on") else D(0),
    }


#: Measured post-fill adverse selection (USD/contract, positive = cost),
#: horizon-appropriate, with 95% CI. Sources:
#:   sports: analysis/l5/calibration/CALIBRATION.md s.4 (08688e1bf):
#:     opening fills, 300 s mid markout -0.029 [-0.050, -0.006] -- the
#:     resting horizon of a sports opening (median first fill 22.6 s,
#:     p90 623 s), consistent with FAIR_FRESHNESS_AND_ADVERSE_SELECTION_
#:     20261202 (adverse selection on sports openings, not on completions)
#:   btc5m: CALIBRATION.md s.3, maker fills, 30 s drift -0.0233
#:     [-0.036, -0.012] (window horizon ~5 min, 30 s is the decision step)
#: A lane not listed is UNSUPPORTED: the input is MISSING, never zero.
CALIBRATED_ADVERSE = {
    "sports": {"mean": D("0.029"), "lo": D("0.006"), "hi": D("0.050"),
               "horizon_s": 300, "n": 76,
               "source": "calibration_08688e1bf:sports_opening_300s"},
    "btc5m": {"mean": D("0.0233"), "lo": D("0.012"), "hi": D("0.036"),
              "horizon_s": 30, "n": 760,
              "source": "calibration_08688e1bf:btc5m_maker_30s"},
}


def calibrated_adverse(lane: str) -> Optional[Dict[str, Any]]:
    """The measured markout for `lane`, or None (unsupported -> missing)."""
    return CALIBRATED_ADVERSE.get(str(lane or "").lower())


# ----------------------------------------------------------------- trigger

class Trigger:
    """Per-market debounce. `check(key, now, snap, forced=None)` returns the
    list of causes to evaluate for, or [] (skip). snap keys (all optional):
    bid, ask, bid_qty, ask_qty, game_state, reward (hashable), inv."""

    def __init__(self, cfg: Optional[Mapping[str, D]] = None):
        c = dict(config({}))
        c.update(cfg or {})
        self.min_gap = float(c["min_interval_s"])
        self.forced_gap = float(c["forced_interval_s"])
        self.mid_move = D(str(c["mid_move"]))
        self.depth_rel = D(str(c["depth_rel"]))
        self._last: Dict[str, Dict[str, Any]] = {}
        self._t: Dict[str, float] = {}
        self.suppressed = 0

    @staticmethod
    def _mid(s: Mapping) -> Optional[D]:
        b, a = _d(s.get("bid")), _d(s.get("ask"))
        return None if b is None or a is None else (b + a) / 2

    def causes(self, key: str, snap: Mapping) -> List[str]:
        prev = self._last.get(key)
        if prev is None:
            return ["initial"]
        out = []
        m0, m1 = self._mid(prev), self._mid(snap)
        if (m0 is None) != (m1 is None) or (
                m0 is not None and abs(m1 - m0) >= self.mid_move) or (
                _d(prev.get("bid")) != _d(snap.get("bid"))
                and _d(prev.get("ask")) != _d(snap.get("ask"))):
            out.append("price")
        for k in ("bid_qty", "ask_qty"):
            a, b = _d(prev.get(k)), _d(snap.get(k))
            if a != b and (a is None or b is None or
                           abs(b - a) > self.depth_rel * max(a, ONE)):
                out.append("book")
                break
        if prev.get("game_state") != snap.get("game_state"):
            out.append("game_state")
        if prev.get("reward") != snap.get("reward"):
            out.append("reward")
        if prev.get("inv") != snap.get("inv"):
            out.append("inventory")
        return out

    def check(self, key: str, now: float, snap: Mapping,
              forced: Optional[str] = None) -> List[str]:
        last_t = self._t.get(key)
        cs = self.causes(key, snap)
        if forced:
            cs = [forced] + [c for c in cs if c != forced]
            gap = self.forced_gap
        else:
            gap = self.min_gap
        if not cs or (last_t is not None and now - last_t < gap):
            if cs:
                self.suppressed += 1
            return []
        self._t[key] = now
        self._last[key] = dict(snap)
        return cs


# ------------------------------------------------------------- evaluation

def learned_adverse(markouts: Iterable, horizon: str = "30",
                    min_n: Any = 5) -> Optional[D]:
    """Per-contract adverse selection from the lane's own decided markouts
    (src/pmus_fill_markout records): -mean markout at `horizon` when at
    least min_n fills decided, floored at 0. None = not enough evidence."""
    try:
        from src import pmus_fill_markout as MK
        s = MK.summary(list(markouts or ()))["h"].get(str(horizon)) or {}
    except Exception:                                     # noqa: BLE001
        return None
    if (s.get("n") or 0) < int(_d(min_n, 5)) or s.get("mean_markout") is None:
        return None
    return max(ZERO, -D(str(s["mean_markout"])))


def _depth(levels: Iterable, limit: Optional[D], buy: bool) -> D:
    tot = ZERO
    for p, q in levels or ():
        p = _d(p)
        if limit is not None and p is not None and (
                p > limit if buy else p < limit):
            break
        tot += _d(q, 0)
    return tot


def evaluate(pos: Mapping[str, Any], cost: Mapping[str, Any], *,
             book: Mapping[str, Any], pending: Iterable = (),
             cause: Iterable[str] = ("manual",), lane: str = "sports",
             slug: str = "", grow_qty: Any = None, sell_qty: Any = None,
             prob_yes: Any = None, adverse_learned: Any = None,
             reward_rate: Any = None, reward_verified: bool = False,
             pair_qty: Any = None, pair_cap: Any = None,
             sizing: Optional[Mapping[str, Any]] = None,
             missing_inputs: Iterable[str] = (),
             blocked_by: Optional[str] = None,
             tick: Any = "0.01", fees: Any = 0,
             cfg: Optional[Mapping[str, D]] = None,
             context: Optional[Mapping[str, Any]] = None
             ) -> Dict[str, Any]:
    """book: {'YES': {'bids': [(px, qty)...], 'asks': [...]}, 'NO': {...}}
    (best first; NO levels may be derived from YES as 1 - px). Returns the
    L5_HYBRID_SHADOW record. Pure: no I/O, no orders."""
    c = dict(config({}))
    c.update(cfg or {})
    th = _d(c["theta"])
    tk = _d(tick, "0.01")
    target = _d(c["target_floor"])
    risk = _d(c.get("risk"), PO.config({})["risk"])
    pf_maker = min(ONE, max(ZERO, _d(c["maker_fill_prob"])))
    st = PO.state(pos, cost, fees)
    deficit = st["short"]
    adv_src = "learned_markout" if adverse_learned is not None else \
        "configured_allowance"
    adv = _d(adverse_learned) if adverse_learned is not None else \
        _d(c["adverse_allowance"])
    adv_cal = None
    if adverse_learned is None and _d(c.get("adverse_model"), 0) == 1:
        adv_cal = calibrated_adverse(lane)
        if adv_cal is None:
            adv_src = "missing:unsupported_lane"
            missing_inputs = list(missing_inputs or ()) + [
                "adverse_selection"]
        else:
            adv, adv_src = adv_cal["mean"], adv_cal["source"]
    reward = _d(reward_rate) if (reward_verified and reward_rate
                                 is not None) else ZERO
    pend = [dict(o) for o in (pending or ()) if _d(o.get("qty"), 0) > 0]

    def side_book(s):
        b = (book or {}).get(s) or {}
        return list(b.get("bids") or ()), list(b.get("asks") or ())

    py = _d(prob_yes)
    if py is None:
        yb, ya = side_book("YES")
        if yb and ya:
            py = (_d(yb[0][0]) + _d(ya[0][0])) / 2
    alts: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    missing: List[str] = []
    if not book or not any(((book or {}).get(s_) or {}).get(k)
                           for s_ in PO.SIDES for k in ("bids", "asks")):
        missing.append("book")
    elif any(_d(q, 0) <= 0 for s_ in PO.SIDES
             for k in ("bids", "asks")
             for _p, q in (((book or {}).get(s_) or {}).get(k) or ())[:1]):
        missing.append("depth")
    if py is None:
        missing.append("fair")
    if adv_src == "missing:unsupported_lane":
        missing.append("adverse_selection")
    entry_max = _d(c.get("entry_max_loss"), "1.00")
    cap = _d(pair_cap) if pair_cap is not None else _d(c.get("pair_cap"),
                                                         "0.98")

    def skip(name, reason):
        skipped.append({"alternative": name, "considered": False,
                        "admissible": False, "rejection": reason})

    def add(name, res, price, depth, taker, p_fill, qty_full):
        hold = alts[0]["_raw"] if alts else res
        q = res["qty_full"]
        parts = [(q * _d(f)).quantize(D("0.01")) for f in ("0.25", "0.5")]
        a_cost = ZERO if taker else adv * q
        ev_full = res.get("ev_full_model")
        ev_hold = hold.get("ev_full_model")
        ev = None
        if ev_full is not None and ev_hold is not None:
            ev = p_fill * (ev_full - a_cost) + (ONE - p_fill) * ev_hold \
                + (reward * p_fill if q > 0 else ZERO)
        fl_exp = p_fill * res["floor_full"] + (ONE - p_fill) * \
            hold["floor_full"]
        score = None if ev is None else ev + risk * fl_exp
        alts.append({
            "alternative": name, "side": res["side"],
            "order_action": res["order_action"], "price": price,
            "qty": q, "executable_depth": depth,
            "partial_fill_qty": parts, "fill_prob": p_fill,
            "fills_full": [[str(p), str(t)] for p, t in res["fills_full"]],
            "fee_gross_full": res["fee_gross_full"],
            "adverse_selection": a_cost, "adverse_source": adv_src,
            "adverse_ci": None if adv_cal is None else
            [adv_cal["lo"], adv_cal["hi"]],
            "reward_marginal": reward * p_fill if q > 0 else ZERO,
            "reward_verified": bool(reward_verified),
            "ev_net": ev,
            # the payoff engine's objective: ev + risk x expected floor
            "expected_floor": fl_exp, "score": score,
            "floor_full": res["floor_full"],
            "worst_case_settlement": res["floor_worst"],
            # ONE leg only: the new order full with no outstanding fill, or
            # the outstanding orders' worst with the new order unfilled
            "worst_one_leg": min(res["floor_full"], hold["floor_worst"]),
            "scenarios": res["scenarios"], "_raw": res})

    def cmp(**kw):
        return PO.compare_actions(pos, cost, pend, theta=th, fees=fees,
                                  prob_yes=py, step="1", **kw)

    base = cmp(side=deficit)
    hold = next(a for a in base["actions"] if a["action"] == "HOLD")
    add("HOLD", hold, None, None, False, ONE, ZERO)
    mcp = None
    if deficit is not None:
        bids, asks = side_book(deficit)
        gap = st["gap"]
        mm = PO.max_completion_price(pos, cost, target, theta=th, tick=tk,
                                     taker=False, fees=fees)
        mcp = PO.max_completion_price(pos, cost, target, theta=th, tick=tk,
                                      taker=True, fees=fees)
        if bids or mm.get("max_price_gross") is not None:
            # join the best bid, never above the maker max price and never
            # crossing the ask (post-only)
            cand = [x for x in (
                _d(bids[0][0]) if bids else None,
                mm.get("max_price_gross"),
                (_d(asks[0][0]) - tk) if asks else None) if x is not None]
            x = min(cand) if cand else None
            if x is not None and x > 0:
                r = cmp(side=deficit, qty=gap, rest_px=x)
                a = next(v for v in r["actions"] if v["action"] == "REST")
                add("MAKER_COMPLETE", a, x, _depth(bids, x, False),
                    False, pf_maker, gap)
        lim = mcp.get("max_price_gross")
        if lim is not None and asks:
            r = cmp(side=deficit, qty=gap, take_limit=lim, ask_levels=asks)
            a = [v for v in r["actions"] if v["action"] == "TAKE"]
            if a:
                dep = _depth(asks, lim, True)
                add("TAKER_COMPLETE", a[0], lim, dep, True,
                    min(ONE, dep / gap) if gap > 0 else ZERO, gap)
        heavy = PO.other(deficit)
        hb, ha = side_book(heavy)
        sq = _d(sell_qty) if sell_qty is not None else gap
        if hb and sq and sq > 0:
            r = cmp(side=deficit, reduce_qty=sq, bid_levels=hb)
            a = [v for v in r["actions"] if v["action"] == "REDUCE"]
            if a:
                dep = _depth(hb, None, False)
                add("SELL", a[0], _d(hb[0][0]), dep, True,
                    min(ONE, dep / sq), sq)
    gq = _d(grow_qty)
    if deficit is None:
        for n_ in ("MAKER_COMPLETE", "TAKER_COMPLETE", "SELL"):
            skip(n_, "not_applicable:no_deficit")
    else:
        names = {a["alternative"] for a in alts}
        for n_, why in (("MAKER_COMPLETE", "no_book"),
                        ("TAKER_COMPLETE", "no_ask_at_or_below_max_price"),
                        ("SELL", "no_heavy_bids")):
            if n_ not in names:
                skip(n_, why)
    # ENTRIES (first-class, independent of pairing): ENTER_YES / ENTER_NO
    # (one post-only bid at that side's best bid) and OPEN_PAIR (both).
    # Each leg fills on its own (maker fill prob); worst case = any subset
    # of legs filled (one leg only included). Size = sizing["base_qty"]
    # clipped by every configured cap; the binding cap is logged.
    sz = dict(sizing or {})
    base_q = _d(sz.get("base_qty")) if sz.get("base_qty") is not None \
        else (_d(pair_qty) if pair_qty is not None else gq)
    caps = list(sz.get("caps") or ())
    hold_r = alts[0]
    pst = PO._pending_states(pend)
    held = {s_: _d(pos.get(s_), 0) for s_ in PO.SIDES}
    avg = {s_: (_d(cost.get(s_), 0) / held[s_]) if held[s_] > 0 else None
           for s_ in PO.SIDES}

    def leg_px(s_):
        b_, a_ = side_book(s_)
        if not b_:
            return None, "no_book"
        x_ = _d(b_[0][0])
        o_ = PO.other(s_)
        bound = "best_bid"
        if held[o_] > held[s_] and avg[o_] is not None and \
                x_ + avg[o_] > cap:
            x_ = ((cap - avg[o_]) / tk).to_integral_value(
                rounding="ROUND_FLOOR") * tk
            bound = "pair_cap"
        if a_ and x_ >= _d(a_[0][0]):
            x_ = _d(a_[0][0]) - tk
            bound = "post_only"
        return (x_ if x_ > 0 else None), bound

    def adds(legs, q):
        """(spend, unpaired_add, worst_loss_add) of buying q on legs."""
        spend = sum((x_ * q for _s, x_ in legs), ZERO)
        worst = ZERO
        for s_, x_ in legs:              # one leg alone (worst case)
            short = max(ZERO, held[PO.other(s_)] - held[s_])
            worst = max(worst, max(ZERO, q - short) * x_)
        return spend, worst, worst

    def clip(legs):
        if base_q is None or base_q <= 0:
            return ZERO, "missing_input:base_qty"
        q, by = base_q, "base_qty"
        for cp in caps:
            nm, kind, room = cp.get("name"), cp.get("kind"), cp.get("room")
            if room is None:
                return ZERO, "missing_input:%s" % nm
            room = _d(room)
            while q > 0:
                sp, un, wl = adds(legs, q)
                val = {"qty": q, "usd_spend": sp, "usd_unpaired": un,
                       "usd_loss": wl}.get(kind, ZERO)
                if val <= room:
                    break
                q -= ONE
                by = nm
            if q <= 0:
                return ZERO, nm
        return q.to_integral_value(rounding="ROUND_FLOOR"), by

    def entry(name, sides):
        legs, pbound = [], {}
        for s_ in sides:
            x_, why = leg_px(s_)
            if x_ is None:
                return skip(name, why if why == "no_book"
                            else "no_price:%s" % why)
            legs.append((s_, x_))
            pbound[s_] = why
        if len(legs) == 2 and legs[0][1] + legs[1][1] > cap:
            x2 = ((cap - legs[0][1]) / tk).to_integral_value(
                rounding="ROUND_FLOOR") * tk
            if x2 <= 0:
                return skip(name, "no_price:pair_cap")
            legs[1] = (legs[1][0], x2)
            pbound[legs[1][0]] = "pair_cap"
        if py is None:
            return skip(name, "missing_input:fair")
        q, by = clip(legs)
        if q <= 0:
            return skip(name, by if by.startswith("missing_input")
                        else "size_zero:%s" % by)
        rows, ev, fl_exp = [], ZERO, ZERO
        n = len(legs)
        for mask in range(1 << n):
            pr, p1, c1, nf = ONE, dict(pos), dict(cost), 0
            for i, (s_, x_) in enumerate(legs):
                if mask >> i & 1:
                    pr *= pf_maker
                    p1, c1 = PO.after_buy(p1, c1, s_, x_, q)
                    nf += 1
                else:
                    pr *= ONE - pf_maker
            o1 = PO.outcomes(p1, c1, fees)
            e1 = py * o1["YES"] + (ONE - py) * o1["NO"] - adv * q * nf \
                + reward * nf / n
            ev += pr * e1
            fl_exp += pr * min(o1.values())
            for ps in pst:
                pp, cc = p1, c1
                for o in ps:
                    s2, x2, q2 = PO._as_buy(o)
                    pp, cc = PO.after_buy(pp, cc, s2, x2, q2)
                rows.append(PO.settlement_floor(pp, cc, fees))
        pf_, cf_ = dict(pos), dict(cost)
        for s_, x_ in legs:
            pf_, cf_ = PO.after_buy(pf_, cf_, s_, x_, q)
        worst = min(rows)
        alts.append({
            "alternative": name,
            "side": sides[0] if n == 1 else "BOTH", "order_action": "BUY",
            "price": legs[0][1] if n == 1 else {s_: x_ for s_, x_ in legs},
            "price_bound_by": pbound,
            "pair_price": sum((x_ for _s, x_ in legs), ZERO) if n > 1
            else None, "pair_cap": cap, "qty": q, "size_bound_by": by,
            "executable_depth": {s_: _depth(side_book(s_)[0], x_, False)
                                 for s_, x_ in legs},
            "fill_prob": pf_maker, "fill_model": "each leg independent",
            "fee_gross_full": ZERO,
            "adverse_selection": adv * q * n * pf_maker,
            "adverse_source": adv_src,
            "adverse_ci": None if adv_cal is None else
            [adv_cal["lo"], adv_cal["hi"]],
            "reward_marginal": reward * pf_maker,
            "reward_verified": bool(reward_verified),
            "ev_net": ev, "expected_floor": fl_exp,
            "score": ev + risk * fl_exp,
            "floor_full": PO.settlement_floor(pf_, cf_, fees),
            "worst_case_settlement": worst, "worst_one_leg": worst,
            "scenarios": len(rows), "entry": True})

    # GROW: an entry that ADDS to held inventory, on the side that is
    # short after outstanding buys fill (lock-and-grow when locked). Flat -> not applicable (that
    # is ENTER_*). Same evaluator, sizing and caps as every entry.
    if not any(held[s_] > 0 for s_ in PO.SIDES):
        skip("GROW", "not_applicable:flat")
    else:
        gb = [(s_, _d(side_book(s_)[0][0][0])) for s_ in PO.SIDES
              if side_book(s_)[0]]
        if not gb:
            skip("GROW", "no_book")
        else:
            # replenish the side that is SHORT once outstanding buys fill
            # (held + pending); tie -> the lower bid
            after = {s_: held[s_] + sum((_d(o.get("qty"), 0) for o in pend
                                         if str(o.get("side")).upper() == s_
                                         and str(o.get("action") or "BUY")
                                         .upper() == "BUY"), ZERO)
                     for s_ in PO.SIDES}
            gs_ = min(gb, key=lambda x: (after[x[0]], x[1]))[0]
            entry("GROW_LOCKED" if st["locked"] else "GROW_ASYMMETRIC",
                  [gs_])
    entry("ENTER_YES", ["YES"])
    entry("ENTER_NO", ["NO"])
    entry("OPEN_PAIR", ["YES", "NO"])
    hw = alts[0]["worst_case_settlement"]
    hev = alts[0]["ev_net"]
    pre_missing = [m for m in (missing_inputs or ()) if m]
    for a in alts:
        a["considered"] = True
        rej = None
        if a is alts[0]:
            pass
        elif pre_missing:
            rej = "missing_input:%s" % pre_missing[0]
        elif blocked_by:
            rej = blocked_by
        elif a.get("entry"):
            if a["ev_net"] is None:
                rej = "missing_input:fair"
            elif a["ev_net"] <= (hev if hev is not None else ZERO):
                rej = "ev_negative"
            elif a["worst_case_settlement"] < hw - entry_max:
                rej = "worst_case_below_entry_limit"
        elif a["worst_case_settlement"] < min(hw, target):
            rej = "worst_case_below_hold"
        a["admissible"] = rej is None
        a["rejection"] = rej
    if pre_missing:
        # RC3: an entry skipped for "no_book" because the book INPUT is
        # missing is a missing input, not an economic hold
        for s_ in skipped:
            if s_.get("rejection") == "no_book":
                s_["rejection"] = "missing_input:%s" % pre_missing[0]
    adm = [a for a in alts if a["admissible"]]

    def key(a):
        sc = a["score"] if a["score"] is not None else a["floor_full"]
        return (sc, a["worst_case_settlement"])
    chosen = max(adm, key=key)
    # HOLD only because every other alternative scores no higher or is
    # rejected by a NAMED constraint
    hold_why = {}
    if chosen is alts[0]:
        for a in alts[1:]:
            hold_why[a["alternative"]] = a["rejection"] or (
                "score_not_higher" if key(a) <= key(alts[0]) else None)
        for s_ in skipped:
            hold_why[s_["alternative"]] = s_["rejection"]
        assert all(hold_why.values()), hold_why
    reasons = [v for v in hold_why.values() if v]
    hold_kind = None
    if chosen is alts[0]:
        hold_kind = "missing_input" if any(
            str(r_).startswith("missing_input") for r_ in reasons) \
            else "economic_or_risk"
    for a in alts:
        a.pop("_raw", None)
    return {
        "kind": KIND, "lane": lane, "slug": slug,
        "cause": list(cause), "shadow_only": True,
        "pos": {s: str(_d(pos.get(s), 0)) for s in PO.SIDES},
        "cost": {s: str(_d(cost.get(s), 0)) for s in PO.SIDES},
        "floor_now": st["worst"], "locked": st["locked"],
        "deficit_side": deficit, "gap": st["gap"],
        "pending_orders": len(pend), "prob_yes_used": py,
        "theta": th, "target_floor": target,
        "max_completion_price_taker": (mcp or {}).get("max_price_gross"),
        "alternatives": alts, "chosen": chosen["alternative"],
        "not_considered": skipped, "missing_inputs": missing,
        "hold_why": hold_why, "hold_kind": hold_kind, "sizing": {
            "base_qty": base_q, "caps": [
                {k: (str(v) if k == "room" and v is not None else v)
                 for k, v in dict(c_).items()} for c_ in caps]},
        "context": dict(context or {}),
        "note": ("SHADOW: nothing here places, cancels or changes an "
                 "order; floors use gross taker fees; rewards zero unless "
                 "verified; fills never assumed"),
    }


def _typed(v: Any, reason: str = "") -> Dict[str, Any]:
    """present / missing (None, with reason) / zero (a legitimate 0)."""
    if v is None:
        return {"status": "missing", "reason": reason or "none"}
    try:
        if D(str(v)) == 0:
            return {"status": "zero", "value": v}
    except Exception:                                     # noqa: BLE001
        pass
    return {"status": "present", "value": v}


def evaluate_market(pos: Mapping[str, Any], cost: Mapping[str, Any], *,
                    bbo: Optional[Mapping[str, Any]],
                    depth: Optional[Mapping[str, Any]],
                    orders: Optional[Mapping[str, Any]] = None,
                    markouts: Iterable = (), sizing: Optional[Mapping] = None,
                    pair_cap: Any = None, cause: Iterable[str] = ("manual",),
                    slug: str = "", lane: str = "sports",
                    cfg: Optional[Mapping[str, D]] = None,
                    context: Optional[Mapping[str, Any]] = None,
                    bbo_age_s: Optional[float] = None,
                    market_status: Optional[str] = "open",
                    game_state: Any = None,
                    reward_state: Optional[str] = None,
                    depth_why: Optional[str] = None,
                    bbo_why: Optional[str] = None
                    ) -> Dict[str, Any]:
    """THE one input path for the live hook and the tape replay: the
    market's memory as the live loop holds it (top-of-book bbo, top depth,
    own orders {id: {side, px, qty, filled, open, action}}, markouts) plus
    the engine's sizing/caps -> evaluate(). Every input is TYPED (present /
    missing + reason / legitimate zero); a missing input is never read as
    0: every alternative but HOLD is then rejected as missing_input:<name>
    and HOLD is reported as hold_kind=missing_input, not economic."""
    c = dict(config({}))
    c.update(cfg or {})
    miss: List[str] = []
    bid = (bbo or {}).get("bid")
    ask = (bbo or {}).get("ask")
    if bid is None or ask is None:
        miss.append("bbo")
    max_age = float(_d(c.get("max_bbo_age_s"), "30"))
    stale = bbo_age_s is not None and bbo_age_s > max_age
    if stale:
        miss.append("fresh_bbo")
    dp = depth or {}
    bq, aq = dp.get("bid_qty"), dp.get("ask_qty")
    if bq is None or aq is None:
        miss.append("depth")
    book = {} if "bbo" in miss else book_from_yes(
        [(bid, bq if bq is not None else 0)],
        [(ask, aq if aq is not None else 0)])
    pend = [{"side": o["side"], "px": o["px"],
             "qty": D(str(o["qty"])) - D(str(o.get("filled") or 0)),
             "action": o.get("action") or "BUY"}
            for o in (orders or {}).values() if o.get("open")]
    sz = dict(sizing or {})
    if sz.get("base_qty") is None:
        miss.append("base_qty")
    for cp in sz.get("caps") or ():
        if cp.get("room") is None:
            miss.append(str(cp.get("name")))
    held = [_d(pos.get(s_), 0) for s_ in PO.SIDES]
    avg = {s_: (str(_d(cost.get(s_), 0) / _d(pos.get(s_)))
                if _d(pos.get(s_), 0) > 0 else None) for s_ in PO.SIDES}
    inputs = {
        "bid": _typed(bid, bbo_why or "no_bbo"),
        "ask": _typed(ask, bbo_why or "no_bbo"),
        "bbo_age_s": _typed(bbo_age_s, "source_has_no_timestamp"),
        "depth_bid_qty": _typed(bq, depth_why or "no_depth_source"),
        "depth_ask_qty": _typed(aq, depth_why or "no_depth_source"),
        "base_qty": _typed(sz.get("base_qty"), "no_sizing"),
        "caps": {str(cp.get("name")): _typed(
            cp.get("room"), cp.get("why") or "unreadable")
                 for cp in sz.get("caps") or ()},
        "pos_yes": _typed(pos.get("YES")), "pos_no": _typed(pos.get("NO")),
        "avg_cost_yes": _typed(avg["YES"], "no_position"),
        "avg_cost_no": _typed(avg["NO"], "no_position"),
        "resting_orders": {"status": "present" if pend else "zero",
                           "value": len(pend)},
        "fee_theta": _typed(c.get("theta")),
        "reward_state": {"status": "missing" if reward_state is None or
                         str(reward_state).startswith("missing")
                         else "present", "value": reward_state},
        "game_state": {"status": "missing" if game_state is None
                       else "present", "value": game_state},
        "market_status": {"status": "missing" if market_status is None
                          else "present", "value": market_status}}
    blocked = None
    if market_status not in (None, "open"):
        blocked = "risk:market_%s" % market_status
    ctx = dict(context or {})
    ctx["missing"] = list(miss)
    rec = evaluate(pos, cost, book=book, pending=pend, cause=cause,
                   lane=lane, slug=slug, cfg=c,
                   adverse_learned=learned_adverse(
                       markouts or (), min_n=c["markout_min_n"]),
                   grow_qty=sz.get("base_qty"), sell_qty=max(held),
                   pair_cap=pair_cap, sizing=sz, context=ctx,
                   missing_inputs=[m for m in miss if m != "base_qty"
                                   and m not in [str(cp.get("name")) for cp
                                                 in sz.get("caps") or ()]],
                   blocked_by=blocked)
    rec["missing_inputs"] = sorted(set(rec["missing_inputs"]) | set(miss))
    rec["inputs"] = inputs
    # one precise reason per missing input (RC3)
    why = {}
    for m in rec["missing_inputs"]:
        if m in ("bbo",):
            why[m] = bbo_why or "no_bbo"
        elif m == "depth":
            why[m] = depth_why or "no_depth_source"
        elif m == "fresh_bbo":
            why[m] = "bbo_age_s>%s" % c.get("max_bbo_age_s")
        elif m in inputs["caps"]:
            why[m] = inputs["caps"][m].get("reason") or "unreadable"
        elif m == "reward":
            why[m] = str(reward_state)
    if why:
        rec["missing_why"] = why
    return rec


def book_from_yes(bids: Iterable, asks: Iterable) -> Dict[str, Any]:
    """Both sides from a YES-quoted book: NO bids = 1 - YES asks, NO asks
    = 1 - YES bids (same quantities)."""
    yb = [(_d(p), _d(q, 0)) for p, q in bids or ()]
    ya = [(_d(p), _d(q, 0)) for p, q in asks or ()]
    return {"YES": {"bids": yb, "asks": ya},
            "NO": {"bids": [(ONE - p, q) for p, q in ya],
                   "asks": [(ONE - p, q) for p, q in yb]}}


# ------------------------------------------------------ crypto / btc5m API

def btc5m_completion_shadow(pos: Mapping[str, Any], cost: Mapping[str, Any],
                            *, book: Mapping[str, Any], pending: Iterable = (),
                            cause: str = "decision", slug: str = "",
                            env: Mapping[str, str] = os.environ,
                            **kw: Any) -> Optional[Dict[str, Any]]:
    """For src/l5_btc5m_runner.py completion decisions: the same record,
    lane='crypto', or None when PMUS_L5_HYBRID_SHADOW_BTC5M is off. Never
    raises (an error becomes a record with `error`)."""
    if not btc5m_on(env):
        return None
    try:
        return evaluate(pos, cost, book=book, pending=pending,
                        cause=[cause], lane="crypto", slug=slug,
                        cfg=config(env), **kw)
    except Exception as exc:                              # noqa: BLE001
        return {"kind": KIND, "lane": "crypto", "slug": slug,
                "error": repr(exc)[:200], "shadow_only": True}


def now() -> float:
    return time.time()
