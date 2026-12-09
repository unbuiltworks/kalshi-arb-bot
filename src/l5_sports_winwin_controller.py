"""Sports Win-Win controller (SHADOW ONLY, default OFF). Issue #251.

Flag: PMUS_SPORTS_WINWIN_CONTROLLER=1 (default OFF). Even when on, the
sports engine only LOGS the decision inside its L5_HYBRID_SHADOW record
(field "winwin_controller"); nothing here places, cancels or amends an
order, and this module imports no venue / transport / order code (AST
test in tests/test_l5_sports_winwin_controller.py).

THE QUESTION (CLAUDE.md, canonical): given the market state, inventory and
outstanding orders, which next action (side, price, size, or no action)
most improves the settlement payoff vector net of all costs, within the
authorized risk limits?

PAYOFF VECTOR. Two settlement states (YES, NO). With all-in booked cost
C = cost_yes + cost_no (fees included), P&L(YES) = pos_yes - C and
P&L(NO) = pos_no - C. Outstanding orders may each fill 0..remaining; since
the payoff is linear in each fill, the worst case is at an all-or-nothing
corner, so every corner is enumerated (exact up to MAX_EXACT orders; beyond
that, per-side aggregated corners, still a valid bound because orders on
one side move the vector in the same direction). The candidate itself is
evaluated at 0 fill, partial and full fill (maker) or at its executable
quantity (taker: visible depth at or better than its limit only).

DECISION per candidate (side, px, qty, maker|taker):
  role COMPLETE  buys the short side (the worse outcome) up to the
                 equalising quantity. Kept only if the worst-case floor,
                 fees included, strictly rises. Any excess over the
                 equalising quantity is re-judged as an ADD of that side.
  role OPEN      flat market: passed to the engine's own gates
                 (DEFER_TO_ENGINE) when no fair band is given; with a fair
                 band it must have non-negative conservative EV.
  role EXTEND    same-side add at or above the held average: kept within
                 the risk limits (asymmetric inventory is allowed; no
                 forced pairing).
  role AVG_DOWN  same-side add on the heavy side BELOW the held average.
                 Explicitly guarded: refused unless a conservative fair
                 band is supplied AND score = conservative EV
                 + risk_weight * (floor_after - floor_before) > min_gain
                 AND every risk limit holds. No fair -> refused
                 (avgdown_unproven). This is the historical loss cause.
Risk limits (all checked on the worst outstanding-fill corner):
  max_market_usd (all-in cost incl. outstanding), max_loss_usd (worst floor
  may not go below -max_loss_usd), max_imbalance (|pos_yes - pos_no|).
  These defaults are research placeholders, NOT authorized limits.
Settlement semantics (merged from dev/l5-winwin-sports, l5_winwin_decide):
  only 'binary' is evaluated. Sports moneylines settle to the winner or, on
  a postponement, to the last fair price (older markets 50-50): a convex
  combination of the binary states, so the binary vector bounds the floor.
  Any other semantics (grouped soccer markets, spread/total/prop lines)
  fails closed: HOLD, every candidate REFUSED (unsupported_semantics).
Outstanding orders flagged "uncertain" (reserved, unacknowledged) are
  treated exactly like open orders: each may fill 0..qty (worst corner).
Rewards: credited_reward_usd is reported as a separate labelled line and
never enters a score; uncredited / projected rewards are not accepted.

Unpaired caps (src/l5_sports_unpaired_caps.py, PMUS_SPORTS_UNPAIRED_CAPS,
  default OFF): decide/evaluate accept unpaired_policy (None = unchanged
  behaviour) and clamp every non-COMPLETE part to the category cap.

No accumulation rule here is established by settled evidence.
"""
from __future__ import annotations

import itertools
import os
from decimal import Decimal as D, ROUND_DOWN
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

SIDES = ("YES", "NO")
ZERO, ONE = D(0), D(1)
MAX_EXACT = 8
SUPPORTED_SEMANTICS = ("binary",)
FLAG = "PMUS_SPORTS_WINWIN_CONTROLLER"
LABEL = ("SHADOW decision: payoff vector under each settlement from booked "
         "all-in cost; not a fill, not realized")
