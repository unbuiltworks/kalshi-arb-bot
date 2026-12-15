"""BTC5m EVENT-DRIVEN EXECUTION ("EDX", 2026-12-15). EVERY SWITCH DEFAULT OFF.

WHY. Live 2026-12-15 (campaign 02:10-04:10Z, and 1405z): the loop steps every
~5-6 s and at a window's open the BTC5m book moves several ticks a second.
Opening post-only legs were refused before send by the pre-send refresh
(PRESEND_TOUCH_MOVED / PRESEND_WOULD_CROSS): 29 refused against 35 sent. In
the refused opening steps the decision-to-STEP-log time was 1.2-1.4 s with
NO POST in it (MEASURED, STEP `decision_utc` vs `utc`): that is the time the
step spends between pricing an order and checking it again just before the
POST -- per leg the account read (open orders + positions, two signed reads
through the process's token bucket), the claim, the reservation and the
ledger write -- and the book moved in it. Waking sooner cannot fix that gap
on its own; pricing LAST can.

THREE SWITCHES (exact spelling ON; anything else, or unset: nothing changes,
no state is created and no extra call is made):

* ``L5_BTC5M_EVENT_DRIVEN_EXEC=ON`` -- the wait between loop bodies becomes
  event driven. EVERY WAKE RUNS THE WHOLE, UNCHANGED LOOP BODY (health tick,
  `gates()` with both halts and account risk, the public record, the
  verified authenticated quote, `Btc5mExecutor.step` with its signed poll and
  everything `_place` enforces: approval, per-class submission budgets,
  claims, reservations, order caps, exposure, pair cost, post-only, the
  pre-send refresh). A wake is taken on, and only on:

    - RETRY: the previous body had a stale-book pre-send refusal and the
      authenticated top of book has changed since;
    - OWN_SIDE_BOOK: an order of ours rests in this market and the top on its
      own side moved (UP: the bid; DOWN: the UP ask), or the far side reached
      its price (CROSS_OWN_PRICE: a fill is possible; only the poll books it);
    - OPENING_BOOK: nothing of ours has been placed in this window yet, we
      hold no order in it, it is the first OPEN_PHASE_S seconds, and the top
      (prices or market state) changed;
    - ORDER_EVENT: the private order stream handed over an update for an
      order WE OWN. A HINT ONLY: it starts the reconciliation body sooner;
      the body's signed poll is what books a fill. Nothing here records a
      fill, a cancel or an inventory change.
  Size-only updates and sequence counters never wake.

  BOUNDS. No wake sooner than ``L5_BTC5M_EDX_MIN_GAP_S`` (default 0.25 s,
  floor 0.1 s, never above STEP_S) after the previous body ENDED; at most
  ``L5_BTC5M_EDX_MAX_PER_WINDOW`` event-triggered bodies per window (default
  40, ceiling 120); none while the process's read limiter is in a 429
  cool-off or holds fewer tokens than the body's signed reads need (one per
  open order of ours + the placement's account reads), so an event body
  never queues behind the limiter -- the event waits for the refill instead
  (READ_BUDGET), and the limiter itself still paces every request; none in
  the last LAST_INTERVAL_S before the stop; none after the gates refused
  (until the next cadence body); none while the ledger is halted or any open
  order of ours is UNCERTAIN or has no venue id. With no event the next body
  runs where the original wait would have ended (STEP_S, or the configured
  L5_BTC5M_STEP_PERIOD_S): the cadence is a floor on reconciliation, never
  removed. While ON this wait replaces L5_BTC5M_EVENT_WAKEUP, OWN_FILL_WAKE,
  L5_BTC5M_EVENT_LOOP and L5_BTC5M_STALE_REFUSAL_RECOMPUTE (none of them is
  consulted), so two wait policies never stack.

BASELINE. Built on L5_BTC5M_PREDECISION_ACCOUNT_READ=ON (branch
dev/l5-btc5m-submission-regression, merged here): with it on, the account
rows are read by the runner BEFORE the book, and the prefetch below is
skipped (never read twice); LATE_DECISION then only re-reads the book after
the executor's poll, which that fix leaves between book read and decision.

* ``L5_BTC5M_EDX_LATE_DECISION=ON`` -- inside `Btc5mExecutor.step`, after the
  signed poll and before the pure decision: (1) when we hold no open order in
  the market and L5_BTC5M_STEP_ACCOUNT_SNAPSHOT=1, the account rows are read
  NOW (the same `account_exposure` read `_place` makes; its step snapshot then
  serves the placements, under that flag's unchanged rules: venue rows at most
  3 s old, our own ledger recomputed on every call, a failed read never
  cached); (2) then the decision book is rebuilt from the authenticated
  socket (in-memory, no request) through the SAME `verified_auth_quote` /
  `auth_priced_book` / `step_book` the loop uses. If the fresh quote does not
  verify, the step keeps the book the loop verified (the original behaviour)
  and says so. Prices are never changed after the decision; the pre-send
  refresh still compares against the book the decision used.

* ``L5_BTC5M_PREOPEN_PREP=ON`` -- the window's opening: (1) the first body
  is held (in-memory slices, no request) until the authenticated book is
  verified tradable, at most STEP_S, so the first decision is not spent on a
  BOOK_UNUSABLE step followed by a whole wait; (2) for the opening step (no
  order of ours in the market has ever had a venue id this window) the
  account read is taken BEFORE the decision and reused by both opening legs
  (the STEP_ACCOUNT_SNAPSHOT rules, armed for that step only), and the book is
  rebuilt after it, as in LATE_DECISION. Nothing is sent before the market is
  tradable and verified, nothing is pre-signed, no claim or reservation is
  taken before the decision.

* ``L5_BTC5M_EDX_TIMING=ON`` (log only; also on with any switch above):
  MEASURED local-clock stage stamps in the STEP line's ``edx`` key.

LABELS. Everything this module writes is MEASURED on the process's own clock
(the virtual clock in simulation, where the report labels it SIMULATED).
"""
from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

