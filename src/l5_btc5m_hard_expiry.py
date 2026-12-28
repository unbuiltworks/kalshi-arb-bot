"""BTC5m CAMPAIGN HARD EXPIRY: one effective deadline, enforced at submit.

WHY (incident 2026-12-11, owner-authorized expiry 01:00Z). The lane traded
the 0100z and 0105z windows because (a) the arming package was regenerated
for a later start and every document it printed carried 01:25Z -- the
package derives the end from `t0 + n * 5m`, so nothing in the deployed
configuration ever said 01:00Z -- and (b) the stop depended on an
agent-scheduled L5_SUBMIT_PAUSE redeploy that never happened. The executor
enforced only `L5_BTC5M_NOT_AFTER` at order time.

WHAT. `effective()` is the MINIMUM of every configured expiry / not-after /
last-window-end the lane can see:

  L5_BTC5M_HARD_EXPIRY_UTC        explicit owner field (new)
  L5_BTC5M_NOT_AFTER              executor deadline
  L5_LIVE_AUTH_NOT_AFTER          authorization deadline
  L5_PERSISTENT_ENVELOPE          .expires_utc
  L5_CAMPAIGN_APPROVAL_BTC5M      .hard_expiry_utc, .expires_utc,
                                  .last_open_utc + 5m, max(window_starts) + 5m
  L5_BTC5M_CAMPAIGN_LOSS_HALT     .expires_utc
  L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN .expires_utc, last of .markets + 5m

FAIL CLOSED: a source that is SET but unreadable makes the whole answer
unreadable, and the caller refuses. An absent source contributes nothing.
`L5_LIVE_AUTH_MAX_WINDOWS` is a count, not a time, and is enforced by the
authorization layer; it is not a source here.

Stdlib only: this module is imported by the executor, the runner and the
arming package and must not widen any import closure.
"""
from __future__ import annotations

from contextvars import ContextVar
import threading
import datetime as dt
import json
import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

HARD_EXPIRY_ENV = "L5_BTC5M_HARD_EXPIRY_UTC"
WINDOW_S = 300

# One synchronous submit, scoped to the worker sending that leg. Never
# put a callback in a serialized order, a credential, or a shared field
# on the transport. This is an additional veto, never a grant.
ORDER_CHECK = ContextVar("l5_5m_order_check", default=None)
#: INDEPENDENT ACCUMULATION V1: the executor's final maker validator for the
#: order being sent, callable(stage, intent, body). The transport calls it on
#: the exact body immediately before the preview ("PREVIEW") and again
#: immediately before the order POST ("POST"). Absent in every other mode.
FINAL_CHECK = ContextVar("l5_btc5m_final_check", default=None)

# An observation of one synchronous preview, never a trading grant.
IOC_PREVIEW = ContextVar("l5_btc5m_ioc_preview", default=None)

# POSITION CYCLE maker orders: the same one-use observation of one synchronous
# preview. Set only by the BTC5m executor with the position cycle on; never a
# grant. It can only prove that a refusal was raised inside the preview
# boundary, on the sending thread, before the order POST was attempted.
MAKER_PREVIEW = ContextVar("l5_btc5m_maker_preview", default=None)


class PreviewAttempt:
    """One-use evidence. No shared last-request flags or serialized tokens."""

    def __init__(self, transport, request):
        self.owner = threading.current_thread()
        self.transport = transport
        self.request = request
        self.expected = dict(request)
        self.started = self.invalid = False
        self.refusal = None

    def begin(self, transport, request):
        if (self.started or threading.current_thread() is not self.owner
                or self.transport is not transport
                or request is not self.request or request != self.expected):
            self.invalid = True
        self.started = True

    def proved(self, exc):
        return (not self.invalid and self.started and exc is not None
                and threading.current_thread() is self.owner
                and exc is self.refusal and self.request == self.expected)


#: refusal reasons
EXPIRED = "CAMPAIGN_HARD_EXPIRY"
UNREADABLE = "CAMPAIGN_HARD_EXPIRY_UNREADABLE"
WINDOW_AFTER = "CAMPAIGN_HARD_EXPIRY_WINDOW_ENDS_AFTER"
REASONS = (EXPIRED, UNREADABLE, WINDOW_AFTER)

_PLAIN = (HARD_EXPIRY_ENV, "L5_BTC5M_NOT_AFTER", "L5_LIVE_AUTH_NOT_AFTER")
_DOCS = ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M",
         "L5_BTC5M_CAMPAIGN_LOSS_HALT", "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN")


class _Bad(ValueError):
    pass


def parse_utc(raw: Any) -> Optional[dt.datetime]:
    """ISO-8601 with an explicit zone; naive or unreadable is None."""
    try:
        t = dt.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        return None
    return t.astimezone(dt.timezone.utc)


