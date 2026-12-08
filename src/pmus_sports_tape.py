"""Lightweight market + execution tape for the sports two-sided bot.

OWNER 2026-11-15: "record order-book depth, quote age, market movement, and
fill outcomes going forward" so entry rules can be tested CHRONOLOGICALLY
out of sample instead of fitted to the 77 markets that exposed the losses.

What it writes (JSON lines, one file per UTC day, inside the bot's existing
state volume -- no new service):
  {"k":"book", t, slug, bids:[top 3 levels as served], asks:[...]}
      throttled to one line per market per BOOK_MIN_GAP_S, on change only
  {"k":"ev", t, kind, ...}  the bot's own ORDER / FILL / pull / cancel /
      recovery / pair events (the same payloads it already logs)
Bounded: MAX_BYTES_PER_DAY per file, KEEP_DAYS files. Recording never
raises into trading: every failure is swallowed and counted.

Storage options (dev/sports-recorder-coverage, 2026-12-08; all default OFF,
i.e. byte-identical to the behaviour above):
  * compress="gzip": the day file is tape_YYYYMMDD.jsonl.gz, one streaming
    gzip member per process/day, sync-flushed every FLUSH_S; the byte caps
    then apply to COMPRESSED bytes on disk. A crash loses at most FLUSH_S
    of buffered rows; iter_rows() tolerates the truncated tail.
  * encoding="delta": book levels are pruned to [[px, qty], ...] strings and
    a market's row carries only the side(s) that changed since its last
    WRITTEN row in the same file (k="bd"); the first row per market per
    file is full (k="book"). iter_rows() rebuilds full rows.
  * max_total_bytes > 0: rolling retention -- oldest day files are removed
    until the tape directory fits (the current day is never removed).
Readers should use iter_rows(root) / iter_lines(path), which accept both
plain and gzip files and both encodings.
"""
from __future__ import annotations

import gzip
import json
import os
import zlib
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

EVENT_KINDS = frozenset({
    "ORDER", "FILL", "PAIR_LOCKED", "EXIT_LONE_LEG", "reactive_pull",
    "jump_pause", "order_closed_by_venue", "RECOVERY_DECISION",
    "RECOVERY_RESOLVED", "open_ev_reject", "market_closed", "SELECTED",
    "released_flat_market", "daily_loss_stop", "HALT_NEW_EXPOSURE",
    "shared_halt", "INVENTORY_RECONCILE", "XV_PAPER_ENTRY",
    "XV_PAPER_RESULT", "XV_PAPER_SUMMARY", "XV_PAPER_MARKETS",
    "intl_guard_pull", "intl_guard_block",
    "EXTEND", "extend_pulled",
    # decision-record join key: the later settlement outcome per slug
    "SETTLEMENT_RECORDED"})


def book_levels(msg: Any, out: Optional[list] = None, slug_hint: str = ""
                ) -> List[Tuple[str, list, list]]:
    """(slug, top-3 bid levels, top-3 ask levels) per book event, levels
    kept exactly as the venue served them (schema-agnostic)."""
    if out is None:
        out = []
    if isinstance(msg, list):
        for item in msg:
            book_levels(item, out, slug_hint)
        return out
    if not isinstance(msg, Mapping):
        return out
    slug = str(msg.get("marketSlug") or msg.get("market_slug")
               or msg.get("slug") or slug_hint or "")
    bids = msg.get("bids")
    asks = msg.get("offers") if "offers" in msg else msg.get("asks")
    if slug and (isinstance(bids, list) or isinstance(asks, list)):
        out.append((slug, list(bids or [])[:3], list(asks or [])[:3]))
    for v in msg.values():
        if isinstance(v, (list, Mapping)):
            book_levels(v, out, slug)
    return out


def _compact_levels(rows: Any) -> List[List[Optional[str]]]:
    """[[px, qty], ...] as strings from any served schema (field pruning)."""
    out: List[List[Optional[str]]] = []
    for r in list(rows or []):
        try:
            if isinstance(r, Mapping):
                px = r.get("px") if "px" in r else r.get("price")
                if isinstance(px, Mapping):
                    px = px.get("value")
                q = r.get("qty") if "qty" in r else (
                    r.get("quantity") if "quantity" in r else r.get("size"))
                if isinstance(q, Mapping):
                    q = q.get("value")
            else:
                px, q = r[0], r[1]
            out.append([None if px is None else str(px),
                        None if q is None else str(q)])
        except Exception:                                 # noqa: BLE001
            continue
    return out


def tape_files(root: Path) -> List[Path]:
    """Day files, plain and gzip, oldest first."""
    root = Path(root)
    return sorted(list(root.glob("tape_*.jsonl")) +
                  list(root.glob("tape_*.jsonl.gz")),
                  key=lambda p: p.name.split(".")[0])


def iter_lines(path: Path) -> Iterable[str]:
    """Raw lines of one tape file; a truncated gzip tail (crash between
    sync flushes) ends the iteration instead of raising."""
    path = Path(path)
    if path.name.endswith(".gz"):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                for line in fh:
                    yield line
        except (EOFError, OSError, zlib.error):
            return
    else:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                yield line