ENV = "L5_BTC5M_EVENT_DRIVEN_EXEC"
LATE_ENV = "L5_BTC5M_EDX_LATE_DECISION"
PREOPEN_ENV = "L5_BTC5M_PREOPEN_PREP"
TIMING_ENV = "L5_BTC5M_EDX_TIMING"
MIN_GAP_ENV = "L5_BTC5M_EDX_MIN_GAP_S"
MAX_PER_WINDOW_ENV = "L5_BTC5M_EDX_MAX_PER_WINDOW"

MIN_GAP_DEFAULT_S = 0.25
MIN_GAP_FLOOR_S = 0.1
MAX_PER_WINDOW_DEFAULT = 40
MAX_PER_WINDOW_CEILING = 120
SLICE_S = 0.02
OPEN_PHASE_S = 60.0
LAST_INTERVAL_S = 1.0
#: signed reads a placement's account check makes (open orders + positions)
ACCOUNT_READS = 2
LABEL = "MEASURED"

STALE_WHYS = frozenset(("PRESEND_TOUCH_MOVED", "PRESEND_WOULD_CROSS",
                        "PRESEND_SIBLING_STALE"))

T_RETRY, T_OWN_SIDE, T_CROSS, T_OPENING, T_ORDER, T_CADENCE, T_STOP = (
    "RETRY", "OWN_SIDE_BOOK", "CROSS_OWN_PRICE", "OPENING_BOOK",
    "ORDER_EVENT", "CADENCE", "STOP")
#: holds that drop the pending event (the cadence body covers it)
DROP_HOLDS = frozenset(("GATES_REFUSED", "WINDOW_CAP", "LAST_INTERVAL",
                        "LEDGER_HALTED", "LEDGER_UNREADABLE",
                        "ORDER_STATE_UNKNOWN"))


def _on(env: str) -> bool:
    return (os.environ.get(env) or "").strip() == "ON"


def on() -> bool:
    return _on(ENV)


def late_on() -> bool:
    return _on(LATE_ENV)


def preopen_on() -> bool:
    return _on(PREOPEN_ENV)


def timing_on() -> bool:
    return _on(TIMING_ENV) or on() or late_on() or preopen_on()


def any_on() -> bool:
    return on() or late_on() or preopen_on() or _on(TIMING_ENV)


def _num(env: str) -> Optional[float]:
    raw = (os.environ.get(env) or "").strip()
    try:
        v = float(raw)
    except ValueError:
        return None
    return v if v == v else None


