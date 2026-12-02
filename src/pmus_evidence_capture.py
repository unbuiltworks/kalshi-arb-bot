"""Evidence capture for the sports lane (2 Dec 2026). MEASUREMENT ONLY.

Why: the MIN-POR reconstruction (analysis/l5/sports/MINPOR_20261202_*.md)
could not tell which fair value an order was priced from, how old it was,
or how deep the book was at the touch: the ORDER/FILL lines carried none of
it, LIVE_FAIR is throttled to one line per market per 30 s and the volume
tape kept only 3 levels with no venue time.

Three pieces, all read from memory the bot already holds (no request, no
lock held across I/O, nothing here can place, cancel or block an order):

  * order_fields()  extra `ev` field on ORDER / FILL lines: the fair the
    engine last computed for the market (source, p/lo/hi, per-source age at
    compute, seconds since compute), the intl / Kalshi readings as they are
    now, and the US book touch with displayed sizes. PMUS_EVIDENCE_ORDER=0
    turns it off. Omitted entirely when nothing is known (fakes, tests).
  * depth + fair tape for ACTIVE markets only, appended to the existing
    bounded tape on the state volume (src/pmus_sports_tape.py): book
    records keep PMUS_EVIDENCE_DEPTH levels (default 5) plus the venue
    timestamp when the frame carries one, and a compact `fair` record per
    fair update at most once per PMUS_EVIDENCE_MIN_GAP_S (>= 1 s) per
    market. PMUS_EVIDENCE_TAPE=0 turns it off.
  * optional stdout lines BOOK_TAPE / FAIR_TAPE (PMUS_EVIDENCE_LOG=1,
    default OFF), at most once per second per active market each, so the
    evidence survives without volume access.

Writes and prints go through one bounded queue drained by a daemon thread:
the caller never waits; a full queue drops the record and counts it.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional


def _env(name: str, default: str) -> str:
    return str(os.getenv(name, default)).strip()


def _num(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(_env(name, str(default)))
    except ValueError:
        v = default
    return min(hi, max(lo, v))


ORDER_ON = _env("PMUS_EVIDENCE_ORDER", "1") != "0"
TAPE_ON = _env("PMUS_EVIDENCE_TAPE", "1") != "0"
LOG_ON = _env("PMUS_EVIDENCE_LOG", "0") == "1"
DEPTH = int(_num("PMUS_EVIDENCE_DEPTH", 5, 1, 10))
MIN_GAP_S = _num("PMUS_EVIDENCE_MIN_GAP_S", 1.0, 1.0, 3600.0)
QUEUE_MAX = int(_num("PMUS_EVIDENCE_QUEUE_MAX", 2000, 10, 100000))
#: keys a venue frame may carry its own time under (first hit wins)
TS_KEYS = ("transactTime", "transact_time", "timestamp", "ts", "time",
           "updateTime", "update_time", "eventTime", "event_time")


# ------------------------------------------------------------- pure helpers
def _val(v: Any) -> Any:
    if isinstance(v, Mapping):
        return v.get("value") if "value" in v else v.get("px")
    return v


def levels(rows: Any, n: int = DEPTH) -> List[List[str]]:
    """[[px, qty], ...] (strings) of the first n venue levels, any schema
    the sports tape accepts ({px|price: {value}|str, qty|quantity|size})."""
    out: List[List[str]] = []
    for r in list(rows or [])[:n]:
        try:
            if isinstance(r, Mapping):
                px = _val(r.get("px") if "px" in r else r.get("price"))
                q = _val(r.get("qty") if "qty" in r else
                         r.get("quantity") if "quantity" in r else
                         r.get("size"))
            else:
                px, q = r[0], r[1]
            out.append([None if px is None else str(px),
                        None if q is None else str(q)])
        except Exception:                                 # noqa: BLE001
            continue
    return out


def frames(msg: Any, n: int = DEPTH, out: Optional[list] = None,
           slug_hint: str = "", ts_hint: Any = None) -> list:
    """(slug, raw bid levels[:n], raw ask levels[:n], venue ts or None) per
    book event in a frame: the same walk as pmus_sports_tape.book_levels,
    keeping n levels and the nearest enclosing venue timestamp."""
    if out is None:
        out = []
    if isinstance(msg, list):
        for item in msg:
            frames(item, n, out, slug_hint, ts_hint)
        return out
    if not isinstance(msg, Mapping):
        return out
    for k in TS_KEYS:
        if msg.get(k) not in (None, ""):
            ts_hint = msg.get(k)
            break
    slug = str(msg.get("marketSlug") or msg.get("market_slug")
               or msg.get("slug") or slug_hint or "")
    bids = msg.get("bids")
    asks = msg.get("offers") if "offers" in msg else msg.get("asks")
    if slug and (isinstance(bids, list) or isinstance(asks, list)):
        out.append((slug, list(bids or [])[:n], list(asks or [])[:n],
                    ts_hint))
    for v in msg.values():
        if isinstance(v, (list, Mapping)):
            frames(v, n, out, slug, ts_hint)
    return out


def _r(x: Any, nd: int = 2) -> Any:
    try:
        return None if x is None else round(float(x), nd)
    except (TypeError, ValueError):
        return None


def _s(x: Any) -> Any:
    return None if x is None else str(x)


class RateGate:
    """allow(key, now): True at most once per gap_s per key (bounded)."""

    def __init__(self, gap_s: float = MIN_GAP_S, max_keys: int = 4096):
        self.gap = float(gap_s)
        self.max_keys = int(max_keys)
        self._last: Dict[str, float] = {}

    def allow(self, key: str, now: float) -> bool:
        if now - self._last.get(key, -1e18) < self.gap:
            return False
        if len(self._last) >= self.max_keys and key not in self._last:
            self._last.clear()
        self._last[key] = now
        return True


class Sink:
    """Bounded, non-blocking hand-off to one daemon writer thread."""

    def __init__(self, maxsize: int = QUEUE_MAX):
        self.q: "queue.Queue" = queue.Queue(maxsize=maxsize)
        self.offered = 0
        self.written = 0
        self.dropped = 0
        self.errors = 0
        self._started = False
        self._lock = threading.Lock()

    def offer(self, fn: Callable[..., Any], *args: Any) -> bool:
        self.offered += 1
        try:
            self.q.put_nowait((fn, args))
        except queue.Full:
            self.dropped += 1
            return False
        if not self._started:
            with self._lock:
                if not self._started:
                    self._started = True
                    threading.Thread(target=self._run, daemon=True,
                                     name="evidence-sink").start()
        return True

    def _run(self) -> None:
        while True:
            fn, args = self.q.get()
            try:
                fn(*args)
                self.written += 1
            except Exception:                             # noqa: BLE001
                self.errors += 1

    def stats(self) -> Dict[str, int]:
        return {"offered": self.offered, "written": self.written,
                "dropped": self.dropped, "errors": self.errors,
                "queued": self.q.qsize()}


# ------------------------------------------------------------ module state
SINK = Sink()
_tape: Any = None
_active: frozenset = frozenset()
_fair_gate = RateGate()
_book_gate = RateGate()


def bind_tape(tape: Any) -> None:
    """The engine's volume tape (or None). Called once at boot."""
    global _tape
    _tape = tape


