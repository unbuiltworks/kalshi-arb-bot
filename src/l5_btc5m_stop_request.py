"""BTC5m STOP-AFTER-WINDOW over the watchdog's record: the lane's side.

ACCEPTING a request is behind `L5_BTC5M_BOUNDARY_STOP=ON` (the switch of
src/l5_btc5m_boundary_stop.py). Unset: `observe` and `boot` return at once
and nothing new can be stored. A stop that was ALREADY STORED is another
matter: it stays in force with the switch unset, under a new campaign id
and on a new commit (`guard`, reached from `BSTOP.requested`), until it is
explicitly resumed. A lane that never stored a stop has no record, `guard`
is never called, and nothing is read, written or logged.

THE GAP THIS CLOSES. The boundary stop could be requested only by SIGTERM or
by a file on the lane's own volume, and the operator can produce neither
without redeploying the lane -- the thing that must not happen while it is
armed. The lane already reads the independent watchdog's "no halt" record on
every step; the watchdog can carry one additive key, `btc5m_stop_request`,
in that record (src/l5_btc5m_stop_channel.py on the watchdog's line).

WHAT IS ACCEPTED. A request is acted on only when ALL of these hold:
  * it arrived in a record the halt gate judged PRESENT, FRESH and NOT
    halted -- an unreadable, stale, absent or halted record carries no stop
    request, and is handled by the existing halt path exactly as before;
  * it is well formed and its HMAC verifies with THIS lane's own secret
    (`L5_BTC5M_STOP_SECRET`): the watchdog is a carrier, not an authority;
  * it names THIS lane's campaign (`L5_EXPERIMENT_ID`), exactly;
  * it was not issued in the future, and its digest was not already spent
    by an authorized resume.
Anything else is REPORTED ONCE (`L5_BTC5M_STOP_REQUEST_IGNORED`, by digest
and reason) and changes nothing. No outcome arms, submits, clears or
extends anything: the only effect an accepted request has is to set the
one-way boundary-stop flag and to write the durable record below.

DURABLE. The acknowledged request is written (fsync + rename) beside the
lane's ledger before the acknowledgement is logged. A later boot that finds
it runs no arming ceremony, even if the watchdog no longer publishes the
request. A record that cannot be read is a stop in force (fail closed).

STATES.  STOP_REQUESTED -> STOPPING_AFTER_WINDOW -> STOPPED_CLEAN
                                                 -> STOPPED_UNRECONCILED
                                                 -> STOPPED_UNCLEAN
STOPPED_CLEAN is written only when, in addition to the lane's own evidence
(disarmed, every own order terminal by exact id), the VENUE was read and
agrees: none of our orders is in its open list and every market we still
hold is verified against its position rows by the campaign's existing
per-market verification (`venue_reconciliation`). When the venue could not
be read or does not agree, the state is STOPPED_UNRECONCILED with the
reasons. An order of ours still open AT THE VENUE is STOPPED_UNCLEAN.
Forward only. RESUMED is written only by `boot`, only for a finished stop,
and only on the owner's resume token: an HMAC over (this stop's digest, a
NEW campaign id) -- `L5_BTC5M_STOP_RESUME_EXPECT` names the digest,
`L5_BTC5M_STOP_RESUME_TOKEN` carries the token. Resuming removes the stop;
it arms nothing. The whole arming ceremony still has to pass.

THE HALT IS NOT THIS MODULE'S BUSINESS. Nothing here reads, writes or
delays a HALTED/STOPPED latch or the watchdog's halt.

Stdlib only.
"""
from __future__ import annotations

import datetime as dt
import hmac as _hmac
import json
import os
import tempfile
import threading
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from src import l5_btc5m_boundary_stop as BSTOP
from src import l5_btc5m_stop_protocol as SP

