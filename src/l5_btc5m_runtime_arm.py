"""RUNTIME ARMING for the BTC5m persistent lane (default OFF).

Development only; see analysis/l5/btc5m/runtime_arm/DESIGN.md.

THE PROBLEM. Arming today means changing four variables (L5_BTC5M_LIVE,
PMUS_Q1_ARM, L5_SHADOW_ONLY, L5_SUBMIT_PAUSE) and a second redeploy, which
takes 5-8 minutes on the critical path of every campaign.

WHAT THIS DOES, ONLY WITH L5_BTC5M_RUNTIME_ARM=ON. A lane booted with its
campaign-specific settings deployed but env-disarmed (L5_BTC5M_LIVE is not
ARMED_BY_OWNER) skips the boot ceremony and stays resident in MONITOR. The
owner may then POST a one-time ARM TOKEN to the internal registry port. The
token is an HMAC-SHA256, under a key already in the environment
(L5_BTC5M_RUNTIME_ARM_KEY), over

    (campaign nonce, release_sha, deployment id, settings digest,
     issued_at, not_after, jti)

It is refused unless every bound value equals what this process is running
with, it is unexpired and short-lived (<= MAX_TTL_S), and its jti was never
seen before (a durable, fsynced ledger on the volume; unreadable = refuse).
A verified token does NOT arm anything by itself: the main loop then runs
the SAME ceremony the boot runs (pre-arm watchdog, pre-arm headroom with
reserve allowlist / reconciliation / venue-authoritative, `enter_armed`
with approval, nonce, envelope expiry, hard expiry and
CAMPAIGN_ALREADY_STARTED) and the readiness evaluation, and only if all
pass does the lane read ARMED. Any failure reverts every change.

The arm itself sets, in-process, exactly the four values the redeploy would
have set; every downstream gate keeps reading os.environ as it does today,
so nothing in the order path changes. L5_LIVE_HALT is never touched.

DISARM is always possible (POST /runtime_disarm, no token needed: it only
removes capability) and takes effect for new orders at once (the overlay is
reverted in the request thread); the durable MONITOR write is made by the
main loop, the state file's single writer. Expiry / halt / stop paths are
unchanged, and any non-ARMED stored state reverts the overlay. A process
runtime-arms at most once; nothing re-arms automatically.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import threading
from typing import Any, Callable, Dict, Mapping, MutableMapping, Optional

UTC = dt.timezone.utc

FLAG_ENV = "L5_BTC5M_RUNTIME_ARM"
KEY_ENV = "L5_BTC5M_RUNTIME_ARM_KEY"
LEDGER_NAME = "btc5m_runtime_arm_used.jsonl"
#: SINGLE-PROCESS OWNERSHIP: an exclusive advisory flock on this file, in the ledger's directory, is held
#: for the process lifetime. A process that cannot take it never runtime-arms (fail closed).
PROCESS_LOCK_NAME = "btc5m_runtime_arm.lock"
DOMAIN = "L5_BTC5M_RUNTIME_ARM/v1"
#: a token may live at most this long from issue to not_after
MAX_TTL_S = 900
#: tolerated clock skew for issued_at in the future
SKEW_S = 30
MIN_KEY_BYTES = 32
MAX_BODY = 4096

LIVE_ENV = "L5_BTC5M_LIVE"
ARM_VALUE = "ARMED_BY_OWNER"
PMUS_ARM_ENV = "PMUS_Q1_ARM"
PMUS_SID_ENV = "PMUS_Q1_SESSION_ID"
SHADOW_ENV = "L5_SHADOW_ONLY"
PAUSE_ENV = "L5_SUBMIT_PAUSE"
#: the names a runtime arm writes, and nothing else
OVERLAY_NAMES = (LIVE_ENV, PMUS_ARM_ENV, SHADOW_ENV, PAUSE_ENV)
DISARM_PAUSE_VALUE = "RUNTIME_DISARMED"

RUNNING_SHA_ENV = "RAILWAY_GIT_COMMIT_SHA"
DEPLOYMENT_ENV = "L5_DEPLOYMENT_ID"
APPROVAL_ENV = "L5_CAMPAIGN_APPROVAL"          # what the ceremony reads

_SECRETISH = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|PASSPHRASE|PRIVATE|"
                        r"CREDENTIAL)", re.I)
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_JTI = re.compile(r"^[0-9a-f]{32,64}$")
CLAIM_KEYS = ("v", "campaign_nonce", "release_sha", "deployment",
              "settings_digest", "issued_at", "not_after", "jti")


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(FLAG_ENV, "") or "").strip() == "ON"


def env_disarmed(env: Optional[Mapping[str, str]] = None) -> bool:
    """The deployment as staged does not arm itself at boot."""
    e = os.environ if env is None else env
    return str(e.get(LIVE_ENV, "") or "").strip().upper() not in (
        "ARMED_BY_OWNER", "YES")


def _utc(v: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t.astimezone(UTC) if t.tzinfo else None


def settings_digest(env: Optional[Mapping[str, str]] = None) -> str:
    """sha256 over every L5_*/PMUS_* setting this process runs with, except
    the four arming switches and anything secret-named. Values are hashed,
    never returned or logged. The issuing tool computes the same digest from
    the staged settings, so a token cannot arm any other configuration."""
    e = os.environ if env is None else env
    rows = sorted((k, str(v)) for k, v in e.items()
                  if (k.startswith("L5_") or k.startswith("PMUS_"))
                  and k not in OVERLAY_NAMES and not _SECRETISH.search(k))
    blob = json.dumps(rows, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _key(env: Mapping[str, str]) -> Optional[bytes]:
    raw = str(env.get(KEY_ENV, "") or "").strip()
    if not raw:
        return None
    try:
        k = bytes.fromhex(raw)
    except ValueError:
        try:
            k = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            return None
    return k if len(k) >= MIN_KEY_BYTES else None


def _canon(claims: Mapping[str, Any]) -> bytes:
    return (DOMAIN + "\n" + json.dumps({k: claims[k] for k in CLAIM_KEYS},
                                       sort_keys=True, separators=(",", ":"))
            ).encode("utf-8")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def mint(key: bytes, claims: Mapping[str, Any]) -> str:
    """Owner-side tooling and tests. `claims` must hold CLAIM_KEYS."""
    body = _canon(claims)
    mac = hmac.new(key, body, hashlib.sha256).hexdigest()
    return _b64(json.dumps({k: claims[k] for k in CLAIM_KEYS},
                           sort_keys=True).encode("utf-8")) + "." + mac


def approval_fields(env: Mapping[str, str]) -> Dict[str, Optional[str]]:
    raw = str(env.get(APPROVAL_ENV, "") or "").strip()
    try:
        doc = json.loads(raw) if raw else None
    except ValueError:
        doc = None
    if not isinstance(doc, Mapping):
        return {"nonce": None, "release_sha": None}
    return {"nonce": str(doc.get("nonce") or "").strip() or None,
            "release_sha": str(doc.get("release_sha") or "").strip().lower()
            or None}


class UsedLedger:
    """Durable single-use record of every jti presented with a valid MAC.

    Unreadable or unwritable is a refusal: a ledger we cannot read could be
    hiding the use we are asked to repeat."""

    def __init__(self, path: Optional[str]) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _seen(self) -> Optional[set]:
        if not self.path:
            return None
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                out = set()
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    out.add(str(json.loads(line).get("jti")))
                return out
        except FileNotFoundError:
            return set()
        except (OSError, ValueError, AttributeError):
            return None

    def consume(self, jti: str, nonce: str, now: dt.datetime) -> Optional[str]:
        """None on success, else the refusal reason."""
        with self._lock:
            seen = self._seen()
            if seen is None:
                return "USED_LEDGER_UNREADABLE"
            if jti in seen:
                return "TOKEN_REPLAYED"
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.path)),
                            exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"jti": jti, "nonce": nonce[:64],
                                         "at_utc": now.isoformat()}) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
            except OSError:
                return "USED_LEDGER_UNWRITABLE"
            return None


def verify(token: Any, *, now: dt.datetime, ledger: UsedLedger,
           env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Authenticate a runtime arm token and burn its jti. Never raises.

    Returns {"ok": True, "claims": {...}} or {"ok": False, "reason": ...}.
    Nothing secret is ever placed in the result."""
    e = os.environ if env is None else env

    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    if not enabled(e):
        return no("RUNTIME_ARM_DISABLED")
    key = _key(e)
    if key is None:
        return no("ARM_KEY_UNAVAILABLE")
    if not isinstance(token, str) or len(token) > MAX_BODY \
            or token.count(".") != 1:
        return no("TOKEN_MALFORMED")
    b, mac = token.split(".")
    try:
        claims = json.loads(_unb64(b).decode("utf-8"))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return no("TOKEN_MALFORMED")
    if not isinstance(claims, dict) or set(claims) != set(CLAIM_KEYS):
        return no("TOKEN_CLAIMS_INVALID")
    try:
        want = hmac.new(key, _canon(claims), hashlib.sha256).hexdigest()
    except (TypeError, ValueError):
        return no("TOKEN_CLAIMS_INVALID")
    if not hmac.compare_digest(want, str(mac).lower()):
        return no("TOKEN_SIGNATURE_INVALID")
    # ---- authenticated from here; still bound to THIS process, exactly
    jti = str(claims.get("jti") or "")
    tag = {"jti_prefix": jti[:8]}
    if claims.get("v") != 1 or not _JTI.match(jti):
        return no("TOKEN_CLAIMS_INVALID", **tag)
    iat, na = _utc(claims.get("issued_at")), _utc(claims.get("not_after"))
    if iat is None or na is None:
        return no("TOKEN_TIMES_UNREADABLE", **tag)
    if na <= iat or (na - iat).total_seconds() > MAX_TTL_S:
        return no("TOKEN_LIFETIME_INVALID", **tag)
    if iat > now + dt.timedelta(seconds=SKEW_S):
        return no("TOKEN_NOT_YET_VALID", **tag)
    if now >= na:
        return no("TOKEN_EXPIRED", **tag)
    ap = approval_fields(e)
    if not ap["nonce"] or claims.get("campaign_nonce") != ap["nonce"]:
        return no("TOKEN_WRONG_CAMPAIGN", **tag)
    rel = str(claims.get("release_sha") or "").lower()
    running = str(e.get(RUNNING_SHA_ENV, "") or "").strip().lower()
    if not _HEX40.match(rel) or running != rel:
        return no("TOKEN_WRONG_RELEASE", **tag)
    if not ap["release_sha"] or len(ap["release_sha"]) < 7 \
            or not rel.startswith(ap["release_sha"]):
        return no("TOKEN_RELEASE_NOT_APPROVED", **tag)
    dep = str(e.get(DEPLOYMENT_ENV, "") or "").strip()
    if not dep or claims.get("deployment") != dep:
        return no("TOKEN_WRONG_DEPLOYMENT", **tag)
    sd = str(claims.get("settings_digest") or "").lower()
    if not _HEX64.match(sd) or sd != settings_digest(e):
        return no("TOKEN_WRONG_SETTINGS", **tag)
    why = ledger.consume(jti, ap["nonce"], now)
    if why is not None:
        return no(why, **tag)
    return {"ok": True, "reason": None, "jti_prefix": jti[:8],
            "not_after": na.isoformat(), "campaign_nonce": ap["nonce"],
            "release_sha": rel, "deployment": dep, "settings_digest": sd}