def set_active(slugs: Iterable[str]) -> None:
    """The engine's active (selected / pinned / still-working) markets."""
    global _active
    a = frozenset(slugs or ())
    if a == _active:
        return
    _active = a
    if _tape is not None and TAPE_ON:
        try:
            _tape.active = a
        except Exception:                                 # noqa: BLE001
            pass


def is_active(slug: str) -> bool:
    return slug in _active


def _emit(kind: str, rec: Mapping[str, Any]) -> None:
    """WRITER THREAD: one stdout line in the bot's usual format."""
    print("PMUS_TWO_SIDED " + json.dumps(
        {"kind": kind, "t": datetime.now(timezone.utc).isoformat(), **rec},
        default=str, separators=(",", ":")), flush=True)


def _tape_write(rec: Mapping[str, Any], now: float) -> None:
    """WRITER THREAD: the existing tape's bounded writer (its caps)."""
    t = _tape
    if t is not None:
        t._write(rec, now, essential=True)


# --------------------------------------------------------------- fair tape
def fair_compact(got: Mapping[str, Any]) -> Dict[str, Any]:
    """Compact view of a live_fair.combine() result."""
    by = got.get("by_source") or {}
    a = {s: (None if not v else v.get("age_s")) for s, v in by.items()}
    m = {s: (None if not v else v.get("mid")) for s, v in by.items()}
    sp = {s: (None if not v else v.get("spread")) for s, v in by.items()}
    return {"ok": bool(got.get("ok")), "why": got.get("why"),
            "src": got.get("source"), "p": _s(got.get("p")),
            "lo": _s(got.get("lo")), "hi": _s(got.get("hi")),
            "dis": got.get("disagree"), "age": a, "mid": m, "spr": sp}


def on_fair(slug: str, got: Mapping[str, Any],
            now: Optional[float] = None) -> None:
    """LiveFair.band() hook (main thread): at most one fair record per
    active market per MIN_GAP_S, handed to the writer thread. Never raises,
    never blocks."""
    try:
        if slug not in _active or not (TAPE_ON or LOG_ON):
            return
        now = time.time() if now is None else now
        if not _fair_gate.allow(slug, now):
            return
        rec = dict(fair_compact(got), slug=slug)
        if TAPE_ON and _tape is not None:
            SINK.offer(_tape_write, dict(rec, k="fair", t=round(now, 3)),
                       now)
        if LOG_ON:
            SINK.offer(_emit, "FAIR_TAPE", rec)
    except Exception:                                     # noqa: BLE001
        pass