DEFAULTS: Dict[str, Any] = {
    "taker_theta": "0.0695",   # gross API taker fee coefficient (no rebate)
    "maker_theta": "0",        # account below maker tier: no fee, no rebate
    "max_market_usd": "10",
    "max_loss_usd": "2",
    "max_imbalance": "20",
    "risk_weight": "1",
    "min_gain": "0",
    "min_ev_per_contract": "0",
    "qty_step": "0.01",
    "tick": "0.01",
}


def enabled(env: Mapping[str, str] = os.environ) -> bool:
    return (env.get(FLAG) or "0").strip().lower() in ("1", "true", "yes", "on")


def config(env: Mapping[str, str] = os.environ) -> Dict[str, D]:
    out = {}
    for k, v in DEFAULTS.items():
        raw = (env.get("PMUS_SPORTS_WINWIN_" + k.upper()) or "").strip()
        try:
            out[k] = D(raw) if raw else D(v)
        except Exception:                                 # noqa: BLE001
            out[k] = D(v)
        if not out[k].is_finite() or out[k] < 0:
            out[k] = D(v)
    return out


def _d(v: Any) -> D:
    return v if isinstance(v, D) else D(str(v if v is not None else 0))


def other(s: str) -> str:
    return "NO" if s == "YES" else "YES"


def fee(px: D, qty: D, taker: bool, cfg: Mapping[str, D]) -> D:
    th = cfg["taker_theta"] if taker else cfg["maker_theta"]
    return (th * qty * px * (ONE - px)).quantize(D("0.0001"))


def vector(pos: Mapping[str, Any], cost: Mapping[str, Any]) -> Dict[str, D]:
    c = _d(cost.get("YES")) + _d(cost.get("NO"))
    return {s: _d(pos.get(s)) - c for s in SIDES}


def _add(pos, cost, side, px, qty, f):
    p = {s: _d(pos.get(s)) for s in SIDES}
    c = {s: _d(cost.get(s)) for s in SIDES}
    p[side] += qty
    c[side] += qty * px + f
    return p, c


def _corners(outstanding: Sequence[Mapping[str, Any]]) -> List[List[tuple]]:
    """Every all-or-nothing fill corner of the outstanding orders, as lists
    of (side, px, qty)."""
    legs = [(o["side"], _d(o["px"]), _d(o["qty"])) for o in outstanding
            if _d(o.get("qty")) > 0]
    if len(legs) > MAX_EXACT:            # aggregate per side (still a bound)
        agg = []
        for s in SIDES:
            q = sum((l[2] for l in legs if l[0] == s), ZERO)
            if q > 0:
                usd = sum((l[1] * l[2] for l in legs if l[0] == s), ZERO)
                agg.append((s, usd / q, q))
        legs = agg
    out = []
    for mask in itertools.product((0, 1), repeat=len(legs)):
        out.append([l for l, m in zip(legs, mask) if m])
    return out


def _legs(outstanding: Sequence[Mapping[str, Any]]) -> List[tuple]:
    """The legs `_corners` enumerates (same filter, same per-side
    aggregation beyond MAX_EXACT), without the 2**n expansion."""
    legs = [(o["side"], _d(o["px"]), _d(o["qty"])) for o in outstanding
            if _d(o.get("qty")) > 0]
    if len(legs) > MAX_EXACT:
        agg = []
        for s in SIDES:
            q = sum((l[2] for l in legs if l[0] == s), ZERO)
            if q > 0:
                usd = sum((l[1] * l[2] for l in legs if l[0] == s), ZERO)
                agg.append((s, usd / q, q))
        legs = agg
    return legs


def _corner_state(pos, cost, corner, cfg):
    p, c = dict(pos), dict(cost)
    for s, px, q in corner:
        p, c = _add(p, c, s, px, q, fee(px, q, False, cfg))
    return p, c


