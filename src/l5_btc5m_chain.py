"""BTC5m PRE-APPROVED SUCCESSOR HANDOFF (default OFF).

WHY. A successor campaign used to need a watchdog redeploy (new hard
expiry) and a lane redeploy (new documents), and neither may happen while
the predecessor is armed, so back-to-back campaigns lost ~25 minutes.

WHAT. When `L5_BTC5M_CHAIN_SUCCESSOR=ON` and the owner's SUCCESSOR
documents were staged with the predecessor's own deploy as
`L5_BTC5M_SUCCESSOR_CAMPAIGN` (a JSON object of campaign variables), the
runner -- and only at the clean CAMPAIGN_ENDED path, after the
predecessor's hard expiry has passed and MONITOR has been written --
re-executes itself (`os.execve`, same PID) with the successor documents
overlaid on its environment. The new image runs the UNCHANGED boot path:
stored-state report, pre-arm watchdog gate, pre-arm lifetime headroom
gate, `enter_armed` (approval, nonce, limits, first window still ahead,
hard expiry, latch), stale-ARMED demotion. Nothing here arms anything.

WHAT IT DOES NOT DO.
  * It never runs before the predecessor's effective hard expiry, so the
    predecessor's last window is never cut.
  * It never runs after a crash: the predecessor must have armed in THIS
    boot. A restarted process (fresh environment) sees the predecessor's
    expired documents and stays disarmed; the successor then needs the
    normal manual deploy.
  * One link only: the successor environment carries neither the flag
    nor a bundle, so it cannot chain again.
  * The bundle may carry only campaign documents and deadlines (the same
    keys the successor tool may change). Limits, arming keys and every
    other variable stay exactly as the predecessor was deployed with.
  * The successor's own approval must be approved and carry nonces, a
    campaign id and a hard expiry different from the predecessor's.

Stdlib only.
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Any, Dict, Mapping, Optional

FLAG_ENV = "L5_BTC5M_CHAIN_SUCCESSOR"
BUNDLE_ENV = "L5_BTC5M_SUCCESSOR_CAMPAIGN"
#: informational marker set on the successor image (never read as authority)
CHAINED_FROM_ENV = "L5_BTC5M_CHAINED_FROM"

ENVELOPE = "L5_PERSISTENT_ENVELOPE"
APPROVAL = "L5_CAMPAIGN_APPROVAL_BTC5M"
#: the name the fleet maps the per-asset approval to inside the child
CHILD_APPROVAL = "L5_CAMPAIGN_APPROVAL"
PROBE = "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"
LOSS_HALT = "L5_BTC5M_CAMPAIGN_LOSS_HALT"
DOC_SHA = "L5_BTC5M_ACCUMULATION_DOC_SHA256"
HARD_EXPIRY = "L5_BTC5M_HARD_EXPIRY_UTC"
ALLOWED = frozenset({ENVELOPE, APPROVAL, PROBE, LOSS_HALT, DOC_SHA,
                     "L5_BTC5M_NOT_AFTER", "L5_LIVE_AUTH_NOT_AFTER",
                     HARD_EXPIRY})
REQUIRED = frozenset({ENVELOPE, APPROVAL, LOSS_HALT, HARD_EXPIRY})


def enabled(env: Mapping[str, str]) -> bool:
    return str(env.get(FLAG_ENV, "") or "").strip().upper() == "ON"


def _utc(raw: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t.astimezone(dt.timezone.utc) if t.tzinfo else None


def _doc(raw: Any) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(str(raw or ""))
    except (TypeError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def plan_handoff(env: Mapping[str, str], *, now: dt.datetime,
                 armed_this_boot: bool,
                 predecessor_end: Optional[dt.datetime]) -> Dict[str, Any]:
    """Decide whether to hand over to the pre-approved successor.

    Returns {"go": False, "reason": ...} or {"go": True, "env": new_env,
    "successor": {...}}. Pure: reads only `env`, writes nothing.
    """
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, go=False, reason=reason)

    if not enabled(env):
        return no("CHAIN_DISABLED")
    raw = str(env.get(BUNDLE_ENV, "") or "").strip()
    if not raw:
        return no("NO_SUCCESSOR_BUNDLE")
    if armed_this_boot is not True:
        #: a restart after a crash never hands over
        return no("PREDECESSOR_NOT_ARMED_THIS_BOOT")
    if predecessor_end is None or now < predecessor_end:
        return no("PREDECESSOR_NOT_EXPIRED")
    bundle = _doc(raw)
    if bundle is None:
        return no("SUCCESSOR_BUNDLE_UNREADABLE")
    extra = sorted(set(bundle) - ALLOWED)
    if extra:
        return no("SUCCESSOR_BUNDLE_KEY_NOT_ALLOWED", keys=extra[:8])
    missing = sorted(REQUIRED - set(bundle))
    if missing:
        return no("SUCCESSOR_BUNDLE_MISSING", keys=missing)
    if any(not isinstance(v, str) for v in bundle.values()):
        return no("SUCCESSOR_BUNDLE_VALUE_NOT_STRING")
    end = _utc(bundle[HARD_EXPIRY])
    if end is None:
        return no("SUCCESSOR_HARD_EXPIRY_UNREADABLE")
    if end <= predecessor_end or end <= now:
        return no("SUCCESSOR_HARD_EXPIRY_NOT_AHEAD",
                  successor_end=end.isoformat())
    appr = _doc(bundle[APPROVAL])
    if appr is None or appr.get("approved") is not True:
        return no("SUCCESSOR_NOT_APPROVED")
    #: FRESH AUTHORIZATION: every nonce and the campaign id must differ
    for key in (APPROVAL, ENVELOPE, PROBE):
        new = _doc(bundle.get(key)) if key in bundle else None
        old = _doc(env.get(key)) if env.get(key) else None
        if key in bundle and new is None:
            return no("SUCCESSOR_DOCUMENT_UNREADABLE", key=key)
        n_new = str((new or {}).get("nonce") or "").strip()
        n_old = str((old or {}).get("nonce") or "").strip()
        if new is not None and (len(n_new) < 8 or n_new == n_old):
            return no("SUCCESSOR_NONCE_NOT_FRESH", key=key)
    halt_new, halt_old = _doc(bundle[LOSS_HALT]), _doc(env.get(LOSS_HALT))
    cid = str((halt_new or {}).get("campaign_id") or "").strip()
    if not cid or cid == str((halt_old or {}).get("campaign_id") or ""):
        return no("SUCCESSOR_CAMPAIGN_ID_NOT_FRESH")
    new_env = {k: v for k, v in env.items()
               if k not in (FLAG_ENV, BUNDLE_ENV)}
    #: a predecessor deadline the bundle does not replace is KEPT: it is
    #: already past, so the successor then refuses (fail closed).
    new_env.update(bundle)
    new_env[CHILD_APPROVAL] = bundle[APPROVAL]
    new_env[CHAINED_FROM_ENV] = str(
        (halt_old or {}).get("campaign_id") or "")
    return {"go": True, "reason": None, "env": new_env,
            "successor": {"campaign_id": cid,
                          "hard_expiry_utc": end.isoformat(),
                          "approval_nonce": str(appr.get("nonce"))}}
