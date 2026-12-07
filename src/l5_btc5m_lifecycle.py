"""BTC5m CAMPAIGN LIFECYCLE: readiness ledger, auto-start gate, expiry.

    RESIDENT -> PREPARED -> READY -> AUTHORIZED -> TRADING -> RECONCILING
             -> RESIDENT

OFF BY DEFAULT. Nothing here changes what the lane does unless the owner
installs `L5_BTC5M_AUTO_LIFECYCLE`. With it unset the runner behaves exactly
as before, apart from READ-ONLY observability (auth-book health emitted in
every loop branch, and the per-window `L5_BTC5M_READINESS_LEDGER` line).

WHAT THE DOCUMENT IS. One JSON object, installed once, ahead of time, beside
the existing envelope / campaign approval / loss halt / ceiling exception:

    {"campaign_id": "...",            # == L5_BTC5M_CAMPAIGN_LOSS_HALT's
     "start_utc": "...Z",             # first window the lane may start in
     "end_utc": "...Z",               # submissions stop; never extended
     "required_passing_windows": 6,   # consecutive ledger passes to start
     "allow_late_start": false}       # start at a LATER listed window?

It ADDS gates; it never removes one. Every existing check (authorization
boundary, envelope, approval, `L5_SUBMIT_PAUSE`, operator halt, watchdog,
account risk, $85 ceiling and its exception, campaign loss halt, ledger
halts) still runs on every order exactly as before. The lifecycle only
decides whether the runner may CALL a window at all.

It never grants, renews or extends authority: `end_utc` is read from the
document, the durable marker binds the document's fingerprint, and a
finished or forfeited campaign is refused forever under the same id.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

UTC = dt.timezone.utc
WINDOW_S = 300

LIFECYCLE_ENV = "L5_BTC5M_AUTO_LIFECYCLE"
MARKER_NAME = "btc5m_lifecycle.json"

RESIDENT, PREPARED, READY = "RESIDENT", "PREPARED", "READY"
AUTHORIZED, TRADING, RECONCILING = "AUTHORIZED", "TRADING", "RECONCILING"
STATES = (RESIDENT, PREPARED, READY, AUTHORIZED, TRADING, RECONCILING)

#: readiness pass rule
INTEGRITY_GRACE_S = 15.0
MIN_TRADABLE_FRACTION = 0.60
LEDGER_KEEP = 24
DEFAULT_REQUIRED_PASSING = 6
MAX_REQUIRED_PASSING = LEDGER_KEEP
#: persisted readiness ledger (beside MARKER_NAME on the /state volume)
LEDGER_FILE_NAME = "btc5m_readiness_ledger.json"
LEDGER_SCHEMA = 1
#: the newest readiness sample must be this fresh to count as
#: current-window integrity evidence
CURRENT_SAMPLE_MAX_AGE_S = 45.0
#: BOUNDED FIRST-WINDOW STARTUP. The first window's market opens AT the
#: boundary, so its first book cannot exist when the loop first reaches it
#: (live 2026-12-07 03:00:00.002Z: market_state CLOSED, NO_BOOK_YET). The
#: first window may therefore start only within its first
#: FIRST_START_GRACE_S seconds, and only once a fresh (<= FIRST_START_
#: SAMPLE_MAX_AGE_S) tradable two-sided sample OF THAT WINDOW exists and
#: every live gate passes. Until then it HOLDS (no marker write); after,
#: it FORFEITS. Never a retroactive start, never a later window.
FIRST_START_GRACE_S = INTEGRITY_GRACE_S
FIRST_START_SAMPLE_MAX_AGE_S = 5.0
FIRST_START_POLL_S = 1.0


def _utc(v: Any) -> Optional[dt.datetime]:
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    try:
        d = dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _iso(t: dt.datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ============================ readiness ledger =============================

def _rule_version() -> str:
    """Code-derived identity of the readiness-JUDGING rule: the pass
    constants plus the source of observe/judge/_row. A file written under a
    different rule is treated as empty. A release that leaves the rule
    byte-identical keeps its evidence (a config-only install restart is the
    case this file exists for). Unreadable source -> a unique value, so no
    file can match (fail closed)."""
    import inspect
    try:
        src = "".join(inspect.getsource(f) for f in (
            ReadinessLedger.observe, ReadinessLedger.judge,
            ReadinessLedger._row))
    except (OSError, TypeError):
        return "UNKNOWN:%s" % os.urandom(8).hex()
    blob = json.dumps([WINDOW_S, INTEGRITY_GRACE_S, MIN_TRADABLE_FRACTION,
                       LEDGER_SCHEMA, src])
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


#: informational release stamp (the gate is the rule version)
RELEASE_ID = (os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "").strip() or None


class ReadinessLedger:
    """Rolling per-window integrity record. In process by default; with
    `attach()` the CLOSED rows are also persisted (see PERSISTENCE below).

    One sample per loop iteration: the auth book's `readiness()` for the
    window trading now. A window PASSES when, counting only samples taken
    at least INTEGRITY_GRACE_S into it:
      * no integrity failure (`integrity_ok` False: stale, locked,
        crossed, unparseable, disconnected, no book ...), and
      * tradable (`ok`) for >= MIN_TRADABLE_FRACTION of the samples that
        were not a correctly reconstructed one-sided / not-open book, with
        at least one tradable sample.
    A window with no post-grace sample has NO EVIDENCE and fails: missing
    health is never read as health."""

    def __init__(self, keep: int = LEDGER_KEEP) -> None:
        self.keep = int(keep)
        self.closed: List[Dict[str, Any]] = []
        self.open: Dict[str, Dict[str, Any]] = {}
        self.last_sample: Optional[Dict[str, Any]] = None
        self.path: Optional[str] = None
        self.series: Optional[str] = None
        self.persist_error: Optional[str] = None

    @staticmethod
    def _row(market: str, ws: float) -> Dict[str, Any]:
        return {"market": market, "window_start": int(ws), "checks": 0,
                "pre_grace": 0, "tradable": 0, "one_sided": 0,
                "integrity_failures": 0, "reasons": {}}

    def observe(self, market: str, ws: float, now: float,
                readiness: Optional[Mapping[str, Any]]) -> None:
        row = self.open.setdefault(market, self._row(market, ws))
        if not isinstance(readiness, Mapping):
            return                       # no evidence is recorded as none
        ok = readiness.get("ok") is True
        integ = readiness.get("integrity_ok") is True or ok
        why = readiness.get("reason")
        self.last_sample = {"market": market, "t": float(now), "ok": ok,
                            "integrity_ok": integ, "reason": why}
        if now - ws < INTEGRITY_GRACE_S:
            row["pre_grace"] += 1
            return
        row["checks"] += 1
        if ok:
            row["tradable"] += 1
        elif integ:
            row["one_sided"] += 1
        else:
            row["integrity_failures"] += 1
        if why:
            row["reasons"][str(why)] = row["reasons"].get(str(why), 0) + 1

    @staticmethod
    def judge(row: Mapping[str, Any]) -> Dict[str, Any]:
        if row.get("unobserved"):
            return dict(row, tradable_fraction=0.0, passed=False,
                        fail_reason=str(row["unobserved"]))
        denom = int(row["checks"]) - int(row["one_sided"])
        frac = (row["tradable"] / denom) if denom > 0 else 0.0
        if row["checks"] == 0:
            why = "NO_EVIDENCE"
        elif row["integrity_failures"]:
            why = "INTEGRITY_FAILURE_AFTER_GRACE"
        elif row["tradable"] == 0 or frac < MIN_TRADABLE_FRACTION:
            why = "TRADABLE_FRACTION_LOW"
        else:
            why = None
        return dict(row, tradable_fraction=round(frac, 3),
                    passed=why is None, fail_reason=why)

    def close_due(self, now: float) -> List[Dict[str, Any]]:
        """Close every open window that has ended; return the judged rows."""
        out = []
        for m in sorted(self.open):
            row = self.open[m]
            if now >= row["window_start"] + WINDOW_S:
                j = self.judge(self.open.pop(m))
                self.closed.append(j)
                out.append(j)
        self.closed = self.closed[-self.keep:]
        if out:
            self.persist()
        return out

    # ---------------------------- PERSISTENCE ----------------------------
    #: Only CLOSED, judged rows are written. On boot (`attach`):
    #:   * a missing / corrupt / wrong-schema / wrong-series file is an EMPTY
    #:     ledger (fail closed);
    #:   * each row is re-judged from its raw counts (a stored `passed` is
    #:     never trusted), must be a whole window of this series that has
    #:     ENDED by now and is no older than `keep` windows; anything else
    #:     is dropped;
    #:   * every window between the newest kept row and the window in
    #:     progress (downtime) gets an explicit failing UNOBSERVED_DOWNTIME
    #:     row, so neither consecutive_passing nor contiguous_passing can
    #:     bridge a gap;
    #:   * the window in progress at boot is recorded as FAILED
    #:     (RESTARTED_MID_WINDOW) unless the process booted exactly at its
    #:     open: a window counts only if the process was running and
    #:     subscribed BEFORE it opened. No grace exception (owner rule).
    #:     A failed (rather than absent) row is persisted when it closes,
    #:     so a second restart cannot erase the break.

    def persist(self) -> None:
        if not self.path:
            return
        doc = {"schema": LEDGER_SCHEMA, "series": self.series,
               "window_s": WINDOW_S,
               "rule_version": READINESS_RULE_VERSION,
               "release": RELEASE_ID, "rows": self.closed[-self.keep:]}
        try:
            write_marker(self.path, doc)
            self.persist_error = None
        except (OSError, TypeError, ValueError) as exc:
            self.persist_error = type(exc).__name__

    @staticmethod
    def _load_rows(path: str, series: str, now: float, keep: int
                   ) -> List[Dict[str, Any]]:
        try:
            with open(path) as f:
                doc = json.load(f)
        except (OSError, ValueError):
            return []
        if (not isinstance(doc, dict) or doc.get("schema") != LEDGER_SCHEMA
                or doc.get("series") != series
                or doc.get("window_s") != WINDOW_S
                or doc.get("rule_version") != READINESS_RULE_VERSION
                or not isinstance(doc.get("rows"), list)):
            return []
        cur_ws = int(now // WINDOW_S) * WINDOW_S
        oldest = cur_ws - keep * WINDOW_S
        by_ws: Dict[int, Dict[str, Any]] = {}
        for r in doc["rows"]:
            try:
                ws = r["window_start"]
                if (type(ws) is not int or ws % WINDOW_S
                        or ws < oldest or ws + WINDOW_S > now
                        or not str(r["market"]).startswith(series)):
                    continue
                raw = {k: r[k] for k in ("checks", "pre_grace", "tradable",
                                         "one_sided", "integrity_failures")}
                if any(type(v) is not int or v < 0 for v in raw.values()):
                    continue
                if raw["tradable"] + raw["one_sided"] + \
                        raw["integrity_failures"] != raw["checks"]:
                    continue
                reasons = r.get("reasons") or {}
                if not isinstance(reasons, dict):
                    continue
                row = dict(raw, market=str(r["market"]), window_start=ws,
                           reasons={str(k): int(v)
                                    for k, v in reasons.items()})
                if r.get("unobserved"):
                    row["unobserved"] = str(r["unobserved"])
            except (KeyError, TypeError, ValueError, AttributeError):
                return []                # a malformed row: distrust it all
            if ws in by_ws:
                return []                # duplicate windows: distrust it all
            by_ws[ws] = row
        return [ReadinessLedger.judge(by_ws[k]) for k in sorted(by_ws)]

    def attach(self, path: str, series: str, now: float,
               slug_for: Callable[[int], str]) -> Dict[str, Any]:
        """Bind the ledger to its file and reload it (see PERSISTENCE)."""
        self.path, self.series = path, str(series)
        rows = self._load_rows(path, self.series, now, self.keep)
        cur_ws = int(now // WINDOW_S) * WINDOW_S
        loaded = len(rows)
        if rows:
            ws = rows[-1]["window_start"] + WINDOW_S
            while ws < cur_ws:
                rows.append(self.judge(dict(self._row(slug_for(ws), ws),
                                            unobserved="UNOBSERVED_DOWNTIME")))
                ws += WINDOW_S
        self.closed = rows[-self.keep:]
        self.open = {}
        self.last_sample = None
        if now > cur_ws:
            self.open[slug_for(cur_ws)] = dict(
                self._row(slug_for(cur_ws), cur_ws),
                unobserved="RESTARTED_MID_WINDOW")
        self.persist()
        return {"path": path, "loaded": loaded, **self.summary()}

    def note_gap(self, market: str, ws: float) -> None:
        """A window the loop never sampled still gets a (failing) row."""
        self.open.setdefault(market, self._row(market, ws))

    def consecutive_passing(self) -> int:
        n = 0
        for r in reversed(self.closed):
            if not r.get("passed"):
                break
            n += 1
        return n

    def contiguous_passing(self) -> int:
        """Consecutive passing windows that are also ADJACENT in time: a
        gap (a window with no row at all) breaks the run."""
        n, prev = 0, None
        for r in reversed(self.closed):
            if not r.get("passed"):
                break
            if prev is not None and prev - r["window_start"] != WINDOW_S:
                break
            prev = r["window_start"]
            n += 1
        return n

    def current_ok(self, now: float) -> Dict[str, Any]:
        s = self.last_sample
        if s is None:
            return {"ok": False, "reason": "NO_CURRENT_SAMPLE"}
        if now - s["t"] > CURRENT_SAMPLE_MAX_AGE_S:
            return {"ok": False, "reason": "CURRENT_SAMPLE_STALE"}
        if not s["integrity_ok"]:
            return {"ok": False, "reason": "CURRENT_INTEGRITY:%s"
                    % s.get("reason")}
        return {"ok": True, "reason": None}

    def summary(self) -> Dict[str, Any]:
        return {"windows": len(self.closed),
                "consecutive_passing": self.contiguous_passing(),
                "recent": "".join("P" if r["passed"] else "F"
                                  for r in self.closed[-12:])}


READINESS_RULE_VERSION = _rule_version()

#: THE process ledger (one lane per process)
LEDGER = ReadinessLedger()


def compact_row(row: Mapping[str, Any], ledger: ReadinessLedger
                ) -> Dict[str, Any]:
    return {"market": row["market"], "passed": row["passed"],
            "fail_reason": row["fail_reason"], "checks": row["checks"],
            "tradable": row["tradable"], "one_sided": row["one_sided"],
            "integrity_failures": row["integrity_failures"],
            "tradable_fraction": row["tradable_fraction"],
            "reasons": dict(row["reasons"]), **ledger.summary()}


def health_tick(book: Any, now: float, *, ledger: ReadinessLedger,
                emit: Callable[[str, Any], None],
                emit_health: Callable[[Any, str, float], Any],
                slug_for: Callable[[int], str],
                max_age_s: float) -> None:
    """ONE CALL PER LOOP ITERATION, BEFORE ANY BRANCH. Rate-limited auth
    book health, a readiness sample, and a ledger line per closed window.
    Observational: never raises (except KeyboardInterrupt/SystemExit)."""
    try:
        ws = int(now // WINDOW_S) * WINDOW_S
        slug = slug_for(ws)
        r = None
        if book is not None and hasattr(book, "readiness"):
            try:
                r = book.readiness(slug, max_age_s, now)
            except TypeError:
                r = book.readiness(slug, max_age_s)
            except Exception as exc:                           # noqa: BLE001
                r = {"ok": False, "integrity_ok": False,
                     "reason": "READINESS_ERROR:%s" % type(exc).__name__}
        ledger.observe(slug, ws, now, r)
        for row in ledger.close_due(now):
            emit("L5_BTC5M_READINESS_LEDGER", compact_row(row, ledger))
        emit_health(book, slug, now)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise


# ============================ the document =================================

def parse_doc(raw: Any) -> Dict[str, Any]:
    """{"ok", "reason", "doc", "fingerprint"}; None/unset -> reason
    NOT_SET. Anything malformed refuses (fails closed)."""
    if raw is None or not str(raw).strip():
        return {"ok": False, "reason": "NOT_SET"}
    try:
        d = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "UNREADABLE"}
    if not isinstance(d, Mapping):
        return {"ok": False, "reason": "UNREADABLE"}
    cid = d.get("campaign_id")
    s, e = _utc(d.get("start_utc")), _utc(d.get("end_utc"))
    req = d.get("required_passing_windows", DEFAULT_REQUIRED_PASSING)
    late = d.get("allow_late_start", False)
    if not isinstance(cid, str) or not cid.strip() or s is None or e is None:
        return {"ok": False, "reason": "UNREADABLE"}
    if not isinstance(req, int) or isinstance(req, bool) \
            or not 1 <= req <= MAX_REQUIRED_PASSING:
        return {"ok": False, "reason": "REQUIRED_PASSING_OUT_OF_RANGE"}
    if not isinstance(late, bool):
        return {"ok": False, "reason": "ALLOW_LATE_START_NOT_BOOLEAN"}
    if s.timestamp() % WINDOW_S or e.timestamp() % WINDOW_S or e <= s:
        return {"ok": False, "reason": "DATES_INCOHERENT"}
    canon = json.dumps({"campaign_id": cid, "start_utc": _iso(s),
                        "end_utc": _iso(e), "required_passing_windows": req,
                        "allow_late_start": late}, sort_keys=True)
    return {"ok": True, "reason": None,
            "doc": {"campaign_id": cid, "start": s, "end": e,
                    "required_passing_windows": req,
                    "allow_late_start": late},
            "fingerprint": hashlib.sha256(canon.encode()).hexdigest()[:16]}


def configured(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return bool(str(e.get(LIFECYCLE_ENV) or "").strip())


# ============================ durable marker ===============================

def read_marker(path: str) -> Dict[str, Any]:
    try:
        with open(path) as f:
            m = json.load(f)
        return m if isinstance(m, dict) else {"unreadable": True}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {"unreadable": True}


def write_marker(path: str, doc: Mapping[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(dict(doc), f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _campaign_entry(marker: Mapping[str, Any], cid: str) -> Dict[str, Any]:
    return dict((marker.get("campaigns") or {}).get(cid) or {})


def _set_entry(path: str, marker: Mapping[str, Any], cid: str,
               entry: Mapping[str, Any]) -> Dict[str, Any]:
    m = dict(marker)
    camps = dict(m.get("campaigns") or {})
    camps[cid] = dict(entry)
    m["campaigns"] = camps
    write_marker(path, m)
    return m


# ============================ the start gate ===============================

def decide(*, parsed: Mapping[str, Any], market: str,
           window_start: dt.datetime, now: dt.datetime,
           listed: Iterable[str], ledger: ReadinessLedger,
           marker: Mapping[str, Any], checks: Mapping[str, Mapping[str, Any]]
           ) -> Dict[str, Any]:
    """PURE. May the runner call window `market` now?

    Returns {"run": bool, "state", "reason", "action"} where action is
    one of None, "START" (first window: record the start), "FORFEIT"
    (record the campaign as forfeited), "EXPIRE" (reconcile and finish).
    `checks` are the live gates already evaluated by the caller, each a
    mapping with "ok" (watchdog, registry, risk, loss_halt, exception).
    """
    def r(run: bool, state: str, reason: Optional[str],
          action: Optional[str] = None, **kw: Any) -> Dict[str, Any]:
        return dict(kw, run=run, state=state, reason=reason, action=action)

    if not parsed.get("ok"):
        return r(False, RESIDENT, "LIFECYCLE_%s" % parsed.get("reason"))
    if marker.get("unreadable"):
        return r(False, RESIDENT, "MARKER_UNREADABLE")
    d = parsed["doc"]
    cid, fp = d["campaign_id"], parsed["fingerprint"]
    ent = _campaign_entry(marker, cid)
    status = ent.get("status")
    if ent and ent.get("fingerprint") != fp:
        return r(False, RESIDENT, "AUTHORIZATION_CHANGED_MID_CAMPAIGN")
    if status in ("DONE", "FORFEITED"):
        return r(False, RESIDENT, "CAMPAIGN_%s" % status)
    # another campaign still marked TRADING: never overlap
    for other, e in (marker.get("campaigns") or {}).items():
        if other != cid and (e or {}).get("status") == TRADING:
            return r(False, RESIDENT, "OTHER_CAMPAIGN_TRADING", other=other)
    if now >= d["end"]:
        if status == TRADING:
            return r(False, RECONCILING, "AUTHORIZATION_EXPIRED", "EXPIRE")
        return r(False, RESIDENT, "AUTHORIZATION_EXPIRED", "FORFEIT")
    lead = dt.timedelta(seconds=WINDOW_S * d["required_passing_windows"])
    if now < d["start"] - lead:
        return r(False, PREPARED, "BEFORE_EVIDENCE_PERIOD")
    in_window = (d["start"] <= window_start
                 and window_start + dt.timedelta(seconds=WINDOW_S) <= d["end"]
                 and market in set(listed))
    n = ledger.contiguous_passing()
    cur = ledger.current_ok(now.timestamp())
    ready = n >= d["required_passing_windows"] and cur["ok"]
    if window_start < d["start"]:
        return r(False, READY if ready else PREPARED,
                 None if ready else "READINESS_NOT_YET_PROVEN",
                 passing=n, current=cur["reason"])
    if not in_window:
        return r(False, RESIDENT if status != TRADING else TRADING,
                 "WINDOW_NOT_LISTED")
    failed = sorted(k for k, v in checks.items()
                    if not (isinstance(v, Mapping) and v.get("ok")))
    if status == TRADING:
        #: RESUME after a restart, or the next window of a running
        #: campaign: the start-time history requirement was already met
        #: once; the current-window integrity and every live gate are not.
        if failed or not cur["ok"]:
            return r(False, TRADING, "GATES_FAILED", failed=failed,
                     current=cur["reason"])
        return r(True, TRADING, None)
    # never started
    first = window_start == d["start"]
    if not first and not d["allow_late_start"]:
        return r(False, RESIDENT, "LATE_START_REFUSED", "FORFEIT")
    if first and not d["allow_late_start"]:
        return _first_start(r, d, market, window_start, now, ledger, n,
                            failed)
    if failed or not ready:
        why = "GATES_FAILED" if failed else "READINESS_NOT_PROVEN"
        if d["allow_late_start"]:
            return r(False, READY if ready else PREPARED, why,
                     failed=failed, passing=n, current=cur["reason"])
        return r(False, RESIDENT, why + ":FIRST_WINDOW_MISSED", "FORFEIT",
                 failed=failed, passing=n, current=cur["reason"])
    return r(True, AUTHORIZED, None, "START", passing=n)


def first_window_book(ledger: ReadinessLedger, market: str,
                      window_start: dt.datetime, now: dt.datetime
                      ) -> Dict[str, Any]:
    """Is there a fresh, tradable (two-sided, integrity-ok) sample of THIS
    window's own book? A sample of the previous window does not count."""
    s = ledger.last_sample
    if s is None:
        return {"ok": False, "reason": "NO_CURRENT_SAMPLE"}
    if s.get("market") != market or s["t"] < window_start.timestamp():
        return {"ok": False, "reason": "NO_SAMPLE_OF_THIS_WINDOW"}
    if now.timestamp() - s["t"] > FIRST_START_SAMPLE_MAX_AGE_S:
        return {"ok": False, "reason": "CURRENT_SAMPLE_STALE"}
    if not s.get("ok"):
        return {"ok": False, "reason": "CURRENT_NOT_TRADABLE:%s"
                % s.get("reason")}
    return {"ok": True, "reason": None}