def worst_case(pos, cost, outstanding, cfg) -> Dict[str, Any]:
    """Same result as `worst_case_enumerated` without visiting 2**n corners
    (PURE PERFORMANCE, dev/l5-latency-bench; equivalence-tested).

    The payoff is additive per leg, so each extreme is reached at a corner
    chosen leg by leg: floor for settlement s takes exactly the legs whose
    own contribution to outcome s is negative; cost exposure takes every
    leg; imbalance is extreme with all YES legs or all NO legs. Each extreme
    corner is then evaluated with the original arithmetic, and ties are
    resolved toward the corner `itertools.product` visits first (the one
    the enumerating min()/max() returns), so values AND Decimal
    representations are identical."""
    legs = _legs(outstanding)
    n = len(legs)
    if n <= 2:              # <= 4 corners: enumeration is cheaper
        return worst_case_enumerated(pos, cost, outstanding, cfg)
    fees = [fee(px, q, False, cfg) for _, px, q in legs]

    def masks_floor(s):
        # contribution of leg i to outcome s: q*[side==s] - (q*px + fee)
        neg, zero = [], []
        for i, (sd, px, q) in enumerate(legs):
            v = (q if sd == s else ZERO) - (q * px + fees[i])
            neg.append(v < 0)
            zero.append(v == 0)
        return neg, zero

    def ev(mask):
        return _corner_state(pos, cost, [l for l, m in zip(legs, mask) if m],
                             cfg)

    # FLOOR. Enumeration order: itertools.product((0,1), repeat=n) is
    # lexicographic with leg 0 most significant. Among corners attaining the
    # minimum, legs with zero contribution are free; the first visited sets
    # them to 0. With ties between the two settlement states, the first
    # corner in lexicographic order wins; min() keeps the first minimum.
    best = None
    for s in SIDES:
        neg, _ = masks_floor(s)
        p, c = ev(neg)
        f = vector(p, c)[s]
        key = tuple(int(x) for x in neg)
        if best is None or f < best[0] or (f == best[0] and key < best[1]):
            best = (f, key, s)
    # The enumerated min() returns min(v.values()) of the first minimal
    # corner; recompute that corner exactly as the original did.
    p, c = ev([bool(x) for x in best[1]])
    floor = min(vector(p, c).values())
    # USD: cost never falls when a leg is added (px, qty, fee >= 0 here),
    # so the all-filled corner is maximal; max() keeps the first maximum,
    # which is the first corner whose cost equals it.
    usd_corner = [q * px + fees[i] > 0 for i, (_, px, q) in enumerate(legs)]
    p, c = ev(usd_corner)
    usd = max(ZERO, _d(c.get("YES")) + _d(c.get("NO")))
    # IMBALANCE: |d + Y - N| is maximal at all-YES or all-NO.
    cands = []
    for mask in ([sd == "YES" for sd, _, _ in legs],
                 [sd == "NO" for sd, _, _ in legs]):
        p, c = ev(mask)
        cands.append((tuple(int(x) for x in mask),
                      abs(_d(p.get("YES")) - _d(p.get("NO")))))
    imb = ZERO
    for _, v in sorted(cands):
        imb = max(imb, v)
    return {"floor": floor, "usd": usd, "imbalance": imb}


def worst_case_enumerated(pos, cost, outstanding, cfg) -> Dict[str, Any]:
    """Worst floor, worst cost exposure and worst imbalance over every
    outstanding-fill corner (outstanding orders are maker: maker fee)."""
    floor, usd, imb = None, ZERO, ZERO
    for corner in _corners(outstanding):
        p, c = dict(pos), dict(cost)
        for s, px, q in corner:
            p, c = _add(p, c, s, px, q, fee(px, q, False, cfg))
        v = vector(p, c)
        f = min(v.values())
        floor = f if floor is None else min(floor, f)
        usd = max(usd, _d(c.get("YES")) + _d(c.get("NO")))
        imb = max(imb, abs(_d(p.get("YES")) - _d(p.get("NO"))))
    return {"floor": floor, "usd": usd, "imbalance": imb}


def classify(pos, cost, side: str, px: D) -> str:
    py, pn = _d(pos.get("YES")), _d(pos.get("NO"))
    if py + pn == 0:
        return "OPEN"
    v = vector(pos, cost)
    if v[side] < v[other(side)]:
        return "COMPLETE"
    held = _d(pos.get(side))
    if held > 0 and px < _d(cost.get(side)) / held:
        return "AVG_DOWN"
    return "EXTEND"