def config(step_s: float = 5.0) -> Dict[str, Any]:
    """The bounds in force. Unreadable values keep the default; nothing can
    be configured below its floor or above its ceiling."""
    g = _num(MIN_GAP_ENV)
    g = MIN_GAP_DEFAULT_S if g is None else g
    g = min(float(step_s), max(MIN_GAP_FLOOR_S, g))
    raw = (os.environ.get(MAX_PER_WINDOW_ENV) or "").strip()
    cap = int(raw) if raw.isdigit() else MAX_PER_WINDOW_DEFAULT
    return {"min_gap_s": g, "max_per_window": min(cap, MAX_PER_WINDOW_CEILING),
            "slice_s": SLICE_S, "open_phase_s": OPEN_PHASE_S,
            "last_interval_s": LAST_INTERVAL_S, "step_s": float(step_s)}


# ------------------------------------------------------------ in-process reads

def top_signature(sess: Any) -> Optional[Tuple[str, str, str]]:
    """(bid, ask, market state) the authenticated socket ALREADY holds for
    this market. In-process; None when there is no book."""
    try:
        bk = vars(sess.t).get("ws_book")
        snap = None if bk is None else bk.snapshot(sess.market)
    except Exception:                                          # noqa: BLE001
        return None
    if not isinstance(snap, Mapping):
        return None
    return (str(snap.get("bid")), str(snap.get("ask")),
            str(snap.get("market_state")))


def _dec(v: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(v))
    except Exception:                                          # noqa: BLE001
        return None
    return d if d.is_finite() else None


def _limiter(sess: Any) -> Any:
    try:
        return vars(sess.t).get("limiter")
    except Exception:                                          # noqa: BLE001
        return None


def read_budget(sess: Any) -> Dict[str, Any]:
    """Tokens the read limiter holds NOW, without taking one, and whether it
    is cooling off after a 429. Unknown when there is no limiter."""
    lim = _limiter(sess)
    if lim is None:
        return {"known": False}
    try:
        now = lim._now()
        tok = min(float(lim.burst),
                  float(lim.tokens) + (now - float(lim.last_t)) * float(lim.rps))
        return {"known": True, "tokens": round(tok, 3),
                "cooloff": now < float(lim.cool_until)}
    except Exception:                                          # noqa: BLE001
        return {"known": False}


def _market_rows(sess: Any) -> List[Mapping[str, Any]]:
    """Our open orders in this market (raises when the ledger cannot say)."""
    live = sess.ex.live_orders()
    if not isinstance(live, Mapping):
        raise ValueError("ledger unreadable")
    return [r for r in live.values()
            if isinstance(r, Mapping) and r.get("market") == sess.market]


def reads_needed(n_open: int, flat: bool) -> int:
    """Signed reads an event body may make before its first POST: the poll
    of each open order, and the account read of a placement (two legs at a
    flat opening read twice unless the step snapshot serves the second)."""
    from src import l5_btc5m_execution as X
    acct = ACCOUNT_READS
    if flat and not (X.step_account_snapshot_on() or preopen_on()
                     or X.predecision_account_on()):
        acct *= 2
    return int(n_open) + acct


# ------------------------------------------------------------ window state

def begin(sess: Any, step_s: float = 5.0) -> None:
    """Before a window's first body. Off: nothing, and nothing is asked of
    `sess`."""
    if not any_on():
        if _state(sess) is not None:
            sess._edx = None
        return None
    sess._edx = {
        "cfg": config(step_s), "on": on(), "late": late_on(),
        "preopen": preopen_on(), "n": 0, "bodies": 0, "cadence": 0,
        "triggers": {}, "held": {}, "detected": 0, "retry": False,
        "blocked": False, "placed": 0, "last_end": None, "top": None,
        "events_seen": len(vars(sess).get("_wake_order_events") or ()),
        "event_to_body_s": [], "last": None, "t_body": None,
        "preopen_hold": None, "presend_refused": 0, "sent": 0}
    return None


def _state(sess: Any) -> Optional[Dict[str, Any]]:
    try:
        return vars(sess).get("_edx")
    except Exception:                                          # noqa: BLE001
        return None


def _rep_counts(rep: Any) -> Tuple[int, int, bool]:
    """(placed, stale pre-send refusals, any refusal that is NOT stale)."""
    if not isinstance(rep, Mapping):
        return 0, 0, False
    placed = len(rep.get("placed") or ())
    ab = [a for a in rep.get("presend_aborted") or () if isinstance(a, Mapping)]
    stale = sum(1 for a in ab if a.get("why") in STALE_WHYS)
    return placed, stale, any(a.get("why") not in STALE_WHYS for a in ab)