# --------------------------------------------------------------- book tape
def on_book(slug: str, bids: list, asks: list, vts: Any,
            now: float) -> None:
    """Tape.book() hook (socket thread) for an ACTIVE market: optional
    BOOK_TAPE line at most once per MIN_GAP_S. Never raises, never blocks."""
    try:
        if not LOG_ON or not _book_gate.allow(slug, now):
            return
        SINK.offer(_emit, "BOOK_TAPE", {
            "slug": slug, "rt": round(now, 3), "vts": vts,
            "b": levels(bids), "a": levels(asks)})
    except Exception:                                     # noqa: BLE001
        pass


# ------------------------------------------------- taker-shadow levels
def shadow_levels(slug: str) -> Optional[Dict[str, Any]]:
    """The tape's in-memory depth for an ACTIVE market, in the shape
    src/pmus_taker_shadow.book_for() accepts from
    `engine.taker_shadow_levels(slug)`: {'bids': [(px, qty)], 'asks':
    [(px, qty)], 'age_s', 'source'}. Memory read only; None when unknown.
    Never raises."""
    try:
        t = _tape
        d = (getattr(t, "depth", None) or {}).get(slug) if t is not None \
            else None
        if not d:
            return None

        def _pairs(rows: Any) -> list:
            return [(px, q) for px, q in levels(rows)
                    if px is not None and q is not None]

        bids, asks = _pairs(d.get("bids")), _pairs(d.get("asks"))
        if not bids and not asks:
            return None
        clock = getattr(t, "clock", None)
        age = max(0.0, float(clock()) - float(d["rt"])) if callable(clock) \
            else None
        return {"bids": bids, "asks": asks, "age_s": age,
                "source": "ws_depth_tape"}
    except Exception:                                     # noqa: BLE001
        return None


# ----------------------------------------------------------- order fields
def _book_now(slug: str, ws: Any, now: float) -> Optional[Dict[str, Any]]:
    d = None
    t = _tape
    if t is not None:
        d = (getattr(t, "depth", None) or {}).get(slug)
    if d:
        b, a = levels(d.get("bids"), 1), levels(d.get("asks"), 1)
        return {"bid": b[0][0] if b else None, "bid_sz": b[0][1] if b
                else None, "ask": a[0][0] if a else None,
                "ask_sz": a[0][1] if a else None,
                "age_s": _r(now - float(d["rt"])), "vts": d.get("vts"),
                "src": "ws_depth"}
    top = (getattr(ws, "_top", None) or {}).get(slug) if ws is not None \
        else None
    if top:
        return {"bid": _s(top.get("bid")), "ask": _s(top.get("ask")),
                "bid_sz": None, "ask_sz": None, "src": "ws_top"}
    return None


def order_fields(slug: str, live_fair: Any = None, guard: Any = None,
                 ws: Any = None) -> Dict[str, Any]:
    """{'ev': {...}} for an ORDER / FILL line, or {} when off or nothing is
    known. Memory reads only. Never raises."""
    if not ORDER_ON:
        return {}
    try:
        now = time.time()
        ev: Dict[str, Any] = {}
        if live_fair is not None:
            got = (getattr(live_fair, "last", None) or {}).get(slug)
            if not isinstance(got, Mapping):
                got = None
            if got:
                f = fair_compact(got)
                lt = (getattr(live_fair, "last_t", None) or {}).get(slug)
                f["ago_s"] = None if lt is None else _r(now - lt)
                ev["fair"] = f
            kr = getattr(live_fair, "kalshi", None)
            rd = getattr(kr, "reading", None)
            if callable(rd):
                k = rd(slug)
                if k:
                    ev["kalshi_now"] = {"bid": _s(k.get("bid")),
                                        "ask": _s(k.get("ask")),
                                        "age_s": _r(k.get("age_s"))}
        intl = getattr(guard, "intl", None)
        top = getattr(intl, "top", None)
        tokf = getattr(guard, "token", None)
        if isinstance(top, Mapping) and callable(tokf):
            tok = tokf(slug)
            it = top.get(tok) if tok else None
            if isinstance(it, Mapping) and it.get("t") is not None:
                clk = getattr(intl, "clock", None) or time.time
                ev["intl_now"] = {
                    "bid": it.get("bid"), "ask": it.get("ask"),
                    "age_s": _r(clk() - float(it["t"])),
                    "src": it.get("src") or "ws", "xts": it.get("xts")}
        bk = _book_now(slug, ws, now)
        if bk:
            ev["book"] = bk
        return {"ev": ev} if ev else {}
    except Exception:                                     # noqa: BLE001
        return {}


def stats() -> Dict[str, Any]:
    return {"order": ORDER_ON, "tape": TAPE_ON, "log": LOG_ON,
            "depth": DEPTH, "min_gap_s": MIN_GAP_S,
            "active": len(_active), **SINK.stats()}
