"""BTC5m WINDOW-BOUNDARY STOP: "stop after the current window", default OFF.

WHY (incident 2026-12-16 18:26Z). The only way to stop the lane was to
change a service variable. The platform then replaces the deployment at a
time nobody controls (1-11 minutes observed) and the runner had no SIGTERM
handler, so the armed process opened the 18:30Z market after the stop was
requested and was killed in the middle of it.

WHAT. One in-process, ONE-WAY flag: "a stop has been requested". Once it is
set in a process it is never cleared in that process. It has two sources,
both only read when `L5_BTC5M_BOUNDARY_STOP=ON`:

  SIGTERM            the handler sets the flag. Nothing else happens in the
                     handler while a window is being worked; outside a
                     window the process simply exits 0.
  L5_BTC5M_STOP_FILE a path on the lane's own volume. The file EXISTING is
                     the request; its content is never read. A path that
                     cannot be examined reads as a request (fail closed).

A THIRD SOURCE sets the same flag through `request()`: an authenticated
stop-after-window request carried by the watchdog's record, or its durable
copy found at boot (src/l5_btc5m_stop_request.py). That is what lets the
operator stop the lane WITHOUT restarting it.

WHAT A REQUEST DOES (enforced by the callers, never here):

  * no NEW market is opened: a market this ledger holds no exposure in is
    refused at the executor's own submission gate, at the session start,
    and by the runner's window loops;
  * a market already opened is left ALONE: it runs to its existing
    cutoffs and its own close cancels every order by exact id and re-reads
    each one, exactly as an unstopped window does;
  * afterwards the durable state goes ARMED -> MONITOR (never over a
    latch) and the process exits or stays resident and disarmed.

A STORED STOP SURVIVES CONFIGURATION CHANGES (owner decision 2026-12-16).
With the switch UNSET, `requested()` still asks ONE question, once per
process: does a durable stop record exist on the lane's volume (beside the
authorization ledger, or at the default state root)? No such file -- the
case for every lane that never stored a stop -- and the answer is None
forever, exactly as before. A file that exists is judged by
src/l5_btc5m_stop_request.py (`guard`): a stop that was stored and not
explicitly resumed is IN FORCE whatever the switch, the campaign id or the
commit now say, and a record that cannot be read is a stop. Nothing is
resumed with the switch unset.

A REQUEST CAN ONLY REDUCE ACTIVITY. Nothing here arms, submits, extends a
deadline, clears a latch or releases a reservation, and there is no way to
withdraw a request short of a new process -- which must pass the whole
arming ceremony again, and refuses to while the stop file is still there.

Stdlib only: imported by the executor and the runner.
"""
from __future__ import annotations

import datetime as dt
import os
import signal
import threading
import time
from typing import Any, Dict, Iterable, Mapping, Optional

ENABLE_ENV = "L5_BTC5M_BOUNDARY_STOP"
ENABLE_TOKEN = "ON"
STOP_FILE_ENV = "L5_BTC5M_STOP_FILE"

#: DRAIN PROBE (default off; a measurement aid for a DISARMED restart test).
#: Seconds this process stays alive after a SIGTERM that arrives OUTSIDE a
#: window, writing one line every DRAIN_PROBE_STEP_S, before it exits 0. It
#: runs inside the signal handler on the main thread, so nothing else the
#: main thread does can run meanwhile, and the stop flag is already set.
#: What it measures: whether the platform waits the configured drain time
#: before SIGKILL (the last line written shows how long it was allowed).
DRAIN_PROBE_ENV = "L5_BTC5M_STOP_DRAIN_PROBE_S"
DRAIN_PROBE_STEP_S = 5.0
DRAIN_PROBE_MAX_S = 900.0

SOURCE_SIGTERM = "SIGTERM"
SOURCE_FILE = "STOP_FILE"
SOURCE_FILE_UNREADABLE = "STOP_FILE_UNREADABLE"