def _owned_event(sess: Any, st: Dict[str, Any]) -> bool:
    events = vars(sess).get("_wake_order_events") or ()
    n = len(events)
    hit = False
    for item in list(events)[st["events_seen"]:n]:
        try:
            if sess.ex.owns_venue_order_id(item[0]):
                hit = True
            else:
                st["held"]["UNOWNED_ORDER_EVENT"] = st["held"].get(
                    "UNOWNED_ORDER_EVENT", 0) + 1
        except Exception:                                      # noqa: BLE001
            continue
    st["events_seen"] = n
    return hit


def relevant(sess: Any, st: Dict[str, Any], old: Any, new: Any,
             t_in_window: float) -> Optional[str]:
    """Why this top-of-book change concerns us, or None."""
    if new is None or new == old:
        return None
    if st["retry"]:
        return T_RETRY
    try:
        rows = _market_rows(sess)
    except Exception:                                          # noqa: BLE001
        return None
    ob = (None, None, None) if old is None else old
    nb, na = _dec(new[0]), _dec(new[1])
    if rows:
        for r in rows:
            px = _dec(r.get("price"))
            side = str(r.get("side"))
            if side == "UP":
                if new[0] != ob[0]:
                    return T_OWN_SIDE
                if px is not None and na is not None and na <= px:
                    return T_CROSS
            elif side == "DOWN":
                if new[1] != ob[1]:
                    return T_OWN_SIDE
                if px is not None and nb is not None and Decimal(1) - nb <= px:
                    return T_CROSS
        return None
    if st["placed"] == 0 and t_in_window < st["cfg"]["open_phase_s"]:
        return T_OPENING
    return None


def hold_reason(sess: Any, st: Dict[str, Any], now: float,
                stop_at: float) -> Optional[str]:
    """Why an event body may not start now, or None. Every doubt is a no."""
    cfg = st["cfg"]
    if st["blocked"]:
        return "GATES_REFUSED"
    if st["n"] >= cfg["max_per_window"]:
        return "WINDOW_CAP"
    if stop_at - now < cfg["last_interval_s"]:
        return "LAST_INTERVAL"
    try:
        if sess.ex.halted_reason:
            return "LEDGER_HALTED"
        rows = _market_rows(sess)
        live = sess.ex.live_orders()
    except Exception:                                          # noqa: BLE001
        return "LEDGER_UNREADABLE"
    from src import l5_btc5m_execution as X
    for r in live.values():
        if not isinstance(r, Mapping):
            return "LEDGER_UNREADABLE"
        if r.get("state") == X.UNCERTAIN or not r.get("venue_order_id"):
            return "ORDER_STATE_UNKNOWN"
    if now - (st["last_end"] or now) < cfg["min_gap_s"]:
        return "MIN_GAP"
    rb = read_budget(sess)
    if rb.get("known"):
        if rb["cooloff"]:
            return "READ_BUDGET"
        if rb["tokens"] < reads_needed(len(rows), not rows):
            return "READ_BUDGET"
    return None


def _hold(st: Dict[str, Any], why: str) -> None:
    st["held"][why] = st["held"].get(why, 0) + 1


