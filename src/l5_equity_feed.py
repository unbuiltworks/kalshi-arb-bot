"""Has money moved in or out of the account since the equity baseline?

A paced, GET-only read of the venue's activity feed, newest first, that
keeps the NON-trading rows (deposits, transfers, bonuses) and how far back
the read is good for. `l5_equity_baseline.net_transfers` turns that into
either "nothing moved" or a refusal. This module decides nothing.

HOW FAR BACK IS FAR ENOUGH: THE END OF THE FEED, AND NOTHING LESS. The feed
is newest-first but NOT strictly ordered (the full walk of 2026-11-20
reported `monotonic: false`), so no row's date proves that everything after
the baseline has been served. An earlier version stopped after two pages
older than the baseline by a day; that rested on an unmeasured assumption
about how far out of order the venue serves rows, and it was removed. The
only read that counts is one the venue itself ended with an explicit `eof`.
A read that hits `MAX_PAGES`, or gets a page with no cursor and no `eof`, is
INCOMPLETE, and incomplete refuses.

THE COST OF THAT, STATED. A full read is a few hundred pages, so it is
repeated every `REFRESH_S`, not every tick. Between reads a NEW deposit is
unseen for up to that long and would read as a gain; a new withdrawal reads
as a loss, which is the safe direction. `l5_equity_baseline` therefore never
lets a gain add room beyond the baseline's allowance, so an unseen deposit
can mask losses only up to its own size and only until the next read.

It writes no state anywhere, calls no ledger method and makes no request but
the feed's GET. Its result lives in memory and goes stale after `STALE_S`,
after which it again refuses.
"""
from __future__ import annotations

import datetime as dt
import threading
from typing import Any, Dict, Mapping, Optional

from src import l5_cost_basis_audit as CBA
from src import l5_venue_cost_attestation as VCA

REFRESH_S = 900.0
STALE_S = 2100.0
PAGES_PER_STEP = 2
MAX_PAGES = 800
#: what a read the venue ended is complete back to
BEGINNING = "1970-01-01T00:00:00+00:00"
ERROR_BACKOFF_S = 60.0
#: the most pages one `step` may take, whatever the caller asks for. The
#: caller (the service's tick, or its background walker) chooses how many;
#: unset it is PAGES_PER_STEP, which is exactly the original behaviour.
PAGES_PER_STEP_MAX = 16
#: RESUMING walks only (`resume_on_error=True`): how many consecutive
#: failures of the SAME page are retried at the same cursor (RESUME_BACKOFF_S
#: below), before the partial walk is dropped and the next one starts over.
RESUME_MAX_ERRORS = 5
#: RESUMING walks only: the retry of a failed page waits RESUME_BACKOFF_S,
#: doubling per consecutive failure of that page, capped at ERROR_BACKOFF_S.
#: A flat 60 s per failed page let a handful of transient errors push one
#: walk past STALE_S - REFRESH_S. This only sets the earliest retry: every
#: retried page still passes the caller's gate, which refuses during the
#: shared limiter's 429 cool-off and until a success clears the 429. The
#: original (non-resuming) path keeps ERROR_BACKOFF_S exactly.
RESUME_BACKOFF_S = 5.0

TRADING_KINDS = frozenset(CBA.FILL_KINDS) | frozenset(
    ("activity_type_position_resolution", "position_resolution"))


def non_trading(row: Any) -> Optional[Dict[str, Any]]:
    """{"type", "time"} for a row that is not a fill or a settlement."""
    if not isinstance(row, Mapping):
        return None
    kind = str(row.get("type") or row.get("kind") or "").lower()
    if not kind or kind in TRADING_KINDS:
        return None
    t = VCA.row_time(row)
    if t is None:
        for v in row.values():
            if isinstance(v, Mapping):
                t = VCA.row_time(v)
                if t is not None:
                    break
    return {"type": kind, "time": None if t is None else t.isoformat()}