SECRET_ENV = "L5_BTC5M_STOP_SECRET"
CAMPAIGN_ENV = "L5_EXPERIMENT_ID"
RESUME_EXPECT_ENV = "L5_BTC5M_STOP_RESUME_EXPECT"
RESUME_TOKEN_ENV = "L5_BTC5M_STOP_RESUME_TOKEN"
STATE_FILE = "btc5m_stop_request.json"
SCHEMA = "l5-btc5m-stop/1"

NONE = "NONE"
STOP_REQUESTED = "STOP_REQUESTED"
STOPPING_AFTER_WINDOW = "STOPPING_AFTER_WINDOW"
STOPPED_CLEAN = "STOPPED_CLEAN"
STOPPED_UNCLEAN = "STOPPED_UNCLEAN"
STOPPED_UNRECONCILED = "STOPPED_UNRECONCILED"
RESUMED = "RESUMED"
TERMINAL = (STOPPED_CLEAN, STOPPED_UNCLEAN, STOPPED_UNRECONCILED)
IN_FORCE = (STOP_REQUESTED, STOPPING_AFTER_WINDOW) + TERMINAL
_RANK = {STOP_REQUESTED: 1, STOPPING_AFTER_WINDOW: 2,
         STOPPED_CLEAN: 3, STOPPED_UNCLEAN: 3, STOPPED_UNRECONCILED: 3}

SOURCE_WATCHDOG = "WATCHDOG_STOP_REQUEST"
SOURCE_DURABLE = "DURABLE_STOP_RECORD"
SOURCE_DURABLE_UNREADABLE = "DURABLE_STOP_RECORD_UNREADABLE"

#: a request may not claim to have been issued further ahead than this
MAX_FUTURE_S = 300.0

ABSENT, PRESENT, UNREADABLE = "ABSENT", "PRESENT", "UNREADABLE"

_LOCK = threading.RLock()
_PATH: Optional[str] = None
_EMIT: Optional[Callable[[str, Any], None]] = None
#: the stop record in force in this process (durable or memory-only)
_DOC: Optional[Dict[str, Any]] = None
#: digests spent by an authorized resume (from the durable record)
_SPENT: List[str] = []
_LAST_KEY: Optional[str] = None
_REPORTED: set = set()


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _reraise(exc: BaseException) -> None:
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


def _emit(kind: str, doc: Mapping[str, Any]) -> None:
    try:
        if _EMIT is not None:
            _EMIT(kind, dict(doc))
        else:
            print("%s %s" % (kind, json.dumps(dict(doc), sort_keys=True,
                                              default=str)), flush=True)
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)


def configure(path: Optional[str],
              emit: Optional[Callable[[str, Any], None]] = None) -> None:
    """Where the durable record lives (a file on the lane's own volume)
    and how lines are logged."""
    global _PATH, _EMIT
    _PATH, _EMIT = (str(path) if path else None), emit


def default_path(root: str) -> str:
    return os.path.join(str(root), STATE_FILE)


# ------------------------------------------------------------ durable file
def _load(path: Optional[str] = None
          ) -> Tuple[str, Optional[Dict[str, Any]]]:
    path = path or _PATH
    if not path:
        return (ABSENT, None)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        return (ABSENT, None)
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        return (UNREADABLE, None)
    try:
        doc = json.loads(text)
    except (ValueError, TypeError):
        return (UNREADABLE, None)
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA \
            or doc.get("state") not in IN_FORCE + (RESUMED,) \
            or not isinstance(doc.get("digest"), str):
        return (UNREADABLE, None)
    return (PRESENT, doc)


def _save(doc: Mapping[str, Any]) -> bool:
    if not _PATH:
        return False
    try:
        folder = os.path.dirname(os.path.abspath(_PATH))
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".l5stop.")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in doc.items()
                       if k != "durable_written"}, fh, sort_keys=True,
                      default=str)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, _PATH)
        return True
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        return False