def wait(sess: Any, stop_at: float, wait_s: float, g: Any = None,
         rep: Any = None, drain: Optional[Callable[[Any], Any]] = None,
         ws_t: float = 0.0) -> None:
    """Between two loop bodies (EDX ON). Returns None: the next body is a
    full reconciliation body, now (an event) or at the cadence deadline."""
    st = _state(sess)
    now = sess.clock()
    st["last_end"] = now
    placed, stale, _other = _rep_counts(rep)
    st["placed"] += placed
    st["sent"] += placed
    st["presend_refused"] += stale
    if stale:
        st["retry"] = True
    elif placed:
        st["retry"] = False
    st["blocked"] = not (isinstance(g, Mapping) and g.get("ok"))
    deadline = now + max(0.0, min(float(wait_s), stop_at - now))
    #: the top the last decision saw (moves DURING the body count), else now
    dtop = vars(sess).get("_edx_decision_top")
    st["top"] = dtop if dtop is not None else top_signature(sess)
    sess._edx_decision_top = None
    pending: Optional[str] = None
    t_event: Optional[float] = None
    held_logged: set = set()
    reason = T_CADENCE
    skip_sleep = False
    if stale:
        #: the refusal itself says the book moved since the decision
        pending, t_event, skip_sleep = T_RETRY, now, True
        st["detected"] += 1
    while True:
        now = sess.clock()
        if now >= deadline:
            reason = T_CADENCE if now < stop_at else T_STOP
            break
        if not skip_sleep:
            sess.sleep(min(SLICE_S, deadline - now))
            now = sess.clock()
            if now >= deadline:
                reason = T_CADENCE if now < stop_at else T_STOP
                break
        skip_sleep = False
        if drain is not None:
            try:
                drain(sess)
            except Exception:                                  # noqa: BLE001
                pass
        top = top_signature(sess)
        if pending is None:
            if _owned_event(sess, st):
                pending = T_ORDER
            elif top is not None and top != st["top"]:
                pending = relevant(sess, st, st["top"], top, now - ws_t)
            if pending is not None:
                t_event = now
                st["detected"] += 1
                held_logged = set()
        if top is not None:
            st["top"] = top
        if pending is None:
            continue
        why = hold_reason(sess, st, now, stop_at)
        if why is None:
            reason = pending
            st["n"] += 1
            break
        if why not in held_logged:
            _hold(st, why)
            held_logged.add(why)
        if why in DROP_HOLDS:
            pending, t_event = None, None
    if reason in (T_CADENCE, T_STOP):
        st["cadence"] += 1
        st["last"] = {"trigger": reason, "waited_s": round(
            sess.clock() - st["last_end"], 3)}
    else:
        st["triggers"][reason] = st["triggers"].get(reason, 0) + 1
        e2b = round(sess.clock() - t_event, 3) if t_event is not None else None
        if e2b is not None:
            st["event_to_body_s"].append(e2b)
        st["last"] = {"trigger": reason, "n": st["n"],
                      "event_to_body_s": e2b,
                      "waited_s": round(sess.clock() - st["last_end"], 3)}
    st["bodies"] += 1
    st["t_body"] = sess.clock()
    return None


def hold_until_tradable(sess: Any, max_s: float,
                        verified: Callable[[], bool]) -> None:
    """PREOPEN_PREP: before the window's first body, wait (in-memory slices,
    no request) until `verified()` says the authenticated book is verified
    tradable, at most `max_s`. Records how long it held."""
    st = _state(sess)
    t0 = sess.clock()
    ok = False
    while True:
        try:
            ok = bool(verified())
        except Exception:                                      # noqa: BLE001
            ok = False
        if ok or sess.clock() - t0 >= max_s:
            break
        sess.sleep(min(SLICE_S, max(0.0, t0 + max_s - sess.clock())))
    if st is not None:
        st["preopen_hold"] = {"held_s": round(sess.clock() - t0, 3),
                              "verified": ok}


def _pct(v: List[float], p: float) -> Optional[float]:
    if not v:
        return None
    s = sorted(v)
    k = (len(s) - 1) * p / 100.0
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 3)


def step_fields(sess: Any, rep: Any) -> Dict[str, Any]:
    """The STEP line's `edx` key. Absent with every switch off."""
    st = _state(sess)
    if st is None:
        return {}
    out: Dict[str, Any] = {"label": LABEL, "clock": "LOCAL"}
    if st.get("last") is not None:
        out["wake"] = dict(st["last"])
    if st.get("preopen_hold") is not None and st["bodies"] == 0:
        out["preopen_hold"] = dict(st["preopen_hold"])
    if isinstance(rep, Mapping) and isinstance(rep.get("edx"), Mapping):
        out["exec"] = dict(rep["edx"])
    rb = read_budget(sess)
    if rb.get("known"):
        out["read_tokens_after"] = rb.get("tokens")
    return {"edx": out}


def end(sess: Any) -> Optional[Dict[str, Any]]:
    """One summary per window. Off: nothing."""
    st = _state(sess)
    if st is None:
        return None
    doc = {"label": LABEL, "config": dict(st["cfg"]),
           "switches": {"event_driven": st["on"], "late_decision": st["late"],
                        "preopen_prep": st["preopen"]},
           "bodies": st["bodies"], "event_bodies": st["n"],
           "cadence_bodies": st["cadence"], "events_detected": st["detected"],
           "triggers": dict(st["triggers"]), "held": dict(st["held"]),
           "event_to_body_s": {"n": len(st["event_to_body_s"]),
                               "p50": _pct(st["event_to_body_s"], 50),
                               "p95": _pct(st["event_to_body_s"], 95),
                               "max": _pct(st["event_to_body_s"], 100)},
           "placed": st["sent"], "presend_stale_refusals": st["presend_refused"],
           "preopen_hold": st["preopen_hold"]}
    sess._log("L5_BTC5M_EDX_SUMMARY", doc)
    sess._edx = None
    return doc


