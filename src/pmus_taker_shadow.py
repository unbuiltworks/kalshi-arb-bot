"""SELECTIVE MAKER/TAKER SHADOW DECISION (2 Dec 2026). DEFAULT OFF, LOG ONLY.

With PMUS_BEST_BID_TAKER_SHADOW=1 the favourite simple profile's best-bid
pass computes, per side, whether CROSSING the spread would have been
justified at this instant, and logs one TAKER_SHADOW line with the whole
breakdown. NOTHING IS EVER SENT: this module has no order path, imports no
venue client, makes no network call, and reads only the pass's own
in-memory state (the book the engine already holds, the fair band the pass
already computed, the market's own inventory). ALLOW_TAKER / taker
authorisation flags are neither read nor written here.

THE QUESTION, per side per pass:

  taker EV / contract = fresh conservative fair
                        - walk of displayed ask levels (avg price)
                        - documented taker fee, per fill, banker's-rounded
                          to the cent (src/pmus_fees; can be $0.00)
                        - adverse-selection allowance (ASSUMED parameter)
                        - inventory-risk term = lambda x marginal worst-case
                          unpaired dollars per contract under the existing
                          caps (RN1.committed; lambda ASSUMED, negative when
                          the cross pairs held inventory)

  maker EV / contract = the admission net of the resting maker price (the
                        production inequality's own number) x a fill
                        probability that is a PLACEHOLDER, labelled ASSUMED

  verdict: CROSS_JUSTIFIED only when the fair is eligible, size is
  executable, taker EV >= the minimum edge and taker EV > maker EV.

Eligibility of the fair: the band's own age AND every confirming source's
age must be KNOWN (unknown => UNEVALUABLE, never eligible) and within the
max age; the band width (hi - lo) must be within the max width.

Executable size = min(clip, the largest quantity the per-market spend and
unpaired caps allow at the walk price, displayed depth). When the book
holds the touch only, the walk stops at the touch and the deeper walk is
marked UNEVALUABLE. No book / a stale or mismatched book => UNEVALUABLE.

Every money figure here is a SHADOW ESTIMATE: not submitted, not filled,
not realized. The 70% API taker rebate is never counted.
"""
from __future__ import annotations

import os
from decimal import ROUND_DOWN, Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, \
    Tuple

from src import pmus_fees as FEES

ONE = D(1)
STEP = D("0.01")


def _env_d(name: str, default: str) -> D:
    try:
        v = D(str(os.getenv(name, default)).strip())
        return v if v.is_finite() else D(default)
    except Exception:                                     # noqa: BLE001
        return D(default)


#: the one switch (default OFF): with it unset nothing below is reached
ON = os.getenv("PMUS_BEST_BID_TAKER_SHADOW", "0").strip() == "1"
#: fair band age ceiling (s); MIN-POR 2 Dec: 4.4-4.6 s fairs were stale
MAX_FAIR_AGE_S = _env_d("PMUS_BEST_BID_TAKER_SHADOW_MAX_FAIR_AGE_S", "2")
#: widest band (hi - lo) a cross may be judged on
MAX_BAND = _env_d("PMUS_BEST_BID_TAKER_SHADOW_MAX_BAND", "0.06")
#: adverse-selection allowance per contract (ASSUMED)
AS_USD = _env_d("PMUS_BEST_BID_TAKER_SHADOW_AS_USD", "0.01")
#: price of marginal worst-case unpaired dollars (ASSUMED)
INV_LAMBDA = _env_d("PMUS_BEST_BID_TAKER_SHADOW_INV_LAMBDA", "0.05")
#: maker fill probability over the comparison horizon (ASSUMED placeholder)
MAKER_FILL_P = _env_d("PMUS_BEST_BID_TAKER_SHADOW_MAKER_FILL_P", "0.30")
#: minimum taker EV per contract
MIN_EDGE = _env_d("PMUS_BEST_BID_TAKER_SHADOW_MIN_EDGE", "0.01")
#: oldest in-memory book (s) a walk may use
MAX_BOOK_AGE_S = _env_d("PMUS_BEST_BID_TAKER_SHADOW_MAX_BOOK_AGE_S", "2")
#: an identical line (same verdict / prices / size / EV) is logged again
#: only after this many seconds; the suppressed count rides the next line
REPEAT_S = float(os.getenv("PMUS_BEST_BID_TAKER_SHADOW_REPEAT_S", "10"))