# ---------------------------------------------------------------- judging
def evaluate(req: Any, *, env: Optional[Mapping[str, str]] = None,
             now: Optional[dt.datetime] = None,
             spent: Any = (), current_digest: Optional[str] = None
             ) -> Dict[str, Any]:
    """Pure decision over one request. `act` True only for a well-formed,
    authenticated, in-date request for THIS campaign that is not spent."""
    e = os.environ if env is None else env
    out: Dict[str, Any] = {"act": False, "reason": None, "digest": None,
                           "campaign_id": None}
    ok, why = SP.shape(req)
    if not ok:
        out["reason"] = why
        return out
    out["digest"] = SP.digest(req)
    secret = SP.usable_secret(e.get(SECRET_ENV))
    if secret is None:
        out["reason"] = "STOP_SECRET_UNSET"
        return out
    if not SP.verify(req, secret):
        out["reason"] = "STOP_REQUEST_BAD_AUTHENTICATOR"
        return out
    out["campaign_id"] = req["campaign_id"]
    at = now or _now()
    issued = SP.parse_utc(req["issued_utc"])
    if issued is None or (issued - at).total_seconds() > MAX_FUTURE_S:
        out["reason"] = "STOP_REQUEST_ISSUED_IN_FUTURE"
        return out
    mine = str(e.get(CAMPAIGN_ENV) or "").strip()
    if not mine:
        out["reason"] = "LANE_CAMPAIGN_ID_UNSET"
        return out
    if req["campaign_id"] != mine:
        out["reason"] = "STOP_REQUEST_WRONG_CAMPAIGN"
        return out
    if out["digest"] in set(spent or ()):
        out["reason"] = "STOP_REQUEST_REPLAYED"
        return out
    if current_digest is not None:
        out["reason"] = ("STOP_ALREADY_ACKNOWLEDGED"
                         if current_digest == out["digest"]
                         else "STOP_ALREADY_IN_FORCE")
        return out
    out["act"] = True
    return out


def observe(halt_state: Any, now: Optional[dt.datetime] = None
            ) -> Optional[Dict[str, Any]]:
    """Called with `HaltGate.state()` each time the lane reads the halt.
    NEVER RAISES and never changes what the caller does with the halt."""
    try:
        if not BSTOP.enabled():
            return None
        if not isinstance(halt_state, Mapping) \
                or halt_state.get("permitted") is not True:
            #: unreadable / stale / absent / halted: not a stop request
            return None
        rec = halt_state.get("record")
        req = rec.get(SP.FIELD) if isinstance(rec, Mapping) else None
        if req is None:
            return None
        return _consider(req, now or _now())
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        return None


def _consider(req: Any, now: dt.datetime) -> Optional[Dict[str, Any]]:
    global _LAST_KEY
    try:
        key = json.dumps(req, sort_keys=True, default=str)[:4096]
    except (TypeError, ValueError):
        key = repr(type(req))
    with _LOCK:
        if key == _LAST_KEY:
            return None                     # judged already; nothing new
        cur = _DOC.get("digest") if _DOC and _DOC.get("state") in IN_FORCE \
            and _DOC.get("digest") else None
        v = evaluate(req, now=now, spent=_SPENT, current_digest=cur)
        if v["reason"] != "STOP_REQUEST_ISSUED_IN_FUTURE":
            _LAST_KEY = key
        if v["act"]:
            return _acknowledge(req, v, now)
        if v["reason"] == "STOP_ALREADY_ACKNOWLEDGED":
            return v
        mark = (v["digest"] or key, v["reason"])
        if mark not in _REPORTED:
            _REPORTED.add(mark)
            _emit("L5_BTC5M_STOP_REQUEST_IGNORED", {
                "reason": v["reason"], "digest": v["digest"],
                "request_campaign_id": v["campaign_id"],
                "lane_campaign_id_set": bool(
                    str(os.environ.get(CAMPAIGN_ENV) or "").strip()),
                "effect": "none: the lane was neither stopped nor changed",
                "utc": now.isoformat()})
        return v