class TransferWatch:
    """Memory only. `step` from ONE stepper (the tick, or the service's
    background walker -- never both); `view` and `progress` from any thread.

    THE LOCK. `view` is served from the registry's thread while a background
    walker may be mid-step, so every read and write of the walk's state is
    taken under one lock. The venue request itself is made OUTSIDE it, so a
    slow page never holds up a `view`; a step that finds its walk replaced
    meanwhile (a new baseline) discards the page it fetched.
    """

    def __init__(self) -> None:
        self._walk: Optional[Dict[str, Any]] = None
        self._seen: Optional[Dict[str, Any]] = None
        self._seen_t: Optional[float] = None
        self._since: Optional[dt.datetime] = None
        self.next_allowed = 0.0
        self.last_error: Optional[str] = None
        self.reads = 0
        self._lock = threading.RLock()
        #: reporting only: pages the caller's gate declined, consecutive
        #: errors of the current page, and how long the last walk took
        self.yields = 0
        self.page_errors = 0
        self.last_walk_s: Optional[float] = None
        self.last_walk_pages: Optional[int] = None

    def step(self, transport: Any, since: dt.datetime, now: float, *,
             pages: Optional[int] = None, may_continue: Any = None,
             resume_on_error: bool = False) -> None:
        """Take up to `pages` pages of the current walk (PAGES_PER_STEP when
        None, at most PAGES_PER_STEP_MAX).

        `may_continue(i)`, when given, is asked before page `i` of this step
        and a false answer ends the step there: it is how the CALLER keeps
        its own higher-priority requests ahead of this read. It decides only
        WHEN a page is read, never what the read concludes.

        `resume_on_error` keeps a partial walk across a failed page and
        retries THAT page, at the same cursor, RESUME_BACKOFF_S later
        (doubling, capped at ERROR_BACKOFF_S), up to RESUME_MAX_ERRORS times; without it (the original behaviour) any
        error drops the walk. Either way an error leaves the previous read
        to go stale on its own clock and never makes a read complete.
        """
        n = PAGES_PER_STEP if pages is None else int(pages)
        n = max(1, min(n, PAGES_PER_STEP_MAX))
        with self._lock:
            if transport is None or now < self.next_allowed:
                return
            if self._since != since:
                #: a new baseline: nothing read for the old one applies
                self._walk, self._seen, self._seen_t = None, None, None
                self._since = since
                self.page_errors = 0
            if self._walk is None:
                if self._seen_t is not None and now - self._seen_t < REFRESH_S:
                    return
                self._walk = {"cursor": None, "pages": 0, "rows": [],
                              "cursors": set(), "t0": now}
                self.page_errors = 0
        for i in range(n):
            if may_continue is not None:
                try:
                    go = bool(may_continue(i))
                except Exception:                              # noqa: BLE001
                    go = False
                if not go:
                    with self._lock:
                        self.yields += 1
                    return
            with self._lock:
                w = self._walk
                if w is None:
                    return
                cursor, done = w["cursor"], int(w["pages"])
            got = CBA.walk_activities(transport, max_pages=done + 1,
                                      cursor=cursor, rows=[],
                                      pages_done=done)
            with self._lock:
                if self._walk is not w:
                    return                 # replaced meanwhile: discard
                ended = str(got.get("ended") or "")
                if ended.startswith("error"):
                    self.last_error = ended
                    self.next_allowed = now + ERROR_BACKOFF_S
                    if resume_on_error:
                        self.page_errors += 1
                        self.next_allowed = now + min(
                            ERROR_BACKOFF_S,
                            RESUME_BACKOFF_S * 2 ** (self.page_errors - 1))
                        if self.page_errors > RESUME_MAX_ERRORS:
                            self._walk = None
                            self.page_errors = 0
                    else:
                        self._walk = None
                    return
                self.page_errors = 0
                w["pages"] = int(got.get("pages") or done + 1)
                for r in got.get("rows") or ():
                    rec = non_trading(r)
                    if rec is not None:
                        w["rows"].append(rec)
                #: ONLY the venue's explicit `eof`. A page that merely carries
                #: no cursor is what a truncated answer looks like too; the
                #: full walk of 2026-11-20 ended on `eof`, so that is required.
                if ended == "eof":
                    return self._finish(now, BEGINNING, "END_OF_FEED")
                nxt = got.get("next_cursor")
                if ended == "no_cursor" or not nxt or w["pages"] >= MAX_PAGES:
                    return self._finish(now, None, "INCOMPLETE")
                nxt = str(nxt)
                #: a cursor served twice in one walk is a loop, not progress:
                #: it can never reach `eof`, so it is INCOMPLETE now rather
                #: than after MAX_PAGES more requests.
                if nxt in w["cursors"]:
                    return self._finish(now, None, "INCOMPLETE")
                w["cursors"].add(nxt)
                w["cursor"] = nxt

    def _finish(self, now: float, back: Optional[str], by: str) -> None:
        with self._lock:
            w = self._walk or {}
            self._seen = {"complete_back_to": back,
                          "rows": list(w.get("rows") or ()),
                          "by": by, "pages": w.get("pages")}
            self._seen_t = now
            if w.get("t0") is not None:
                self.last_walk_s = round(now - float(w["t0"]), 1)
            self.last_walk_pages = w.get("pages")
            self._walk = None
            self.last_error = None
            self.reads += 1

    def progress(self, now: float) -> Dict[str, Any]:
        """WHERE THE READ IS, for an operator. Reporting only: nothing
        reads this to decide anything, and `view` is unchanged.

        Until a read finishes `view` says NOT_READ_YET with no page count,
        which from outside is indistinguishable from a read that never
        started or has stalled -- seen on 2026-11-21, when a restart's
        eleven-minute read looked for all of it exactly like a hung one.
        """
        with self._lock:
            w = self._walk
            return {"walking": w is not None,
                    "pages_this_walk": None if w is None else int(w["pages"]),
                    "reads_completed": int(self.reads),
                    "backing_off_s": round(max(0.0, self.next_allowed - now),
                                           1),
                    "last_error": self.last_error}

    def pace(self, now: float) -> Dict[str, Any]:
        """How fast the walk is going, for an operator. Reporting only;
        published by the service only when a pace setting is opted in, so
        the default `progress` block is byte-identical to before."""
        with self._lock:
            return {"yields": int(self.yields),
                    "page_errors": int(self.page_errors),
                    "last_walk_s": self.last_walk_s,
                    "last_walk_pages": self.last_walk_pages,
                    "read_age_s": (None if self._seen_t is None
                                   else round(now - self._seen_t, 1))}

    def view(self, since: dt.datetime, now: float) -> Dict[str, Any]:
        """What `net_transfers` reads. Never raises; stale or absent is a
        result with `complete_back_to` None, which refuses."""
        with self._lock:
            if (self._seen is None or self._seen_t is None
                    or self._since != since):
                return {"complete_back_to": None, "rows": [],
                        "by": "NOT_READ_YET", "last_error": self.last_error}
            age = now - self._seen_t
            if age > STALE_S or age < 0:
                return {"complete_back_to": None, "rows": [], "by": "STALE",
                        "age_s": round(age, 1), "last_error": self.last_error}
            return dict(self._seen, age_s=round(age, 1),
                        last_error=self.last_error)
