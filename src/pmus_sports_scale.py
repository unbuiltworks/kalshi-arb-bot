"""Scaling the sports trading-first controller to 8 / 16 / 32 markets.

EVERYTHING HERE IS DEFAULT OFF. No limit is read from anywhere but the
engine's existing ones, none is changed, and the engine's own gates
(final gate, loss stops, per-market / campaign / unpaired ceilings, account
limit, tracked ceiling) stay the last word on every order: this module can
only WITHHOLD an opening bid, release a completely flat market that has
nothing resting, or re-price an opening INSIDE the limits the engine then
re-checks. Completions are never touched.

PMUS_RN1_SCALE=1            dynamic allocation
  * SCORE  expected fill rate x edge per market (pure, `score`): in-play
    state, how far our 2c-under-fair bid sits from the US touch, US spread
    and touch depth, the international lead, recent US touch moves, time
    remaining. Measured constants: analysis/l5/sports/SCALING_20261129.md.
  * TIERS  a tracked market is RESTING (it may hold an opening bid),
    ARMED (flat, nothing resting: watched on the public websocket /
    gateway, zero signed requests) or INVENTORY (it holds contracts and
    works its completion). An ARMED market is not released by the 120 s
    idle rule; it is released -- at no signed cost, it has no order -- only
    for a waiting candidate that scores higher by a margin. A market with
    a resting opening bid is released only by the existing rotation rule
    (PMUS_RN1_SLOT_ROTATE); a market with inventory never is.
  * RESTING-EXPOSURE BUDGET  the campaign loss stop counts every resting
    bid, and the aggregate unpaired ceiling counts what they could become.
    With many markets the first few to bid would use all of that room.
    `rest_allocation` chooses WHICH markets may rest opening bids: the
    room is min(stop + book worst case, unpaired ceiling - unpaired held)
    x PMUS_RN1_SCALE_REST_FRACTION, markets are ranked by score per dollar
    of worst-case resting exposure, a market already resting keeps its
    place unless a challenger beats it by PMUS_RN1_SCALE_REST_MARGIN.

PMUS_RN1_TF_INSIDE=1        event-driven inside quote (trading-first only)
  The live opening rests one tick BEHIND the US touch and only while that
  price is 2c under the conservative fair, i.e. it waits for the US price
  to fall onto it. When the international book has moved so that
  floor_to_tick(conservative fair - required edge) is AT OR INSIDE the US
  touch, the bid is placed there instead (never at or through the ask):
  the first resting bid at a level the US book has not yet reached, with
  the full required edge, floored to the market's own tick (quarter-cent
  NFL books included). Otherwise nothing changes. The required edge, the
  settled-band test, the weakening filter and every cap are unchanged.

PMUS_RN1_PAIR_REOPEN=1      replenishment after a completed pair
  The side that has just completed a pair waits REFILL_COOLDOWN_S before it
  may open again. That cooldown is an adverse-selection control for a side
  that was just hit while UNPAIRED inventory is building; once the pair is
  locked the position is flat in risk terms. With the flag a balanced
  market's refill cooldown is PMUS_RN1_PAIR_REOPEN_COOLDOWN_S (default 0)
  instead; an unbalanced market keeps the full cooldown.
"""
from __future__ import annotations

import math
import os
import time
from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional, Tuple

ONE, ZERO = D(1), D(0)