def _acknowledge(req: Mapping[str, Any], v: Mapping[str, Any],
                 now: dt.datetime) -> Dict[str, Any]:
    global _DOC
    in_window = BSTOP.active()
    #: the one-way flag FIRST: from this line no new market can open, even
    #: if the durable write below fails
    BSTOP.request(SOURCE_WATCHDOG)
    doc: Dict[str, Any] = {
        "schema": SCHEMA, "state": STOP_REQUESTED, "digest": v["digest"],
        "campaign_id": req["campaign_id"], "source": SOURCE_WATCHDOG,
        "request": SP.public_view(req), "acked_utc": now.isoformat(),
        "durable": True, "final": None, "resumed": None,
        "spent_digests": list(_SPENT),
        "history": [{"state": STOP_REQUESTED, "at_utc": now.isoformat(),
                     "detail": {"in_window": in_window}}]}
    doc["durable_written"] = _save(doc)
    _DOC = doc
    _emit("L5_BTC5M_STOP_ACK", {
        "digest": v["digest"], "campaign_id": req["campaign_id"],
        "issued_utc": req["issued_utc"], "reason": req["reason"][:80],
        "state": STOP_REQUESTED, "in_window": in_window,
        "durable_written": doc["durable_written"],
        "effect": ("no further market will be opened; a window already "
                   "holding exposure finishes under its existing cutoffs"),
        "utc": now.isoformat()})
    if in_window:
        transition(STOPPING_AFTER_WINDOW, {"in_window": True}, now)
    return dict(v, acknowledged=True)


# ------------------------------------------------------------- lifecycle
def transition(state: str, detail: Optional[Mapping[str, Any]] = None,
               now: Optional[dt.datetime] = None) -> Optional[str]:
    """Move the stop FORWARD (never back, never out of a terminal state).
    Covers every source: a SIGTERM or stop-file stop is tracked in memory
    only, a watchdog request durably. Returns the state now in force."""
    global _DOC
    if state not in _RANK:
        return None
    at = now or _now()
    with _LOCK:
        if _DOC is None or _DOC.get("state") not in IN_FORCE:
            req = BSTOP.requested()
            if req is None:
                return None
            _DOC = {"schema": SCHEMA, "state": STOP_REQUESTED,
                    "digest": None, "campaign_id": None,
                    "source": req.get("source"), "request": None,
                    "acked_utc": req.get("at_utc"), "durable": False,
                    "final": None, "resumed": None,
                    "spent_digests": list(_SPENT), "history": []}
            _file_stop_durable(_DOC)
        cur = _DOC["state"]
        if _RANK[state] <= _RANK.get(cur, 0):
            return cur
        _DOC["state"] = state
        _DOC["history"] = (list(_DOC.get("history") or [])
                           + [{"state": state, "at_utc": at.isoformat(),
                               "detail": dict(detail or {})}])[-32:]
        if state in TERMINAL:
            _DOC["final"] = dict(detail or {}, at_utc=at.isoformat())
        if _DOC.get("durable"):
            _DOC["durable_written"] = _save(_DOC)
        return state


def finalize(clean: bool, detail: Mapping[str, Any],
             now: Optional[dt.datetime] = None, *,
             unreconciled: Any = None) -> Optional[str]:
    """`unreconciled`: the reasons the venue could not be read or does not
    agree (`venue_reconciliation`). Never upgrades an unclean stop."""
    unrec = [str(x) for x in (unreconciled or ())]
    if not clean:
        state = STOPPED_UNCLEAN
    elif unrec:
        state = STOPPED_UNRECONCILED
        detail = dict(detail, unreconciled=unrec)
    else:
        state = STOPPED_CLEAN
    return transition(state, detail, now)


