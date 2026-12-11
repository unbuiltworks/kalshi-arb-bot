"""BTC5m DURABLE CAMPAIGN TRANSITION. DEFAULT OFF. FAIL CLOSED.

WHY (2026-12, issue #251). Ending owner-approved campaign X at its window
boundary and starting owner-approved campaign Y needed a Claude session to
set ~34 variables, pin the commit, move the watchdog's expiry and verify
ARM/preflight inside a ~4-minute gap. Worker restarts of that session
repeatedly made us miss Y's first window, and a lane booted after its first
window is (correctly) refused CAMPAIGN_ALREADY_STARTED.

WHAT THIS REMOVES: THE TIMING DEPENDENCY, NOTHING ELSE. Y is staged ahead
of time in `L5_BTC5M_NEXT_CAMPAIGNS` together with the owner's approval for
an EXACT release SHA. At X's end the running lane itself decides, once,
whether to adopt Y. If it adopts, it replaces the managed campaign
variables in its own environment and RE-EXECUTES ITSELF (`os.execv`), so Y
is validated by the unchanged fresh-boot path: envelope, approval gate,
`enter_armed` (including CAMPAIGN_ALREADY_STARTED and the hard expiry),
per-window preflight, `authorize_arming`, watchdog halt, reconciliation,
account reservation. Nothing here arms, writes ARMED or relaxes a limit.

ADOPTION REQUIRES ALL OF (each refusal is recorded with its reason):
  * `L5_BTC5M_TRANSITION` == "ON" (unset: this module does nothing);
  * X ENDED CLEANLY IN THIS PROCESS: the durable state was ARMED for X's
    own documents when X's deadline passed (or the caller has just
    written MONITOR on X's normal end), no latch, no ledger halt, ZERO own
    open orders, the transport disarmed, the watchdog halt readable and
    clear, and (if the lifecycle is on) its expiry unwind clean;
  * exactly one staged entry names X's approval nonce as its predecessor;
  * that entry's owner approval names THIS running SHA
    (`RAILWAY_GIT_COMMIT_SHA`), THIS deployment, the exact package digest,
    is unexpired, and carries the fixed acknowledgement;
  * the package touches only managed campaign keys, and the resulting
    environment passes the release's own parsers: hard-expiry consistency
    (`package_failures`), the envelope for this deployment, the approval
    gate, enumerated windows whose first is at least MIN_LEAD_S ahead;
  * neither the package digest nor its approval nonce was adopted before
    (durable log beside the state file), and the log is writable.

NEVER AFTER A CRASH OR HALT. The lane's restart policy is NEVER, a latch
refuses here, and adoption is reachable only from a process that armed X
before X started (a fresh boot cannot be ARMED for a started campaign) and
saw X out. A redeploy into an expired X finds MONITOR, not ARMED, and is
refused. The ACCEPTED record makes every package single-use.

Stdlib + modules already in the lane image only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

ENABLE_ENV = "L5_BTC5M_TRANSITION"
ENABLE_VALUE = "ON"
QUEUE_ENV = "L5_BTC5M_NEXT_CAMPAIGNS"
RUNNING_SHA_ENV = "RAILWAY_GIT_COMMIT_SHA"
DEPLOYMENT_ENV = "L5_DEPLOYMENT_ID"
#: set in the re-executed process, for its logs only (never read as a grant)
ADOPTED_ENV = "L5_BTC5M_TRANSITION_ADOPTED"
LOG_SUFFIX = ".transitions.jsonl"

ACTION = "ADOPT_NEXT_CAMPAIGN_AT_BOUNDARY"
ACKNOWLEDGEMENT = (
    "I APPROVE THIS EXACT PACKAGE FOR THIS EXACT RELEASE SHA. IT MAY BE "
    "ADOPTED ONCE, ONLY AFTER THE NAMED CAMPAIGN ENDS CLEANLY, AND ONLY "
    "THROUGH THE UNCHANGED FRESH-BOOT ARMING AND PREFLIGHT.")
APPROVAL_FIELDS = frozenset((
    "approved", "action", "release_sha", "deployment", "package_sha256",
    "after_campaign_nonce", "nonce", "issued_utc", "expires_utc",
    "acknowledgement"))
MAX_APPROVAL_LIFETIME_S = 24 * 3600.0
MAX_QUEUE = 4
#: the re-executed process needs time to boot before Y's first window
MIN_LEAD_S = 60.0
SERIES = "cpc-btc-updown-5m-"

#: THE MANAGED CAMPAIGN NAMESPACE: every variable the arming package
#: (scripts/l5_btc5m_arming_package.py) can print, plus the two campaign
#: switches and the gate's own approval variable. Adoption REPLACES this set:
#: a managed key Y does not set is removed, so nothing of X's configuration
#: leaks into Y. Keys outside it (credentials, infrastructure, PMUS_Q1_ARM,
#: watchdog, state paths) are never touched, and a package naming one is
#: refused.
MANAGED_KEYS = frozenset((
    "L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL",
    "L5_CAMPAIGN_APPROVAL_BTC5M", "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",
    "L5_BTC5M_CAMPAIGN_LOSS_HALT", "L5_BTC5M_NOT_AFTER",
    "L5_LIVE_AUTH_NOT_AFTER", "L5_BTC5M_HARD_EXPIRY_UTC",
    "L5_LIVE_AUTH_MAX_WINDOWS", "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD",
    "L5_WINDOW_BUDGET_EXACT", "L5_BTC5M_DYNAMIC_SIZING",
    "L5_BTC5M_TAKER_COMPLETION", "L5_BTC5M_TAKER_COMPLETION_MAX_USD",
    "L5_BTC5M_TAKER_MIN_MARGIN", "L5_BTC5M_TAKER_SLIPPAGE_TICKS",
    "L5_BTC5M_ACCUM_SELECTION", "L5_BTC5M_HYBRID_EXEC",
    "L5_BTC5M_HYBRID_TAKER_POLICY", "L5_BTC5M_DYNAMIC_ACCUM",
    "L5_BTC5M_ADAPTIVE_COMPLETION", "L5_BTC5M_AC_LOSS_BUDGET_USD",
    "L5_BTC5M_DYNAMIC_ACCUM_VALUATION", "L5_BTC5M_RECORDER_GATE",
    "L5_BTC5M_RECORDER_FRESHNESS_URL", "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD",
    "L5_BTC5M_MAX_ORDERS_PER_WINDOW", "L5_LIVE_AUTH_MAX_SUBMISSIONS",
    "L5_LIVE_AUTH_MAX_REPLACE", "L5_BTC5M_ACCUMULATION_DOC_SHA256",
    "L5_BTC5M_CAMPAIGN", "L5_BTC5M_ACCUMULATION"))
REQUIRED_KEYS = ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL",
                 "L5_CAMPAIGN_APPROVAL_BTC5M", "L5_BTC5M_NOT_AFTER",
                 "L5_BTC5M_HARD_EXPIRY_UTC")

TRIGGER_ENVELOPE_EXPIRED = "ENVELOPE_EXPIRED"
TRIGGER_CAMPAIGN_ENDED = "CAMPAIGN_ENDED"
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(ENABLE_ENV) or "").strip() == ENABLE_VALUE


def _utc(raw: Any) -> Optional[dt.datetime]:
    if isinstance(raw, dt.datetime):
        return raw if raw.tzinfo else None
    try:
        t = dt.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t.astimezone(dt.timezone.utc) if t.tzinfo else None


def package_sha256(package: Mapping[str, Any]) -> str:
    """The digest the owner approves: canonical JSON of the package's `set`."""
    return hashlib.sha256(json.dumps(
        {str(k): package[k] for k in package}, sort_keys=True,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def overlay(env: Mapping[str, str], package: Mapping[str, str]
            ) -> Dict[str, str]:
    """The environment Y boots with: every managed key replaced."""
    out = {k: v for k, v in env.items() if k not in MANAGED_KEYS}
    out.update({str(k): str(v) for k, v in package.items()})
    return out


def _nonce_of(raw: Any) -> Optional[str]:
    try:
        doc = json.loads(str(raw or ""))
    except (TypeError, ValueError):
        return None
    if not isinstance(doc, Mapping):
        return None
    n = str(doc.get("nonce") or "").strip()
    return n or None


# ============================================================ durable log

def log_path(state_path: Optional[str] = None) -> Optional[str]:
    from src import l5_persistent_mode as PMODE
    p = state_path or PMODE.state_path()
    return (p + LOG_SUFFIX) if p else None


def read_log(path: Optional[str]) -> Dict[str, Any]:
    """{"ok", "records"}; a missing log is empty, an unreadable one is not."""
    if not path:
        return {"ok": False, "reason": "STATE_PATH_UNSET", "records": []}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return {"ok": True, "records": []}
    except OSError as exc:
        return {"ok": False, "reason": "LOG_UNREADABLE:%s"
                % type(exc).__name__, "records": []}
    recs = []
    for ln in lines:
        if not ln.strip():
            continue
        try:
            r = json.loads(ln)
        except ValueError:
            return {"ok": False, "reason": "LOG_CORRUPT", "records": []}
        if isinstance(r, Mapping):
            recs.append(dict(r))
    return {"ok": True, "records": recs}


def append_record(path: Optional[str], rec: Mapping[str, Any]) -> bool:
    if not path:
        return False
    try:
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(rec), sort_keys=True, default=str) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return True
    except OSError:
        return False


def consumed(records: Iterable[Mapping[str, Any]]) -> Dict[str, set]:
    pk, nn = set(), set()
    for r in records:
        if r.get("decision") == "ACCEPTED":
            if r.get("package_sha256"):
                pk.add(str(r["package_sha256"]))
            if r.get("approval_nonce"):
                nn.add(str(r["approval_nonce"]))
    return {"packages": pk, "nonces": nn}


# =========================================================== validation

class _ConstStore:
    def __init__(self, raw: str) -> None:
        self.raw = raw

    def get(self, key: str) -> Optional[bytes]:
        return self.raw.encode("utf-8")


def validate_entry(entry: Any, *, now: dt.datetime, env: Mapping[str, str],
                   running_sha: Any, deployment: Any,
                   current_nonce: Optional[str],
                   used: Mapping[str, set]) -> Dict[str, Any]:
    """One staged entry, checked as a fresh boot would check it."""
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    if not isinstance(entry, Mapping) or set(entry) != {"package", "approval"}:
        return no("ENTRY_SHAPE")
    pkg, ap = entry["package"], entry["approval"]
    if not isinstance(pkg, Mapping) or not isinstance(ap, Mapping):
        return no("ENTRY_SHAPE")
    if set(ap) != APPROVAL_FIELDS:
        return no("APPROVAL_FIELDS",
                  missing=sorted(APPROVAL_FIELDS - set(ap)),
                  extra=sorted(set(ap) - APPROVAL_FIELDS)[:8])
    if ap.get("approved") is not True:
        return no("APPROVAL_NOT_APPROVED")
    if ap.get("action") != ACTION:
        return no("APPROVAL_WRONG_ACTION")
    if ap.get("acknowledgement") != ACKNOWLEDGEMENT:
        return no("APPROVAL_ACKNOWLEDGEMENT_MISMATCH")
    nonce = str(ap.get("nonce") or "").strip()
    if len(nonce) < 8:
        return no("APPROVAL_NONCE_TOO_SHORT")
    want_sha = str(ap.get("release_sha") or "").strip().lower()
    run_sha = str(running_sha or "").strip().lower()
    if not _SHA_RE.match(want_sha):
        return no("APPROVAL_SHA_NOT_FULL")
    if not _SHA_RE.match(run_sha):
        return no("RUNNING_SHA_UNKNOWN", env=RUNNING_SHA_ENV)
    if want_sha != run_sha:
        return no("RELEASE_SHA_MISMATCH", approved=want_sha, running=run_sha)
    dep = str(deployment or "").strip()
    if not dep or str(ap.get("deployment") or "").strip() != dep:
        return no("APPROVAL_FOR_ANOTHER_DEPLOYMENT")
    if not current_nonce or ap.get("after_campaign_nonce") != current_nonce:
        return no("APPROVAL_NOT_FOR_THIS_PREDECESSOR")
    iss, exp = _utc(ap.get("issued_utc")), _utc(ap.get("expires_utc"))
    if iss is None or exp is None:
        return no("APPROVAL_TIMES_UNREADABLE")
    if not iss <= now < exp:
        return no("APPROVAL_NOT_IN_FORCE", issued_utc=iss.isoformat(),
                  expires_utc=exp.isoformat())
    if (exp - iss).total_seconds() > MAX_APPROVAL_LIFETIME_S:
        return no("APPROVAL_LIFETIME_TOO_LONG")
    digest = package_sha256(pkg)
    if str(ap.get("package_sha256") or "").strip().lower() != digest:
        return no("PACKAGE_DIGEST_MISMATCH", package_sha256=digest)
    if digest in used.get("packages", ()):
        return no("PACKAGE_ALREADY_ADOPTED", package_sha256=digest)
    if nonce in used.get("nonces", ()):
        return no("APPROVAL_ALREADY_USED")

    bad = sorted(k for k in pkg if k not in MANAGED_KEYS)
    if bad:
        return no("PACKAGE_KEY_NOT_MANAGED", keys=bad[:8])
    if any(not isinstance(v, str) for v in pkg.values()):
        return no("PACKAGE_VALUE_NOT_STRING")
    missing = [k for k in REQUIRED_KEYS if not str(pkg.get(k) or "").strip()]
    if missing:
        return no("PACKAGE_MISSING_KEYS", keys=missing)
    if pkg["L5_CAMPAIGN_APPROVAL"] != pkg["L5_CAMPAIGN_APPROVAL_BTC5M"]:
        return no("PACKAGE_APPROVAL_COPIES_DIFFER")

    cand = overlay(env, pkg)
    from src import l5_btc5m_hard_expiry as HX
    fails = HX.package_failures(cand)
    if fails:
        return no("PACKAGE_HARD_EXPIRY_INCONSISTENT", failures=fails[:6])
    hx = HX.effective(cand)
    if not hx["ok"] or hx["expiry"] is None or hx["expiry"] <= now:
        return no("PACKAGE_HARD_EXPIRY_NOT_AHEAD")

    from src import l5_persistent_mode as PMODE
    e = PMODE.parse_envelope(cand["L5_PERSISTENT_ENVELOPE"],
                             deployment=dep, now=now)
    if not e.get("ok"):
        return no("PACKAGE_ENVELOPE:%s" % e.get("reason"))

    from src import l5_campaign_approval as CA
    raw_appr = cand["L5_CAMPAIGN_APPROVAL"]
    st = CA.ApprovalGate(_ConstStore(raw_appr), max_age_s=CA.MAX_CAMPAIGN_S,
                         now_fn=lambda: now).state()
    if not st.get("approved"):
        return no("PACKAGE_APPROVAL:%s" % st.get("why"))
    scope = st.get("scope") or {}
    if str(scope.get("series") or "") != SERIES:
        return no("PACKAGE_APPROVAL_SERIES")
    y_nonce = _nonce_of(raw_appr)
    if not y_nonce or y_nonce == current_nonce:
        return no("PACKAGE_REUSES_CURRENT_CAMPAIGN_NONCE")
    try:
        starts = sorted(_utc(s) for s in json.loads(raw_appr)["window_starts"])
    except (KeyError, TypeError, ValueError):
        return no("PACKAGE_WINDOWS_NOT_ENUMERATED")
    if not starts or any(s is None for s in starts):
        return no("PACKAGE_WINDOWS_NOT_ENUMERATED")
    lead = (starts[0] - now).total_seconds()
    if lead < MIN_LEAD_S:
        #: the no-late-start rule, applied before the exec as well as by the
        #: re-executed ceremony itself
        return no("TOO_LATE_FOR_FIRST_WINDOW", first_window_utc=
                  starts[0].isoformat(), lead_s=round(lead, 1))
    return {"ok": True, "reason": None, "package": dict(pkg),
            "package_sha256": digest, "approval_nonce": nonce,
            "campaign_nonce": y_nonce,
            "first_window_utc": starts[0].isoformat(),
            "hard_expiry_utc": hx["expiry"].isoformat(),
            "keys": sorted(pkg)}


def select(raw_queue: Any, **kw: Any) -> Dict[str, Any]:
    """The ONE staged entry for this predecessor, validated, or why none."""
    if raw_queue is None or not str(raw_queue).strip():
        return {"ok": False, "reason": "NO_NEXT_CAMPAIGN_STAGED"}
    try:
        q = json.loads(str(raw_queue))
    except ValueError:
        return {"ok": False, "reason": "QUEUE_UNPARSEABLE"}
    if isinstance(q, Mapping):
        q = [q]
    if not isinstance(q, list) or not q or len(q) > MAX_QUEUE:
        return {"ok": False, "reason": "QUEUE_SHAPE"}
    cur = kw.get("current_nonce")
    mine = [x for x in q if isinstance(x, Mapping)
            and isinstance(x.get("approval"), Mapping)
            and cur and x["approval"].get("after_campaign_nonce") == cur]
    if not mine:
        return {"ok": False, "reason": "NO_ENTRY_FOR_THIS_PREDECESSOR"}
    if len(mine) > 1:
        return {"ok": False, "reason": "AMBIGUOUS_ENTRIES_FOR_PREDECESSOR"}
    return validate_entry(mine[0], **kw)


# ================================================================ attempt

def _exec_self() -> None:                    # pragma: no cover - replaces us
    os.execv(sys.executable, [sys.executable, "-u", "-m",
                              "src.l5_btc5m_runner"])


def attempt(*, now: dt.datetime, trigger: str, ex: Any,
            halt_fn: Callable[[], Mapping[str, Any]],
            lifecycle_clean: bool = True,
            env: Optional[Dict[str, str]] = None,
            state_path: Optional[str] = None,
            emit: Optional[Callable[[str, Any], None]] = None,
            execv: Optional[Callable[[], None]] = None
            ) -> Optional[Dict[str, Any]]:
    """Decide, record and (on ACCEPTED) perform the transition.

    Returns None when the switch is off (nothing recorded, nothing changed),
    else the decision. On ACCEPTED it does not return in production: the
    process is replaced. Any refusal leaves the caller's existing path
    (resident / exit) exactly as it was.
    """
    from src import l5_persistent_mode as PMODE
    e = os.environ if env is None else env
    if not enabled(e):
        return None
    lp = log_path(state_path)
    rec: Dict[str, Any] = {"utc": now.isoformat(), "trigger": trigger,
                           "running_sha": str(e.get(RUNNING_SHA_ENV) or "")
                           [:40] or None,
                           "from_campaign_nonce": _nonce_of(
                               e.get("L5_CAMPAIGN_APPROVAL"))}

    def refuse(reason: str, **kw: Any) -> Dict[str, Any]:
        out = dict(rec, decision="REFUSED", reason=reason, **kw)
        out["recorded"] = append_record(lp, out)
        if emit:
            emit("L5_BTC5M_TRANSITION", out)
        return out

    try:
        # ---- 1. X ended cleanly, in this process, with nothing at risk
        st = PMODE.read_state(state_path)
        if not st.get("ok"):
            return refuse("STATE:%s" % st.get("reason"))
        cur = st.get("state")
        if cur in PMODE.LATCHED:
            return refuse("STATE_%s" % cur)
        if trigger == TRIGGER_ENVELOPE_EXPIRED:
            want = PMODE.arm_digest(e.get(PMODE.ENVELOPE_ENV),
                                    e.get("L5_CAMPAIGN_APPROVAL"))
            seen = str((st.get("detail") or {}).get("latch_digest") or "")
            if cur != PMODE.ARMED or seen != want:
                return refuse("CAMPAIGN_NOT_ENDED_ARMED", state=cur)
        elif trigger == TRIGGER_CAMPAIGN_ENDED:
            if cur != PMODE.MONITOR:
                return refuse("STATE_NOT_MONITOR_AFTER_END", state=cur)
        else:
            return refuse("UNKNOWN_TRIGGER")
        if not lifecycle_clean:
            return refuse("LIFECYCLE_EXPIRY_NOT_CLEAN")
        if getattr(ex, "halted_reason", None):
            return refuse("LEDGER_HALTED")
        live = ex.live_orders()
        if not isinstance(live, Mapping):
            return refuse("OPEN_ORDERS_UNREADABLE")
        if live:
            return refuse("OPEN_ORDERS_PRESENT", count=len(live))
        t = getattr(ex, "transport", None)
        if t is not None:
            t.disarm("BTC5M_TRANSITION")
            if bool(getattr(t, "armed", False)):
                return refuse("TRANSPORT_STILL_ARMED")
        wd = halt_fn()
        if not isinstance(wd, Mapping) or not wd.get("ok"):
            return refuse("WATCHDOG_HALT:%s" % (
                wd.get("reason") if isinstance(wd, Mapping) else "UNREADABLE"))

        # ---- 2. the staged package, as a fresh boot would read it
        log = read_log(lp)
        if not log["ok"]:
            return refuse("TRANSITION_LOG:%s" % log.get("reason"))
        v = select(e.get(QUEUE_ENV), now=now, env=e,
                   running_sha=e.get(RUNNING_SHA_ENV),
                   deployment=e.get(DEPLOYMENT_ENV),
                   current_nonce=rec["from_campaign_nonce"],
                   used=consumed(log["records"]))
        if not v.get("ok"):
            return refuse(str(v.get("reason")),
                          detail={k: x for k, x in v.items()
                                  if k not in ("ok", "reason")})

        # ---- 3. MONITOR, then the record, then the switch
        if cur != PMODE.MONITOR:
            w = PMODE.write_state(PMODE.MONITOR, now=now, path=state_path,
                                  why="CAMPAIGN_ENDED_FOR_TRANSITION:%s"
                                  % v["package_sha256"][:16])
            if not w.get("ok"):
                return refuse("STATE_NOT_WRITTEN:%s" % w.get("reason"))
        acc = dict(rec, decision="ACCEPTED", reason=None,
                   package_sha256=v["package_sha256"],
                   approval_nonce=v["approval_nonce"],
                   to_campaign_nonce=v["campaign_nonce"],
                   first_window_utc=v["first_window_utc"],
                   hard_expiry_utc=v["hard_expiry_utc"], keys=v["keys"])
        if not append_record(lp, acc):
            #: an adoption that cannot be recorded could be repeated
            return refuse("TRANSITION_LOG_NOT_WRITTEN")
        acc["recorded"] = True
        if emit:
            emit("L5_BTC5M_TRANSITION", acc)
        new = overlay(e, v["package"])
        new[ADOPTED_ENV] = v["package_sha256"]
        for k in [k for k in e if k not in new]:
            del e[k]
        e.update(new)
        try:
            (execv or _exec_self)()
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            #: the environment already names Y in this process: it must not
            #: carry on. The caller exits; nothing relaunches it.
            out = dict(acc, decision="EXEC_FAILED", exit=True,
                       reason="EXEC_FAILED:%s" % type(exc).__name__)
            out["recorded"] = append_record(lp, out)
            if emit:
                emit("L5_BTC5M_TRANSITION", out)
            return out
        return acc
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return refuse("TRANSITION_ERROR:%s" % type(exc).__name__)


# ======================================================== owner staging

def stage_entry(package: Mapping[str, str], *, release_sha: str,
                deployment: str, after_campaign_nonce: str, nonce: str,
                issued_utc: str, expires_utc: str) -> Dict[str, Any]:
    """Build one queue entry (OFFLINE helper; approves nothing itself).

    The arming package prints only L5_CAMPAIGN_APPROVAL_BTC5M; the lane's
    gate reads L5_CAMPAIGN_APPROVAL, so both are carried, identical.
    """
    pkg = {str(k): str(v) for k, v in package.items()}
    if "L5_CAMPAIGN_APPROVAL_BTC5M" in pkg:
        pkg.setdefault("L5_CAMPAIGN_APPROVAL",
                       pkg["L5_CAMPAIGN_APPROVAL_BTC5M"])
    return {"package": pkg, "approval": {
        "approved": True, "action": ACTION,
        "release_sha": str(release_sha).strip().lower(),
        "deployment": deployment, "package_sha256": package_sha256(pkg),
        "after_campaign_nonce": after_campaign_nonce, "nonce": nonce,
        "issued_utc": issued_utc, "expires_utc": expires_utc,
        "acknowledgement": ACKNOWLEDGEMENT}}
