"""Resident arming: a running, disarmed BTC5m lane picks up a new
owner-SIGNED campaign without a redeploy. DEFAULT OFF.

WHY. Arming used to mean setting Railway variables (envelope, campaign
approval, NOT_AFTER, campaign loss halt) and waiting for the redeploy they
trigger. Railway sometimes starts that redeploy 10+ minutes late, so
windows were missed. The lane is already resident while disarmed; this lets
it accept the same documents from a file on its own volume instead.

WHAT THIS IS NOT. It is not a new authority and not a new set of limits.
The accepted documents are the SAME four the variables carried, placed into
this process's environment, and the SAME `PMODE.enter_armed` ceremony then
runs on them. Every gate downstream (envelope parse + compiled ceilings,
campaign-vs-envelope comparison, campaign loss halt and its compiled cap,
venue-authoritative account risk, equity room, budgets, preflight, watchdog
halt, `authorize_arming`) reads them exactly as before.

AUTHENTICITY. The file is a JSON object
    {"key_id": ..., "sig": <hex Ed25519 over canonical_bytes(payload)>,
     "payload": {"schema": SCHEMA, "nonce", "deployment", "issued_utc",
                 "first_window_utc", "not_after_utc",
                 "envelope", "campaign_approval", "campaign_loss_halt"}}
verified with `l5_mandate_signature`'s Ed25519 verifier against
`RESIDENT_PUBKEYS`, compiled into this module. That registry is EMPTY as
shipped, so nothing verifies until the owner commits a public key in a
reviewed change. The private key never exists in the repo or on Railway.
Nothing is read from the network: the file is written to the volume by the
owner's tooling (e.g. `railway ssh` / a volume copy).

SINGLE USE. The payload nonce AND the arm digest are written to an
append-only spent ledger (fsync'd) BEFORE arming is attempted, so a document
is consumed even if arming then refuses, and can never arm twice. Expiry is
the existing path: NOT_AFTER / the envelope expiry return the lane to
MONITOR, and the spent ledger refuses the same document again.

LOCKS WIN. A set `L5_SUBMIT_PAUSE`, `L5_SHADOW_ONLY` != "0", a latched or
unreadable state, or a failing watchdog halt read refuses BEFORE the nonce is
spent (so an emergency stop does not burn the owner's document), and the
same locks keep refusing downstream regardless.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from typing import Any, Callable, Dict, Mapping, MutableMapping, Optional

from src import l5_mandate_signature as MS
from src import l5_persistent_mode as PMODE

FLAG_ENV = "L5_BTC5M_RESIDENT_ARMING"
FILE_ENV = "L5_BTC5M_RESIDENT_CAMPAIGN_FILE"
SCHEMA = "l5.btc5m.resident_campaign.v1"
SPENT_NAME = "resident_campaign_spent.jsonl"
#: OWNER DEFAULTS (#251, 2026-12-08): 60 min document age, 60 min campaign.
#: a signed document older than this is refused, even if its campaign is
#: still ahead: the owner signs close to the campaign, not days before.
MAX_DOC_AGE_S = 60 * 60.0
#: one campaign document may not authorize longer than this
MAX_CAMPAIGN_S = 60 * 60.0

#: {key_id: 64-hex Ed25519 public key}. EMPTY = nothing verifies. Kept
#: separate from `MS.MANDATE_PUBKEYS` on purpose: registering a key there
#: activates the BTC15m mandate gate, which is a different decision.
RESIDENT_PUBKEYS: Dict[str, str] = {}

#: the ONLY variables a document may set. The locks (L5_SUBMIT_PAUSE,
#: L5_SHADOW_ONLY), the halt URL, limits and ceilings are not here and
#: cannot be touched.
PAYLOAD_TO_ENV = {
    "envelope": PMODE.ENVELOPE_ENV,                     # L5_PERSISTENT_ENVELOPE
    "campaign_approval": "L5_CAMPAIGN_APPROVAL",
    "not_after_utc": "L5_BTC5M_NOT_AFTER",
    "campaign_loss_halt": "L5_BTC5M_CAMPAIGN_LOSS_HALT",
}
REQUIRED = ("schema", "nonce", "deployment", "issued_utc",
            "first_window_utc", "not_after_utc", "envelope",
            "campaign_approval", "campaign_loss_halt")


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(FLAG_ENV, "")).strip() == "ON"


def _utc(v: Any) -> Optional[dt.datetime]:
    try:
        d = dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else None


def _as_text(v: Any) -> Optional[str]:
    if isinstance(v, str):
        return v
    if isinstance(v, Mapping):
        return json.dumps(v, sort_keys=True, separators=(",", ":"))
    return None


def lock_refusal(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """An emergency lock always wins over a resident authorization."""
    e = os.environ if env is None else env
    p = str(e.get("L5_SUBMIT_PAUSE") or "").strip()
    if p and p.lower() not in ("0", "false", "no", "off"):
        return "LOCK_SUBMIT_PAUSE"
    if str(e.get("L5_SHADOW_ONLY", "1") or "").strip() != "0":
        return "LOCK_SHADOW_ONLY"
    return None


def verify(raw: Any, *, now: dt.datetime, deployment: str,
           keys: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Signature and shape only. Pure; never raises."""
    def no(r: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=r)
    reg = RESIDENT_PUBKEYS if keys is None else keys
    if not reg:
        return no("NO_TRUSTED_KEY")
    try:
        doc = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    except (TypeError, ValueError):
        return no("DOC_UNPARSEABLE")
    if not isinstance(doc, Mapping):
        return no("DOC_NOT_AN_OBJECT")
    kid = str(doc.get("key_id") or "")
    if kid not in reg:
        return no("UNKNOWN_KEY_ID")
    p = doc.get("payload")
    if not isinstance(p, Mapping):
        return no("PAYLOAD_NOT_AN_OBJECT")
    if not MS._verify_ed25519(reg[kid], str(doc.get("sig") or ""),
                              MS.canonical_bytes(p)):
        return no("BAD_SIGNATURE")
    #: only after the signature: everything below is owner-signed content
    unknown = sorted(set(p) - set(REQUIRED))
    missing = [k for k in REQUIRED if k not in p]
    if unknown or missing:
        return no("PAYLOAD_FIELDS", unknown=unknown, missing=missing)
    if p["schema"] != SCHEMA:
        return no("SCHEMA_UNKNOWN")
    nonce = str(p["nonce"] or "").strip()
    if len(nonce) < 16:
        return no("NONCE_TOO_SHORT")
    if not deployment or str(p["deployment"]) != deployment:
        return no("OTHER_DEPLOYMENT")
    issued, first, end = (_utc(p[k]) for k in
                          ("issued_utc", "first_window_utc", "not_after_utc"))
    if issued is None or first is None or end is None:
        return no("TIMES_UNREADABLE")
    if issued > now + dt.timedelta(seconds=60):
        return no("ISSUED_IN_FUTURE")
    if (now - issued).total_seconds() > MAX_DOC_AGE_S:
        return no("DOC_TOO_OLD")
    if end <= first or (end - first).total_seconds() > MAX_CAMPAIGN_S:
        return no("CAMPAIGN_SPAN_INVALID")
    if end <= now:
        return no("CAMPAIGN_EXPIRED")
    texts = {k: _as_text(p[k]) for k in PAYLOAD_TO_ENV if k != "not_after_utc"}
    if any(v is None or not v.strip() for v in texts.values()):
        return no("DOCUMENT_TEXT_UNREADABLE")
    texts["not_after_utc"] = end.isoformat()
    return {"ok": True, "reason": None, "key_id": kid, "nonce": nonce,
            "first_window_utc": first.isoformat(),
            "not_after_utc": end.isoformat(), "env": texts,
            "doc_sha256": hashlib.sha256(MS.canonical_bytes(p)).hexdigest()}


