"""Bounded, non-blocking market-data capture (book depth + trades).

READ-ONLY. This module never sends a frame and owns no order path. It is
the calibration tape for BTC5m / BTC15m / sports / gold / silver markets
recorded by ``src.pmus_ws_evidence_recorder``.

Producer side (hot loop): ``MarketDataCapture.offer(msg, recv_wall_ns,
recv_mono_ns)`` is one ``queue.put_nowait``. It NEVER blocks and never
raises; a full queue drops the frame and counts it, and the drop is later
written to the tape as an explicit ``gap`` record (reason ``queue_drop``).
All parsing, gap detection, gzip and disk I/O happen on a daemon writer
thread.

Record schema (``v`` = SCHEMA_VERSION), one JSON object per line, gzip:

  common   v, k (kind), m (market slug or "*"), rw (receive wall ns),
           rm (receive monotonic ns), xt (exchange ns or null), xt_raw
  book     b / a: [[px, qty], ...] best-first, at most DEPTH levels;
           nb / na: levels the venue served; bt / at: truncated flags;
           bb / ba: venue bestBid / bestAsk if served
  trade    px, qty, side (venue side or null), id (trade id or null)
  gap      reason (reconnect | out_of_order | silence | seq | queue_drop |
           write_drop), start_rw, end_rw, n (count when relevant)
  resnap   periodic marker: last book of the market, its age (age_ns)
  session  event (connect | disconnect), detail

Polymarket US market frames carry NO sequence number (verified against the
recorder's frame vocabulary), so gaps are inferred from reconnects,
out-of-order exchange time and silence. If a frame ever carries
``sequence``/``seq``/``seqNum`` it is honoured (reason ``seq``).
"""
from __future__ import annotations

import gzip
import heapq
import itertools
import json
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

SCHEMA_VERSION = 1
FILE_PREFIX = "md_"
FILE_SUFFIX = ".jsonl.gz"

ENABLE_ENV = "PMUS_MD_CAPTURE"                  # "1" turns it on
ROOT_ENV = "PMUS_MD_ROOT"                       # default <PMUS_WS_ROOT>/md
DEPTH_ENV = "PMUS_MD_DEPTH"                     # levels per side (0 = all)
QUEUE_ENV = "PMUS_MD_QUEUE_MAX"
FILE_BYTES_ENV = "PMUS_MD_FILE_MAX_BYTES"       # compressed bytes per part
ROTATE_S_ENV = "PMUS_MD_ROTATE_S"
TOTAL_BYTES_ENV = "PMUS_MD_MAX_TOTAL_BYTES"
SILENCE_S_ENV = "PMUS_MD_SILENCE_S"
RESNAP_S_ENV = "PMUS_MD_RESNAP_S"

DEFAULTS = {DEPTH_ENV: 50, QUEUE_ENV: 20000, FILE_BYTES_ENV: 64 << 20,
            ROTATE_S_ENV: 3600, TOTAL_BYTES_ENV: 8 << 30,
            SILENCE_S_ENV: 120, RESNAP_S_ENV: 300}

HYPOTHETICAL_LABEL = "HYPOTHETICAL_TAKER_ENTRY_NOT_A_FILL"


def _env_num(name: str) -> float:
    try:
        return float(str(os.getenv(name, "")).strip() or DEFAULTS[name])
    except ValueError:
        return float(DEFAULTS[name])


