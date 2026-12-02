"""A durable index of the venue's activity feed, so attesting a settled
market reads only the pages added since the last read -- not the whole
history. OFF unless `L5_INCREMENTAL_ATTESTATION` is exactly "1".

THE LATENCY IT REMOVES. `l5_venue_cost_attestation.Walk` re-reads the
account-wide feed from its head for every set of settled markets. The cheap
time-floor proof needs the feed's dated rows in non-increasing order, and
the live feed is not (`monotonic: false`), so every walk runs to the end of
the feed: ~261 pages at `PAGES_PER_STEP` pages per `STEP_INTERVAL_S`, behind
the process's shared venue limiter -- about 16 minutes. A market retired
after a walk began is skipped (RETIRED_AFTER_WALK) and waits for the whole
next walk.

WHAT IS DURABLE (one JSON file beside the inventory store, written
atomically):
  * `keys`  -- every row ever read, by key (`<kind>:<trade id>`, or the
    row's content fingerprint when it carries no id) -> its fingerprint and
    the walk epoch that added it;
  * `fills` -- the raw TRADE rows, per market, newest first: exactly the
    rows the attestation's readers (`legs_from_rows`,
    `round_trip_from_rows`) consume;
  * `head`  -- the keys of the first `BOUNDARY_ROWS` rows the last closed
    walk read, in feed order: the boundary the next walk must reach;
  * the base walk, the verification count and any anomaly.

THE COMPLETENESS ARGUMENT. Order by TIME is never relied on.
  1. BASE: one walk from the head to the venue's explicit `eof` (the same
     bar as `l5_equity_feed`). Every row that existed when it began is in
     the index.
  2. CHAIN: every later walk starts at the head and reads until it meets
     the previous walk's `head` -- the SAME `BOUNDARY_ROWS` keys,
     CONSECUTIVELY. The rows above that boundary are the rows added since.
     A walk that cannot find it (`MAX_HEAD_PAGES`, end of feed, a broken
     sequence) breaks the chain; the index is then unusable until a new base
     is read, and the attestation falls back to the full walk.
  3. THE ASSUMPTION, NAMED: every row the venue adds or changes appears
     ABOVE the previous boundary (the feed is an insertion- or update-
     ordered log, which is also what makes its timestamps non-monotonic).
     It is not taken on trust: a VERIFICATION walk (a full head-to-`eof`
     read, `REBASE_S` apart, run only when the attestation is idle) compares
     the whole feed with the index. A known row below the boundary whose
     content changed, a row below it the index has never seen, a known row
     that disappeared, or a known row re-served unchanged above a boundary,
     LATCHES the index off -- durably, until the file is removed -- and the
     attestation is the full walk again. The index is used only after
     `MIN_VERIFICATIONS` clean verifications.
  4. A row re-served above the boundary under a known trade id with
     CHANGED content (an update) replaces the stored version: the head
     carries the venue's latest word on that trade.
And whatever the index says, the store's exact-quantity rule still decides:
a fill the index missed makes the venue quantity differ from the held
quantity, which refuses and keeps the $1 bound.

This module moves no money and calls no store method. Any fault is the
caller's to swallow; a corrupt or unreadable file is an unusable index.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
from typing import Any, Dict, List, Mapping, Optional

from src import l5_cost_basis_audit as CBA

ENV = "L5_INCREMENTAL_ATTESTATION"
TOKEN = "1"
PATH_ENV = "L5_ACTIVITY_INDEX_PATH"
FILE_NAME = "venue_activity_index.json"
VERSION = 1

#: consecutive rows a walk must re-read, in the same order, to close
BOUNDARY_ROWS = 5
#: a head walk that has not met the boundary after this many pages breaks
#: the chain (a long outage): the next read is a full base walk
MAX_HEAD_PAGES = 60
#: a full walk (base or verification) is abandoned past this many pages
MAX_FULL_PAGES = 800
#: clean verifications required before the index is used
MIN_VERIFICATIONS = 1
#: verification walks are this far apart (wall clock, seconds), idle only
REBASE_S = 3600.0
#: while idle, the head is re-read this often so that a settlement's walk
#: is about one page
HEAD_REFRESH_S = 60.0
#: how many anomaly examples are kept
ANOMALY_EXAMPLES = 8


def enabled() -> bool:
    return str(os.getenv(ENV, "") or "").strip() == TOKEN


def _kind(row: Mapping[str, Any]) -> str:
    return str(row.get("kind") or row.get("type") or "").strip().lower()


def fingerprint(row: Mapping[str, Any]) -> str:
    raw = json.dumps(row, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def row_key(row: Mapping[str, Any], fp: Optional[str] = None) -> str:
    body = CBA._payload(row)
    for k in ("tradeId", "id"):
        v = body.get(k) if isinstance(body, Mapping) else None
        if v not in (None, ""):
            return "%s:%s" % (_kind(row), v)
    return "fp:%s" % (fp or fingerprint(row))


def is_fill(row: Mapping[str, Any]) -> bool:
    return _kind(row) in CBA.FILL_KINDS


def path_for(store: Any) -> Optional[str]:
    override = str(os.getenv(PATH_ENV, "") or "").strip()
    if override:
        return override
    p = getattr(store, "path", None)
    if not p:
        return None
    return str(pathlib.Path(str(p)).parent / FILE_NAME)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class FeedWalk:
    """One read of the feed from its head, either to the index's boundary
    (`mode` "head") or to the venue's `eof` (`mode` "full")."""

    def __init__(self, mode: str, *, epoch: int, head: List[str],
                 started_at: dt.datetime,
                 markets: Optional[List[str]] = None,
                 head_fps: Optional[List[Optional[str]]] = None) -> None:
        assert mode in ("head", "full")
        self.mode = mode
        self.epoch = int(epoch)
        self.boundary = list(head)
        #: the boundary rows' CONTENT as the index holds it; a boundary row
        #: re-served under the same key with other content was changed in
        #: place, which the chain cannot account for
        self.boundary_fps = list(head_fps) if head_fps is not None else None
        self.started_at = started_at
        self.markets = list(markets or [])
        self.keys: List[str] = []
        self.pos: Dict[str, int] = {}
        self.fps: Dict[str, str] = {}
        self.rows: Dict[str, Dict[str, Any]] = {}     # fill rows, by key
        self.cursor: Optional[str] = None
        self.pages = 0
        self.ended: Optional[str] = None
        self.closed_at: Optional[int] = None          # boundary position
        self.broken: Optional[str] = None

    @property
    def done(self) -> bool:
        return (self.ended is not None or self.closed_at is not None
                or self.broken is not None)

    def add(self, row: Any) -> None:
        if not isinstance(row, Mapping):
            return
        fp = fingerprint(row)
        k = row_key(row, fp)
        if k in self.pos:
            return                      # re-served inside this walk
        self.pos[k] = len(self.keys)
        self.keys.append(k)
        self.fps[k] = fp
        if is_fill(row):
            self.rows[k] = dict(row)

    def _boundary_check(self, eof: bool) -> None:
        b = self.boundary
        if not b:
            # the index was built from an empty feed: only the end closes
            if eof:
                self.closed_at = len(self.keys)
            return
        i = self.pos.get(b[0])
        if i is None:
            return
        have = self.keys[i:i + len(b)]
        if have == b[:len(have)] and len(have) < len(b) and not eof:
            return                      # read one more page to confirm
        if have == b:
            if self.boundary_fps is not None and any(
                    f is not None and self.fps.get(k) != f
                    for k, f in zip(b, self.boundary_fps)):
                self.broken = "BOUNDARY_ROW_CHANGED"
                return
            self.closed_at = i
        else:
            self.broken = "BOUNDARY_SEQUENCE_MISMATCH"

    def step(self, transport: Any, pages: int) -> None:
        for _ in range(max(1, int(pages))):
            if self.done:
                return
            cap = MAX_HEAD_PAGES if self.mode == "head" else MAX_FULL_PAGES
            if self.pages >= cap:
                if self.mode == "head":
                    self.broken = "BOUNDARY_NOT_FOUND_IN_%d_PAGES" % cap
                else:
                    self.ended = "max_pages"
                return
            got = CBA.walk_activities(transport, max_pages=self.pages + 1,
                                      cursor=self.cursor, rows=[],
                                      pages_done=self.pages)
            ended = str(got.get("ended") or "")
            if ended.startswith("error"):
                self.ended = ended
                return
            self.pages = int(got.get("pages") or self.pages + 1)
            for r in got.get("rows") or ():
                self.add(r)
            eof = ended == "eof"
            if self.mode == "head":
                self._boundary_check(eof)
                if self.done:
                    return
                if eof:
                    self.broken = "END_OF_FEED_WITHOUT_BOUNDARY"
                    return
            elif eof:
                self.ended = "eof"
                return
            nxt = got.get("next_cursor")
            if not nxt:
                # a page with neither `eof` nor a cursor is what a truncated
                # answer looks like too: never an end of feed here
                if self.mode == "head":
                    self.broken = "NO_CONTINUATION"
                else:
                    self.ended = "no_continuation"
                return
            self.cursor = str(nxt)

    def proof(self) -> Dict[str, Any]:
        return {"mode": self.mode, "pages": self.pages, "ended": self.ended,
                "closed_at_row": self.closed_at, "broken": self.broken,
                "rows_read": len(self.keys),
                "started_at": self.started_at.isoformat()}