def _first_start(r: Callable[..., Dict[str, Any]], d: Mapping[str, Any],
                 market: str, window_start: dt.datetime, now: dt.datetime,
                 ledger: ReadinessLedger, n: int, failed: List[str]
                 ) -> Dict[str, Any]:
    """The first window, late start not allowed. See FIRST_START_GRACE_S."""
    book = first_window_book(ledger, market, window_start, now)
    kw = {"failed": failed, "passing": n, "current": book["reason"]}
    if n < d["required_passing_windows"]:
        #: closed windows cannot change inside this one: waiting is useless
        return r(False, RESIDENT,
                 "READINESS_NOT_PROVEN:FIRST_WINDOW_MISSED", "FORFEIT", **kw)
    into = (now - window_start).total_seconds()
    if into < 0:
        #: not open yet: nothing to decide, nothing recorded
        return r(False, READY, "FIRST_WINDOW_NOT_OPEN", None, **kw)
    in_grace = into < FIRST_START_GRACE_S
    if in_grace and not failed and book["ok"]:
        return r(True, AUTHORIZED, None, "START", passing=n,
                 started_after_s=round(into, 3))
    why = "GATES_FAILED" if failed else (
        "FIRST_BOOK_NOT_READY" if not book["ok"] else "FIRST_START_GRACE")
    if in_grace:
        return r(False, READY, why + ":FIRST_WINDOW_HOLD", None, hold=True,
                 hold_left_s=round(FIRST_START_GRACE_S - into, 3), **kw)
    return r(False, RESIDENT, why + ":FIRST_WINDOW_MISSED", "FORFEIT",
             grace_s=FIRST_START_GRACE_S, **kw)