def _f(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


ON = os.getenv("PMUS_RN1_SCALE", "0").strip() == "1"
REST_FRACTION = D(os.getenv("PMUS_RN1_SCALE_REST_FRACTION", "0.9"))
REST_MARGIN = _f("PMUS_RN1_SCALE_REST_MARGIN", "0.25")
REALLOC_S = _f("PMUS_RN1_SCALE_REALLOC_S", "5")
ARMED_MIN_HOLD_S = _f("PMUS_RN1_SCALE_ARMED_MIN_HOLD_S", "60")
ARMED_MARGIN = _f("PMUS_RN1_SCALE_ARMED_MARGIN", "0.25")
ARMED_RELEASES_PER_PASS = int(_f("PMUS_RN1_SCALE_RELEASES_PER_PASS", "4"))
ARMED_BACKOFF_S = _f("PMUS_RN1_SCALE_ARMED_BACKOFF_S", "120")
INSIDE = os.getenv("PMUS_RN1_TF_INSIDE", "0").strip() == "1"
INSIDE_MAX_TICKS = int(_f("PMUS_RN1_TF_INSIDE_MAX_TICKS", "4"))
PAIR_REOPEN = os.getenv("PMUS_RN1_PAIR_REOPEN", "0").strip() == "1"
PAIR_REOPEN_COOLDOWN_S = _f("PMUS_RN1_PAIR_REOPEN_COOLDOWN_S", "0")

# ---- score constants (MEASURED on the 21 / 28 Nov tapes and the lifetime
# heartbeat phases; see SCALING_20261129.md section 2 -- relative weights,
# not probabilities)
LIVE_MULT = 15.0            # in-play vs pre-game fills per resting hour
GAP_DECAY = 1.1             # per tick behind the touch: exp(-GAP_DECAY*gap)
DEPTH_REF = 2000.0          # contracts at the touch where the factor is 1/2
SPREAD_REF_TICKS = 2.0
MOVES_REF_PER_MIN = 2.0
LATE_RAMP_S = 600.0


# ------------------------------------------------------------------ score
def score(f: Mapping[str, Any]) -> Optional[float]:
    """Expected fill rate x edge, in arbitrary units (higher is better).
    `f`: live (bool), gap_ticks (how far behind the touch the bid that
    keeps the required edge would rest; <= 0 = at or inside the touch),
    edge_usd (edge of that bid vs the fair), spread_ticks, touch_depth
    (contracts, optional), lead_usd (US mid richer than the international
    fair for our side: the US price is expected to come to us),
    moves_per_min (recent US touch changes), remaining_s (optional).
    None when the edge or the gap is unknown (an unknown never outranks a
    known)."""
    try:
        gap = f.get("gap_ticks")
        edge = f.get("edge_usd")
        if gap is None or edge is None:
            return None
        gap = max(0.0, float(gap))
        edge = float(edge)
        if edge <= 0:
            return 0.0
        rate = math.exp(-GAP_DECAY * gap)
        rate *= LIVE_MULT if f.get("live") else 1.0
        sp = f.get("spread_ticks")
        if sp is not None and gap > 0:
            # a wide dead spread: the touch does not come down to a bid
            # resting behind it
            rate *= SPREAD_REF_TICKS / max(SPREAD_REF_TICKS, float(sp))
        dp = f.get("touch_depth")
        if dp is not None and gap > 0:
            rate *= DEPTH_REF / (DEPTH_REF + max(0.0, float(dp)))
        lead = f.get("lead_usd")
        if lead is not None:
            rate *= 1.0 + min(3.0, max(0.0, float(lead)) / 0.01)
        mv = f.get("moves_per_min")
        if mv is not None:
            rate *= 0.5 + min(2.5, max(0.0, float(mv)) / MOVES_REF_PER_MIN)
        rem = f.get("remaining_s")
        if rem is not None:
            rate *= max(0.0, min(1.0, float(rem) / LATE_RAMP_S))
        return rate * edge
    except Exception:                                     # noqa: BLE001
        return None


def assign_slots(scores: Mapping[str, Optional[float]], n: int,
                 pinned: Any = ()) -> List[str]:
    """The n markets that hold a slot: every pinned market (inventory or a
    resting order: never displaced here), then the best scores. Unknown
    scores come last, in name order (deterministic)."""
    pinned = [s for s in pinned]
    rest = sorted((s for s in scores if s not in pinned),
                  key=lambda s: (scores[s] is None,
                                 -(scores[s] or 0.0), s))
    return (pinned + rest)[:max(n, len(pinned))]


# ------------------------------------------------- resting-exposure budget
def rest_room(stop: Any, book_worst: Any, unpaired_cap: Any,
              unpaired_now: Any, fraction: Any = None) -> D:
    """Dollars of worst-case RESTING exposure the allocator may hand out:
    the smaller of the loss-stop room (stop + book worst case; unlimited
    when the stop is off) and the aggregate unpaired room, times the
    fraction. Never negative."""
    fr = REST_FRACTION if fraction is None else D(str(fraction))
    rooms = [D(str(unpaired_cap)) - D(str(unpaired_now))]
    if D(str(stop)) > 0:
        rooms.append(D(str(stop)) + D(str(book_worst)))
    return max(ZERO, min(rooms) * fr)


def rest_allocation(cands: List[Mapping[str, Any]], room: Any,
                    margin: Optional[float] = None) -> Dict[str, Any]:
    """Which markets may rest opening bids. `cands`: {slug, cost (worst-
    case dollars its wanted opening bids add), score, resting (bool: it
    already has an opening bid resting)}. Ranked by score per dollar; a
    market already resting is ranked as if its score were (1 + margin)
    times larger (hysteresis: no cancel/replace churn for a near tie).
    Greedy under `room`; a market that does not fit is skipped and a
    cheaper one behind it may still fit. Unknown score = last."""
    mg = REST_MARGIN if margin is None else float(margin)
    room = D(str(room))

    def dens(c: Mapping[str, Any]) -> Tuple[int, float, str]:
        sc = c.get("score")
        cost = float(c.get("cost") or 0)
        if sc is None:
            return (1, 0.0, str(c["slug"]))
        v = float(sc) * ((1.0 + mg) if c.get("resting") else 1.0)
        return (0, -(v / cost if cost > 0 else float("inf")),
                str(c["slug"]))
    used = ZERO
    allow, denied = [], []
    for c in sorted(cands, key=dens):
        cost = D(str(c.get("cost") or 0))
        if cost <= 0:
            allow.append(c["slug"])
            continue
        if used + cost <= room:
            used += cost
            allow.append(c["slug"])
        else:
            denied.append(c["slug"])
    return {"allow": allow, "denied": denied, "used": used, "room": room}


# ------------------------------------------------------- inside quoting
def inside_price(side: str, bid: Any, ask: Any, tick: Any, fair_c: Any,
                 need: Any, max_ticks: Optional[int] = None
                 ) -> Optional[D]:
    """PMUS_RN1_TF_INSIDE: the price floor_to_tick(fair_c - need) when it
    is at or inside this side's touch, capped one tick under this side's
    ask and at `max_ticks` above the touch; None when it is behind the
    touch (the ordinary quote applies) or anything is unreadable."""
    try:
        t = D(str(tick))
        b, a = D(str(bid)), D(str(ask))
        touch = b if side == "YES" else ONE - a
        s_ask = a if side == "YES" else ONE - b
        px = ((D(str(fair_c)) - D(str(need))) / t).to_integral_value(
            rounding="ROUND_FLOOR") * t
        if px < touch:
            return None
        mt = INSIDE_MAX_TICKS if max_ticks is None else int(max_ticks)
        px = min(px, s_ask - t, touch + mt * t)
        if px < touch or px <= 0 or px >= s_ask:
            return None
        return px
    except Exception:                                     # noqa: BLE001
        return None


# ------------------------------------------------------------ engine side
def features(e: Any, M: Any, slug: str, bbo: Optional[Mapping[str, Any]],
             tick: Any, now: float) -> Optional[Dict[str, Any]]:
    """Score inputs for one market from what the engine already holds
    (public data only: the websocket top, the read-only fair peek, the
    venue-mid history). None when the fair or the book is unknown."""
    try:
        if not bbo:
            return None
        fair = e.rn1_tf_peek_fair(slug)
        if fair is None:
            return None
        b, a = D(str(bbo["bid"])), D(str(bbo["ask"]))
        t = D(str(tick))
        if not (ZERO < b < a < ONE) or t <= 0:
            return None
        best = None
        for sd, f_side, touch in (("YES", fair, b), ("NO", ONE - fair,
                                                     ONE - a)):
            need = M.RN1_TF_EDGE_USD + (
                M.RN1_TF_DOG_EXTRA_USD if f_side < D("0.5") else ZERO)
            px = ((f_side - need) / t).to_integral_value(
                rounding="ROUND_FLOOR") * t
            px = min(px, touch if INSIDE else touch - t)
            if px <= 0:
                continue
            gap = (touch - px) / t
            row = (float(gap), float(f_side - px), sd,
                   float((b + a) / 2 - fair) * (1 if sd == "YES" else -1))
            if best is None or (row[0], -row[1]) < (best[0], -best[1]):
                best = row
        if best is None:
            return None
        h = [(t_, m_) for t_, m_ in
             (getattr(e, "_vol_hist", {}) or {}).get(slug) or ()
             if now - t_ <= 60.0]
        moves = sum(1 for i in range(1, len(h)) if h[i][1] != h[i - 1][1])
        live = None
        try:
            live = bool(e.event_live(slug))
        except Exception:                                 # noqa: BLE001
            live = None
        return {"gap_ticks": best[0], "edge_usd": best[1], "side": best[2],
                "lead_usd": best[3], "spread_ticks": float((a - b) / t),
                "moves_per_min": float(moves) if h else None,
                "live": bool(live)}
    except Exception:                                     # noqa: BLE001
        return None


def note_intent(e: Any, M: Any, slug: str, mk: Dict[str, Any],
                want: Mapping[str, Any], ladder: list, bbo: Any,
                tick: Any, now: float) -> None:
    """Record what this market's opening bids would add to the worst-case
    resting exposure, and its score, for the allocator."""
    st = getattr(e, "_scale", None)
    if st is None:
        st = e._scale = {"intent": {}, "alloc": None, "alloc_t": -1e18,
                         "denied": 0, "armed_released": 0}
    try:
        _note_intent(e, M, slug, mk, want, ladder, bbo, tick, now, st)
        st.setdefault("intent_err", {}).pop(slug, None)
    except Exception as exc:                              # noqa: BLE001
        # FAIL CLOSED: a market whose cost cannot be computed rests no
        # opening bid (may_rest refuses it) and is charged nothing
        st["intent"].pop(slug, None)
        st.setdefault("intent_err", {})[slug] = \
            "intent:%s" % type(exc).__name__
        st["alloc_t"] = -1e18


def _note_intent(e: Any, M: Any, slug: str, mk: Dict[str, Any],
                 want: Mapping[str, Any], ladder: list, bbo: Any,
                 tick: Any, now: float, st: Dict[str, Any]) -> None:
    from src import pmus_rn1_replica as RN1
    opens = [(sd, D(str(tg["px"])), D(str(tg["qty"])), False)
             for sd, tg in want.items()
             if tg is not None and tg.get("role") != "complete"]
    opens += [(l_["side"], D(str(l_["px"])), D(str(l_["qty"])), False)
              for l_ in ladder if l_.get("role") != "complete"]
    cost = ZERO
    if opens:
        comp = [(sd, D(str(tg["px"])), D(str(tg["qty"])), True)
                for sd, tg in want.items()
                if tg is not None and tg.get("role") == "complete"]
        cost = max(ZERO, RN1.committed(mk["pos"], mk["cost"],
                                       opens + comp)["unmatched"] -
                   RN1.committed(mk["pos"], mk["cost"], comp)["unmatched"])
        # the EXACT valuation (release 1c92611cf, PMUS_RN1_LOSS_STOP_EXACT):
        # where the engine counts a resting bid for all it can take off
        # the worst settlement result, the budget charges the same figure,
        # so it never hands out room the final gate would refuse
        exact = getattr(RN1, "resting_loss_add", None)
        if exact is not None and getattr(M, "RN1_LOSS_STOP_EXACT", False):
            cost = max(cost, exact(mk["pos"], opens))
    f = features(e, M, slug, bbo, tick, now)
    st["intent"][slug] = {"cost": cost, "score": None if f is None
                          else score(f), "t": now, "features": f}


def allocation(e: Any, M: Any, now: float) -> Dict[str, Any]:
    """The current resting allocation (recomputed at most every
    REALLOC_S).

    FAIL CLOSED (owner, 29 Nov): if any input cannot be read or the
    calculation raises or yields no room figure, the allocation allows
    NOTHING (allow = empty set, `error` names the step): every market's
    new opening and extension bids are withheld until a later calculation
    succeeds. Completions, cancels, reconciliation and the release of
    flat markets do not pass through here. The change is logged once
    (scale_error / scale_recovered); an error lasting ERROR_ALARM_S raises
    one SCALE_ERROR event."""
    st = e._scale
    if st["alloc"] is not None and now - st["alloc_t"] < REALLOC_S:
        return st["alloc"]
    step = "book"
    try:
        from src import pmus_pilot_pnl as PP
        markets = e.b.d.get("markets")
        if not isinstance(markets, Mapping):
            raise ValueError("markets unreadable")
        cands = []
        step = "intents"
        for s_, it in list(st["intent"].items()):
            m_ = markets.get(s_)
            if m_ is None or m_.get("done") or now - it["t"] > 120.0:
                st["intent"].pop(s_, None)
                continue
            resting = any(o.get("open") and not M.is_completion_stage(
                o.get("stage")) for o in (m_.get("orders") or {}).values())
            cands.append({"slug": s_, "cost": it["cost"],
                          "score": it["score"], "resting": resting})
        step = "worst_case"
        worst = D(str(_book_worst(PP, markets, e.since)))
        if M.RN1_SOCCER:
            step = "soccer_adjust"
            worst += D(str(_soccer_adjust(e)))
        step = "unpaired"
        unp = D(str(_filled_unmatched(markets, PP, e.since)))
        step = "room"
        room = rest_room(M.PILOT_LOSS_USD, worst,
                         M.RN1.TOTAL_UNMATCHED_USD, unp)
        if room is None or not D(str(room)).is_finite() or \
                not worst.is_finite() or not unp.is_finite():
            raise ValueError("no room figure")
        step = "allocate"
        out = rest_allocation(cands, room)
        out["allow"] = set(out["allow"])
        out["t"] = now
    except Exception as exc:                              # noqa: BLE001
        out = {"allow": set(), "denied": sorted(st["intent"]),
               "room": None, "used": None,
               "error": "%s:%s" % (step, type(exc).__name__), "t": now}
    st["alloc"], st["alloc_t"] = out, now
    _note_error(st, out.get("error"), now)
    return out


ERROR_ALARM_S = _f("PMUS_RN1_SCALE_ERROR_ALARM_S", "120")


def _note_error(st: Dict[str, Any], err: Optional[str], now: float) -> None:
    """Log once per change; one SCALE_ERROR per episode once it has lasted
    ERROR_ALARM_S. Never raises."""
    try:
        from src.pmus_sports_two_sided import log
        prev = st.get("err")
        if err != prev:
            st["err"] = err
            if err is None:
                log("scale_recovered", was=prev, after_s=round(
                    now - st.get("err_since", now), 1),
                    label="the resting allocation computes again: "
                          "opening bids are rationed as normal")
                st["err_since"], st["err_alarmed"] = None, False
            else:
                if prev is None:
                    st["err_since"], st["err_alarmed"] = now, False
                    st["errors"] = st.get("errors", 0) + 1
                log("scale_error", error=err,
                    label="the resting allocation could not be computed: "
                          "ALL new opening and extension bids are "
                          "withheld; completions, cancels and "
                          "reconciliation continue")
        if err is not None and not st.get("err_alarmed") and \
                now - st.get("err_since", now) >= ERROR_ALARM_S:
            st["err_alarmed"] = True
            log("SCALE_ERROR", error=err, lasted_s=round(
                now - st["err_since"], 1), alarm_s=ERROR_ALARM_S,
                label="the resting allocation has failed for this long: "
                      "no market can open or extend until it recovers")
    except Exception:                                     # noqa: BLE001
        pass


def _soccer_adjust(e: Any) -> Any:
    return e.rn1_soccer_book_adjust()


def _book_worst(PP: Any, markets: Mapping[str, Any], since: Any) -> Any:
    return PP.book_worst_case(markets, since)


def _filled_unmatched(markets: Mapping[str, Any], PP: Any,
                      since: Any) -> D:
    from src import pmus_rn1_replica as RN1
    tot = ZERO
    for s_ in PP.pilot_slugs(markets, since):
        m_ = markets[s_]
        if m_.get("settle_px") is None:
            tot += RN1.unmatched_usd(m_["pos"], m_["cost"])
    return tot


def deny_why(e: Any, slug: str) -> str:
    st = getattr(e, "_scale", None) or {}
    if (st.get("alloc") or {}).get("error") or \
            slug in (st.get("intent_err") or {}):
        return "scale_error"
    return "resting_budget"


def may_rest(e: Any, M: Any, slug: str, now: float) -> bool:
    """False = this market's opening bids are withheld by the resting
    budget this pass. FAIL CLOSED: an allocation or intent that could not
    be computed withholds them too (see `allocation`)."""
    try:
        al = allocation(e, M, now)
        ok = al.get("allow") is not None and slug in al["allow"] and \
            slug not in (e._scale.get("intent_err") or {})
    except Exception:                                     # noqa: BLE001
        ok = False
    if not ok:
        e._scale["denied"] += 1
    return ok


WATCH = int(_f("PMUS_RN1_SCALE_WATCH", "16"))
_HOLD_OK = (None, "min_hold", "hold_unknown", "backoff")


def armed_release(e: Any, M: Any, scored: list, log: Any) -> list:
    """Release ARMED markets (flat, nothing resting or in flight) that a
    waiting candidate out-scores by ARMED_MARGIN; at most
    ARMED_RELEASES_PER_PASS. Costs no signed request and cancels nothing.
    Never while new exposure is blocked account-wide. Returns `scored`
    with the candidates that won a place moved to the front. Any error
    returns the list unchanged."""
    try:
        return _armed_release(e, M, scored, log)
    except Exception as exc:                              # noqa: BLE001
        log("SCALE_ERROR", err="%s:%s" % (type(exc).__name__,
                                          str(exc)[:160]))
        return scored


def _armed_release(e: Any, M: Any, scored: list, log: Any) -> list:
    st = getattr(e, "_scale", None)
    if st is None:
        st = e._scale = {"intent": {}, "alloc": None, "alloc_t": -1e18,
                         "denied": 0, "armed_released": 0}
    # follow the first WATCH waiting candidates on the public
    # international feed so their fair (and score) is known next pass
    e._scale_watch = [r[2] for r in scored[:max(0, WATCH)]]
    if not scored:
        return scored
    now = time.time()
    markets = e.b.d.get("markets") or {}
    if len(e.slot_claimants()) < M.MAX_MARKETS and not e.full():
        return scored                         # a slot is free anyway
    if e.rn1_rotate_block():
        return scored                         # nothing new may come in
    armed = []
    for s_, m_ in markets.items():
        if m_.get("done") or M.CR.is_crypto_market(s_, m_):
            continue
        if e.rn1_rotate_holder_why(s_, m_, now) not in _HOLD_OK:
            continue                          # inventory, order, in flight
        if any(o.get("open") for o in (m_.get("orders") or {}).values()):
            continue                          # resting: rotation's job
        since = float(m_.get("slot_since") or now)
        if now - since < ARMED_MIN_HOLD_S:
            continue
        # compared on the inputs a waiting candidate also has (its recent
        # touch moves are not known), so neither side is favoured
        f_ = (st["intent"].get(s_) or {}).get("features")
        sc = None if f_ is None else score(dict(f_, moves_per_min=None))
        armed.append((sc if sc is not None else -1.0, s_))
    if not armed:
        return scored
    armed.sort()
    cs = []
    for r in scored:
        s_ = r[2]
        m_ = markets.get(s_) or {}
        if now < float(m_.get("scale_backoff_until") or 0):
            continue
        q_ = (getattr(e, "_tf_listing_quotes", None) or {}).get(s_)
        if q_ is None:
            continue
        f = features(e, M, s_, {"bid": q_[0], "ask": q_[1]},
                     D(str((getattr(e.v, "spec", lambda _s: None)(s_) or
                            {}).get("tick") or "0.01")), now)
        sc = None if f is None else score(dict(f, moves_per_min=None))
        if sc is not None:
            cs.append((sc, s_))
    cs.sort(reverse=True)
    n = 0
    won = []
    for (a_sc, a_slug), (c_sc, c_slug) in zip(armed, cs):
        if n >= ARMED_RELEASES_PER_PASS:
            break
        if c_sc <= 0 or c_sc <= max(a_sc, 0.0) * (1.0 + ARMED_MARGIN):
            break                             # sorted: no later pair passes
        won.append(c_slug)
        mk = markets[a_slug]
        mk["done"] = True
        mk["released_flat"] = now
        mk["scale_backoff_until"] = now + ARMED_BACKOFF_S
        mk.pop("idle_since", None)
        mk.pop("slot_since", None)
        st["intent"].pop(a_slug, None)
        st["armed_released"] += 1
        n += 1
        log("SCALE_RELEASED", slug=a_slug, score=round(a_sc, 6),
            for_score=round(c_sc, 6), reselectable=M.RN1_RESELECT,
            label="armed market (flat, nothing resting) released for a "
                  "waiting candidate with a better fill-rate x edge "
                  "score; no order was cancelled and no signed request "
                  "made")
    if n:
        e.b.save()
        st["alloc_t"] = -1e18
        return [r for w in won for r in scored if r[2] == w] + \
            [r for r in scored if r[2] not in won]
    return scored


def report(e: Any) -> Dict[str, Any]:
    st = getattr(e, "_scale", None) or {}
    al = st.get("alloc") or {}
    return {"on": ON, "inside": INSIDE, "pair_reopen": PAIR_REOPEN,
            "rest_room_usd": None if al.get("room") is None
            else str(al["room"]),
            "rest_used_usd": None if al.get("used") is None
            else str(al["used"]),
            "rest_allowed": None if al.get("allow") is None
            else len(al["allow"]),
            "rest_denied_now": len(al.get("denied") or ()),
            "denied_total": st.get("denied", 0),
            "armed_released": st.get("armed_released", 0),
            "error": al.get("error"),
            "error_s": None if not st.get("err_since") or not
            al.get("error") else round(
                al.get("t", 0) - st["err_since"], 1),
            "errors": st.get("errors", 0),
            "intent_errors": dict(st.get("intent_err") or {}),
            "fail_closed": bool(al.get("error")),
            "label": "allocation: which markets may rest opening bids "
                     "under the loss stop and the unpaired ceiling; the "
                     "engine's own gates still judge every order"}
