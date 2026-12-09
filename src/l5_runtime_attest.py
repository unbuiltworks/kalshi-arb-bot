"""Narrowly allowlisted runtime configuration attestation (BTC5m lane).

The lane prints ONE structured log line

    L5_RUNTIME_ATTEST {"keys": {...}, "map_sha256": "...", ...}

at boot, every `L5_RUNTIME_ATTEST_INTERVAL_S` seconds (default 300) and on
SIGUSR1, so an operator can confirm from read-only logs what the process
actually runs with, without ever reading the platform's variable values.

SAFETY BY ALLOWLIST, NOT DENYLIST. Only names in `VALUE_KEYS` are printed
by value (non-secret switches, limits, times). Only names in `HASH_KEYS`
(signed/approval documents) appear, and only as sha256 of the raw string
plus a short non-secret id (`nonce` / `campaign_id`) when one parses out.
Every other environment variable is never read by this module. A
VALUE_KEYS value that is longer than `MAX_VALUE_LEN` or contains a
non-printable character is reported as a hash only.

REPORTING ONLY: reads env, prints, nothing else. No trading behaviour.
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import threading
from typing import Any, Callable, Dict, Mapping, Optional

KIND = "L5_RUNTIME_ATTEST"
SCHEMA = 1
INTERVAL_ENV = "L5_RUNTIME_ATTEST_INTERVAL_S"
DEFAULT_INTERVAL_S = 300.0
MAX_VALUE_LEN = 128
SHA_ENVS = ("RAILWAY_GIT_COMMIT_SHA",)

#: printed by value (non-secret).
VALUE_KEYS = (
    "L5_SUBMIT_PAUSE",
    "L5_SHADOW_ONLY",
    "L5_BTC5M_CAMPAIGN",
    "L5_BTC5M_WINWIN_DECIDE",
    "L5_BTC5M_WINWIN_PROPOSE",
    "L5_BTC5M_WINWIN_SELECTIVE_COMPLETION",
    "L5_BTC5M_TAKER_COMPLETION",
    "L5_BTC5M_TAKER_COMPLETION_MAX_USD",
    "L5_BTC5M_TAKER_MIN_MARGIN",
    "L5_BTC5M_TAKER_SLIPPAGE_TICKS",
    "L5_BTC5M_TAKER_FEE_COEF_FLOOR",
    "L5_BTC5M_RECOVERY_TAKER",
    "L5_BTC5M_NOT_AFTER",
    "L5_LIVE_AUTH_NOT_AFTER",
    "L5_BTC5M_OPEN_AFTER_REJECT_GUARD_S",
    "L5_BTC5M_ENTRY_MODE",
    "L5_5M_STRATEGY",
    "L5_DEPLOYMENT_ID",
    "RAILWAY_GIT_COMMIT_SHA",
    "L5_BTC5M_RESIDENT_ARMING",
    "L5_BTC5M_RESIDENT_CAMPAIGN_FILE",
)

#: approval / envelope documents: sha256 + id only, never the content.
HASH_KEYS = (
    "L5_PERSISTENT_ENVELOPE",
    "L5_CAMPAIGN_APPROVAL",
    "L5_CAMPAIGN_APPROVAL_BTC5M",
    "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",
    "L5_BTC5M_CAMPAIGN_LOSS_HALT",
)
ID_FIELDS = ("nonce", "campaign_id")

#: resident arming (src/l5_btc5m_resident_arming.py) reads the owner-signed
#: campaign document from the file named by this variable. The attestation
#: reports the sha256 of the file's BYTES (same first 256 KiB the arming
#: module reads, so it equals that module's `file_sha256`), never content.
RESIDENT_FILE_ENV = "L5_BTC5M_RESIDENT_CAMPAIGN_FILE"
RESIDENT_FILE_KEY = "RESIDENT_CAMPAIGN_FILE_SHA256"
RESIDENT_FILE_MAX = 256 * 1024


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _printable(v: str) -> bool:
    return all(32 <= ord(c) < 127 for c in v)


def _doc_id(raw: str) -> Optional[str]:
    try:
        d = json.loads(raw)
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    for f in ID_FIELDS:
        v = d.get(f)
        if isinstance(v, str) and 0 < len(v) <= 96 and _printable(v):
            return v
    return None


def attested_map(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Allowlisted keys only. Absent keys are reported as None so that
    "unset" is itself attested."""
    env = os.environ if env is None else env
    out: Dict[str, Any] = {}
    for k in VALUE_KEYS:
        v = env.get(k)
        if v is None:
            out[k] = None
        elif len(v) <= MAX_VALUE_LEN and _printable(v):
            out[k] = {"value": v}
        else:
            out[k] = {"sha256": sha256_text(v), "len": len(v)}
    for k in HASH_KEYS:
        v = env.get(k)
        if v is None:
            out[k] = None
        else:
            out[k] = {"sha256": sha256_text(v), "id": _doc_id(v)}
    out[RESIDENT_FILE_KEY] = resident_file_sha256(env)
    return out


def resident_file_sha256(env: Optional[Mapping[str, str]] = None
                         ) -> Optional[str]:
    """sha256 hex of the resident campaign file, or None when the variable
    is unset, the file is absent or unreadable. Never returns content."""
    env = os.environ if env is None else env
    fp = str(env.get(RESIDENT_FILE_ENV) or "").strip()
    if not fp:
        return None
    try:
        with open(fp, "rb") as fh:
            return hashlib.sha256(fh.read(RESIDENT_FILE_MAX)).hexdigest()
    except OSError:
        return None


def canonical(m: Mapping[str, Any]) -> str:
    return json.dumps(m, sort_keys=True, separators=(",", ":"))


def build(env: Optional[Mapping[str, str]] = None,
          reason: str = "boot") -> Dict[str, Any]:
    m = attested_map(env)
    return {"schema": SCHEMA, "reason": reason, "keys": m,
            "map_sha256": sha256_text(canonical(m))}


def line(env: Optional[Mapping[str, str]] = None, reason: str = "boot") -> str:
    return "%s %s" % (KIND, canonical(build(env, reason)))


def emit(reason: str = "boot",
         out: Callable[[str], None] = lambda s: print(s, flush=True)) -> None:
    try:
        out(line(None, reason))
    except Exception as e:        # reporting must never stop the lane
        try:
            out("%s %s" % (KIND, canonical({"schema": SCHEMA,
                                            "error": type(e).__name__})))
        except Exception:
            pass


def interval_s(env: Optional[Mapping[str, str]] = None) -> float:
    env = os.environ if env is None else env
    try:
        v = float((env.get(INTERVAL_ENV) or "").strip())
        return v if 30.0 <= v <= 86400.0 else DEFAULT_INTERVAL_S
    except ValueError:
        return DEFAULT_INTERVAL_S


def start(out: Callable[[str], None] = lambda s: print(s, flush=True),
          install_signal: bool = True) -> threading.Event:
    """Emit at boot, then periodically from a daemon thread; SIGUSR1 asks
    for an immediate line. Returns the wake event (tests set it)."""
    wake = threading.Event()
    emit("boot", out)

    def _run() -> None:
        period = interval_s()
        while True:
            hit = wake.wait(period)
            wake.clear()
            emit("on_demand" if hit else "periodic", out)

    threading.Thread(target=_run, name="l5-runtime-attest",
                     daemon=True).start()
    if install_signal and hasattr(signal, "SIGUSR1"):
        try:
            signal.signal(signal.SIGUSR1, lambda *_: wake.set())
        except (ValueError, OSError):
            pass        # not the main thread: periodic only
    return wake
