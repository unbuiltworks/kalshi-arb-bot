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
    - ``decision_to_ack_s``: decision to local ACK processing. For deferred
      pairs, both sends return before ordered processing starts. Legacy
      submit_rtt_s also includes this queue time. With DETAIL enabled,
      deferred_us splits worker time from the wait to be processed.
      ``decision_to_venue_create_s`` when the ack carries a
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

* ``L5_BTC5M_ENGINE_HOOK=ON``: the executor calls the hook the shared
  engine registered (``Btc5mExecutor.set_resting_hook(fn)``) once per step,
  after the signed poll and before the decision, i.e. on every event-driven
  wake. ``fn(view)`` receives a read-only copy of our open orders, the
  ledger inventory, the step's book and the wake event; it returns
  ``{"cancel": [client_order_id, ...]}``. Each named order that we own and
  that is open is cancelled at once by exact venue id through `_cancel`,
  which re-reads it (reconciliation is the only confirmation). The hook
  cannot place, cannot cancel an order we do not own, and an exception or
  malformed answer does nothing. The keep-or-cancel POLICY lives in the
  engine, not here. A replacement then follows in the same step through the
  normal decision and `_place` (and SAME_CYCLE_REPLACE for the Win-Win
  cancel path).

  MEASURED with ``L5_BTC5M_LATENCY_MEASURE=ON``: ``event_to_cancel_request_s``
  (the wake event's detection to the cancel being sent), ``cancel_request_
  to_confirm_s`` (the cancel sent to the re-read that found it terminal, in
  this or a later step), and ``fills_while_cancel_in_flight`` (fills booked
  on an order whose cancel was already sent).

* ``L5_BTC5M_REPRICE_MIN_TICKS=<n>`` (1..5; unset/0/unreadable = off):
  a resting Win-Win order is KEPT instead of cancel-and-replace when the
  controller only wants to RAISE its price on the same side by fewer than
  n ticks, for no more than the resting quantity. A lower wanted price
  (the resting order is now too dear) is always repriced: the guard only
  ever keeps the cheaper, already-risk-checked order.
"""
from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import os
import threading
import time
from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional

MEASURE_ENV = "L5_BTC5M_LATENCY_MEASURE"
EVENT_LOOP_ENV = "L5_BTC5M_EVENT_LOOP"
EVENT_LOOP_MIN_INTERVAL_ENV = "L5_BTC5M_EVENT_LOOP_MIN_INTERVAL_S"
EVENT_LOOP_HEARTBEAT_ENV = "L5_BTC5M_EVENT_LOOP_HEARTBEAT_S"
SAME_CYCLE_ENV = "L5_BTC5M_SAME_CYCLE_REPLACE"
REPRICE_MIN_TICKS_ENV = "L5_BTC5M_REPRICE_MIN_TICKS"
ENGINE_HOOK_ENV = "L5_BTC5M_ENGINE_HOOK"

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


def engine_hook_on() -> bool:
    return _on(ENGINE_HOOK_ENV)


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


#: LATENCY DETAIL (exec latency, 2026-12-16; default OFF; log only; needs
#: L5_BTC5M_LATENCY_MEASURE=ON, which owns the STEP `latency` record). Adds
#: to that record, in seconds, 3 decimals:
#:   book_frame_to_decision_s   last authenticated socket frame before the
#:                              pricing read -> decision (LOCAL)
#:   book_read_to_decision_s    the pricing read -> decision (LOCAL)
#:   submit_legs[]              per POSTed leg: side, decision_to_submit_s,
#:                              preview_s (preview POST round trip),
#:                              order_post_s (order POST round trip)
#:   ack_to_fill_s              local ack -> the venue's fill time (MIXED),
#:                              where the venue row carries one
#:   first_fill_to_complement_submit_s      venue fill time -> the first
#:                              submit on the other side (MIXED)
#:   first_fill_learnt_to_complement_submit_s   the same from the moment the
#:                              fill was booked here (LOCAL)
#: No decision reads any of it.
DETAIL_ENV = "L5_BTC5M_LATENCY_DETAIL"
IO_DETAIL_ENV = "L5_BTC5M_PREPARE_IO_DETAIL"


def detail_on() -> bool:
    return measure_on() and _on(DETAIL_ENV)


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
        st = {"pending_fills": [], "cancel_confirm": {}, "step": None,
              "cancel_sent": {}}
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
        "event_to_cancel_request_s": [], "cancel_request_to_confirm_s": [],
        "fills_while_cancel_in_flight": [],
        "same_cycle_replace": 0}
    if detail_on():
        _state(ex)["step"].update({
            "book_frame_to_decision_s": None,
            "book_read_to_decision_s": None, "submit_legs": [],
            "ack_to_fill_s": [],
            "first_fill_to_complement_submit_s": [],
            "first_fill_learnt_to_complement_submit_s": []})


def note_book(ex: Any, depth: Any, t_read: float) -> None:
    """DETAIL only: the authenticated snapshot the step is about to price
    on was read at `t_read`; its last socket frame was `stream_age_s`
    before that."""
    try:
        age = float((depth or {}).get("stream_age_s"))
    except (TypeError, ValueError, AttributeError):
        age = None
    _state(ex)["book"] = {"read": t_read,
                          "frame": None if age is None else t_read - age}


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
    bk = st.get("book")
    if "submit_legs" in rec and isinstance(bk, dict) and rec[
            "book_read_to_decision_s"] is None:
        rec["book_read_to_decision_s"] = round(t - bk["read"], 3)
        if bk.get("frame") is not None:
            rec["book_frame_to_decision_s"] = round(t - bk["frame"], 3)
        st["book"] = None
    for ft in st["pending_fills"]:
        if ft is None:
            rec["fill_ts_missing"] += 1
        else:
            rec["fill_to_decision_s"].append(round(t - ft, 3))
    st["pending_fills"] = []


def note_fill(ex: Any, venue_row: Any, coid: Any = None, side: Any = None,
              market: Any = None) -> None:
    """A fill was booked from this venue row (by the poll or a re-read)."""
    st = _state(ex)
    ft = _first_ts(venue_row, FILL_TS_KEYS)
    st["pending_fills"].append(ft)
    if coid is None or not detail_on():
        return
    ack = st.setdefault("ack_t", {}).get(str(coid))
    rec = st["step"]
    if rec is not None and "ack_to_fill_s" in rec and ft is not None \
            and ack is not None:
        rec["ack_to_fill_s"].append(round(ft - ack, 3))
    st.setdefault("first_fill", {}).setdefault(
        str(market), {"venue": ft, "learnt": wall(), "side": side,
                      "done": False})


def note_cancel_sent(ex: Any, coid: Any) -> None:
    """A cancel request is about to be sent for this order of ours."""
    st = _state(ex)
    t = wall()
    st["cancel_sent"][str(coid)] = t
    ev = vars(ex).get("_c6_event")
    rec = st["step"]
    if (rec is not None and isinstance(ev, dict) and ev.get("t") is not None
            and not ev.get("cancel_timed")):
        #: the FIRST cancel request after the event that woke this step
        rec["event_to_cancel_request_s"].append(round(t - ev["t"], 3))
        ev["cancel_timed"] = True


def note_cancel_confirmed(ex: Any, market: Any, coid: Any = None) -> None:
    st = _state(ex)
    t = wall()
    st["cancel_confirm"][str(market)] = t
    sent = st["cancel_sent"].pop(str(coid), None) if coid is not None else None
    if st["step"] is not None:
        st["step"]["cancels_confirmed"] += 1
        if sent is not None:
            st["step"]["cancel_request_to_confirm_s"].append(round(t - sent, 3))


def note_terminal(ex: Any, market: Any, coid: Any) -> None:
    """Any re-read found an order terminal: if its cancel was in flight,
    that is the confirmation (it may come in a later step's poll)."""
    if str(coid) in _state(ex)["cancel_sent"]:
        note_cancel_confirmed(ex, market, coid)


def note_fill_in_flight(ex: Any, coid: Any, qty: Any) -> None:
    rec = _state(ex)["step"]
    if rec is not None:
        rec["fills_while_cancel_in_flight"].append(str(qty))


# ------------------------------------------------------------ engine hook

def hook_view(ex: Any, market: str, book: Any) -> Dict[str, Any]:
    """A read-only copy for the engine; no venue id is exposed."""
    keep = ("side", "price", "qty", "filled_qty", "state", "reason",
            "cancel_requested", "slot")
    orders = []
    for coid, r in sorted(ex.live_orders().items()):
        if r.get("market") == market:
            orders.append(dict({k: r.get(k) for k in keep},
                               client_order_id=coid))
    ev = vars(ex).get("_c6_event")
    return {"market": market, "orders": orders,
            "inventory": {k: dict(v) for k, v in ex.inventory(market).items()},
            "book": dict(book) if isinstance(book, Mapping) else None,
            "event": dict(ev) if isinstance(ev, Mapping) else None}


def run_hook(ex: Any, market: str, book: Any, now: Any,
             report: Dict[str, Any]) -> None:
    """Call the engine's hook; cancel what it names, ours and open only."""
    fn = vars(ex).get("_c6_hook")
    if fn is None:
        return
    out: Dict[str, Any] = {"called": True, "asked": 0, "cancelled": [],
                           "refused": []}
    report["engine_hook"] = out
    try:
        ans = fn(hook_view(ex, market, book))
        ids = list((ans or {}).get("cancel") or ()) if isinstance(
            ans, Mapping) else []
    except Exception as exc:                                   # noqa: BLE001
        out["error"] = type(exc).__name__
        return
    out["asked"] = len(ids)
    live = ex.live_orders()
    for coid in ids:
        r = live.get(coid) if isinstance(coid, str) else None
        if r is None or r.get("market") != market or not ex.owns(coid):
            out["refused"].append("NOT_OWN_OPEN_ORDER")
            continue
        if r.get("cancel_requested"):
            out["refused"].append("CANCEL_ALREADY_IN_FLIGHT")
            continue
        res = ex._cancel(coid, now, report["fills"])
        if res.get("refused"):
            report["refused"].append({"order": {"op": "CANCEL", "id": coid},
                                      "reason": res["refused"]})
            out["refused"].append(res["refused"])
            continue
        report["cancelled"].append(res)
        out["cancelled"].append({"client_order_id": coid,
                                 "terminal": bool(res.get("terminal")),
                                 "filled": str(res.get("filled"))})


def note_submit(ex: Any, market: Any, t_sent: float, t_ack: float,
                ack: Any, coid: Any = None, side: Any = None,
                timing: Any = None) -> None:
    st = _state(ex)
    rec = st["step"]
    cc = st["cancel_confirm"].pop(str(market), None)
    if coid is not None and detail_on():
        #: DETAIL (log only): per-leg split, ack time, complement timing
        acks = st.setdefault("ack_t", {})
        if len(acks) > 256:
            acks.clear()
        acks[str(coid)] = t_ack
        ff = st.setdefault("first_fill", {}).get(str(market))
        if rec is not None and "submit_legs" in rec:
            tm = timing if isinstance(timing, Mapping) else {}
            rec["submit_legs"].append({
                "side": side,
                "decision_to_submit_s": (
                    None if rec["decision_t"] is None
                    else round(t_sent - rec["decision_t"], 3)),
                "preview_s": tm.get("preview_s"),
                "order_post_s": tm.get("order_post_s")})
            if ff is not None and not ff["done"] and side is not None \
                    and ff.get("side") is not None and side != ff["side"]:
                ff["done"] = True
                if ff.get("venue") is not None:
                    rec["first_fill_to_complement_submit_s"].append(
                        round(t_sent - ff["venue"], 3))
                rec["first_fill_learnt_to_complement_submit_s"].append(
                    round(t_sent - ff["learnt"], 3))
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


def note_prepare(ex: Any, phase: str, side: Any = None, *,
                 reused: Optional[bool] = None) -> None:
    """Elapsed offsets on the same local clock as decision_to_submit_s.
    Deferred legs are prepared serially. A fresh pair after an abort gets
    new entries relative to the same decision. No I/O or order identifiers.
    """
    try:
        rec = (vars(ex).get("_lat") or {}).get("step")
        if not rec or "submit_legs" not in rec or rec.get("decision_t") is None:
            return
        if len(rec.get("prepare", ())) >= 64:
            return
        timestamp = wall()
        offset = round(timestamp - rec["decision_t"], 3)
        if 0 <= offset < 3600:
            rec.setdefault("prepare", []).append({
                "decision": rec["decisions"], "phase": phase,
                "side": side if side in ("UP", "DOWN") else None,
                "elapsed_s": offset})
            _prepare_detail(ex, rec, timestamp, phase, reused)
    except Exception:  # telemetry must not interrupt any decision
        return


def _prepare_detail(ex: Any, rec: dict, timestamp: float, phase: str,
                    reused: Optional[bool]) -> None:
    """DETAIL only. Pair adjacent marks, using their 1-based ending index.
    Each value in work_us is [wall, current thread CPU]. For account_done
    append [step rows reused, process limiter scheduled wait delta]. The
    latter can include concurrent users and is neither additive nor proof
    the current request waited. No transport method or trading clock read.
    """
    if phase == "pair_dispatch":
        rows = vars(ex).get("_step_acct_rows")
        if isinstance(rows, tuple) and rows:
            age = timestamp - rows[0]
            if 0 <= age < 3600:
                rec.setdefault("dispatch_rows_age_ms", []).append(round(age * 1000))
        return
    if phase not in ("account_start", "account_done", "claim", "reserve", "ledger"):
        return
    i = len(rec["prepare"])
    wall_ns, cpu_ns = time.monotonic_ns(), time.thread_time_ns()
    wait = None
    if phase.startswith("account_"):
        try:
            limiter = vars(vars(ex)["transport"])["limiter"]
            wait = round(vars(limiter)["total_wait_s"] * 1000000)
        except Exception:
            pass
    prev = rec.pop("_prep_start", None)
    if phase in ("account_start", "claim", "reserve"):
        rec["_prep_start"] = (i, wall_ns, cpu_ns, wait)
    if prev is None or prev[0] != i-1:
        return
    a, b = rec["prepare"][-2:]
    if (a["decision"] != b["decision"] or a["side"] != b["side"]
            or (a["phase"], phase) not in (("account_start", "account_done"),
                ("claim", "reserve"), ("reserve", "ledger"))):
        return
    if wall_ns < prev[1] or cpu_ns < prev[2]:
        return
    sample = [(wall_ns - prev[1]) // 1000, (cpu_ns - prev[2]) // 1000]
    if phase == "account_done":
        sample.extend([reused, wait - prev[3] if wait is not None
                       and prev[3] is not None and wait >= prev[3] else None])
    rec.setdefault("work_us", {})[str(i)] = sample


def cost_clock() -> Optional[int]:
    """Independent of the wall clock used for authorization and trading."""
    try:
        return time.monotonic_ns()
    except Exception:
        return None


class _PrepareIO:
    """Synchronous deferred leg only. io_us[N] measures work AFTER the
    Nth prepare mark. Per operation [count, total us, max us], including
    failed calls. These intervals overlap work_us and are not additive.
    Limiter wall includes contention and oversleep. No scheduled counters,
    paths, identifiers, responses, credentials or I/O in this recorder.
    """

    def __init__(self, rec):
        self.rec = rec
        self.owner = threading.get_ident()

    start = staticmethod(cost_clock)

    def stop(self, key, start):
        try:
            if self.owner != threading.get_ident():
                return
            end = cost_clock()
            n = len(self.rec.get("prepare", ()))
            if not 0 < n < 64 or start is None or end is None or end < start:
                return
            us = (end - start) // 1000
            row = self.rec.setdefault("io_us", {}).setdefault(str(n), {})
            count, total, peak = row.get(key, (0, 0, 0))
            row[key] = [count + 1, total + us, max(peak, us)]
        except Exception:
            pass


@contextmanager
def prepare_io(ex, auth, resv):
    """Attach only while preparing a deferred leg, never across dispatch.
    Isolate setup/teardown failures without catching an execution error.
    """
    tokens = []
    meter = None
    try:
        if os.environ.get(IO_DETAIL_ENV) == "ON" and detail_on():
            rec = (vars(ex).get("_lat") or {}).get("step")
            if rec and "submit_legs" in rec and rec.get("decision_t") is not None:
                meter = _PrepareIO(rec)
                reads = getattr(type(vars(ex).get("transport")), "READ_TIMING", None)
                for slot in (auth.CLAIM_TIMING, resv.LOCK_TIMING, reads):
                    if slot is not None:
                        tokens.append((slot, slot.set(meter)))
    except Exception:
        pass
    try:
        yield
    finally:
        if meter is not None:
            meter.owner = None
        for slot, token in reversed(tokens):
            try:
                slot.reset(token)
            except Exception:
                pass


def note_worker(ex: Any, side: str, start: Any, returned: Any) -> None:
    """Called on the executor thread, before it handles the worker result."""
    try:
        finish = cost_clock()
        rec = (vars(ex).get("_lat") or {}).get("step")
        if (rec is not None and "submit_legs" in rec and side in ("UP", "DOWN")
                and len(rec.get("deferred_us", ())) < 8 and start <= returned <= finish):
            rec.setdefault("deferred_us", []).append({
                "side": side, "worker": (returned - start) // 1000,
                "await_finish": (finish - returned) // 1000})
    except Exception:
        pass


def save_meter(ex: Any) -> Any:
    """DETAIL only. Record successful changed ledger saves and skip no-ops.
    'after' counts prepare markers already recorded. A save after dispatch
    must not be charged to pre-send latency. CPU is the whole save's local
    thread time, not a further duration to add to wall time.
    """
    try:
        rec = (vars(ex).get("_lat") or {}).get("step")
        if (not rec or "submit_legs" not in rec or not rec.get("prepare")
                or len(rec.get("ledger_us", ())) >= 16):
            return None
        start = cost_clock()
        cpu = time.thread_time_ns()
        if start is None:
            return None
    except Exception:
        return None
    row = {"after": len(rec["prepare"])}
    previous = start

    def mark(name, size=None):
        nonlocal previous
        try:
            now = cost_clock()
            if previous is None or now is None or now < previous:
                previous = None
                return
            row[name] = (now - previous) // 1000
            previous = now
            if size is not None:
                row["bytes"] = size  # ASCII json.dumps(..., ensure_ascii=True)
                row["cpu"] = (time.thread_time_ns() - cpu) // 1000
                rec.setdefault("ledger_us", []).append(row)
        except Exception:
            previous = None
    return mark


def end_step(ex: Any) -> Optional[Dict[str, Any]]:
    """Close the step's record and return it (JSON-ready), or None."""
    st = vars(ex).get("_lat")
    if st is None or st.get("step") is None:
        return None
    rec = dict(st["step"])
    rec.pop("_prep_start", None)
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
    if isinstance(rep.get("engine_hook"), Mapping):
        out["engine_hook"] = _plain(rep["engine_hook"])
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
    t_event = None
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
            if pending is not None:
                t_event = wall()
        else:
            top = _top_prices(sess)
            if top is not None:
                st["top"] = top
            _owned_hint(sess, st)
    st["wakes"][reason] = st["wakes"].get(reason, 0) + 1
    try:
        #: the executor's view of WHY this step runs and WHEN the event was
        #: seen (local clock): read by the engine hook and the MEASURED
        #: event-to-cancel-request interval. Books nothing.
        sess.ex._c6_event = {"reason": reason,
                             "t": t_event if t_event is not None else wall()}
    except Exception:                                          # noqa: BLE001
        pass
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