LABEL = ("SHADOW ONLY: no order is sent. Taker fee per the documented "
         "schedule, banker's-rounded per fill; 70% API taker rebate NOT "
         "counted. AS allowance, inventory lambda and maker fill "
         "probability are ASSUMED parameters. Not submitted, not filled, "
         "not realized.")

UNEVALUABLE = "UNEVALUABLE"
INELIGIBLE = "INELIGIBLE"
CROSS = "CROSS_JUSTIFIED"
MAKER = "MAKER_PREFERRED"
NEGATIVE = "TAKER_EV_BELOW_MIN"


def _d(v: Any) -> Optional[D]:
    try:
        x = D(str(v))
        return x if x.is_finite() else None
    except Exception:                                     # noqa: BLE001
        return None


def _s(v: Any) -> Optional[str]:
    return None if v is None else str(v)


# --------------------------------------------------------------- the fair
def fair_check(prob: Optional[Mapping[str, Any]], side: str,
               max_age_s: D = None, max_band: D = None) -> Dict[str, Any]:
    """Eligibility of the band for a cross on `side`. status: OK,
    UNEVALUABLE (no fair / unknown age) or INELIGIBLE (stale / wide)."""
    max_age_s = MAX_FAIR_AGE_S if max_age_s is None else D(str(max_age_s))
    max_band = MAX_BAND if max_band is None else D(str(max_band))
    if prob is None:
        return {"status": UNEVALUABLE, "why": "no_fair"}
    lo, hi, p = _d(prob.get("lo")), _d(prob.get("hi")), _d(prob.get("p"))
    if lo is None or hi is None or p is None:
        return {"status": UNEVALUABLE, "why": "fair_unreadable"}
    fair_c = lo if side == "YES" else ONE - hi
    out: Dict[str, Any] = {
        "source": prob.get("source"), "p": str(p), "lo": str(lo),
        "hi": str(hi), "band": str(hi - lo), "fair_c": str(fair_c),
        "fair_age_s": _s(prob.get("age_s"))}
    ages: Dict[str, Optional[D]] = {
        "band": None if prob.get("age_s") in (None, "")
        else _d(prob.get("age_s"))}
    by = prob.get("by_source")
    used = [str(prob.get("source") or "").split(":", 1)[-1]] + \
        [str(c) for c in (prob.get("confirmed_by") or [])]
    if isinstance(by, Mapping):
        for s in used:
            if s in by:
                r = by.get(s)
                ages[s] = None if not isinstance(r, Mapping) or \
                    r.get("age_s") in (None, "") else _d(r.get("age_s"))
    out["source_ages_s"] = {k: _s(v) for k, v in ages.items()}
    unknown = sorted(k for k, v in ages.items() if v is None)
    if unknown:
        return dict(out, status=UNEVALUABLE,
                    why="fair_age_unknown:" + ",".join(unknown))
    oldest = max(ages.values())
    out["fair_age_max_s"] = str(oldest)
    if oldest > max_age_s:
        return dict(out, status=INELIGIBLE, why="fair_stale")
    if hi - lo > max_band:
        return dict(out, status=INELIGIBLE, why="band_too_wide")
    return dict(out, status="OK", why=None, fair_c_d=fair_c)


# --------------------------------------------------------------- the walk
def walk(levels: Sequence[Tuple[D, D]], want: D, touch_only: bool
         ) -> Dict[str, Any]:
    """Fill up to `want` against `levels` [(px, qty)] cheapest first.
    touch_only: the book holds level 1 only -- the walk cannot go beyond it
    and says so."""
    fills: List[Tuple[D, D]] = []
    left = want
    for px, qty in sorted(levels, key=lambda lv: lv[0]):
        if left <= 0:
            break
        if qty <= 0:
            continue
        take = min(left, qty)
        fills.append((px, take))
        left -= take
    got = sum((q for _p, q in fills), D(0))
    displayed = sum((q for _p, q in levels if q > 0), D(0))
    return {"fills": fills, "qty": got,
            "displayed_qty": displayed,
            "deeper_walk": ("UNEVALUABLE:touch_only" if touch_only and
                            want > displayed else
                            "not_needed" if touch_only else "evaluated")}