def record(path: str, marker: Mapping[str, Any], parsed: Mapping[str, Any],
           verdict: Mapping[str, Any], market: str, now: dt.datetime
           ) -> Dict[str, Any]:
    """Apply a verdict's action to the durable marker. Returns the
    marker as written (unchanged when there is no action)."""
    act = verdict.get("action")
    if not act or not parsed.get("ok"):
        return dict(marker)
    d = parsed["doc"]
    cid = d["campaign_id"]
    ent = _campaign_entry(marker, cid)
    base = {"fingerprint": parsed["fingerprint"],
            "end_utc": _iso(d["end"]), **ent}
    if act == "START":
        if ent.get("status") == TRADING:
            return dict(marker)          # never a double start
        base.update(status=TRADING, started_market=market,
                    started_utc=_iso(now))
    elif act == "FORFEIT":
        base.update(status="FORFEITED", reason=verdict.get("reason"),
                    at_utc=_iso(now))
    elif act == "EXPIRE":
        base.update(status="DONE", at_utc=_iso(now))
    return _set_entry(path, marker, cid, base)


def expire(ex: Any, *, reconcile: Callable[[], Any]) -> Dict[str, Any]:
    """TRADING -> RECONCILING: cancel anything of ours still resting, then
    reconcile and release only what the ledger shows finished. Never
    raises; reports what it could not do."""
    out: Dict[str, Any] = {"cancelled": [], "errors": []}
    try:
        lo = ex.live_orders() if hasattr(ex, "live_orders") else {}
        markets = sorted({str((o or {}).get("market"))
                          for o in (lo or {}).values()
                          if (o or {}).get("market")})
        for m in markets:
            rep = ex.end_of_window(m)
            out["cancelled"] += [c.get("venue_order_id")
                                 for c in (rep or {}).get("cancelled") or ()]
    except Exception as exc:                                   # noqa: BLE001
        out["errors"].append("CANCEL:%s" % type(exc).__name__)
    try:
        out["reconcile"] = reconcile()
    except Exception as exc:                                   # noqa: BLE001
        out["errors"].append("RECONCILE:%s" % type(exc).__name__)
    try:
        out["reservation"] = ex.sync_reservation()
    except Exception as exc:                                   # noqa: BLE001
        out["errors"].append("RESERVATION:%s" % type(exc).__name__)
    try:
        left = ex.live_orders() if hasattr(ex, "live_orders") else {}
        out["still_live"] = sorted(left or {})
    except Exception as exc:                                   # noqa: BLE001
        out["errors"].append("RECHECK:%s" % type(exc).__name__)
        out["still_live"] = None
    out["clean"] = not out["errors"] and out.get("still_live") == []
    return out