def _file_stop_durable(doc: Dict[str, Any]) -> None:
    """A STOP-FILE stop is stored too (never a SIGTERM: every redeploy
    sends one). The record names the file; it stays in force while that
    file exists, whatever `L5_BTC5M_STOP_FILE` or the switch later say."""
    if doc.get("source") != BSTOP.SOURCE_FILE or not _PATH:
        return
    path = str(os.environ.get(BSTOP.STOP_FILE_ENV) or "").strip()
    if not path:
        return
    doc.update(durable=True, digest="", stop_file=path)
    doc["durable_written"] = _save(doc)


def status() -> Dict[str, Any]:
    """The `boundary_stop` block of the lane's /status. Digest only."""
    with _LOCK:
        req = BSTOP.requested()
        d = _DOC if _DOC and _DOC.get("state") in IN_FORCE else None
        return {
            "requested": req is not None,
            "source": (d or {}).get("source") or (req or {}).get("source"),
            "state": (d["state"] if d else
                      (STOP_REQUESTED if req is not None else NONE)),
            "acknowledged_digest": (d or {}).get("digest") or None,
            "campaign_id": (d or {}).get("campaign_id"),
            "acked_utc": (d or {}).get("acked_utc"),
            "durable": bool((d or {}).get("durable")),
            "durable_written": (d or {}).get("durable_written"),
            "final": (d or {}).get("final"),
            "last_resumed_digest": (_SPENT[-1] if _SPENT else None),
            "labels": ("STOPPED_CLEAN: disarmed, every own order read "
                       "terminal by exact id, ledger readable, none of our "
                       "orders in the venue's open list and every held "
                       "market verified against the venue's position rows. "
                       "STOPPED_UNRECONCILED: stopped, but the venue could "
                       "not be read or does not agree (final.unreconciled). "
                       "Nothing here says the lane may trade; resuming "
                       "needs the owner's resume token and the whole arming "
                       "ceremony."),
        }


def in_force() -> bool:
    with _LOCK:
        return bool(_DOC and _DOC.get("state") in IN_FORCE)


# ------------------------------------------------------------------- boot
def _resume_verdict(doc: Mapping[str, Any], e: Mapping[str, str],
                    lane_latched: Optional[bool]) -> Tuple[bool, str]:
    expect = str(e.get(RESUME_EXPECT_ENV) or "").strip()
    token = str(e.get(RESUME_TOKEN_ENV) or "").strip()
    if doc.get("source") == BSTOP.SOURCE_FILE:
        #: a stop-file stop ends when the file it names is removed
        return (False, "RESUME_BY_REMOVING_THE_STOP_FILE")
    if not expect and not token:
        return (False, "RESUME_NOT_REQUESTED")
    if doc.get("state") not in TERMINAL:
        return (False, "RESUME_REFUSED_STOP_NOT_FINISHED")
    if not expect or not _hmac.compare_digest(expect, str(doc.get("digest"))):
        return (False, "RESUME_EXPECT_MISMATCH")
    secret = SP.usable_secret(e.get(SECRET_ENV))
    if secret is None:
        return (False, "STOP_SECRET_UNSET")
    cid = str(e.get(CAMPAIGN_ENV) or "").strip()
    if not cid:
        return (False, "LANE_CAMPAIGN_ID_UNSET")
    if cid == str(doc.get("campaign_id")):
        return (False, "RESUME_REQUIRES_NEW_CAMPAIGN_ID")
    if not token or not _hmac.compare_digest(
            token, SP.resume_token(doc["digest"], cid, secret)):
        return (False, "RESUME_TOKEN_INVALID")
    if lane_latched is not False:
        #: a latch (or a state that could not be read) is cleared by its
        #: own owner reset first; a resume never stands in for that
        return (False, "RESUME_REFUSED_LANE_LATCHED_OR_UNREADABLE")
    return (True, "RESUME_AUTHORIZED")