# ------------------------------------------------------------ spent ledger

def spent_path(state_path: Optional[str] = None) -> Optional[str]:
    sp = state_path or PMODE.state_path()
    return os.path.join(os.path.dirname(sp) or ".", SPENT_NAME) if sp else None


def spent_keys(path: str) -> Optional[set]:
    """Spent nonces and digests, or None when unreadable (= refuse)."""
    out: set = set()
    if not os.path.exists(path):
        return out
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    r = json.loads(line)
                    out.add("n:" + str(r["nonce"]))
                    out.add("d:" + str(r["arm_digest"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return out


def spend(path: str, rec: Mapping[str, Any]) -> bool:
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(rec), sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return True
    except OSError:
        return False


# --------------------------------------------------------------- the poll

class ResidentArming:
    """Polled from the resident-disarmed loop. `poll()` returns None when
    there is nothing new, else a report; `report["armed"]` is True only
    after `PMODE.enter_armed` wrote ARMED."""

    def __init__(self, *, env: Optional[MutableMapping[str, str]] = None,
                 keys: Optional[Mapping[str, str]] = None,
                 state_path: Optional[str] = None,
                 enter_armed: Callable[..., Mapping[str, Any]] = None
                 ) -> None:
        self.env = os.environ if env is None else env
        self.keys = keys
        self.state_path = state_path
        self.enter_armed = enter_armed or PMODE.enter_armed
        self._seen: Optional[str] = None

    def poll(self, *, now: dt.datetime,
             halt: Callable[[], Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
        if not enabled(self.env):
            return None
        fp = str(self.env.get(FILE_ENV) or "").strip()
        if not fp or not os.path.exists(fp):
            return None
        try:
            with open(fp, "rb") as fh:
                raw = fh.read(256 * 1024)
        except OSError as exc:
            return self._once("x", {"armed": False,
                                    "reason": "FILE_UNREADABLE:%s"
                                    % type(exc).__name__})
        fsha = hashlib.sha256(raw).hexdigest()
        if fsha == self._seen:
            return None                   # already decided on these bytes
        #: A PARTIAL OR IN-PROGRESS FILE IS NOT A DECISION. Delivery is
        #: write-to-temp + rename, but a reader must still tolerate a torn
        #: write: unparseable bytes are reported, not remembered and not
        #: spent, and are looked at again on the next poll.
        try:
            json.loads(raw)
        except (ValueError, TypeError):
            return {"armed": False, "reason": "FILE_INCOMPLETE_OR_UNPARSEABLE",
                    "file_sha256": fsha, "retry": True}
        lk = lock_refusal(self.env)
        if lk:
            #: not remembered: re-evaluated once the lock is lifted, and
            #: the nonce is not spent
            return {"armed": False, "reason": lk, "file_sha256": fsha}
        self._seen = fsha
        return self._decide(raw, fsha, now, halt)

    def _once(self, key: str, rep: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if self._seen == key:
            return None
        self._seen = key
        return rep

    def _decide(self, raw: bytes, fsha: str, now: dt.datetime,
                halt: Callable[[], Mapping[str, Any]]) -> Dict[str, Any]:
        def no(r: str, **kw: Any) -> Dict[str, Any]:
            return dict(kw, armed=False, reason=r, file_sha256=fsha)
        dep = str(self.env.get(PMODE.DEPLOYMENT_ENV) or "").strip()
        v = verify(raw, now=now, deployment=dep, keys=self.keys)
        if not v["ok"]:
            return no("VERIFY:%s" % v["reason"])
        st = PMODE.read_state(self.state_path)
        if not st.get("ok"):
            return no("STATE:%s" % st.get("reason"))
        if st["state"] != PMODE.MONITOR:
            return no("STATE_NOT_MONITOR:%s" % st["state"])
        wd = halt()
        if not wd.get("ok"):
            self._seen = None             # retry once the halt is readable
            return no("WATCHDOG:%s" % wd.get("reason"))
        sp = spent_path(self.state_path)
        if not sp:
            return no("NO_STATE_PATH")
        spent = spent_keys(sp)
        if spent is None:
            return no("SPENT_LEDGER_UNREADABLE")
        e = v["env"]
        dig = PMODE.arm_digest(e["envelope"], e["campaign_approval"])
        if "n:" + v["nonce"] in spent or "d:" + dig in spent:
            return no("REPLAY", nonce=v["nonce"][:32])
        #: SPEND FIRST: a document is single-use whatever happens next
        if not spend(sp, {"nonce": v["nonce"], "arm_digest": dig,
                          "doc_sha256": v["doc_sha256"],
                          "key_id": v["key_id"], "utc": now.isoformat(),
                          "not_after_utc": v["not_after_utc"]}):
            return no("SPENT_LEDGER_UNWRITABLE")
        prev = {k: self.env.get(PAYLOAD_TO_ENV[k]) for k in PAYLOAD_TO_ENV}
        for k, name in PAYLOAD_TO_ENV.items():
            self.env[name] = e[k]
        try:
            arm = dict(self.enter_armed(
                raw_campaign=e["campaign_approval"],
                first_window_utc=v["first_window_utc"],
                not_after_utc=v["not_after_utc"], now=now,
                raw_envelope=e["envelope"], deployment=dep,
                path=self.state_path))
        except Exception as exc:                               # noqa: BLE001
            arm = {"ok": False, "reason": "ENTER_ARMED_RAISED:%s"
                   % type(exc).__name__}
        if not arm.get("ok"):
            for k, name in PAYLOAD_TO_ENV.items():   # put back what was there
                if prev[k] is None:
                    self.env.pop(name, None)
                else:
                    self.env[name] = prev[k]
            return no("ARM:%s" % arm.get("reason"), nonce=v["nonce"][:32])
        return {"armed": True, "reason": None, "file_sha256": fsha,
                "nonce": v["nonce"][:32], "key_id": v["key_id"],
                "digest": arm.get("digest"),
                "first_window_utc": v["first_window_utc"],
                "not_after_utc": v["not_after_utc"]}