# ------------------------------------------------------------ env overlay
def apply_overlay(env: MutableMapping[str, str]) -> Dict[str, Optional[str]]:
    """Set the four arming values; return what was there (for revert)."""
    sid = str(env.get(PMUS_SID_ENV, "") or "").strip()
    if not sid:
        raise ValueError("PMUS_SESSION_ID_UNSET")
    prev = {k: env.get(k) for k in OVERLAY_NAMES}
    env[LIVE_ENV] = ARM_VALUE
    env[PMUS_ARM_ENV] = sid
    env[SHADOW_ENV] = "0"
    env[PAUSE_ENV] = ""
    return prev


def disarm_overlay(env: MutableMapping[str, str]) -> None:
    """Fail-safe values: never the armed ones, whatever was staged."""
    env[LIVE_ENV] = ""
    env[PMUS_ARM_ENV] = ""
    env[SHADOW_ENV] = "1"
    env[PAUSE_ENV] = DISARM_PAUSE_VALUE


# --------------------------------------------------- single-process ownership
_HELD: Dict[str, int] = {}          # realpath -> fd, held (never closed) for the process lifetime
_HELD_LOCK = threading.Lock()


def acquire_process_lock(path: Optional[str]) -> bool:
    """Take (or confirm this process already holds) an exclusive, non-blocking flock on `path`.
    False on any doubt: no path, unopenable, or held by another process. The fd is deliberately kept
    open until the process exits, so the kernel releases the lock only then (also on a crash)."""
    if not path:
        return False
    try:
        import fcntl
        rp = os.path.realpath(path)
        with _HELD_LOCK:
            if rp in _HELD:
                return True
            os.makedirs(os.path.dirname(rp), exist_ok=True)
            fd = os.open(rp, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                return False
            try:
                os.ftruncate(fd, 0)
                os.write(fd, ("%d\n" % os.getpid()).encode())
            except OSError:
                pass
            _HELD[rp] = fd
            return True
    except Exception:                                          # noqa: BLE001
        return False


def process_lock_path(ledger: "UsedLedger") -> Optional[str]:
    if not getattr(ledger, "path", None):
        return None
    return os.path.join(os.path.dirname(os.path.abspath(ledger.path)),
                        PROCESS_LOCK_NAME)


# ------------------------------------------------------------- the broker
class Broker:
    """Hands a verified request from the HTTP thread to the main loop.

    The HTTP thread authenticates and burns the token; ONLY the main loop
    runs the ceremony and writes durable state."""

    def __init__(self, *, ledger: UsedLedger,
                 emit: Callable[[str, Any], None],
                 clock: Callable[[], dt.datetime] = (
                     lambda: dt.datetime.now(UTC)),
                 env: Optional[MutableMapping[str, str]] = None) -> None:
        self.ledger, self.emit, self.clock = ledger, emit, clock
        self.env = os.environ if env is None else env
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.standby = False          # set by main once the boot skipped
        self.used = False             # one runtime arm per process
        self.overlay_active = False
        self.disarm_requested = False
        #: bumped by every disarm; a ceremony captures it at take() and
        #: re-checks it under the lock immediately before the overlay is
        #: set and again before it reports ARMED
        self.gen = 0
        self._pending: Optional[Dict[str, Any]] = None
        #: single-process ownership of the ledger/state volume, taken now and held for the process life
        self.process_lock_path = process_lock_path(ledger)
        self.owns_process_lock = acquire_process_lock(self.process_lock_path)
        if not self.owns_process_lock:
            emit("L5_BTC5M_RUNTIME_ARM_LOCK_REFUSED", {
                "path": self.process_lock_path,
                "note": "another process owns this state volume; runtime arm refused for this process"})

    # ---- HTTP side
    def request_arm(self, token: Any, *, wait_s: float = 0.0,
                    peer: Any = None) -> Dict[str, Any]:
        now = self.clock()
        with self._lock:
            pre = None
            if not self.owns_process_lock:
                pre = "SINGLE_PROCESS_LOCK_NOT_HELD"
            elif not self.standby:
                pre = "NOT_IN_RUNTIME_ARM_STANDBY"
            elif self.used:
                pre = "RUNTIME_ARM_ALREADY_USED_THIS_BOOT"
            elif self._pending is not None:
                pre = "ARM_REQUEST_ALREADY_PENDING"
            elif self.disarm_requested:
                pre = "DISARM_PENDING"
            v = ({"ok": False, "reason": pre} if pre else
                 verify(token, now=now, ledger=self.ledger, env=self.env))
            if not v.get("ok"):
                self.emit("L5_BTC5M_RUNTIME_ARM_REFUSED", {
                    "stage": "AUTH", "reason": v.get("reason"),
                    "jti_prefix": v.get("jti_prefix"),
                    "peer": str(peer)[:64] if peer else None,
                    "utc": now.isoformat()})
                return {"accepted": False, "reason": v.get("reason")}
            req = {"claims": v, "done": threading.Event(), "result": None}
            self._pending = req
            self.used = True
            self.emit("L5_BTC5M_RUNTIME_ARM_ACCEPTED", {
                k: v.get(k) for k in ("jti_prefix", "not_after",
                                      "campaign_nonce", "release_sha",
                                      "deployment")})
        self._wake.set()
        if wait_s > 0 and req["done"].wait(wait_s):
            return {"accepted": True, "result": req["result"]}
        return {"accepted": True, "result": None,
                "note": "queued; the main loop runs every gate"}

    def request_disarm(self, peer: Any = None) -> Dict[str, Any]:
        with self._lock:
            disarm_overlay(self.env)          # new orders refused now
            self.disarm_requested = True
            self.gen += 1
            pend = self._pending
            self._pending = None
            if pend is not None:
                pend["result"] = {"armed": False, "reason": "DISARMED"}
                pend["done"].set()
        self.emit("L5_BTC5M_RUNTIME_DISARM", {
            "peer": str(peer)[:64] if peer else None,
            "overlay": "REVERTED", "utc": self.clock().isoformat()})
        self._wake.set()
        return {"disarmed": True}

    # ---- main-loop side
    def wait(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def take(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            req, self._pending = self._pending, None
            if req is not None:
                req["gen"] = self.gen
            return req

    @property
    def lock(self) -> Any:
        """Held by the ceremony around the overlay set and the final
        commit, so a disarm cannot interleave with either."""
        return self._lock

    def disarmed_since(self, gen: Any) -> bool:
        return bool(self.disarm_requested or gen is None or self.gen != gen)

    def finish(self, req: Dict[str, Any], result: Dict[str, Any]) -> None:
        req["result"] = result
        req["done"].set()


def run_ceremony(*, claims: Mapping[str, Any], now: Callable[[], dt.datetime],
                 env: MutableMapping[str, str],
                 emit: Callable[[str, Any], None],
                 read_state: Callable[[], Mapping[str, Any]],
                 write_monitor: Callable[[str], Mapping[str, Any]],
                 stop_requested: Callable[[], Any],
                 watchdog_gate: Callable[[float], Mapping[str, Any]],
                 headroom_on: Callable[[], bool],
                 headroom_gate: Callable[[], Mapping[str, Any]],
                 enter_armed: Callable[[], Mapping[str, Any]],
                 readiness: Callable[[], Mapping[str, Any]],
                 watchdog_wait_s: float,
                 disarmed: Callable[[], bool] = lambda: False,
                 halted: Callable[[], Optional[str]] = lambda: None,
                 lock: Any = None) -> Dict[str, Any]:
    """Every boot gate, again, now. Fail closed; revert on any failure.

    Injected callables are the runner's own gate functions, so nothing is
    restated here. `disarmed` (a disarm arrived since the request was
    taken) and `halted` (the watchdog halt record is no longer clear;
    returns a reason or None) are re-checked immediately before the
    overlay is set and immediately before ARMED is reported; `lock` (the
    broker's) is held across each check-and-act so a disarm cannot slip
    between them. Any doubt is a refusal."""
    import contextlib
    guard = (lambda: lock) if lock is not None else contextlib.nullcontext

    def _halt() -> Optional[str]:
        try:
            return halted()
        except Exception as exc:                               # noqa: BLE001
            return "HALT_CHECK_ERROR:%s" % type(exc).__name__
    def no(stage: str, reason: Any, **kw: Any) -> Dict[str, Any]:
        out = dict(kw, armed=False, stage=stage, reason=str(reason))
        emit("L5_BTC5M_RUNTIME_ARM_REFUSED", dict(
            out, jti_prefix=claims.get("jti_prefix"),
            utc=now().isoformat()))
        return out

    na = _utc(claims.get("not_after"))
    if na is None or now() >= na:
        return no("TOKEN", "TOKEN_EXPIRED_BEFORE_CEREMONY")
    if stop_requested() is not None:
        return no("BOUNDARY_STOP", "BOUNDARY_STOP_IN_FORCE")
    st = read_state()
    if not st.get("ok"):
        return no("STATE", "STATE:%s" % st.get("reason"))
    if st.get("state") != "MONITOR":
        return no("STATE", "STATE_%s" % st.get("state"))
    from src import l5_btc5m_execution as X
    blocked = X.blocked_open_experiments(env)
    if blocked:
        return no("OPEN_EXPERIMENT", X.EXPERIMENT_REFUSAL, keys=list(blocked))
    # INVENTORY FIRST PROMOTION: the selector's own named refusal.
    _cycle = (X.position_cycle_fault(env, arming=True)
              if X.position_cycle_requested(env) else None)
    if _cycle:
        return no("POSITION_CYCLE", _cycle)
    _iff = X.inventory_first_fault(env, arming=True)
    if _iff:
        return no("INVENTORY_FIRST", _iff)
    # 1. pre-arm watchdog, bounded by the token's remaining life
    left = max(0.0, (na - now()).total_seconds())
    wd = dict(watchdog_gate(min(float(watchdog_wait_s), left)))
    emit("L5_BTC5M_PREARM_WATCHDOG", dict(wd, runtime=True,
                                          utc=now().isoformat()))
    if wd.get("verdict") != "ARM_OK":
        return no("PREARM_WATCHDOG", "PREARM_WATCHDOG_NOT_READY:%s"
                  % wd.get("reason") if wd.get("verdict") == "REFUSE"
                  else "PREARM_WATCHDOG_%s" % wd.get("verdict"))
    # 2. pre-arm headroom (reserve allowlist, reconciliation, venue-auth)
    if headroom_on():
        hd = dict(headroom_gate())
        emit("L5_BTC5M_PREARM_HEADROOM", dict(hd, runtime=True,
                                              utc=now().isoformat()))
        if hd.get("verdict") != "ARM_OK":
            return no("PREARM_HEADROOM", "PREARM_HEADROOM_REFUSED:%s"
                      % hd.get("reason"))
    else:
        emit("L5_BTC5M_PREARM_HEADROOM", {"verdict": "DISABLED",
                                          "runtime": True})
    if now() >= na:
        return no("TOKEN", "TOKEN_EXPIRED_DURING_CEREMONY")
    h = _halt()
    if h is not None:
        return no("HALT", "HALT_BEFORE_OVERLAY:%s" % h)
    # 3. overlay, ceremony, readiness -- reverted together on any failure
    with guard():
        if disarmed():
            disarm_overlay(env)
            return no("DISARM", "DISARMED_DURING_CEREMONY")
        try:
            apply_overlay(env)
        except ValueError as exc:
            disarm_overlay(env)
            return no("OVERLAY", str(exc))
    wrote = False
    try:
        armed = dict(enter_armed())
        emit("L5_BTC5M_ARM", dict({k: v for k, v in armed.items()
                                   if k not in ("scope", "written")},
                                  runtime=True))
        if not armed.get("ok"):
            raise _Refuse("ARM", armed.get("reason"))
        wrote = not armed.get("already")
        if armed.get("already"):
            raise _Refuse("ARM", "ALREADY_ARMED_NOT_BY_THIS_TOKEN")
        rd = dict(readiness())
        if not rd.get("ready"):
            raise _Refuse("READINESS", "READINESS:%s" % ",".join(
                str(b) for b in (rd.get("blockers") or ())[:12]))
        if now() >= na:
            raise _Refuse("TOKEN", "TOKEN_EXPIRED_DURING_CEREMONY")
        h = _halt()
        if h is not None:
            raise _Refuse("HALT", "HALT_DURING_CEREMONY:%s" % h)
        with guard():
            if disarmed():
                raise _Refuse("DISARM", "DISARMED_DURING_CEREMONY")
            if now() >= na:
                raise _Refuse("TOKEN", "TOKEN_EXPIRED_AT_COMMIT")
    except BaseException as exc:                               # noqa: BLE001
        disarm_overlay(env)
        if wrote:
            w = write_monitor("RUNTIME_ARM_ROLLBACK")
            if not w.get("ok"):
                emit("L5_BTC5M_DISARM_WRITE_FAILED",
                     {"reason": w.get("reason"), "runtime": True})
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        if isinstance(exc, _Refuse):
            return no(exc.stage, exc.reason, rolled_back=True)
        return no("ERROR", "ERROR:%s" % type(exc).__name__, rolled_back=True)
    out = {"armed": True, "stage": "DONE", "reason": None,
           "jti_prefix": claims.get("jti_prefix"),
           "digest": armed.get("digest"),
           "campaign_nonce": armed.get("campaign_nonce"),
           "utc": now().isoformat()}
    emit("L5_BTC5M_RUNTIME_ARMED", out)
    return out


class _Refuse(Exception):
    def __init__(self, stage: str, reason: Any) -> None:
        super().__init__(reason)
        self.stage, self.reason = stage, str(reason)


def http_post(broker: Broker, path: str, body: bytes, peer: Any = None,
              wait_s: float = 60.0) -> tuple:
    """(status, document) for a POST to the registry port."""
    p = path.split("?", 1)[0].lstrip("/")
    if p == "runtime_disarm":
        return 200, broker.request_disarm(peer=peer)
    if p != "runtime_arm":
        return 404, {"error": "no such key"}
    if len(body) > MAX_BODY:
        broker.emit("L5_BTC5M_RUNTIME_ARM_REFUSED",
                    {"stage": "AUTH", "reason": "BODY_TOO_LARGE"})
        return 413, {"accepted": False, "reason": "BODY_TOO_LARGE"}
    try:
        tok = json.loads(body.decode("utf-8")).get("token")
    except (ValueError, UnicodeDecodeError, AttributeError):
        tok = None
    r = broker.request_arm(tok, wait_s=wait_s, peer=peer)
    return (202 if r.get("accepted") else 403), r