class ActivityIndex:
    """The durable index. `load` never raises; an unreadable file is an
    empty, unusable index (and is reported)."""

    def __init__(self, path: Optional[str]) -> None:
        self.path = path
        self.load_error: Optional[str] = None
        self.data: Dict[str, Any] = self._empty()
        self.load()

    @staticmethod
    def _empty() -> Dict[str, Any]:
        return {"version": VERSION, "epoch": 0, "keys": {}, "fills": {},
                "head": [], "base": None, "chain": 0, "verified": 0,
                "last_verified_at": None, "last_head_at": None,
                "chain_broken": None, "anomaly": None, "superseded": 0}

    # ------------------------------------------------------------ storage
    def load(self) -> None:
        if not self.path:
            return
        p = pathlib.Path(self.path)
        if not p.exists():
            return
        try:
            d = json.loads(p.read_text())
            if not isinstance(d, dict) or d.get("version") != VERSION:
                raise ValueError("version")
            for k, typ in (("keys", dict), ("fills", dict), ("head", list)):
                if not isinstance(d.get(k), typ):
                    raise ValueError(k)
            base = self._empty()
            base.update(d)
            self.data = base
        except (ValueError, OSError, TypeError) as exc:
            self.load_error = type(exc).__name__
            self.data = self._empty()
            # a latched anomaly must survive even a damaged file: unreadable
            # is treated as latched, so the full walk decides
            self.data["anomaly"] = {"reason": "INDEX_FILE_UNREADABLE"}

    def save(self) -> None:
        if not self.path:
            return
        p = pathlib.Path(self.path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, default=str,
                                  separators=(",", ":")))
        tmp.replace(p)

    # ------------------------------------------------------------- state
    def usable(self) -> bool:
        d = self.data
        return bool((d.get("base") or {}).get("complete")
                    and not d.get("chain_broken") and not d.get("anomaly")
                    and int(d.get("verified") or 0) >= MIN_VERIFICATIONS)

    def has_base(self) -> bool:
        d = self.data
        return bool((d.get("base") or {}).get("complete")
                    and not d.get("chain_broken"))

    def latched(self) -> bool:
        return bool(self.data.get("anomaly"))

    def next_epoch(self) -> int:
        self.data["epoch"] = int(self.data.get("epoch") or 0) + 1
        return self.data["epoch"]

    def new_walk(self, mode: str, *, markets: Optional[List[str]] = None,
                 started_at: Optional[dt.datetime] = None) -> FeedWalk:
        head = list(self.data.get("head") or [])
        keys = self.data.get("keys") or {}
        return FeedWalk(mode, epoch=self.next_epoch(), head=head,
                        head_fps=[(keys.get(k) or {}).get("fp") for k in head],
                        started_at=started_at or _now(), markets=markets)

    def rows_for(self, markets: List[str]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        fills = self.data.get("fills") or {}
        for m in markets:
            for _k, row in fills.get(m) or ():
                out.append(dict(row))
        return out

    def _latch(self, reason: str, examples: List[str]) -> None:
        if not self.data.get("anomaly"):
            self.data["anomaly"] = {"reason": reason,
                                    "examples": examples[:ANOMALY_EXAMPLES],
                                    "at": _now().isoformat()}

    def _put_fill(self, key: str, row: Mapping[str, Any], *,
                  front: bool) -> None:
        m = CBA._row_market(row)
        fills = self.data.setdefault("fills", {})
        # an updated trade replaces its old version wherever it was
        for mk, lst in list(fills.items()):
            kept = [e for e in lst if e[0] != key]
            if len(kept) != len(lst):
                fills[mk] = kept
        lst = fills.setdefault(m, [])
        if front:
            lst.insert(0, [key, dict(row)])
        else:
            lst.append([key, dict(row)])

    # ------------------------------------------------------------ results
    def install_base(self, w: FeedWalk) -> bool:
        """A full walk that ended on the venue's `eof` becomes the base."""
        if w.mode != "full" or w.ended != "eof":
            return False
        d = self.data
        d["keys"] = {k: {"fp": w.fps[k], "e": w.epoch} for k in w.keys}
        d["fills"] = {}
        for k in w.keys:
            if k in w.rows:
                self._put_fill(k, w.rows[k], front=False)
        d["head"] = list(w.keys[:BOUNDARY_ROWS])
        d["base"] = {"complete": True, "started_at": w.started_at.isoformat(),
                     "pages": w.pages, "rows": len(w.keys)}
        d["chain"] = 0
        # `verified` counts checks of how the FEED behaves, not of this
        # base, so a rebuilt base keeps it (a latched index is never rebuilt
        # into use: `usable` reads the latch)
        d["verified"] = int(d.get("verified") or 0)
        d["chain_broken"] = None
        d["last_head_at"] = w.started_at.isoformat()
        return True

    def merge_head(self, w: FeedWalk) -> Dict[str, Any]:
        """A head walk that met the boundary: the rows above it are new.
        Returns what changed; latches on a known row re-served unchanged."""
        assert w.mode == "head" and w.closed_at is not None
        d = self.data
        keys = d.setdefault("keys", {})
        new = w.keys[:w.closed_at]
        added = superseded = 0
        unchanged: List[str] = []
        for k in reversed(new):                     # oldest first
            known = keys.get(k)
            if known is not None and known.get("fp") == w.fps[k]:
                unchanged.append(k)
                continue
            if known is not None:
                superseded += 1
            else:
                added += 1
            keys[k] = {"fp": w.fps[k], "e": w.epoch}
            if k in w.rows:
                self._put_fill(k, w.rows[k], front=True)
        if unchanged:
            # a row this index already holds, served again unchanged ABOVE
            # the boundary: the feed reordered. The assumption is false.
            self._latch("KNOWN_ROW_REORDERED_ABOVE_BOUNDARY", unchanged)
        if w.keys:
            d["head"] = list(w.keys[:BOUNDARY_ROWS])
        d["chain"] = int(d.get("chain") or 0) + 1
        d["superseded"] = int(d.get("superseded") or 0) + superseded
        d["last_head_at"] = w.started_at.isoformat()
        return {"added": added, "superseded": superseded,
                "reordered": len(unchanged), "pages": w.pages}

    def break_chain(self, reason: str) -> None:
        self.data["chain_broken"] = {"reason": reason, "at": _now().isoformat()}
        if reason == "BOUNDARY_ROW_CHANGED":
            # changed in place, not re-served at the head: the assumption
            # the chain rests on is false for this feed
            self._latch("ROW_CHANGED_IN_PLACE_AT_BOUNDARY",
                        list(self.data.get("head") or []))

    def verify(self, w: FeedWalk) -> Dict[str, Any]:
        """Compare a full head-to-`eof` walk with the index. With no usable
        base it BECOMES the base. Otherwise every row below the first row
        the index already knew must be known and unchanged, and every row
        the index knew before this walk began must still be there."""
        if w.mode != "full" or w.ended != "eof":
            return {"verified": False, "reason": "WALK_NOT_COMPLETE"}
        if not self.has_base():
            self.install_base(w)
            return {"verified": False, "base_installed": True,
                    "rows": len(w.keys), "pages": w.pages}
        keys = self.data.get("keys") or {}
        known = {k for k, v in keys.items()
                 if int((v or {}).get("e") or 0) < w.epoch}
        j = next((i for i, k in enumerate(w.keys) if k in known),
                 len(w.keys))
        inserted, mutated = [], []
        for k in w.keys[j:]:
            v = keys.get(k)
            if v is None:
                inserted.append(k)
            elif k in known and v.get("fp") != w.fps[k]:
                mutated.append(k)
        seen = set(w.keys)
        deleted = [k for k in known if k not in seen]
        if inserted:
            self._latch("ROW_INSERTED_BELOW_BOUNDARY", inserted)
        elif mutated:
            self._latch("ROW_CHANGED_BELOW_BOUNDARY", mutated)
        elif deleted:
            self._latch("KNOWN_ROW_MISSING_FROM_FEED", sorted(deleted))
        ok = not (inserted or mutated or deleted)
        if ok:
            self.data["verified"] = int(self.data.get("verified") or 0) + 1
            self.data["last_verified_at"] = _now().isoformat()
        return {"verified": ok, "inserted": len(inserted),
                "mutated": len(mutated), "deleted": len(deleted),
                "pages": w.pages, "rows": len(w.keys)}

    def summary(self) -> Dict[str, Any]:
        try:
            return self._summary()
        except (RuntimeError, TypeError, ValueError) as exc:
            # read from another thread while the tick mutates it
            return {"enabled": enabled(), "error": type(exc).__name__}

    def _summary(self) -> Dict[str, Any]:
        d = self.data
        return {"enabled": enabled(), "usable": self.usable(),
                "base": d.get("base"), "chain": d.get("chain"),
                "verified": d.get("verified"),
                "last_verified_at": d.get("last_verified_at"),
                "last_head_at": d.get("last_head_at"),
                "rows_indexed": len(d.get("keys") or {}),
                "fill_rows": sum(len(v) for v in
                                 (d.get("fills") or {}).values()),
                "superseded": d.get("superseded"),
                "chain_broken": d.get("chain_broken"),
                "anomaly": d.get("anomaly"), "load_error": self.load_error}