# ============================ window economics =============================

def _f(v: Any) -> Optional[float]:
    try:
        return float(str(v))
    except (TypeError, ValueError):
        return None


class Economics:
    """Per-window economic evidence from data the lane already produces
    (step reports, the ledger's inventory, the settled history). In
    process; emitted at RECONCILING. Reporting only: never gates."""

    def __init__(self) -> None:
        self.w: Dict[str, Dict[str, Any]] = {}

    def _row(self, m: str) -> Dict[str, Any]:
        return self.w.setdefault(m, {
            "market": m, "fills": [], "refused": {}, "blocked": {},
            "one_sided_s": 0.0, "one_sided_peak_cost": 0.0,
            "floor_peak": None, "floor_final": None, "_last_t": None,
            "_was_one_sided": False})

    def observe_blocked(self, m: str, reason: Any) -> None:
        b = self._row(m)["blocked"]
        b[str(reason)] = b.get(str(reason), 0) + 1

    def observe_step(self, m: str, t: float, rep: Mapping[str, Any],
                     inv: Any) -> None:
        r = self._row(m)
        for f in rep.get("fills") or ():
            r["fills"].append({"t": round(float(t), 1),
                               "side": f.get("side"),
                               "qty": str(f.get("qty")),
                               "price": str(f.get("price"))})
        for x in rep.get("refused") or ():
            k = str((x or {}).get("reason"))
            r["refused"][k] = r["refused"].get(k, 0) + 1
        dt_s = 0.0 if r["_last_t"] is None else max(0.0, t - r["_last_t"])
        r["_last_t"] = t
        try:
            legs = [inv[k] for k in sorted(inv)]
            q = [_f(x.get("qty")) or 0.0 for x in legs]
            c = [_f(x.get("cost")) or 0.0 for x in legs]
        except Exception:                                      # noqa: BLE001
            return
        if len(q) != 2:
            return
        floor = round(min(q) - sum(c), 4)  # guaranteed payout less cost
        r["floor_final"] = floor
        r["floor_peak"] = (floor if r["floor_peak"] is None
                           else max(r["floor_peak"], floor))
        if r["_was_one_sided"]:
            r["one_sided_s"] += dt_s     # time since the last step
        r["_was_one_sided"] = q[0] != q[1]
        if q[0] != q[1]:
            hi = 0 if q[0] > q[1] else 1
            unmatched = c[hi] * (q[hi] - q[1 - hi]) / q[hi] if q[hi] else 0.0
            r["one_sided_peak_cost"] = max(r["one_sided_peak_cost"],
                                           round(unmatched, 4))

    def report(self, m: str, settled: Any) -> Dict[str, Any]:
        r = {k: v for k, v in self._row(m).items()
             if k not in ("_last_t", "_was_one_sided")}
        r["one_sided_s"] = round(r["one_sided_s"], 1)
        row = settled.get(m) if isinstance(settled, Mapping) else None
        r["settled"] = isinstance(row, Mapping)
        r["settled_net_usd"] = (str(row.get("pnl")) if r["settled"]
                                else None)
        return r


ECON = Economics()