#: WHERE A DURABLE STOP RECORD MAY BE (see src/l5_btc5m_stop_request.py; the
#: names are pinned equal to the runner's and that module's by test). The
#: runner keeps it in the directory of the authorization ledger; the default
#: root is looked at as well so that re-pointing that variable cannot hide
#: a stop that was stored under the default.
AUTH_LEDGER_ENV = "L5_LIVE_AUTH_LEDGER"
DEFAULT_AUTH_LEDGER = "/state/btc5m/auth.jsonl"
DURABLE_NAME = "btc5m_stop_request.json"
SOURCE_DURABLE = "DURABLE_STOP_RECORD"
SOURCE_DURABLE_UNREADABLE = "DURABLE_STOP_RECORD_UNREADABLE"

#: refusal reason at every layer
REASON = "STOP_AFTER_WINDOW_REQUESTED"

#: the one-way flag. `_REQ` is None or {"source", "at_utc"}.
_REQ: Optional[Dict[str, Any]] = None
#: SWITCH-UNSET GUARD. `_GUARD_SEEN`: the candidate paths already found
#: empty in this process (nothing can store a stop while the switch is
#: unset, so one look is enough). `_GUARD`: the stored stop found in force.
_GUARD_SEEN: Optional[tuple] = None
_GUARD: Optional[Dict[str, Any]] = None
#: True from just before a window's session is built until the runner's
#: loop has dealt with it. The SIGTERM handler never exits while it is set.
_ACTIVE = False


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(ENABLE_ENV) or "").strip() == ENABLE_TOKEN


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def request(source: str) -> Dict[str, Any]:
    """Set the flag (first request wins; it is never cleared)."""
    global _REQ
    if _REQ is None:
        _REQ = {"source": str(source), "at_utc": _now_iso()}
    return dict(_REQ)