def _find(e: Mapping[str, str], paths: Any = None
          ) -> Tuple[str, Optional[Dict[str, Any]], Optional[str]]:
    """(kind, record, path) over every place a record may be: the
    configured path, then `BSTOP.durable_paths` (so re-pointing the state
    root cannot hide a stop stored under the default one). An unreadable
    record or one in force wins over a resumed one."""
    cands: List[str] = []
    for p in ([_PATH] if _PATH else []) + list(
            paths if paths is not None else BSTOP.durable_paths(e)):
        if p and p not in cands:
            cands.append(p)
    resumed: Optional[Tuple[str, Optional[Dict[str, Any]], str]] = None
    for p in cands:
        kind, doc = _load(p)
        if kind == ABSENT and BSTOP.present(p) is None:
            kind = UNREADABLE           # cannot be examined: not "absent"
        if kind == UNREADABLE:
            return (UNREADABLE, None, p)
        if kind == PRESENT and doc is not None:
            if doc.get("state") != RESUMED:
                return (PRESENT, doc, p)
            resumed = resumed or (PRESENT, doc, p)
    return resumed or (ABSENT, None, None)


def _file_stop_removed(doc: Mapping[str, Any]) -> bool:
    """A stored STOP-FILE stop whose file is positively gone."""
    return (doc.get("source") == BSTOP.SOURCE_FILE
            and bool(doc.get("stop_file"))
            and BSTOP.present(str(doc.get("stop_file"))) is False)


def _boot(at: dt.datetime, e: Mapping[str, str],
          lane_latched: Optional[bool], switch_on: bool,
          paths: Any = None) -> Dict[str, Any]:
    global _DOC, _SPENT, _PATH
    mark = BSTOP.request if switch_on else BSTOP.guard_hit
    out: Dict[str, Any] = {
        "enabled": switch_on, "stop_in_force": False, "state": NONE,
        "digest": None, "state_path_set": bool(_PATH),
        "secret_set": SP.usable_secret(e.get(SECRET_ENV)) is not None,
        "campaign_id_set": bool(str(e.get(CAMPAIGN_ENV) or "").strip()),
        "resume": None, "utc": at.isoformat()}
    with _LOCK:
        kind, doc, where = _find(e, paths)
        if where and where != _PATH:
            #: the record is where it was STORED; later writes go there
            out["record_found_at_other_root"] = True
            _PATH = where
        if kind == UNREADABLE:
            mark(SOURCE_DURABLE_UNREADABLE)
            _DOC = {"schema": SCHEMA, "state": STOP_REQUESTED, "digest": None,
                    "campaign_id": None, "source": SOURCE_DURABLE_UNREADABLE,
                    "request": None, "acked_utc": None, "durable": False,
                    "final": None, "resumed": None, "spent_digests": [],
                    "history": []}
            out.update(stop_in_force=True, state=STOP_REQUESTED,
                       reason="STOP_RECORD_UNREADABLE",
                       note=("the durable stop record exists but cannot be "
                             "read; it may be a stop, so this boot does not "
                             "arm. Inspect the file on the lane's volume."))
        elif kind == PRESENT and doc is not None:
            _SPENT = [str(x) for x in (doc.get("spent_digests") or [])]
            if doc.get("state") == RESUMED:
                out.update(state=RESUMED, digest=doc.get("digest"))
            else:
                if not switch_on:
                    #: NOTHING IS RESUMED WITH THE SWITCH UNSET
                    ok, why = (False, "RESUME_REQUIRES_THE_SWITCH_ON")
                elif _file_stop_removed(doc):
                    ok, why = (True, "STOP_FILE_REMOVED")
                else:
                    ok, why = _resume_verdict(doc, e, lane_latched)
                out["resume"] = why
                out["digest"] = doc.get("digest") or None
                if ok:
                    spent = _SPENT + ([doc["digest"]] if doc.get("digest")
                                      else [])
                    done = dict(doc, state=RESUMED, resumed={
                        "at_utc": at.isoformat(),
                        "from_state": doc.get("state"), "by": why,
                        "new_campaign_id": str(
                            e.get(CAMPAIGN_ENV) or "").strip()},
                        spent_digests=spent)
                    if _save(done):
                        _SPENT = list(spent)
                        out.update(state=RESUMED)
                        _emit("L5_BTC5M_STOP_RESUMED", {
                            "digest": doc.get("digest") or None,
                            "stopped_campaign_id": doc.get("campaign_id"),
                            "new_campaign_id": done["resumed"][
                                "new_campaign_id"],
                            "from_state": doc.get("state"), "by": why,
                            "effect": ("the stop is removed. Nothing is "
                                       "armed by this: every arming gate "
                                       "still has to pass"),
                            "utc": at.isoformat()})
                        return out
                    out["resume"] = "RESUME_NOT_RECORDED"
                mark(SOURCE_DURABLE)
                _DOC = dict(doc, durable=True)
                out.update(stop_in_force=True, state=doc.get("state"),
                           campaign_id=doc.get("campaign_id"),
                           acked_utc=doc.get("acked_utc"),
                           reason=("DURABLE_STOP_IN_FORCE" if switch_on else
                                   "DURABLE_STOP_IN_FORCE_SWITCH_UNSET"))
                if not switch_on:
                    out["note"] = (
                        "a stop was stored on this lane's volume and has "
                        "not been resumed. It stays in force although %s "
                        "is not ON: no market is opened and no arming "
                        "ceremony runs. Resume needs the switch ON and the "
                        "owner's resume token for a new campaign id."
                        % BSTOP.ENABLE_ENV)
        if switch_on and not out["stop_in_force"]:
            #: a STOP-FILE stop seen at boot is stored as well
            req = BSTOP.requested(e)
            if req is not None and req.get("source") == BSTOP.SOURCE_FILE:
                transition(STOP_REQUESTED, None, at)
                if _DOC is None:
                    _DOC = {"schema": SCHEMA, "state": STOP_REQUESTED,
                            "digest": None, "campaign_id": None,
                            "source": BSTOP.SOURCE_FILE, "request": None,
                            "acked_utc": req.get("at_utc"), "durable": False,
                            "final": None, "resumed": None,
                            "spent_digests": list(_SPENT), "history": []}
                    _file_stop_durable(_DOC)
                out.update(stop_in_force=True, state=STOP_REQUESTED,
                           reason="STOP_FILE_PRESENT",
                           durable_written=_DOC.get("durable_written"))
    if switch_on or out["stop_in_force"]:
        _emit("L5_BTC5M_STOP_BOOT", out)
    return out


