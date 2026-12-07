"""Sports-lane client for the unified risk budget (for release d40c7ebc1).

Copy this file and `l5_risk_budget.py` + `l5_shared_reservation.py` into
the sports RC; apply the call sites in docs/L5_UNIFIED_RISK_BUDGET.md
§3.9. OFF unless `L5_RISK_BUDGET_MODE` is set. The sports service must
mount the shared volume (`L5_SHARED_RESERVATION`); without it the client
reads the registry's read-only copy for REPORTING and, when enforcing,
REFUSES (it never admits on a copy it cannot compare-and-set).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import urllib.request
from typing import Any, Dict, Mapping, Optional

from src import l5_risk_budget as RB
from src import l5_shared_reservation as RESV

LANE = "sports"


def _remote_copy(url: Optional[str]) -> Dict[str, Any]:
    if not url:
        return {"ok": False, "reason": "NO_VOLUME_AND_NO_REGISTRY_URL"}
    try:
        with urllib.request.urlopen(url, timeout=3.0) as r:   # noqa: S310
            doc = json.loads(r.read().decode("utf-8"))
        blk = ((doc or {}).get("account_risk") or {}).get("risk_budget")
        return dict(blk) if isinstance(blk, Mapping) else {
            "ok": False, "reason": "REGISTRY_COPY_MISSING"}
    except Exception as exc:                               # noqa: BLE001
        return {"ok": False, "reason": "REGISTRY_UNREADABLE:%s"
                % type(exc).__name__}


def account_gate(legacy: Mapping[str, Any], *, now: dt.datetime,
                 registry_url: Optional[str] = None) -> Dict[str, Any]:
    """Wrap sports' `AR.evaluate` verdict (pmus_sports_two_sided.py:8808
    @d40): superseded legacy refusals (cumulative ceiling, drawdown) become
    report-only once enforcing; everything else unchanged."""
    if RB.mode() == "off":
        return dict(legacy)
    if not RESV.path():
        cp = _remote_copy(registry_url or os.environ.get("L5_ACCOUNT_RISK_URL"))
        return dict(legacy, risk_budget_shadow={"budget": cp,
                                                "class": "NO_VOLUME"})
    return RB.overlay(legacy, lane=LANE, now=now)


def reserve(*, key: str, worst_case_usd: Any, market: str, campaign: Any,
            now: dt.datetime) -> Dict[str, Any]:
    """Call at `final_gate` (:10936 @d40) before submission. ok True when
    not enforcing (legacy gates decide); refuses without a volume."""
    if RB.mode() == "off":
        return {"ok": True, "reason": "OFF"}
    if not RESV.path():
        return ({"ok": False, "reason": "RISK_BUDGET_NO_VOLUME"}
                if RB.mode() == "enforce" else {"ok": True, "reason": "SHADOW"})
    if not RB.enforcing(now):
        return {"ok": True, "reason": "SHADOW", "status": RB.status(now)}
    return RB.reserve(lane=LANE, key="%s|%s" % (LANE, key),
                      usd=worst_case_usd, market=market, campaign=campaign,
                      now=now)


def sync(*, settled: Mapping[str, Mapping[str, Any]],
         risk_by_market: Mapping[str, Any], now: dt.datetime) -> Dict[str, Any]:
    """Each loop: settled {market: {at, pnl, campaign}} since start, and
    per-market capital at risk (`RB.market_risk`). Required for admission:
    a lane holding risk without a fresh sync refuses everyone."""
    if RB.mode() == "off" or not RESV.path():
        return {"ok": True, "reason": "SKIPPED"}
    return {"sync": RB.sync_settlements(lane=LANE, rows=settled, now=now),
            "settle": RB.settle_markets(lane=LANE, risk_by_market=risk_by_market,
                                        now=now)}