def enabled() -> bool:
    return str(os.getenv(ENABLE_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- parsing

def _pxs(v: Any) -> Optional[str]:
    if isinstance(v, Mapping):
        v = v.get("value") if "value" in v else v.get("px")
    return None if v is None else str(v)


def exch_ns(v: Any) -> Optional[int]:
    """Exchange timestamp -> epoch ns. Accepts int/str ns, s or ms, and
    ISO-8601 strings. Unparseable -> None (raw value is kept as xt_raw)."""
    if v is None or v == "":
        return None
    if isinstance(v, Mapping):
        v = v.get("ts") or v.get("value")
        if v is None:
            return None
    try:
        x = Decimal(str(v))
        if x > 10 ** 17:
            return int(x)
        if x > 10 ** 14:
            return int(x * 1000)
        if x > 10 ** 11:
            return int(x * 1_000_000)
        return int(x * 1_000_000_000)
    except (InvalidOperation, ValueError):
        pass
    try:
        s = str(v).replace("Z", "+00:00")
        frac = ""
        if "." in s:                          # keep sub-microsecond digits
            head, rest = s.split(".", 1)
            digits = "".join(itertools.takewhile(str.isdigit, rest))
            tz = rest[len(digits):]
            frac, s = digits, head + tz
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ns = int(dt.timestamp()) * 1_000_000_000
        if frac:
            ns += int((frac + "000000000")[:9])
        return ns
    except (ValueError, TypeError):
        return None


def _levels(raw: Any, depth: int) -> Tuple[Optional[list], int, bool]:
    if not isinstance(raw, list):
        return None, 0, False
    out = []
    for lv in raw:
        if isinstance(lv, (list, tuple)) and len(lv) >= 2:
            lv = {"px": lv[0], "qty": lv[1]}
        if not isinstance(lv, Mapping):
            continue
        px = _pxs(lv.get("px") if "px" in lv else lv.get("price"))
        qty = _pxs(lv.get("qty") if "qty" in lv else lv.get("size"))
        if px is None or qty is None:
            continue
        out.append([px, qty])
    n = len(out)
    if depth > 0 and n > depth:
        return out[:depth], n, True
    return out, n, False


def _seq_of(m: Mapping[str, Any]) -> Optional[int]:
    for key in ("sequence", "seq", "seqNum", "sequenceNumber"):
        if key in m:
            try:
                return int(m[key])
            except (TypeError, ValueError):
                return None
    return None


def extract(msg: Any, depth: int, out: list, slug_hint: str = "") -> None:
    """Walk one venue frame; append ('book'|'trade', slug, fields) tuples.
    Same tolerance as the recorder's own walker (camelCase/snake_case)."""
    if isinstance(msg, list):
        for it in msg:
            extract(it, depth, out, slug_hint)
        return
    if not isinstance(msg, Mapping):
        return
    slug = str(msg.get("marketSlug") or msg.get("market_slug")
               or msg.get("slug") or slug_hint or "")
    seq = _seq_of(msg)
    if slug and any(k in msg for k in ("bids", "offers", "asks", "bestBid",
                                       "best_bid", "bestAsk", "best_ask")):
        raw_xt = msg.get("transactTime") or msg.get("transact_time")
        b, nb, bt = _levels(msg.get("bids"), depth)
        a, na, at = _levels(msg.get("offers") if "offers" in msg else msg.get("asks"), depth)
        out.append(("book", slug, {
            "xt": exch_ns(raw_xt), "xt_raw": raw_xt, "seq": seq,
            "b": b, "a": a, "nb": nb, "na": na, "bt": bt, "at": at,
            "bb": _pxs(msg.get("bestBid") or msg.get("best_bid")),
            "ba": _pxs(msg.get("bestAsk") or msg.get("best_ask"))}))
    if slug and "price" in msg and any(k in msg for k in ("qty", "quantity", "size")):
        raw_xt = msg.get("tradeTime") or msg.get("trade_time") or msg.get("transactTime")
        side = msg.get("side") or msg.get("takerSide") or msg.get("taker_side")
        if side is None and isinstance(msg.get("taker"), Mapping):
            side = msg["taker"].get("side")
        tid = None
        for key in ("tradeId", "trade_id", "id", "execId", "matchId"):
            if msg.get(key) is not None:
                tid = str(msg[key])
                break
        out.append(("trade", slug, {
            "xt": exch_ns(raw_xt), "xt_raw": raw_xt, "seq": seq,
            "px": _pxs(msg.get("price")),
            "qty": _pxs(msg.get("qty") or msg.get("quantity") or msg.get("size")),
            "side": None if side is None else str(side), "id": tid}))
    for v in msg.values():
        if isinstance(v, (Mapping, list)):
            extract(v, depth, out, slug)


# ------------------------------------------------------------- gap logic

@dataclass
class _MState:
    last_rw: int = 0
    last_xt: Optional[int] = None
    last_seq: Optional[int] = None
    last_book: Optional[dict] = None
    last_book_rw: int = 0
    last_resnap_rw: int = 0


class Normalizer:
    """Pure (clock-free) frame -> records transformer with gap detection.
    Runs on the writer thread; deterministic, so it is unit-tested alone."""

    def __init__(self, depth: int = 50, silence_ns: int = 120 * 10 ** 9,
                 resnap_ns: int = 300 * 10 ** 9) -> None:
        self.depth = int(depth)
        self.silence_ns = int(silence_ns)
        self.resnap_ns = int(resnap_ns)
        self.ms: Dict[str, _MState] = {}
        self.disconnected_rw: Optional[int] = None

    def _base(self, k: str, m: str, rw: int, rm: int, xt=None, xt_raw=None) -> dict:
        return {"v": SCHEMA_VERSION, "k": k, "m": m, "rw": rw, "rm": rm,
                "xt": xt, "xt_raw": xt_raw}

    def gap(self, m: str, reason: str, start_rw: int, end_rw: int, rw: int,
            rm: int, **extra: Any) -> dict:
        r = self._base("gap", m, rw, rm)
        r.update({"reason": reason, "start_rw": start_rw, "end_rw": end_rw})
        r.update(extra)
        return r

    def session(self, event: str, rw: int, rm: int, detail: Any = None) -> List[dict]:
        out = []
        if event == "disconnect":
            self.disconnected_rw = rw
        elif event == "connect" and self.disconnected_rw is not None:
            out.append(self.gap("*", "reconnect", self.disconnected_rw, rw, rw, rm))
            self.disconnected_rw = None
            for st in self.ms.values():       # silence across a reconnect is
                st.last_rw = 0                # already covered by this record
        r = self._base("session", "*", rw, rm)
        r.update({"event": event, "detail": detail})
        out.append(r)
        return out

    def frame(self, msg: Any, rw: int, rm: int) -> List[dict]:
        evs: list = []
        try:
            extract(msg, self.depth, evs)
        except Exception:                     # noqa: BLE001 - never crash
            return []
        out: List[dict] = []
        for kind, slug, f in evs:
            st = self.ms.setdefault(slug, _MState())
            if st.last_rw and rw - st.last_rw > self.silence_ns:
                out.append(self.gap(slug, "silence", st.last_rw, rw, rw, rm,
                                    silence_ns=rw - st.last_rw))
            seq = f.pop("seq")
            if seq is not None:
                if st.last_seq is not None and seq != st.last_seq + 1:
                    out.append(self.gap(slug, "seq", st.last_rw, rw, rw, rm,
                                        seq_prev=st.last_seq, seq=seq))
                st.last_seq = seq
            xt = f["xt"]
            ooo = xt is not None and st.last_xt is not None and xt < st.last_xt
            if ooo:
                out.append(self.gap(slug, "out_of_order", st.last_rw, rw, rw, rm,
                                    xt_prev=st.last_xt, xt=xt))
            elif xt is not None and kind == "book":
                st.last_xt = xt
            st.last_rw = rw
            r = self._base(kind, slug, rw, rm, xt, f.pop("xt_raw"))
            f.pop("xt")
            r.update(f)
            if ooo:
                r["ooo"] = True
            out.append(r)
            if kind == "book" and not ooo:
                st.last_book, st.last_book_rw = r, rw
            if st.last_book is not None and rw - st.last_resnap_rw >= self.resnap_ns:
                out.append(self.resnap(slug, st, rw, rm))
        return out

    def resnap(self, slug: str, st: _MState, rw: int, rm: int) -> dict:
        lb = st.last_book or {}
        r = self._base("resnap", slug, rw, rm, lb.get("xt"))
        r.update({k: lb.get(k) for k in ("b", "a", "nb", "na", "bt", "at")})
        r["age_ns"] = rw - st.last_book_rw
        st.last_resnap_rw = rw
        return r


# ----------------------------------------------------------- the writer

class RotatingGzipSink:
    """Size/time rotated gzip parts under ``root`` with a total-bytes
    budget (oldest part deleted first; the open part never). Every OSError
    is absorbed: the record is counted as dropped and the sink keeps going."""

    def __init__(self, root: Path, file_max_bytes: int, rotate_s: float,
                 max_total_bytes: int, clock: Callable[[], float] = time.time) -> None:
        self.root = Path(root)
        self.file_max_bytes = int(file_max_bytes)
        self.rotate_s = float(rotate_s)
        self.max_total_bytes = int(max_total_bytes)
        self.clock = clock
        self._fh = None
        self._raw = None
        self._path: Optional[Path] = None
        self._opened = 0.0
        self._n = 0
        self.write_errors = 0
        self.dropped_writes = 0
        self.deleted_parts = 0
        self.last_error: Optional[str] = None

    def parts(self) -> List[Path]:
        try:
            return sorted(p for p in self.root.glob(FILE_PREFIX + "*" + FILE_SUFFIX) if p.is_file())
        except OSError:
            return []

    def _open(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._n += 1
        ts = datetime.fromtimestamp(self.clock(), timezone.utc)
        self._path = self.root / f"{FILE_PREFIX}{ts:%Y%m%dT%H%M%S}_{os.getpid()}_{self._n:05d}{FILE_SUFFIX}"
        self._raw = open(self._path, "ab")
        self._fh = gzip.GzipFile(fileobj=self._raw, mode="ab", compresslevel=6)
        self._opened = self.clock()

    def close(self) -> None:
        for h in (self._fh, self._raw):
            try:
                if h is not None:
                    h.close()
            except OSError:
                pass
        self._fh = self._raw = None

    def _due(self) -> bool:
        if self._fh is None:
            return True
        try:
            size = self._raw.tell()
        except (OSError, ValueError):
            size = 0
        return size >= self.file_max_bytes or self.clock() - self._opened >= self.rotate_s

    def sweep(self) -> int:
        """Delete oldest parts until the directory fits the budget."""
        parts = self.parts()
        sizes = {}
        for p in parts:
            try:
                sizes[p] = p.stat().st_size
            except OSError:
                sizes[p] = 0
        total = sum(sizes.values())
        freed = 0
        for p in parts:
            if total <= self.max_total_bytes:
                break
            if p == self._path:
                continue
            try:
                p.unlink()
                total -= sizes[p]
                freed += sizes[p]
                self.deleted_parts += 1
            except OSError:
                pass
        return freed

    def write_lines(self, lines: List[bytes]) -> bool:
        data = b"".join(lines)
        for attempt in (0, 1):
            try:
                if self._due():
                    self.close()
                    self._open()
                    self.sweep()
                self._fh.write(data)
                self._fh.flush()
                return True
            except Exception as exc:          # noqa: BLE001 - disk-full etc.
                self.write_errors += 1
                self.last_error = f"{type(exc).__name__}:{str(exc)[:100]}"
                self.close()                  # next attempt opens a new part
                try:
                    self.sweep()
                except Exception:             # noqa: BLE001
                    pass
        self.dropped_writes += len(lines)
        return False


class MarketDataCapture:
    """Bounded queue + daemon writer thread. ``offer`` is the only call the
    recorder's receive loop makes per frame and it cannot block."""

    def __init__(self, root: Path, *, depth: Optional[int] = None,
                 queue_max: Optional[int] = None, file_max_bytes: Optional[int] = None,
                 rotate_s: Optional[float] = None, max_total_bytes: Optional[int] = None,
                 silence_s: Optional[float] = None, resnap_s: Optional[float] = None,
                 start: bool = True) -> None:
        def pick(v, env):
            return _env_num(env) if v is None else v
        self.q: "queue.Queue" = queue.Queue(maxsize=max(1, int(pick(queue_max, QUEUE_ENV))))
        self.norm = Normalizer(int(pick(depth, DEPTH_ENV)),
                               int(pick(silence_s, SILENCE_S_ENV) * 1e9),
                               int(pick(resnap_s, RESNAP_S_ENV) * 1e9))
        self.sink = RotatingGzipSink(Path(root), int(pick(file_max_bytes, FILE_BYTES_ENV)),
                                     float(pick(rotate_s, ROTATE_S_ENV)),
                                     int(pick(max_total_bytes, TOTAL_BYTES_ENV)))
        self.offered = 0
        self.dropped = 0                       # producer-side queue_full drops
        self._drop_lock = threading.Lock()
        self._pending_drop: Optional[List[int]] = None   # [n, first_rw, last_rw]
        self.written = 0
        self.writer_errors = 0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        if start:
            self.start()

    # -- producer side (hot loop) -------------------------------------
    def offer(self, msg: Any, recv_wall_ns: Optional[int] = None,
              recv_mono_ns: Optional[int] = None) -> bool:
        try:
            rw = recv_wall_ns if recv_wall_ns is not None else time.time_ns()
            rm = recv_mono_ns if recv_mono_ns is not None else time.monotonic_ns()
            self.q.put_nowait(("frame", msg, rw, rm))
            self.offered += 1
            return True
        except queue.Full:
            self._note_drop(rw)
            return False
        except Exception:                     # noqa: BLE001
            return False

    def mark_session(self, event: str, detail: Any = None) -> bool:
        rw, rm = time.time_ns(), time.monotonic_ns()
        try:
            self.q.put_nowait(("session", (event, detail), rw, rm))
            return True
        except queue.Full:
            self._note_drop(rw)
            return False

    def _note_drop(self, rw: int) -> None:
        with self._drop_lock:
            self.dropped += 1
            if self._pending_drop is None:
                self._pending_drop = [1, rw, rw]
            else:
                self._pending_drop[0] += 1
                self._pending_drop[2] = rw

    # -- writer side ---------------------------------------------------
    def _records_for(self, item) -> List[dict]:
        kind, payload, rw, rm = item
        if kind == "session":
            return self.norm.session(payload[0], rw, rm, payload[1])
        return self.norm.frame(payload, rw, rm)

    def _take_drop_gap(self) -> Optional[dict]:
        with self._drop_lock:
            pd, self._pending_drop = self._pending_drop, None
        if pd is None:
            return None
        return self.norm.gap("*", "queue_drop", pd[1], pd[2], pd[2],
                             time.monotonic_ns(), n=pd[0])

    def drain_once(self, timeout: float = 0.2, max_items: int = 2000) -> int:
        """Write up to ``max_items`` queued frames. Returns items consumed."""
        items = []
        try:
            items.append(self.q.get(timeout=timeout))
            while len(items) < max_items:
                items.append(self.q.get_nowait())
        except queue.Empty:
            pass
        recs: List[dict] = []
        for it in items:
            try:
                recs.extend(self._records_for(it))
            except Exception:                 # noqa: BLE001
                self.writer_errors += 1
        g = self._take_drop_gap()
        if g is not None:
            recs.append(g)
        if recs:
            before = self.sink.dropped_writes
            lines = [json.dumps(r, separators=(",", ":"), default=str).encode() + b"\n"
                     for r in recs]
            if self.sink.write_lines(lines):
                self.written += len(lines)
            elif self.sink.dropped_writes > before:
                pass                          # counted in sink.dropped_writes
        return len(items)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.drain_once()
            except Exception:                 # noqa: BLE001 - thread never dies
                self.writer_errors += 1
                time.sleep(0.1)
        while self.drain_once(timeout=0.0):
            pass
        self.sink.close()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="md-capture", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        else:
            while self.drain_once(timeout=0.0):
                pass
            self.sink.close()

    def stats(self) -> dict:
        return {"offered": self.offered, "dropped_queue_full": self.dropped,
                "queue_depth": self.q.qsize(), "queue_max": self.q.maxsize,
                "written": self.written, "write_errors": self.sink.write_errors,
                "dropped_writes": self.sink.dropped_writes,
                "deleted_parts": self.sink.deleted_parts,
                "writer_errors": self.writer_errors,
                "last_error": self.sink.last_error}


def from_env(ws_root: Path) -> Optional[MarketDataCapture]:
    if not enabled():
        return None
    try:
        root = Path(os.getenv(ROOT_ENV, "") or (Path(ws_root) / "md"))
        return MarketDataCapture(root)
    except Exception:                         # noqa: BLE001 - never block startup
        return None


# ------------------------------------------------------------- reader

def iter_records(root: Path, kinds: Optional[Iterable[str]] = None) -> Iterator[dict]:
    """Every record under ``root``, part by part (oldest first). A
    truncated gzip tail (crash / disk full) ends that part quietly."""
    want = set(kinds) if kinds else None
    for p in sorted(Path(root).glob(FILE_PREFIX + "*" + FILE_SUFFIX)):
        try:
            with gzip.open(p, "rb") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(r, dict) and (want is None or r.get("k") in want):
                        yield r
        except (OSError, EOFError, gzip.BadGzipFile):
            continue


@dataclass
class ReplayEvent:
    kind: str                     # book | trade | gap | resnap | session
    market: str
    recv_ns: int
    exch_ns: Optional[int]
    record: dict
    bids: Optional[list] = None   # causal book state AFTER this event
    asks: Optional[list] = None


def replay(roots: Iterable[Path] | Path, markets: Optional[Iterable[str]] = None,
           reorder_window: int = 4096) -> Iterator[ReplayEvent]:
    """Causal replay ordered by OUR receive wall time (never exchange time:
    the exchange stamp is not knowable before the frame arrives). Several
    roots are heap-merged; a bounded heap repairs small local disorder.
    Each book event carries the book as known at that receive time."""
    if isinstance(roots, (str, Path)):
        roots = [roots]
    want = set(markets) if markets else None
    streams = [iter_records(r) for r in roots]
    merged = heapq.merge(*streams, key=lambda r: r.get("rw", 0))
    heap: list = []
    books: Dict[str, Tuple[list, list]] = {}
    i = 0

    def emit(r: dict) -> Optional[ReplayEvent]:
        m = r.get("m", "")
        if want is not None and m not in want and m != "*":
            return None
        ev = ReplayEvent(r.get("k", ""), m, int(r.get("rw", 0)), r.get("xt"), r)
        if r.get("k") in ("book", "resnap") and not r.get("ooo"):
            prev = books.get(m, ([], []))
            b = r.get("b") if r.get("b") is not None else prev[0]
            a = r.get("a") if r.get("a") is not None else prev[1]
            books[m] = (b, a)
        if m in books:
            ev.bids, ev.asks = books[m]
        return ev

    for r in merged:
        heapq.heappush(heap, (int(r.get("rw", 0)), i, r))
        i += 1
        if len(heap) > reorder_window:
            ev = emit(heapq.heappop(heap)[2])
            if ev is not None:
                yield ev
    while heap:
        ev = emit(heapq.heappop(heap)[2])
        if ev is not None:
            yield ev


def sweep_cost(levels: Optional[list], qty: float) -> Optional[dict]:
    """VWAP to take ``qty`` from best-first levels; None if depth is short."""
    if not levels:
        return None
    need, cost = Decimal(str(qty)), Decimal(0)
    filled = Decimal(0)
    for px, q in levels:
        take = min(need - filled, Decimal(str(q)))
        if take <= 0:
            continue
        cost += take * Decimal(str(px))
        filled += take
        if filled >= need:
            break
    if filled < need:
        return {"vwap": None, "filled": float(filled), "short": True}
    return {"vwap": float(cost / need), "filled": float(filled), "short": False}


def _mid(bids, asks) -> Optional[float]:
    try:
        return (float(bids[0][0]) + float(asks[0][0])) / 2.0
    except (TypeError, IndexError, ValueError):
        return None


def hypothetical_taker_markouts(
        events: Iterable[ReplayEvent],
        decide: Callable[[ReplayEvent], Optional[Tuple[str, float]]],
        horizons_s: Iterable[float] = (1, 5, 30, 60)) -> Iterator[dict]:
    """For every event where ``decide(ev)`` returns (side, qty), price a
    HYPOTHETICAL taker entry against the executable depth known at that
    receive time ("buy" sweeps asks, "sell" sweeps bids), then mark it to the
    mid at receive time + each horizon. These are NOT fills: no queue, no
    latency, no market impact, no fees. Every row says so."""
    hz = sorted(float(h) for h in horizons_s)
    open_: List[dict] = []
    for ev in events:
        if ev.bids is not None:
            mid = _mid(ev.bids, ev.asks)
            still = []
            for o in open_:
                if o["market"] != ev.market or mid is None:
                    still.append(o)
                    continue
                while o["_next"] < len(hz) and ev.recv_ns >= o["decision_recv_ns"] + int(hz[o["_next"]] * 1e9):
                    h = hz[o["_next"]]
                    sgn = 1.0 if o["side"] == "buy" else -1.0
                    o["markouts"][str(h)] = None if o["entry_vwap"] is None else sgn * (mid - o["entry_vwap"])
                    o["_next"] += 1
                if o["_next"] >= len(hz):
                    o.pop("_next")
                    yield o
                else:
                    still.append(o)
            open_ = still
        if ev.kind not in ("book", "trade", "resnap"):
            continue
        d = decide(ev)
        if not d:
            continue
        side, qty = d
        levels = ev.asks if side == "buy" else ev.bids
        sc = sweep_cost(levels, qty) or {"vwap": None, "filled": 0.0, "short": True}
        open_.append({"label": HYPOTHETICAL_LABEL, "market": ev.market,
                      "decision_recv_ns": ev.recv_ns, "decision_exch_ns": ev.exch_ns,
                      "side": side, "qty": qty, "entry_vwap": sc["vwap"],
                      "depth_short": sc["short"], "depth_filled": sc["filled"],
                      "mid_at_decision": _mid(ev.bids, ev.asks),
                      "markouts": {}, "_next": 0})
    for o in open_:                            # tape ended before horizons
        o.pop("_next", None)
        o["incomplete"] = True
        yield o