def boot(now: Optional[dt.datetime] = None, *,
         env: Optional[Mapping[str, str]] = None,
         lane_latched: Optional[bool] = None) -> Dict[str, Any]:
    """Read the durable record ONCE at process start (switch ON; with the
    switch unset the same reading is reached through `guard`).

    `lane_latched`: False only when the lane's persistent state was
    positively read and is not HALTED/STOPPED.
    """
    e = os.environ if env is None else env
    if not BSTOP.enabled(e):
        return {"enabled": False, "stop_in_force": False}
    return _boot(now or _now(), e, lane_latched, True)


def guard(paths: Any, env: Optional[Mapping[str, str]] = None
          ) -> Optional[Dict[str, Any]]:
    """SWITCH UNSET, and something exists where a stop record is kept
    (called by `BSTOP.requested`, at most until it answers). Returns the
    stop in force, or None when every record found was explicitly resumed.
    Resumes nothing, arms nothing; a record that cannot be read is a
    stop."""
    e = os.environ if env is None else env
    try:
        out = _boot(_now(), e, None, False, list(paths))
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        return BSTOP.guard_hit(SOURCE_DURABLE_UNREADABLE)
    if not out.get("stop_in_force"):
        return None
    return BSTOP.guard_hit(SOURCE_DURABLE)


def _reset_for_tests() -> None:
    global _PATH, _EMIT, _DOC, _SPENT, _LAST_KEY, _REPORTED
    _PATH, _EMIT, _DOC, _SPENT, _LAST_KEY = None, None, None, [], None
    _REPORTED = set()