def equalising_qty(pos, cost, side: str, px: D, taker: bool, cfg) -> D:
    """Contracts of `side` at px that bring its outcome up to the other's
    (fee per contract included; floored to the quantity step)."""
    v = vector(pos, cost)
    gap = v[other(side)] - v[side]
    if gap <= 0:
        return ZERO
    # buying q of side raises v[side] by q*(1-px) - f and lowers v[other]
    # by q*px + f; equal when q = gap / 1 (fee is symmetric in both)
    q = gap
    step = cfg["qty_step"]
    return (q / step).to_integral_value(rounding=ROUND_DOWN) * step


def _ev(side: str, px: D, qty: D, f: D, fair) -> Optional[D]:
    if fair is None:
        return None
    lo, hi = _d(fair[0]), _d(fair[1])
    worth = lo if side == "YES" else ONE - hi        # side's least favourable
    return qty * (worth - px) - f


def _executable(cand, book) -> D:
    """Taker: visible depth at or better than the limit. Maker: its qty
    (fill uncertain, judged at every corner)."""
    q = _d(cand["qty"])
    if not cand.get("taker"):
        return q
    asks = ((book or {}).get(cand["side"]) or {}).get("asks") or ()
    vis = sum((_d(a[1]) for a in asks if _d(a[0]) <= _d(cand["px"])), ZERO)
    return min(q, vis)


def evaluate(pos, cost, cand: Mapping[str, Any], *, outstanding=(),
             book=None, fair=None, cfg=None, unpaired_policy=None,
             sport: Optional[str] = None) -> Dict[str, Any]:
    """Judge ONE candidate BUY. Returns the kept quantity (0 = refused),
    its role, reason, and before/after worst-case payoff vectors."""
    cfg = dict(cfg or config({}))
    side, px = cand["side"], _d(cand["px"])
    taker = bool(cand.get("taker"))
    q_req = _d(cand["qty"])
    q = _executable(cand, book)
    before = worst_case(pos, cost, outstanding, cfg)
    role = classify(pos, cost, side, px)
    rec: Dict[str, Any] = {"side": side, "px": str(px), "qty_req": str(q_req),
                           "taker": taker, "role": role,
                           "floor_before": str(before["floor"])}
    if q <= 0:
        rec.update(qty=str(ZERO), decision="REFUSE", reason="not_executable")
        return rec
    if q < q_req:
        rec["depth_limited"] = str(q)
    parts = []
    if role == "COMPLETE":
        eq = equalising_qty(pos, cost, side, px, taker, cfg)
        parts.append(("COMPLETE", min(q, eq)))
        if q > eq:
            parts.append(("EXCESS", q - eq))
    else:
        parts.append((role, q))
    kept, reasons = ZERO, []
    p, c = dict(pos), dict(cost)
    score_total = ZERO
    for prole, pq in parts:
        if pq <= 0:
            continue
        if unpaired_policy is not None and prole != "COMPLETE":
            # PMUS_SPORTS_UNPAIRED_CAPS (default OFF; None when off):
            # category unpaired cap / adaptive shrink. Never limits COMPLETE.
            allow, ur = unpaired_policy.allowed_add(
                sport or "", p, c, side, px, pq)
            if allow < pq:
                rec.setdefault("unpaired_cap", []).append(ur)
                if allow <= 0:
                    reasons.append("%s:%s" % (prole.lower(), ur))
                    break
                pq = allow
        f = fee(px, pq, taker, cfg)
        p2, c2 = _add(p, c, side, px, pq, f)
        aft = worst_case(p2, c2, outstanding, cfg)
        # a maker fill may not happen: the vector must be acceptable at
        # 0 fill (= before) and at full fill (= aft); partials lie between
        dfl = aft["floor"] - worst_case(p, c, outstanding, cfg)["floor"]
        ev = _ev(side, px, pq, f, fair)
        lim = None
        if aft["usd"] > cfg["max_market_usd"]:
            lim = "limit:max_market_usd"
        elif aft["floor"] < -cfg["max_loss_usd"] and dfl < 0:
            lim = "limit:max_loss_usd"
        elif aft["imbalance"] > cfg["max_imbalance"] and \
                aft["imbalance"] > worst_case(p, c, outstanding, cfg)["imbalance"]:
            lim = "limit:max_imbalance"
        r = None
        if prole == "COMPLETE":
            r = "complete:floor_up" if dfl > 0 else "complete:floor_not_up"
            ok = dfl > 0 and lim is None
            score = dfl
        elif prole == "OPEN":
            if ev is None:
                ok, r, score = lim is None, "open:defer_to_engine", ZERO
            else:
                ok = ev >= cfg["min_ev_per_contract"] * pq and lim is None
                r, score = "open:ev", ev
        elif prole == "AVG_DOWN" or (prole == "EXCESS" and classify(
                p, c, side, px) == "AVG_DOWN"):
            if ev is None:
                ok, r, score = False, "avgdown_unproven:no_fair", ZERO
            else:
                score = ev + cfg["risk_weight"] * dfl
                ok = score > cfg["min_gain"] and lim is None
                r = "avgdown:payoff_improves" if ok else "avgdown:payoff_not_improved"
        else:                                     # EXTEND / EXCESS extend
            score = (ev if ev is not None else ZERO) + cfg["risk_weight"] * dfl
            if ev is not None and ev < cfg["min_ev_per_contract"] * pq:
                ok, r = False, "extend:negative_ev"
            else:
                ok, r = lim is None, "extend:within_limits"
        if lim and not ok:
            r = lim
        reasons.append("%s:%s" % (prole.lower(), r))
        if not ok:
            break
        kept += pq
        score_total += score
        p, c = p2, c2
    aft = worst_case(p, c, outstanding, cfg)
    rec.update(qty=str(kept), decision=("KEEP" if kept == q_req else
                                        "SHRINK" if kept > 0 else "REFUSE"),
               reason=";".join(reasons), score=str(score_total),
               floor_after=str(aft["floor"]),
               vector_after={k: str(v) for k, v in vector(p, c).items()})
    return rec


