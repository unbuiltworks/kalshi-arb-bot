"""BTC5m Campaign 6 execution latency (2026-12-13). EVERY FLAG DEFAULT OFF.

Campaign 4 measured a 5.28 s median loop interval, 95% of it a fixed sleep,
and a cancel-to-replacement cycle of 5.8 s p50 because a replacement was
never placed in the step that confirmed the cancel (0 of 106). This module
holds the three self-contained corrections and the instrumentation that
lets Campaign 6 record the intervals live. Nothing here sends a request,
books a fill or records a cancel.

FLAGS (exact spelling ON, unless a number; unset = behaviour unchanged):

* ``L5_BTC5M_LATENCY_MEASURE=ON``: the executor stamps (local wall clock)
  the decision, each submit's send and ack, each cancel confirmed terminal
  by its exact-id re-read, and takes the venue's own fill time from the
  order row that booked the fill. The STEP line then carries a ``latency``
  object labelled MEASURED with:

    - ``fill_to_decision_s``: venue fill time (venue clock) to our next
      decision (local clock): mixed clocks, see ``clock`` in the record;
    - ``cancel_confirm_to_replace_submit_s``: cancel confirmed terminal by
      re-read to the next submit being sent in that market (local clock);
    - ``decision_to_ack_s``: decision to the venue's submit ack returning
      (local clock); ``decision_to_venue_create_s`` when the ack carries a
      venue createTime (mixed clocks).

* ``L5_BTC5M_EVENT_LOOP=ON``: the wait between loop iterations becomes
  event driven. The next FULL reconciliation step (every gate, the signed
  poll, `Btc5mExecutor.step`, every `_place` check) starts as soon as one
  of these is seen, but never sooner than the minimum interval after the
  previous step started:

    - a private-stream order or fill update for an order we own (HINT
      only: it starts the poll sooner; it never books a fill or a cancel);
    - an own cancel still pending confirmation (so its re-read is sooner);
    - a meaningful book change: the authenticated top-of-book bid or ask
      PRICE moved (size-only updates and sequence counters do not wake);
    - otherwise the bounded heartbeat.

  ``L5_BTC5M_EVENT_LOOP_MIN_INTERVAL_S`` (default 1.0, floor 0.5) is the
  rate limit on decisions; ``L5_BTC5M_EVENT_LOOP_HEARTBEAT_S`` (default
  2.0, within [min interval, STEP_S]) bounds the wait without an event.

* ``L5_BTC5M_SAME_CYCLE_REPLACE=ON``: in the Win-Win seed step, when every
  order this pass asked to cancel is confirmed terminal by its exact-id
  re-read and no fill was booked by those re-reads, the step re-derives the
  whole state (venue-confirmed inventory, every outstanding order) and runs
  the proposal once more in the same cycle, instead of returning and
  waiting a whole step. Placement still goes through `_place`. Any doubt
  (a cancel not yet terminal, a refused cancel, a fill found, a second
  re-entry) keeps the old behaviour: the replacement waits.

* ``L5_BTC5M_REPRICE_MIN_TICKS=<n>`` (1..5; unset/0/unreadable = off):
  a resting Win-Win order is KEPT instead of cancel-and-replace when the
  controller only wants to RAISE its price on the same side by fewer than
  n ticks, for no more than the resting quantity. A lower wanted price
  (the resting order is now too dear) is always repriced: the guard only
  ever keeps the cheaper, already-risk-checked order.
"""
from __future__ import annotations

import datetime as dt
import os
import time
from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional

MEASURE_ENV = "L5_BTC5M_LATENCY_MEASURE"
EVENT_LOOP_ENV = "L5_BTC5M_EVENT_LOOP"
EVENT_LOOP_MIN_INTERVAL_ENV = "L5_BTC5M_EVENT_LOOP_MIN_INTERVAL_S"
EVENT_LOOP_HEARTBEAT_ENV = "L5_BTC5M_EVENT_LOOP_HEARTBEAT_S"
SAME_CYCLE_ENV = "L5_BTC5M_SAME_CYCLE_REPLACE"
REPRICE_MIN_TICKS_ENV = "L5_BTC5M_REPRICE_MIN_TICKS"