def iter_rows(root: Path) -> Iterable[Dict[str, Any]]:
    """Every record of every day file, delta rows ("bd") expanded to full
    "book" rows. Malformed lines are skipped."""
    for path in tape_files(root):
        last: Dict[str, Tuple[Any, Any]] = {}
        for line in iter_lines(path):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            k = r.get("k") if isinstance(r, dict) else None
            if k == "book":
                last[r.get("slug")] = (r.get("bids"), r.get("asks"))
            elif k == "bd":
                pb, pa = last.get(r.get("slug"), ([], []))
                b = r.pop("b", pb)
                a = r.pop("a", pa)
                last[r.get("slug")] = (b, a)
                r.update(k="book", bids=b, asks=a)
            yield r


class Tape:
    #: gzip sync-flush period (seconds) when compress="gzip"
    FLUSH_S = 5.0

    def __init__(self, root: Path, *, max_bytes_per_day: int = 40_000_000,
                 keep_days: int = 7, book_min_gap_s: float = 1.0,
                 clock=time.time, compress: str = "",
                 encoding: str = "full", max_total_bytes: int = 0):
        self.root = Path(root)
        self.compress = "gzip" if str(compress).lower() == "gzip" else ""
        self.encoding = "delta" if str(encoding).lower() == "delta" \
            else "full"
        self.max_total = max(0, int(max_total_bytes or 0))
        self._gz: Optional[Tuple[Path, Any, float]] = None
        self._delta_day = ""
        self._written_book: Dict[str, Tuple[str, str]] = {}
        self.max_bytes = int(max_bytes_per_day)
        self.keep_days = int(keep_days)
        self.gap = float(book_min_gap_s)
        self.clock = clock
        self._lock = threading.Lock()
        self._last_book: Dict[str, Tuple[float, str]] = {}
        self.written = 0
        self.dropped = 0
        self.errors = 0
        #: markets where the lane holds an UNPAIRED leg. Their book frames
        #: are what a stranded-leg replay needs, so they are ESSENTIAL.
        self.priority: set = set()
        self.dropped_events = 0
        #: EVIDENCE (src/pmus_evidence_capture.py): the engine's ACTIVE
        #: markets. Their book records keep PMUS_EVIDENCE_DEPTH levels and
        #: the venue timestamp; their latest depth is kept in memory for the
        #: ORDER/FILL evidence fields. Empty = exactly the old behaviour.
        self.active: frozenset = frozenset()
        self.depth: Dict[str, Dict[str, Any]] = {}

    def _path(self, now: float) -> Path:
        day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d")
        return self.root / (f"tape_{day}.jsonl.gz" if self.compress
                            else f"tape_{day}.jsonl")

    #: 2026-11-18: the 40 MB/day cap was spent on book frames before 12:50Z
    #: (frames kept recording through a halt), after which EVERY row --
    #: including the lane's own ORDER/FILL/RECOVERY events -- was dropped for
    #: the rest of the UTC day: exactly the evening the replay needs. Now:
    #: ordinary book frames may use only BOOK_SHARE of the cap; ESSENTIAL
    #: rows (events, and frames of markets holding an unpaired leg) may use
    #: the whole cap, and events alone may exceed it up to EVENT_HARD_X.
    BOOK_SHARE = 0.6
    EVENT_HARD_X = 2.0

    def _write(self, rec: Mapping[str, Any], now: float, *,
               essential: bool = False, is_event: bool = False) -> bool:
        try:
            line = json.dumps(rec, default=str, separators=(",", ":")) + "\n"
            p = self._path(now)
            with self._lock:
                self.root.mkdir(parents=True, exist_ok=True)
                size = p.stat().st_size if p.exists() else 0
                limit = (self.max_bytes * self.EVENT_HARD_X if is_event
                         else self.max_bytes if essential
                         else self.max_bytes * self.BOOK_SHARE)
                # compressed: the cap is on disk bytes; a line costs about
                # 1/8 of its length there, so test against that
                cost = len(line) // 8 if self.compress else len(line)
                if size + cost > limit:
                    self.dropped += 1
                    if is_event:
                        self.dropped_events += 1
                    return False
                new_file = size == 0 and (self._gz is None or
                                          self._gz[0] != p)
                if self.compress:
                    self._gz_write(p, line, now)
                else:
                    with open(p, "a", encoding="utf-8") as fh:
                        fh.write(line)
                self.written += 1
                if new_file:
                    self._prune()
                return True
        except Exception:                                 # noqa: BLE001
            self.errors += 1
            return False

    def _gz_write(self, p: Path, line: str, now: float) -> None:
        g = self._gz
        if g is None or g[0] != p:
            self._gz_close()
            g = self._gz = (p, gzip.open(p, "ab", compresslevel=6), now)
        g[1].write(line.encode("utf-8"))
        if now - g[2] >= self.FLUSH_S:
            g[1].flush()                 # Z_SYNC_FLUSH: readable on disk
            self._gz = (g[0], g[1], now)

    def _gz_close(self) -> None:
        g, self._gz = self._gz, None
        if g is not None:
            try:
                g[1].close()
            except Exception:                             # noqa: BLE001
                self.errors += 1

    def flush(self) -> None:
        """Make every buffered compressed row readable (shutdown/tests)."""
        with self._lock:
            if self._gz is not None:
                try:
                    self._gz[1].flush()
                except Exception:                         # noqa: BLE001
                    self.errors += 1

    def close(self) -> None:
        with self._lock:
            self._gz_close()

    def _prune(self) -> None:
        files = tape_files(self.root)
        for old in files[:-self.keep_days] if self.keep_days > 0 else []:
            try:
                old.unlink()
            except Exception:                             # noqa: BLE001
                self.errors += 1
        if self.max_total > 0:
            files = [f for f in tape_files(self.root) if f.exists()]
            sizes = {f: f.stat().st_size for f in files}
            total = sum(sizes.values())
            for old in files[:-1]:             # never the current day
                if total <= self.max_total:
                    break
                try:
                    old.unlink()
                    total -= sizes.get(old, 0)
                except Exception:                         # noqa: BLE001
                    self.errors += 1

    def book(self, msg: Any) -> None:
        """Called with every raw WS frame (cheap when nothing changed)."""
        now = self.clock()
        try:
            levels = book_levels(msg)
        except Exception:                                 # noqa: BLE001
            self.errors += 1
            return
        deep = self._deep(msg, now) if self.active else {}
        for slug, bids, asks in levels:
            ext: Dict[str, Any] = {}
            if slug in deep:
                bids, asks, vts = deep[slug]
                ext = {"vts": vts, "deep": len(bids) + len(asks)}
            sig = json.dumps([bids, asks], default=str, sort_keys=True)
            last = self._last_book.get(slug)
            if last and (last[1] == sig or now - last[0] < self.gap):
                continue
            self._last_book[slug] = (now, sig)
            if self.encoding == "delta":
                self._book_delta(slug, bids, asks, ext, now)
                continue
            self._write({"k": "book", "t": round(now, 3), "slug": slug,
                         "bids": bids, "asks": asks, **ext}, now,
                        essential=slug in self.priority)

    def _book_delta(self, slug: str, bids: list, asks: list,
                    ext: Mapping[str, Any], now: float) -> None:
        """Pruned levels; only the changed side(s) after the first row of
        the market in this day file. The chain advances only on a
        successful write, so a dropped row never corrupts the rebuild."""
        day = self._path(now).name
        if day != self._delta_day:
            self._delta_day, self._written_book = day, {}
        cb, ca = _compact_levels(bids), _compact_levels(asks)
        sb = json.dumps(cb, separators=(",", ":"))
        sa = json.dumps(ca, separators=(",", ":"))
        prev = self._written_book.get(slug)
        if prev is None:
            rec: Dict[str, Any] = {"k": "book", "t": round(now, 3),
                                   "slug": slug, "bids": cb, "asks": ca}
        else:
            if prev == (sb, sa):
                return
            rec = {"k": "bd", "t": round(now, 3), "slug": slug}
            if prev[0] != sb:
                rec["b"] = cb
            if prev[1] != sa:
                rec["a"] = ca
        rec.update(ext)
        if self._write(rec, now, essential=slug in self.priority):
            self._written_book[slug] = (sb, sa)

    def _deep(self, msg: Any, now: float) -> Dict[str, tuple]:
        """ACTIVE markets in this frame -> (bids, asks, venue ts), deeper
        than the 3 kept for the rest; remembered for the order evidence and
        echoed (optional, rate-limited) as a BOOK_TAPE line. Never raises."""
        out: Dict[str, tuple] = {}
        try:
            from src import pmus_evidence_capture as EVC
            if not EVC.TAPE_ON:
                return out
            for slug, bids, asks, vts in EVC.frames(msg, EVC.DEPTH):
                if slug not in self.active:
                    continue
                out[slug] = (bids, asks, vts)
                prev = self.depth.get(slug) or {}
                self.depth[slug] = {
                    "rt": now, "vts": vts,
                    "bids": bids if bids else prev.get("bids"),
                    "asks": asks if asks else prev.get("asks")}
                EVC.on_book(slug, bids, asks, vts, now)
            for s_ in [s_ for s_ in self.depth if s_ not in self.active]:
                self.depth.pop(s_, None)
        except Exception:                                 # noqa: BLE001
            self.errors += 1
        return out

    def event(self, kind: str, payload: Mapping[str, Any]) -> None:
        if kind not in EVENT_KINDS:
            return
        now = self.clock()
        self._write({"k": "ev", "t": round(now, 3), "kind": kind,
                     **payload}, now, essential=True, is_event=True)

    def stats(self) -> Dict[str, int]:
        out = {"written": self.written, "dropped": self.dropped,
               "dropped_events": self.dropped_events,
               "priority_markets": len(self.priority),
               "errors": self.errors}
        if self.active:
            try:
                from src import pmus_evidence_capture as EVC
                out["evidence"] = EVC.stats()
            except Exception:                             # noqa: BLE001
                pass
        return out