def candidates_from_book(pos, cost, book, clip, cfg) -> List[Dict[str, Any]]:
    """Maker at each side's best bid and taker at each side's best ask."""
    out = []
    for s in SIDES:
        b = ((book or {}).get(s) or {})
        if b.get("bids"):
            out.append({"side": s, "px": max(_d(x[0]) for x in b["bids"]),
                        "qty": clip, "taker": False})
        if b.get("asks"):
            out.append({"side": s, "px": min(_d(x[0]) for x in b["asks"]),
                        "qty": clip, "taker": True})
    return out


def decide(pos, cost, *, outstanding=(), book=None, fair=None,
           candidates: Optional[Iterable[Mapping[str, Any]]] = None,
           clip: Any = "1", credited_reward_usd: Any = None,
           cfg=None, semantics: str = "binary", unpaired_policy=None,
           sport: Optional[str] = None) -> Dict[str, Any]:
    """Best action (or HOLD) among the candidates. Ranking: highest score
    among KEEP/SHRINK; ties and nothing positive -> HOLD. Openings deferred
    to the engine never outrank HOLD on their own."""
    cfg = dict(cfg or config({}))
    cands = list(candidates) if candidates is not None else \
        candidates_from_book(pos, cost, book, _d(clip), cfg)
    if semantics in SUPPORTED_SEMANTICS:
        evals = [evaluate(pos, cost, c_, outstanding=outstanding, book=book,
                          fair=fair, cfg=cfg, unpaired_policy=unpaired_policy,
                          sport=sport) for c_ in cands]
    else:                                 # fail closed: nothing evaluated
        evals = [{"side": c_["side"], "px": str(_d(c_["px"])),
                  "qty": "0", "decision": "REFUSE", "score": "0",
                  "reason": "unsupported_semantics:%s" % semantics}
                 for c_ in cands]
    best = None
    for e in evals:
        if e["decision"] == "REFUSE" or D(e["score"]) <= 0:
            continue
        if best is None or D(e["score"]) > D(best["score"]):
            best = e
    now = worst_case(pos, cost, outstanding, cfg)
    return {"label": LABEL, "shadow_only": True, "semantics": semantics,
            "fair_band": (None if fair is None
                          else [str(_d(fair[0])), str(_d(fair[1]))]),
            "action": "HOLD" if best is None else "BUY",
            "chosen": best, "alternatives": evals,
            "floor_now": str(now["floor"]),
            "vector_now": {k: str(v) for k, v in vector(pos, cost).items()},
            "reward_credited_usd_separate": (None if credited_reward_usd is None
                                             else str(_d(credited_reward_usd))),
            "reward_in_score": False}
