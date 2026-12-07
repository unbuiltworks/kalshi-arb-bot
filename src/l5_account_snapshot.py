"""THE ONE ACCOUNT RISK SNAPSHOT, as a lane reads it. PURE AND FAIL-CLOSED.

OWNER 2026-12-07 (issue #251): one authoritative account ledger and one risk
calculation, consumed by every lane. The account service (`l5-pmus-live`) is
the only place any account-wide figure is computed; it publishes ONE
versioned, timestamped, sequenced, hashed snapshot on the account-risk record
it already serves. A lane does no account arithmetic of its own: it calls
`evaluate` on that snapshot and gets back either the same headroom number
every other lane gets, or a refusal.

THIS FILE IS BYTE-IDENTICAL ON EVERY BRANCH THAT CARRIES IT (the publisher and
each lane). It imports only the standard library, reads no clock, no file and
no network, and writes nothing. No limit, anchor or ceiling is defined here:
every limit is a value the snapshot states, which the publisher read from its
existing configuration.

WHAT A REFUSAL MEANS, AND WHAT IT NEVER MEANS. A refusal here blocks NEW
EXPOSURE ONLY (`NEW_EXPOSURE`): an opening order, an extension, anything that
can add loss. It never blocks a cancel and never blocks a completion that
reduces risk -- `permits` answers True for those without looking at the
snapshot at all, so a stale, missing or inconsistent snapshot cannot stop a
lane from getting out. The watchdog does not read this block.

WHAT IS CHECKED, in order; the first failure is the reason:
  1. the block is present and its `schema` is one this reader knows;
  2. `content_sha256` matches the block's own content (a truncated or edited
     document is not a snapshot);
  3. `as_of_utc` is within `max_age_s` of the caller's clock, and not from
     the future;
  4. `sequence` has not gone backwards from the one the caller last saw;
  5. `reconciliation.status` is RECONCILED or RESERVED (every discrepancy is
     either absent or quantified and already counted against headroom);
  6. the figures parse, and satisfy the snapshot's own identities:
       conservative lifetime = realized trading P&L + unresolved reserve
       lifetime headroom     = ceiling + conservative lifetime
       unresolved reserve   <= 0
       new-exposure headroom = the least of the headrooms it lists;
  7. new-exposure headroom is positive.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Mapping, Optional

D = Decimal

SCHEMA = "l5-account-risk-snapshot/1"
#: the key the snapshot is published under inside the account-risk record
BLOCK_KEY = "canonical_snapshot"
HASH_KEY = "content_sha256"

#: OFF unless exactly "1". Off, a lane calls nothing in this file.
CONSUME_ENV = "L5_ACCOUNT_SNAPSHOT"
#: the freshness the account-risk record is already held to
MAX_AGE_S = 30.0
FUTURE_SLACK_S = 5.0

RECONCILED = "RECONCILED"
RESERVED = "RESERVED"
UNRECONCILED = "UNRECONCILED"
ACCEPTED_STATUSES = (RECONCILED, RESERVED)

NEW_EXPOSURE = "NEW_EXPOSURE"
CANCEL = "CANCEL"
RISK_REDUCING = "RISK_REDUCING"
ACTIONS = (NEW_EXPOSURE, CANCEL, RISK_REDUCING)

#: half the ledger's fourth decimal place
TOLERANCE = D("0.00005")

HEADROOM_KEYS = ("lifetime_usd", "daily_usd", "drawdown_usd",
                 "equity_baseline_usd")


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(CONSUME_ENV) or "").strip() == "1"


def dec(v: Any) -> Optional[Decimal]:
    """A finite Decimal, or None. None is UNKNOWN, never zero."""
    if v is None or isinstance(v, bool) or v == "":
        return None
    try:
        out = D(str(v))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return out if out.is_finite() else None


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      default=str, ensure_ascii=True)


def content_hash(snapshot: Mapping[str, Any]) -> str:
    """sha256 over the snapshot without its own hash field."""
    body = {k: v for k, v in snapshot.items() if k != HASH_KEY}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def seal(snapshot: Mapping[str, Any]) -> Dict[str, Any]:
    """The snapshot with its content hash. Used by the publisher, so the
    publisher and every reader hash the same bytes by construction."""
    out = {k: v for k, v in snapshot.items() if k != HASH_KEY}
    out[HASH_KEY] = content_hash(out)
    return out


def _when(v: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else None


def _no(reason: str, **kw: Any) -> Dict[str, Any]:
    return dict(kw, ok=False, reason="ACCOUNT_SNAPSHOT:%s" % reason,
                headroom_usd=None, blocks=NEW_EXPOSURE)


def _reported(snap: Mapping[str, Any]) -> Dict[str, Any]:
    def at(block: str, key: str) -> Optional[str]:
        b = snap.get(block)
        v = b.get(key) if isinstance(b, Mapping) else None
        return None if v is None else str(v)[:40]
    return {"lifetime_headroom_usd": at("headroom", "lifetime_usd"),
            "conservative_lifetime_usd": at("conservative", "lifetime_usd"),
            "realized_trading_pnl_usd": at("trading",
                                           "realized_trading_pnl_usd"),
            "unresolved_reserve_usd": at("reserve", "unresolved_usd")}


def find(doc: Any) -> Any:
    """The snapshot inside a registry document, an account-risk record, or
    given bare. None when it is not there."""
    if not isinstance(doc, Mapping):
        return None
    if doc.get("schema") and HASH_KEY in doc:
        return doc
    if isinstance(doc.get(BLOCK_KEY), Mapping):
        return doc[BLOCK_KEY]
    risk = doc.get("account_risk")
    if isinstance(risk, Mapping) and isinstance(risk.get(BLOCK_KEY), Mapping):
        return risk[BLOCK_KEY]
    return None


def evaluate(doc: Any, *, now: dt.datetime, max_age_s: float = MAX_AGE_S,
             last_sequence: Optional[int] = None) -> Dict[str, Any]:
    """The verdict for NEW EXPOSURE from one snapshot.

    {"ok": True, "headroom_usd": str, ...} or {"ok": False, "reason": ...}.
    `headroom_usd` is the publisher's `headroom.new_exposure_usd`, verbatim:
    two lanes handed the same snapshot return the same string.
    """
    snap = find(doc)
    if not isinstance(snap, Mapping):
        return _no("NOT_PUBLISHED")
    if snap.get("schema") != SCHEMA:
        return _no("SCHEMA_UNKNOWN", schema=str(snap.get("schema"))[:60])
    stated = snap.get(HASH_KEY)
    if not isinstance(stated, str) or stated != content_hash(snap):
        return _no("HASH_MISMATCH")
    as_of = _when(snap.get("as_of_utc"))
    if as_of is None or now.tzinfo is None:
        return _no("UNDATED")
    age = (now - as_of).total_seconds()
    base = {"sequence": snap.get("sequence"), "age_s": round(age, 1),
            "content_sha256": stated,
            #: what the snapshot states, for the log line. On a refusal
            #: these are information only: `headroom_usd` stays None.
            "reported": _reported(snap)}
    if age > float(max_age_s):
        return _no("STALE", **base)
    if age < -FUTURE_SLACK_S:
        return _no("FROM_THE_FUTURE", **base)
    seq = snap.get("sequence")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        return _no("SEQUENCE_UNREADABLE", **base)
    if last_sequence is not None and seq < int(last_sequence):
        return _no("SEQUENCE_WENT_BACKWARDS", last_sequence=last_sequence,
                   **base)
    rec = snap.get("reconciliation")
    status = rec.get("status") if isinstance(rec, Mapping) else None
    base["reconciliation_status"] = status
    if status not in ACCEPTED_STATUSES:
        why = rec.get("reasons") if isinstance(rec, Mapping) else None
        return _no("RECONCILIATION_%s" % str(status)[:24],
                   reconciliation_reasons=list(why or ())[:8], **base)
    lim, tr, rs, cons, head = (snap.get(k) for k in (
        "limits", "trading", "reserve", "conservative", "headroom"))
    if not all(isinstance(x, Mapping) for x in (lim, tr, rs, cons, head)):
        return _no("BLOCKS_MISSING", **base)
    ceiling = dec(lim.get("cumulative_loss_ceiling_usd"))
    realized = dec(tr.get("realized_trading_pnl_usd"))
    reserve = dec(rs.get("unresolved_usd"))
    life = dec(cons.get("lifetime_usd"))
    h_life = dec(head.get("lifetime_usd"))
    h_new = dec(head.get("new_exposure_usd"))
    if None in (ceiling, realized, reserve, life, h_life, h_new):
        return _no("FIGURES_UNREADABLE", **base)
    if ceiling <= 0:
        return _no("CEILING_NOT_POSITIVE", **base)
    if reserve > 0:
        return _no("INCONSISTENT:RESERVE_POSITIVE", **base)
    if abs(life - (realized + reserve)) > TOLERANCE:
        return _no("INCONSISTENT:CONSERVATIVE_LIFETIME", **base)
    if abs(h_life - (ceiling + life)) > TOLERANCE:
        return _no("INCONSISTENT:LIFETIME_HEADROOM", **base)
    listed: Dict[str, Decimal] = {}
    for k in HEADROOM_KEYS:
        if head.get(k) is None:
            continue                    # that control is not configured
        v = dec(head.get(k))
        if v is None:
            return _no("FIGURES_UNREADABLE", field="headroom.%s" % k, **base)
        listed[k] = v
    if "lifetime_usd" not in listed or "daily_usd" not in listed:
        return _no("HEADROOM_INCOMPLETE", **base)
    if abs(h_new - min(listed.values())) > TOLERANCE:
        return _no("INCONSISTENT:NEW_EXPOSURE_HEADROOM", **base)
    binding = min(sorted(listed), key=lambda k: listed[k])
    out = dict(base, headroom_usd=str(head.get("new_exposure_usd")),
               lifetime_headroom_usd=str(head.get("lifetime_usd")),
               daily_headroom_usd=str(head.get("daily_usd")),
               drawdown_headroom_usd=(None if head.get("drawdown_usd") is None
                                      else str(head.get("drawdown_usd"))),
               conservative_lifetime_usd=str(cons.get("lifetime_usd")),
               realized_trading_pnl_usd=str(tr.get(
                   "realized_trading_pnl_usd")),
               unresolved_reserve_usd=str(rs.get("unresolved_usd")),
               cumulative_loss_ceiling_usd=str(lim.get(
                   "cumulative_loss_ceiling_usd")),
               binding=binding, blocks=NEW_EXPOSURE)
    if h_new <= 0:
        return dict(out, ok=False,
                    reason="ACCOUNT_SNAPSHOT:NO_HEADROOM:%s"
                    % binding.replace("_usd", "").upper())
    return dict(out, ok=True, reason=None)


def permits(action: str, verdict: Any, *, worst_case_loss_usd: Any = None
            ) -> bool:
    """May this action go ahead as far as the account snapshot is concerned?

    CANCEL and RISK_REDUCING: always True. They are decided without reading
    `verdict`, so no state of the snapshot can stop them.
    NEW_EXPOSURE: only on an ok verdict, and, when the caller states the
    most the action can lose, only if that fits inside the headroom.
    Anything else is not an action this reader knows and is refused.
    """
    if action in (CANCEL, RISK_REDUCING):
        return True
    if action != NEW_EXPOSURE:
        return False
    if not isinstance(verdict, Mapping) or verdict.get("ok") is not True:
        return False
    if worst_case_loss_usd is None:
        return True
    need, room = dec(worst_case_loss_usd), dec(verdict.get("headroom_usd"))
    if need is None or room is None or need < 0:
        return False
    return need <= room