def _floor_step(q: D) -> D:
    return (q / STEP).to_integral_value(rounding=ROUND_DOWN) * STEP


# --------------------------------------------------------------- decision
def decide(*, side: str, prob: Optional[Mapping[str, Any]],
           book: Optional[Mapping[str, Any]], clip_qty: Optional[D],
           cap_qty_at: Callable[[D], D], min_qty: D,
           pos: Mapping[str, Any], cost: Mapping[str, Any],
           resting: Sequence[Tuple[str, Any, Any, bool]],
           maker: Optional[Mapping[str, Any]],
           params: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """PURE. One side's crossing decision with the full breakdown.

    book: {'levels': [(px, qty)] for BUYING `side` (cheapest first or
    not), 'touch_only': bool, 'age_s': float|None, 'source': str} or None.
    cap_qty_at(px): the largest quantity the existing per-market spend /
    unpaired caps allow at that price (0 when none).
    maker: the resting alternative {'px', 'net', 'ok'} -- `net` is the
    production admission net at that price."""
    from src import pmus_rn1_replica as RN1
    p = dict(params or {})
    as_usd = D(str(p.get("as_usd", AS_USD)))
    lam = D(str(p.get("inv_lambda", INV_LAMBDA)))
    fill_p = D(str(p.get("maker_fill_p", MAKER_FILL_P)))
    min_edge = D(str(p.get("min_edge", MIN_EDGE)))
    max_book_age = D(str(p.get("max_book_age_s", MAX_BOOK_AGE_S)))
    out: Dict[str, Any] = {
        "side": side, "executed": False,
        "params": {"as_usd": str(as_usd), "inv_lambda": str(lam),
                   "maker_fill_p_ASSUMED": str(fill_p),
                   "min_edge": str(min_edge),
                   "max_fair_age_s": str(p.get("max_fair_age_s",
                                               MAX_FAIR_AGE_S)),
                   "max_band": str(p.get("max_band", MAX_BAND)),
                   "max_book_age_s": str(max_book_age),
                   "fee_theta": str(FEES.taker_theta(p.get("when"))),
                   "api_taker_rebate_counted": False}}
    # the maker alternative (reported whatever happens to the taker leg)
    m_net = _d((maker or {}).get("net"))
    m_ev = None if m_net is None else m_net * fill_p
    out["maker"] = {"px": _s((maker or {}).get("px")),
                    "admission_net": _s(m_net),
                    "admission_ok": (maker or {}).get("ok"),
                    "fill_p_ASSUMED": str(fill_p),
                    "ev_per_contract": _s(m_ev)}
    fc = fair_check(prob, side, p.get("max_fair_age_s"), p.get("max_band"))
    fair_c = fc.pop("fair_c_d", None)
    out["fair"] = fc
    if fc["status"] != "OK":
        return dict(out, verdict=fc["status"], why=fc["why"])
    # the book
    if not book or not book.get("levels"):
        return dict(out, verdict=UNEVALUABLE, why="no_depth")
    age = book.get("age_s")
    out["book"] = {"source": book.get("source"),
                   "age_s": _s(None if age is None else round(age, 3)),
                   "touch_only": bool(book.get("touch_only")),
                   "levels": [[str(a), str(b)] for a, b in book["levels"]]}
    if age is None:
        return dict(out, verdict=UNEVALUABLE, why="book_age_unknown")
    if D(str(age)) > max_book_age:
        return dict(out, verdict=UNEVALUABLE, why="book_stale")
    levels = [(D(str(a)), D(str(b))) for a, b in book["levels"]]
    touch_px = min(a for a, _b in levels)
    # size: clip, caps (at the touch, then again at the walk's worst
    # price), displayed depth
    if clip_qty is None or clip_qty <= 0:
        return dict(out, verdict=INELIGIBLE, why="clip_unavailable")
    cap0 = D(str(cap_qty_at(touch_px)))
    want = min(clip_qty, cap0)
    w = walk(levels, want, bool(book.get("touch_only")))
    worst = max((a for a, _q in w["fills"]), default=touch_px)
    cap1 = D(str(cap_qty_at(worst))) if worst != touch_px else cap0
    qty = _floor_step(min(want, cap1, w["qty"])).quantize(STEP)
    binding = min((("clip", clip_qty), ("caps", min(cap0, cap1)),
                   ("depth", w["displayed_qty"])), key=lambda kv: kv[1])[0]
    if qty != w["qty"]:
        w = walk(levels, qty, bool(book.get("touch_only")))
    out["size"] = {"clip": str(clip_qty), "cap_at_touch": str(cap0),
                   "cap_at_worst": str(cap1),
                   "displayed": str(w["displayed_qty"]),
                   "executable": str(qty), "binding": binding,
                   "deeper_walk": w["deeper_walk"],
                   "caps_modelled": ["per_market_spend", "unpaired",
                                     "rn1_qty", "best_bid_max_qty", "clip"],
                   "caps_not_modelled": ["campaign", "account_limits",
                                         "final_gate"]}
    if qty <= 0 or qty < D(str(min_qty)):
        return dict(out, verdict=INELIGIBLE,
                    why=("inventory_cap_binding" if binding == "caps"
                         else "size_below_min:" + binding))
    # price walk and the documented per-fill fee
    notional = sum((a * q for a, q in w["fills"]), D(0))
    avg = notional / qty
    charges = FEES.taker_fee_order(w["fills"], when=p.get("when"))
    fee_total = sum(charges, D(0))
    fee_raw = sum((FEES.taker_theta(p.get("when")) * q * a * (ONE - a)
                   for a, q in w["fills"]), D(0))
    fee_pc = fee_total / qty
    # marginal worst-case unpaired dollars from this cross, under the caps
    rest = list(resting)
    before = RN1.committed(pos, cost, rest)
    pos2 = {s: D(str(pos.get(s) or 0)) for s in ("YES", "NO")}
    cost2 = {s: D(str(cost.get(s) or 0)) for s in ("YES", "NO")}
    pos2[side] += qty
    cost2[side] += notional
    after = RN1.committed(pos2, cost2, rest)
    d_unm = after["unmatched"] - before["unmatched"]
    risk_pc = lam * d_unm / qty
    ev_pc = fair_c - avg - fee_pc - as_usd - risk_pc
    out["taker"] = {
        "fills": [[str(a), str(q), str(c)]
                  for (a, q), c in zip(w["fills"], charges)],
        "avg_px": str(avg.quantize(D("0.000001"))),
        "touch_px": str(touch_px),
        "slippage_vs_touch": str((avg - touch_px).quantize(D("0.000001"))),
        "fee_total": str(fee_total),
        "fee_unrounded": str(fee_raw.quantize(D("0.000001"))),
        "fee_rounding_effect": str((fee_total - fee_raw).quantize(
            D("0.000001"))),
        "fee_per_contract": str(fee_pc.quantize(D("0.000001"))),
        "as_allowance": str(as_usd),
        "worst_unpaired_before": str(before["unmatched"]),
        "worst_unpaired_after": str(after["unmatched"]),
        "inventory_risk_per_contract": str(risk_pc.quantize(D("0.000001"))),
        "ev_per_contract": str(ev_pc.quantize(D("0.000001"))),
        "ev_total": str((ev_pc * qty).quantize(D("0.000001")))}
    if ev_pc < min_edge:
        return dict(out, verdict=NEGATIVE, why="taker_ev_below_min_edge")
    if m_ev is not None and (maker or {}).get("ok") and m_ev >= ev_pc:
        return dict(out, verdict=MAKER, why="maker_ev_dominates")
    return dict(out, verdict=CROSS, why=None)


# ------------------------------------------------------- engine adapter
def book_for(engine: Any, slug: str, side: str, bbo: Mapping[str, Any],
             now_mono: float) -> Optional[Dict[str, Any]]:
    """The in-memory book for BUYING `side`, or None. NO request is made.

    Order of preference: (1) an engine-provided full ladder
    `engine.taker_shadow_levels(slug)` -> {'bids': [(px, qty)],
    'asks': [(px, qty)], 'age_s': float, 'source': str} (a book tape may
    provide one; duck-typed, optional); (2) the Venue's own cached touch
    depth (`_depth`, filled by the minimum-liquidity gate), read from the
    dict only -- top_depth() is never called here. A cached touch that no
    longer matches this pass's BBO is not used."""
    fn = getattr(engine, "taker_shadow_levels", None)
    if callable(fn):
        try:
            lv = fn(slug)
        except Exception:                                 # noqa: BLE001
            lv = None
        if lv:
            if side == "YES":
                levels = [(D(str(a)), D(str(q))) for a, q in
                          lv.get("asks") or []]
            else:
                levels = [(ONE - D(str(b)), D(str(q))) for b, q in
                          lv.get("bids") or []]
            if levels:
                return {"levels": levels, "touch_only": False,
                        "age_s": lv.get("age_s"),
                        "source": lv.get("source") or "engine_levels"}
    cache = (getattr(getattr(engine, "v", None), "__dict__", {}) or {}
             ).get("_depth") or {}
    hit = cache.get(slug)
    if not hit or not hit[1]:
        return None
    t0, d = hit[0], hit[1]
    try:
        if side == "YES":
            px, q, cur = D(str(d["ask"])), D(str(d["ask_qty"])), \
                D(str(bbo["ask"]))
        else:
            px, q, cur = ONE - D(str(d["bid"])), D(str(d["bid_qty"])), \
                ONE - D(str(bbo["bid"]))
    except Exception:                                     # noqa: BLE001
        return None
    if px != cur:
        return {"levels": [], "touch_only": True, "age_s": None,
                "source": "venue_depth_cache:mismatch"}
    return {"levels": [(px, q)], "touch_only": True,
            "age_s": max(0.0, now_mono - float(t0)),
            "source": "venue_depth_cache"}


def shadow_pass(engine: Any, slug: str, mk: Mapping[str, Any],
                spec: Mapping[str, Any], bbo: Mapping[str, Any],
                prob: Optional[Mapping[str, Any]],
                join: Mapping[str, Mapping[str, Any]],
                touch: Mapping[str, D], now: float,
                log: Callable[..., None],
                clock_mono: Optional[Callable[[], float]] = None) -> None:
    """Log one TAKER_SHADOW line per side (identical repeats throttled).
    Never raises into the pass; never places, cancels or writes the book."""
    import time as _t
    mono = (clock_mono or _t.monotonic)()
    mem = engine.__dict__.setdefault("_taker_shadow", {})
    if len(mem) > 256:
        for k_ in sorted(mem, key=lambda k_: mem[k_][1])[:128]:
            mem.pop(k_, None)
    resting = [(o["side"], D(str(o["px"])),
                D(str(o["qty"])) - D(str(o.get("filled") or "0")), False)
               for o in (mk.get("orders") or {}).values() if o.get("open")]
    for side in ("YES", "NO"):
        try:
            book = book_for(engine, slug, side, bbo, mono)
            if book is not None and book.get("source", "").endswith(
                    ":mismatch"):
                res = {"side": side, "executed": False,
                       "verdict": UNEVALUABLE, "why": "book_touch_mismatch"}
            else:
                cross_px = (min((a for a, _q in book["levels"]),
                                default=None) if book and book.get("levels")
                            else None)
                clip, _cw = engine._bb_clip_qty(
                    cross_px if cross_px is not None else touch[side], spec)

                def cap_at(px: D, _side=side) -> D:
                    return engine.best_bid_qty_frac(
                        mk, _side, px, list(resting),
                        spec.get("min_qty", STEP), clip or D(0))
                res = decide(side=side, prob=prob, book=book,
                             clip_qty=clip, cap_qty_at=cap_at,
                             min_qty=D(str(spec.get("min_qty") or STEP)),
                             pos=mk["pos"], cost=mk["cost"],
                             resting=resting,
                             maker=dict(join.get(side) or {},
                                        px=str(touch[side])))
        except Exception as exc:                          # noqa: BLE001
            res = {"side": side, "executed": False, "verdict": UNEVALUABLE,
                   "why": "shadow_error:%s" % type(exc).__name__}
        key = repr((res.get("verdict"), res.get("why"),
                    (res.get("taker") or {}).get("avg_px"),
                    (res.get("size") or {}).get("executable"),
                    (res.get("taker") or {}).get("ev_per_contract"),
                    (res.get("maker") or {}).get("ev_per_contract")))
        k = (slug, side)
        last = mem.get(k)
        if last is not None and last[0] == key and now - last[1] < REPEAT_S:
            mem[k] = (key, last[1], last[2] + 1)
            continue
        suppressed = 0 if last is None else last[2]
        mem[k] = (key, now, 0)
        log("TAKER_SHADOW", slug=slug, bid=str(bbo.get("bid")),
            ask=str(bbo.get("ask")), repeats_suppressed=suppressed,
            label=LABEL, **res)


def reduce_pass(engine: Any, slug: str, mk: Mapping[str, Any],
                spec: Mapping[str, Any], bbo: Mapping[str, Any],
                prob: Optional[Mapping[str, Any]], side: str, qty: D,
                maker_px: Any, now: float, log: Callable[..., None],
                clock_mono: Optional[Callable[[], float]] = None) -> None:
    """PMUS_EDGE_REDUCE (log only): the TAKER alternative of an edge-driven
    inventory reduction -- crossing to BUY `side` (the side the market
    holds less of; equivalent to selling the held side) for `qty`, judged
    by decide() against the MAKER reduction bid at `maker_px` the engine
    rests instead. One TAKER_SHADOW line (intent "edge_reduce"), identical
    repeats throttled. NOTHING IS SENT; never raises into the pass."""
    import time as _t
    mono = (clock_mono or _t.monotonic)()
    mem = engine.__dict__.setdefault("_taker_shadow", {})
    resting = [(o["side"], D(str(o["px"])),
                D(str(o["qty"])) - D(str(o.get("filled") or "0")), False)
               for o in (mk.get("orders") or {}).values() if o.get("open")]
    try:
        book = book_for(engine, slug, side, bbo, mono)
        if book is not None and str(book.get("source", "")).endswith(
                ":mismatch"):
            res = {"side": side, "executed": False,
                   "verdict": UNEVALUABLE, "why": "book_touch_mismatch"}
        else:
            q = _floor_step(D(str(qty)))

            def cap_at(px: D) -> D:
                return engine.best_bid_qty_frac(
                    mk, side, px, list(resting),
                    spec.get("min_qty", STEP), q)
            res = decide(side=side, prob=prob, book=book, clip_qty=q,
                         cap_qty_at=cap_at,
                         min_qty=D(str(spec.get("min_qty") or STEP)),
                         pos=mk["pos"], cost=mk["cost"], resting=resting,
                         maker={"px": str(maker_px), "ok": True,
                                "net": None})
    except Exception as exc:                              # noqa: BLE001
        res = {"side": side, "executed": False, "verdict": UNEVALUABLE,
               "why": "shadow_error:%s" % type(exc).__name__}
    key = repr(("reduce", res.get("verdict"), res.get("why"),
                (res.get("taker") or {}).get("avg_px"),
                (res.get("size") or {}).get("executable"), str(maker_px)))
    k = (slug, side, "reduce")
    last = mem.get(k)
    if last is not None and last[0] == key and now - last[1] < REPEAT_S:
        mem[k] = (key, last[1], last[2] + 1)
        return
    suppressed = 0 if last is None else last[2]
    mem[k] = (key, now, 0)
    log("TAKER_SHADOW", slug=slug, intent="edge_reduce",
        maker_reduce_px=str(maker_px), bid=str(bbo.get("bid")),
        ask=str(bbo.get("ask")), repeats_suppressed=suppressed,
        label=LABEL, **res)