# ------------------------------------------------------------ executor side

def executor_mode(ex: Any, market: str) -> Optional[Dict[str, Any]]:
    """What LATE_DECISION / PREOPEN_PREP do in THIS executor step, or None
    (both off, or neither applies): one env read each when unset."""
    late, pre = late_on(), preopen_on()
    if not (late or pre):
        return None
    try:
        rows = [r for r in ex._ledger["orders"].values()
                if isinstance(r, Mapping) and r.get("market") == market]
        from src import l5_btc5m_execution as X
        flat = not any(r.get("state") in X.OPEN for r in rows)
        opening = pre and not any(r.get("venue_order_id") for r in rows)
    except Exception:                                          # noqa: BLE001
        return None
    if not late and not opening:
        return None
    return {"late": late, "opening": opening, "flat": flat}


def late_decision(ex: Any, market: str, book: Any, report: Dict[str, Any],
                  mode: Mapping[str, Any]) -> Any:
    """Slow reads first, then the freshest verified book. Returns the book
    the decision is to be taken on (the given one when no fresh book
    verifies). Never raises."""
    from src import l5_btc5m_execution as X
    rec: Dict[str, Any] = {"label": LABEL, "mode": dict(mode)}
    t0 = _t(ex)
    try:
        snap = X.step_account_snapshot_on()
        if X.predecision_account_on():
            #: L5_BTC5M_PREDECISION_ACCOUNT_READ already read the account
            #: rows before the loop read its book (the baseline fix); no
            #: second read here -- only the book is re-read below
            rec["prefetch"] = {"skipped": "PREDECISION_ACCOUNT_READ"}
        elif mode.get("flat") and (snap or mode.get("opening")):
            if mode.get("opening") and not snap:
                #: the STEP_ACCOUNT_SNAPSHOT rules, for this step only
                ex._edx_snap_force = True
                ex._step_acct_armed = True
            acct = ex.account_exposure()
            rec["prefetch"] = {"unknown": bool(acct.get("unknown")),
                               "reason": acct.get("unknown_reason"),
                               "rows_source": acct.get("rows_source", "VENUE")}
        t1 = _t(ex)
        fn = vars(ex).get("edx_book_fn")
        if callable(fn):
            fresh = fn()
            if isinstance(fresh, Mapping) and fresh.get("ok") is True \
                    and isinstance(fresh.get("book"), Mapping):
                ob = book if isinstance(book, Mapping) else {}
                rec["late_book"] = {
                    "used": True,
                    "moved": (str(ob.get("bid")) != str(fresh["book"].get("bid"))
                              or str(ob.get("ask")) != str(fresh["book"].get("ask"))),
                    "bid_before": _s(ob.get("bid")),
                    "ask_before": _s(ob.get("ask")),
                    "bid": _s(fresh["book"].get("bid")),
                    "ask": _s(fresh["book"].get("ask"))}
                book = dict(fresh["book"])
            else:
                rec["late_book"] = {"used": False, "reason": (
                    fresh.get("reason") if isinstance(fresh, Mapping)
                    else "UNREADABLE")}
        else:
            rec["late_book"] = {"used": False, "reason": "NOT_WIRED"}
        if t0 is not None and t1 is not None:
            rec["prefetch_s"] = round(t1 - t0, 3)
    except Exception as exc:                                   # noqa: BLE001
        rec["error"] = type(exc).__name__
    report["edx"] = dict(report.get("edx") or {}, **rec)
    return book


def _s(v: Any) -> Any:
    return None if v is None else str(v)


def _t(ex: Any) -> Optional[float]:
    try:
        n = ex._now()
        return None if n is None else n.timestamp()
    except Exception:                                          # noqa: BLE001
        return None


def note_stage(ex: Any, report: Dict[str, Any], stage: str) -> None:
    """TIMING (log only): a MEASURED stamp on the executor's clock."""
    t = _t(ex)
    if t is None:
        return
    tm = report.setdefault("edx", {}).setdefault("t", {})
    if stage in ("presend", "post"):
        tm.setdefault(stage, []).append(round(t, 3))
    else:
        tm[stage] = round(t, 3)