def slug_window_start(market: Any) -> Optional[dt.datetime]:
    """Window start from a slug ending `-YYYY-MM-DD-HHMMz`, or None."""
    if not isinstance(market, str) or len(market) < 17:
        return None
    tail = market[-17:]
    if tail[0] != "-" or tail[-1] != "z":
        return None
    try:
        return dt.datetime.strptime(tail[1:16], "%Y-%m-%d-%H%M").replace(
            tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def _need(name: str, raw: Any) -> dt.datetime:
    t = parse_utc(raw)
    if t is None:
        raise _Bad(name)
    return t


def sources(env: Optional[Mapping[str, str]] = None
            ) -> List[Tuple[str, dt.datetime]]:
    """Every configured deadline as (name, utc). Raises _Bad(name) on a set
    but unreadable source."""
    e = os.environ if env is None else env
    out: List[Tuple[str, dt.datetime]] = []
    step = dt.timedelta(seconds=WINDOW_S)
    for k in _PLAIN:
        raw = (e.get(k) or "").strip()
        if raw:
            out.append((k, _need(k, raw)))
    for k in _DOCS:
        raw = (e.get(k) or "").strip()
        if not raw:
            continue
        try:
            doc = json.loads(raw)
        except ValueError:
            raise _Bad(k)
        if not isinstance(doc, Mapping):
            raise _Bad(k)
        for f in ("hard_expiry_utc", "expires_utc"):
            if doc.get(f) not in (None, ""):
                out.append(("%s.%s" % (k, f), _need("%s.%s" % (k, f), doc[f])))
        if doc.get("last_open_utc") not in (None, ""):
            n = "%s.last_open_utc" % k
            out.append((n + "+5m", _need(n, doc["last_open_utc"]) + step))
        ws = doc.get("window_starts")
        if isinstance(ws, list) and ws:
            n = "%s.window_starts" % k
            out.append((n + "[-1]+5m",
                        max(_need(n, w) for w in ws) + step))
        mk = doc.get("markets")
        if isinstance(mk, list) and mk:
            starts = [slug_window_start(m) for m in mk]
            if any(s is None for s in starts):
                raise _Bad("%s.markets" % k)
            out.append(("%s.markets[-1]+5m" % k, max(starts) + step))
    return out


def effective(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """{"ok", "expiry" (utc or None), "binding", "sources", "why"}."""
    try:
        got = sources(env)
    except _Bad as b:
        return {"ok": False, "expiry": None, "binding": None, "sources": [],
                "why": "%s:%s" % (UNREADABLE, b)}
    if not got:
        return {"ok": True, "expiry": None, "binding": None, "sources": [],
                "why": None}
    name, t = min(got, key=lambda x: x[1])
    return {"ok": True, "expiry": t, "binding": name,
            "sources": [(n, x.isoformat()) for n, x in got], "why": None}


def refusal(market: Any, now: dt.datetime,
            env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Why no new order may be submitted for `market` at `now`, or None.

    Refuses after the effective expiry (the same `>` as NOT_AFTER), on an unreadable source, and for
    any window that ENDS after the expiry (no order may outlive it)."""
    eff = effective(env)
    if not eff["ok"]:
        return UNREADABLE
    exp = eff["expiry"]
    if exp is None:
        return None
    if now > exp:
        return EXPIRED
    ws = slug_window_start(market)
    if ws is not None and ws + dt.timedelta(seconds=WINDOW_S) > exp:
        return WINDOW_AFTER
    return None


def passed(now: dt.datetime, env: Optional[Mapping[str, str]] = None
           ) -> Optional[str]:
    """EXPIRED / UNREADABLE when the campaign as a whole is over, else None
    (market-independent; used to unwind and to refuse re-arming)."""
    eff = effective(env)
    if not eff["ok"]:
        return UNREADABLE
    if eff["expiry"] is not None and now > eff["expiry"]:
        return EXPIRED
    return None


def package_failures(pkg: Mapping[str, str]) -> List[Tuple[str, Any, str]]:
    """Consistency of an arming package's documents.

    The explicit owner field must be present, equal in the approval and the
    env, and <= every other source; every document's deadline must be the
    same instant (one campaign, one end), and the last window must end at
    or before the hard expiry."""
    bad: List[Tuple[str, Any, str]] = []
    try:
        got = dict(sources(pkg))
    except _Bad as b:
        return [("hard_expiry", str(b), "UNREADABLE")]
    hx = got.get(HARD_EXPIRY_ENV)
    ax = got.get("L5_CAMPAIGN_APPROVAL_BTC5M.hard_expiry_utc")
    if hx is None or ax is None:
        return [("hard_expiry", None, "OWNER_HARD_EXPIRY_MISSING")]
    if hx != ax:
        bad.append(("hard_expiry", None, "APPROVAL_DIFFERS_FROM_ENV"))
    for n, t in got.items():
        if t < hx:
            continue
        if n.endswith("+5m"):
            if t > hx:
                bad.append(("hard_expiry", n, "WINDOW_ENDS_AFTER_HARD_EXPIRY"))
        elif t != hx:
            bad.append(("hard_expiry", n, "DEADLINE_DIFFERS_FROM_HARD_EXPIRY"))
    for n, t in got.items():
        if t < hx and not n.endswith("+5m"):
            bad.append(("hard_expiry", n, "DEADLINE_DIFFERS_FROM_HARD_EXPIRY"))
    return bad