def _file_request(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    e = os.environ if env is None else env
    p = str(e.get(STOP_FILE_ENV) or "").strip()
    if not p:
        return None
    try:
        os.lstat(p)
    except FileNotFoundError:
        return None
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        #: a path we cannot examine could be hiding a request
        return SOURCE_FILE_UNREADABLE
    return SOURCE_FILE


def durable_paths(env: Optional[Mapping[str, str]] = None) -> tuple:
    """Every place a durable stop record may be: the configured state root
    first, then the default one."""
    e = os.environ if env is None else env
    out = []
    for led in (str(e.get(AUTH_LEDGER_ENV) or "").strip()
                or DEFAULT_AUTH_LEDGER, DEFAULT_AUTH_LEDGER):
        p = os.path.join(os.path.dirname(led), DURABLE_NAME)
        if p not in out:
            out.append(p)
    return tuple(out)


def present(path: str) -> Optional[bool]:
    """Is there something at `path`? None: it cannot be examined."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None
    return True


def guard_hit(source: str) -> Dict[str, Any]:
    """Record the stored stop found with the switch unset (first wins)."""
    global _GUARD
    if _GUARD is None:
        _GUARD = {"source": str(source), "at_utc": _now_iso()}
    return dict(_GUARD)


def _stored_stop(env: Optional[Mapping[str, str]] = None
                 ) -> Optional[Dict[str, Any]]:
    """SWITCH UNSET: the stored stop in force, or None. One look per
    process at paths that hold nothing; a record that exists is judged by
    the stop-request module, and anything that goes wrong is a stop."""
    global _GUARD_SEEN
    if _GUARD is not None:
        return dict(_GUARD)
    paths = durable_paths(env)
    if _GUARD_SEEN == paths:
        return None
    found = [p for p in paths if present(p) is not False]
    if not found:
        _GUARD_SEEN = paths
        return None
    try:
        from src import l5_btc5m_stop_request as _sreq
        got = _sreq.guard(found, env)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return guard_hit(SOURCE_DURABLE_UNREADABLE)
    if got is None:
        _GUARD_SEEN = paths          # every record found was RESUMED
    return got


def requested(env: Optional[Mapping[str, str]] = None
              ) -> Optional[Dict[str, Any]]:
    """The stop request in force, or None. Switch unset: None unless a
    stop was STORED on the volume and never resumed (`_stored_stop`)."""
    if not enabled(env):
        return _stored_stop(env)
    if _REQ is not None:
        return dict(_REQ)
    src = _file_request(env)
    if src is not None:
        return request(src)
    return None


def set_active(on: bool) -> None:
    global _ACTIVE
    _ACTIVE = bool(on)


def active() -> bool:
    return _ACTIVE


#: order states that may still be working (mirrors the executor's OPEN)
_WORKING = ("NEW", "LIVE", "UNCERTAIN")


def market_opened(orders: Any, market: Any) -> Optional[bool]:
    """Does the ledger hold exposure in `market`: an order that may still
    be working, or any filled quantity? None: unreadable.

    Rows that were refused, rejected or cancelled unfilled are NOT an
    opening: a market with only those has nothing to finish."""
    try:
        for r in orders.values():
            if r.get("market") != market:
                continue
            if r.get("state") in _WORKING:
                return True
            if float(str(r.get("filled_qty") or "0")) > 0:
                return True
        return False
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None


def new_market_refusal(orders: Any, market: Any,
                       env: Optional[Mapping[str, str]] = None
                       ) -> Optional[str]:
    """Why nothing may be submitted for `market`, or None.

    Refuses only while a stop is requested AND this ledger has no exposure in
    the market (or cannot say). A market we already hold or are working
    is never refused here: its window finishes under its own rules."""
    if requested(env) is None:
        return None
    if market_opened(orders, market) is True:
        return None
    return REASON


def drain_probe_s(env: Optional[Mapping[str, str]] = None) -> float:
    e = os.environ if env is None else env
    try:
        v = float(str(e.get(DRAIN_PROBE_ENV) or "0").strip())
    except ValueError:
        return 0.0
    return min(max(v, 0.0), DRAIN_PROBE_MAX_S) if v == v else 0.0


def _write(line: str) -> None:
    try:
        os.write(1, (line + "\n").encode())
    except OSError:
        pass


def _on_sigterm(signum: int, frame: Any) -> None:
    first = _REQ is None
    request(SOURCE_SIGTERM)
    if _ACTIVE:
        #: a window is being worked: the loop finishes it, cancels with
        #: confirmation and then exits. Nothing is printed from here (a
        #: handler may interrupt a print in progress).
        return
    t0 = time.time()
    hold = drain_probe_s() if first else 0.0
    if hold > 0:
        _write('L5_BTC5M_DRAIN_PROBE {"event": "SIGTERM_RECEIVED", '
               '"pid": %d, "unix": %.3f, "hold_s": %.1f}'
               % (os.getpid(), t0, hold))
        while time.time() - t0 < hold:
            time.sleep(min(DRAIN_PROBE_STEP_S,
                           max(0.0, hold - (time.time() - t0))))
            _write('L5_BTC5M_DRAIN_PROBE {"event": "STILL_ALIVE", '
                   '"elapsed_s": %.1f}' % (time.time() - t0))
    _write('L5_BTC5M_BOUNDARY_STOP {"source": "SIGTERM", "in_window": false, '
           '"action": "EXIT_0", "pid": %d, "unix": %.3f}'
           % (os.getpid(), time.time()))
    raise SystemExit(0)


def install() -> Dict[str, Any]:
    """Install the SIGTERM handler when the switch is ON. Main thread only.
    Never raises; says what it did."""
    if not enabled():
        return {"installed": False, "reason": "SWITCH_OFF"}
    if threading.current_thread() is not threading.main_thread():
        return {"installed": False, "reason": "NOT_MAIN_THREAD"}
    try:
        signal.signal(signal.SIGTERM, _on_sigterm)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"installed": False, "reason": type(exc).__name__}
    return {"installed": True, "reason": None,
            "stop_file_set": bool(
                str(os.environ.get(STOP_FILE_ENV) or "").strip())}


def _reset_for_tests() -> None:
    global _REQ, _ACTIVE, _GUARD, _GUARD_SEEN
    _REQ, _ACTIVE, _GUARD, _GUARD_SEEN = None, False, None, None