MIN_INTERVAL_DEFAULT_S = 1.0
MIN_INTERVAL_FLOOR_S = 0.5
HEARTBEAT_DEFAULT_S = 2.0
SLICE_S = 0.05
REPRICE_MAX_TICKS = 5
TICK = D("0.01")
LABEL = "MEASURED"

WAKE_ORDER_HINT, WAKE_CANCEL_PENDING, WAKE_BOOK, WAKE_HEARTBEAT, WAKE_STOP = (
    "ORDER_HINT", "CANCEL_PENDING", "BOOK_CHANGE", "HEARTBEAT", "STOP")


def _on(env: str) -> bool:
    return (os.environ.get(env) or "").strip() == "ON"


def measure_on() -> bool:
    return _on(MEASURE_ENV)


def event_loop_on() -> bool:
    return _on(EVENT_LOOP_ENV)


def same_cycle_on() -> bool:
    return _on(SAME_CYCLE_ENV)


def reprice_min_ticks() -> int:
    raw = (os.environ.get(REPRICE_MIN_TICKS_ENV) or "").strip()
    if not raw.isdigit():
        return 0
    return min(REPRICE_MAX_TICKS, int(raw))


def _num(env: str) -> Optional[float]:
    raw = (os.environ.get(env) or "").strip()
    try:
        v = float(raw)
    except ValueError:
        return None
    return v if v == v else None


def event_loop_config(step_s: float = 5.0) -> Dict[str, float]:
    """The rate limit and the heartbeat in force; never faster than the
    floor, never slower than the original STEP_S."""
    mi = _num(EVENT_LOOP_MIN_INTERVAL_ENV)
    mi = MIN_INTERVAL_DEFAULT_S if mi is None else mi
    mi = min(step_s, max(MIN_INTERVAL_FLOOR_S, mi))
    hb = _num(EVENT_LOOP_HEARTBEAT_ENV)
    hb = HEARTBEAT_DEFAULT_S if hb is None else hb
    hb = min(step_s, max(mi, hb))
    return {"min_interval_s": mi, "heartbeat_s": hb, "step_s": step_s}


def wall() -> float:
    """Local wall clock (seconds). Patched in tests."""
    return time.time()


# ------------------------------------------------------------ reprice guard

def keep_instead_of_reprice(resting_px: Any, resting_rem: Any,
                            want_px: Any, want_qty: Any,
                            min_ticks: int) -> bool:
    """True when a same-side resting order should be KEPT: the wanted price
    is higher by fewer than `min_ticks` ticks (never lower) and the
    resting remainder is within the wanted quantity."""
    if min_ticks <= 0:
        return False
    try:
        rp, rq = D(str(resting_px)), D(str(resting_rem))
        wp, wq = D(str(want_px)), D(str(want_qty))
    except Exception:                                          # noqa: BLE001
        return False
    if rq <= 0 or rq > wq:
        return False
    up = wp - rp
    return D("0") < up < TICK * min_ticks


# ------------------------------------------------------------ measurement

