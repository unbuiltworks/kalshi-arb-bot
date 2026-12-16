"""The BTC5m "stop after the current window" REQUEST: its bytes and its MAC.

ONE FILE, IDENTICAL ON BOTH RELEASE LINES (the watchdog's and the lane's).
Both test suites pin the same vector, so the two copies cannot drift apart
without a test failing on each side.

WHAT A REQUEST IS. Five signed strings and an authenticator:

    {"action": "STOP_AFTER_WINDOW", "campaign_id": "...", "nonce": "...",
     "issued_utc": "2026-12-16T19:00:00+00:00", "reason": "...",
     "hmac": "<hex HMAC-SHA256 over canonical() with the shared secret>"}

WHAT IT CAN DO. Ask one lane, running one named campaign, to open no further
market. Nothing here arms, submits, clears, resumes or extends anything, and
no outcome of any function below is "permitted to trade".

IDENTIFY BY DIGEST. `digest()` is the sha256 of the signed bytes. It is the
only identifier that belongs in a log line: the secret is never emitted, and
neither is the MAC.

Stdlib only. No I/O.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
from typing import Any, Mapping, Optional, Tuple

#: the additive key in the watchdog's "no halt" record
FIELD = "btc5m_stop_request"

ACTION_STOP = "STOP_AFTER_WINDOW"
ACTION_RESUME = "RESUME_AFTER_STOP"

#: built from a fixed list, never from the document: a field cannot be
#: stripped to change what was signed, and a new one cannot go unsigned
SIGNED_FIELDS = ("action", "campaign_id", "issued_utc", "nonce", "reason")
MAC_FIELD = "hmac"

MAX_CAMPAIGN_ID = 128
MAX_REASON = 200
_NONCE = re.compile(r"^[A-Za-z0-9_.-]{8,64}$")
#: a shorter secret is treated as NOT SET (nothing authenticates)
MIN_SECRET = 16
#: the whole request, as bytes, may not exceed this
MAX_BYTES = 2048


def usable_secret(secret: Any) -> Optional[str]:
    s = str(secret or "").strip()
    return s if len(s) >= MIN_SECRET else None


def parse_utc(value: Any) -> Optional[dt.datetime]:
    """A timezone-aware instant, or None. A naive time is not a time."""
    try:
        t = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else None


def canonical(req: Mapping[str, Any]) -> bytes:
    sub = {k: ("" if req.get(k) is None else str(req.get(k)))
           for k in SIGNED_FIELDS}
    return json.dumps(sub, sort_keys=True, separators=(",", ":")).encode()


def digest(req: Mapping[str, Any]) -> str:
    """sha256 of the signed bytes: the request's public identity."""
    return hashlib.sha256(canonical(req)).hexdigest()


def sign(req: Mapping[str, Any], secret: str) -> str:
    return hmac.new(str(secret).encode(), canonical(req),
                    hashlib.sha256).hexdigest()


def shape(req: Any) -> Tuple[bool, Optional[str]]:
    """Is this a well-formed STOP request? (ok, reason). Authenticates
    nothing."""
    if not isinstance(req, Mapping):
        return (False, "STOP_REQUEST_MALFORMED")
    if set(req.keys()) - set(SIGNED_FIELDS) - {MAC_FIELD}:
        return (False, "STOP_REQUEST_UNKNOWN_FIELD")
    for k in SIGNED_FIELDS + (MAC_FIELD,):
        if not isinstance(req.get(k), str) or not req.get(k).strip():
            return (False, "STOP_REQUEST_MALFORMED")
    if req["action"] != ACTION_STOP:
        #: RESUME, CLEAR, ARM, anything: never acted on through this channel
        return (False, "STOP_REQUEST_WRONG_ACTION")
    if len(req["campaign_id"]) > MAX_CAMPAIGN_ID \
            or len(req["reason"]) > MAX_REASON:
        return (False, "STOP_REQUEST_MALFORMED")
    if not _NONCE.match(req["nonce"]):
        return (False, "STOP_REQUEST_BAD_NONCE")
    if parse_utc(req["issued_utc"]) is None:
        return (False, "STOP_REQUEST_BAD_ISSUED_UTC")
    return (True, None)


def verify(req: Mapping[str, Any], secret: Any) -> bool:
    s = usable_secret(secret)
    if s is None:
        return False
    got = str(req.get(MAC_FIELD) or "")
    return bool(got) and hmac.compare_digest(got, sign(req, s))


def public_view(req: Mapping[str, Any]) -> dict:
    """What may be logged or stored about a request: the signed fields and
    the digest. Never the MAC."""
    out = {k: str(req.get(k))[:MAX_REASON] for k in SIGNED_FIELDS}
    out["digest"] = digest(req)
    return out


# ----------------------------------------------------------------- resume
def resume_canonical(stop_digest: Any, new_campaign_id: Any) -> bytes:
    return json.dumps({"action": ACTION_RESUME,
                       "campaign_id": str(new_campaign_id),
                       "stop_digest": str(stop_digest)},
                      sort_keys=True, separators=(",", ":")).encode()


def resume_token(stop_digest: Any, new_campaign_id: Any, secret: str) -> str:
    """The owner's resume authorization for ONE acknowledged stop (named by
    its digest) under ONE new campaign id. Domain-separated from `sign` by
    its action and field set: a stop MAC is never a resume token."""
    return hmac.new(str(secret).encode(),
                    resume_canonical(stop_digest, new_campaign_id),
                    hashlib.sha256).hexdigest()