def _parse_ts(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        return x / 1000.0 if x > 1e11 else x
    s = str(v).strip()
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.timestamp()


FILL_TS_KEYS = ("lastTransactTime", "transactTime", "updateTime",
                "updatedAt", "lastUpdateTime")
CREATE_TS_KEYS = ("createTime", "createdAt", "insertTime")


def _first_ts(row: Any, keys) -> Optional[float]:
    if not isinstance(row, Mapping):
        return None
    for k in keys:
        if k in row:
            t = _parse_ts(row.get(k))
            if t is not None:
                return t
    inner = row.get("order")
    if isinstance(inner, Mapping):
        return _first_ts(inner, keys)
    return None


def _state(ex: Any) -> Dict[str, Any]:
    st = vars(ex).get("_lat")
    if st is None:
        st = {"pending_fills": [], "cancel_confirm": {}, "step": None}
        ex._lat = st
    return st


def begin_step(ex: Any, market: str) -> None:
    """A step starts: open its record. Only with the flag on."""
    _state(ex)["step"] = {
        "label": LABEL, "market": market,
        "clock": {"decision": "LOCAL", "fill": "VENUE",
                  "fill_to_decision": "MIXED_VENUE_TO_LOCAL",
                  "cancel_confirm_to_replace_submit": "LOCAL",
                  "decision_to_ack": "LOCAL",
                  "decision_to_venue_create": "MIXED_LOCAL_TO_VENUE"},
        "decisions": 0, "decision_t": None,
        "fill_to_decision_s": [], "fill_ts_missing": 0,
        "cancel_confirm_to_replace_submit_s": [],
        "decision_to_ack_s": [], "decision_to_venue_create_s": [],
        "submit_rtt_s": [], "cancels_confirmed": 0,
        "same_cycle_replace": 0}


def note_decision(ex: Any) -> None:
    """A decision is being taken now (after the poll, or a same-cycle
    re-entry): every fill learnt since the previous decision is timed."""
    st = _state(ex)
    rec = st["step"]
    if rec is None:
        return
    t = wall()
    rec["decisions"] += 1
    rec["decision_t"] = t
    for ft in st["pending_fills"]:
        if ft is None:
            rec["fill_ts_missing"] += 1
        else:
            rec["fill_to_decision_s"].append(round(t - ft, 3))
    st["pending_fills"] = []


def note_fill(ex: Any, venue_row: Any) -> None:
    """A fill was booked from this venue row (by the poll or a re-read)."""
    _state(ex)["pending_fills"].append(_first_ts(venue_row, FILL_TS_KEYS))


def note_cancel_confirmed(ex: Any, market: Any) -> None:
    st = _state(ex)
    st["cancel_confirm"][str(market)] = wall()
    if st["step"] is not None:
        st["step"]["cancels_confirmed"] += 1


def note_submit(ex: Any, market: Any, t_sent: float, t_ack: float,
                ack: Any) -> None:
    st = _state(ex)
    rec = st["step"]
    cc = st["cancel_confirm"].pop(str(market), None)
    if rec is None:
        return
    rec["submit_rtt_s"].append(round(t_ack - t_sent, 3))
    if cc is not None:
        rec["cancel_confirm_to_replace_submit_s"].append(round(t_sent - cc, 3))
    if rec["decision_t"] is not None:
        rec["decision_to_ack_s"].append(round(t_ack - rec["decision_t"], 3))
        vc = _first_ts(ack, CREATE_TS_KEYS)
        if vc is not None:
            rec["decision_to_venue_create_s"].append(
                round(vc - rec["decision_t"], 3))


def end_step(ex: Any) -> Optional[Dict[str, Any]]:
    """Close the step's record and return it (JSON-ready), or None."""
    st = vars(ex).get("_lat")
    if st is None or st.get("step") is None:
        return None
    rec = dict(st["step"])
    st["step"] = None
    t = rec.pop("decision_t", None)
    rec["decision_utc"] = (None if t is None else dt.datetime.fromtimestamp(
        t, dt.timezone.utc).isoformat())
    return rec


def _plain(v: Any, depth: int = 0) -> Any:
    if depth > 6:
        return str(v)
    if isinstance(v, Mapping):
        return {str(k): _plain(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x, depth + 1) for x in v]
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    return str(v)


def step_fields(rep: Any) -> Dict[str, Any]:
    """The STEP line's `latency` key (MEASURED intervals) and `c6_winwin`
    (same-cycle replace and reprice-guard traces). Each is absent unless
    its flag produced it, so a flag-off line is byte-identical."""
    out: Dict[str, Any] = {}
    if not isinstance(rep, Mapping):
        return out
    if isinstance(rep.get("latency"), Mapping):
        out["latency"] = _plain(rep["latency"])
    ww = rep.get("winwin")
    if isinstance(ww, Mapping):
        c6 = {k: _plain(ww[k]) for k in ("same_cycle_replace",
                                         "reprice_suppressed") if k in ww}
        if c6:
            out["c6_winwin"] = c6
    return out


# ------------------------------------------------------------ event loop

def _top_prices(sess: Any) -> Any:
    try:
        bk = vars(sess.t).get("ws_book")
        snap = None if bk is None else bk.snapshot(sess.market)
    except Exception:                                          # noqa: BLE001
        return None
    if not isinstance(snap, Mapping):
        return None
    return (str(snap.get("bid")), str(snap.get("ask")))


def _cancel_pending(sess: Any) -> bool:
    try:
        live = sess.ex.live_orders()
    except Exception:                                          # noqa: BLE001
        return False
    if not isinstance(live, Mapping):
        return False
    return any(isinstance(r, Mapping) and r.get("cancel_requested")
               for r in live.values())


def _owned_hint(sess: Any, st: Dict[str, Any]) -> bool:
    events = vars(sess).get("_wake_order_events") or ()
    n = len(events)
    hit = False
    for item in list(events)[st["events_seen"]:n]:
        try:
            vid = item[0]
            if sess.ex.owns_venue_order_id(vid):
                hit = True
        except Exception:                                      # noqa: BLE001
            continue
    st["events_seen"] = n
    return hit


def event_wait(sess: Any, stop_at: float, step_s: float = 5.0,
               drain: Any = None) -> None:
    """Wait until the next full reconciliation step is due; return None.

    Reads only in-process state (the authenticated book snapshot, the
    private-stream hand-off list, our own ledger). No request is made and
    nothing is booked: the step that follows does the signed poll."""
    cfg = event_loop_config(step_s)
    st = vars(sess).get("_evloop")
    if st is None:
        st = {"events_seen": len(vars(sess).get("_wake_order_events") or ()),
              "top": _top_prices(sess), "wakes": {}, "last": None}
        sess._evloop = st
    t0 = getattr(sess, "_iter_t0", None)
    now = sess.clock()
    if t0 is None:
        t0 = now
    earliest = t0 + cfg["min_interval_s"]
    heartbeat = t0 + cfg["heartbeat_s"]
    reason = None
    pending = None
    while True:
        now = sess.clock()
        if now >= stop_at:
            reason = WAKE_STOP
            break
        if pending is not None and now >= earliest:
            reason = pending
            break
        if now >= heartbeat:
            reason = WAKE_HEARTBEAT
            break
        nxt = min(stop_at, heartbeat,
                  earliest if pending is not None else heartbeat)
        sess.sleep(max(0.0, min(SLICE_S, nxt - now)))
        if drain is not None:
            try:
                drain(sess)
            except Exception:                                  # noqa: BLE001
                pass
        if pending is None:
            if _owned_hint(sess, st):
                pending = WAKE_ORDER_HINT
            elif _cancel_pending(sess):
                pending = WAKE_CANCEL_PENDING
            else:
                top = _top_prices(sess)
                if top is not None and top != st["top"]:
                    pending = WAKE_BOOK
                if top is not None:
                    st["top"] = top
        else:
            top = _top_prices(sess)
            if top is not None:
                st["top"] = top
            _owned_hint(sess, st)
    st["wakes"][reason] = st["wakes"].get(reason, 0) + 1
    st["last"] = {"reason": reason,
                  "waited_s": round(sess.clock() - t0, 3),
                  "min_interval_s": cfg["min_interval_s"],
                  "heartbeat_s": cfg["heartbeat_s"]}
    return None


def event_loop_fields(sess: Any) -> Dict[str, Any]:
    """The STEP line's `event_loop` key: why THIS step started. Absent
    with the flag off."""
    st = vars(sess).get("_evloop") if hasattr(sess, "__dict__") else None
    if st is None or st.get("last") is None:
        return {}
    return {"event_loop": dict(st["last"], counts=dict(st["wakes"]))}
