# VENDORED COPY, for the end-to-end contract test only. Source:
# branch dev/l5-btc5m-accum-postcampaign @ e5f637c68435ece7cad2237a1d31703f396c18cd
# src/l5_btc5m_recorder_gate.py. Do not edit; refresh from that branch.
"""Recorder prerequisite for BTC5m arming (post-campaign 2026-12-09, D1).

DEFAULT OFF. With `L5_BTC5M_RECORDER_GATE=ON` the lane refuses to arm the
transport for a market unless the read-only recorder has a FRESH tape for
that exact market. The rule mirrors `analysis/l5/btc5m/exp40/analyze.py`
`check_recorder`: the market must be subscribed (named in the recorder's
`forced_window_subscribe`) or carry ladder rows, and any ladder rows must be
no older than the horizon.

Why: markouts, adverse selection and outcome checks for a live window are
only measurable from the recorder tape. A window traded without it is money
spent on evidence we cannot read.

FAIL CLOSED when ON: an unset URL, an unreadable or malformed document, a
missing market or a stale tape all refuse. When OFF nothing changes.
Arms nothing, widens nothing; it can only add a refusal.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any, Callable, Dict, Optional

GATE_ENV = "L5_BTC5M_RECORDER_GATE"
URL_ENV = "L5_BTC5M_RECORDER_FRESHNESS_URL"
HORIZON_ENV = "L5_BTC5M_RECORDER_HORIZON_S"
DEFAULT_HORIZON_S = 120.0
REFUSAL = "RECORDER_NOT_FRESH"


def gate_on(env: Optional[Dict[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get(GATE_ENV) or "").strip().upper() == "ON"


def _horizon(env) -> float:
    try:
        h = float((env.get(HORIZON_ENV) or "").strip() or DEFAULT_HORIZON_S)
    except ValueError:
        return DEFAULT_HORIZON_S
    # tightening only: a horizon above the default is not accepted
    return min(max(h, 1.0), DEFAULT_HORIZON_S)


def _ts(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        pass
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def evaluate(doc: Any, market: str, now: float,
             horizon_s: float = DEFAULT_HORIZON_S) -> Dict[str, Any]:
    """The check itself, on an already-read recorder document.

    `doc` is a PMUS_LADDER_ROWS-shaped document ({"markets": {slug: [rows
    with "t"]}}), optionally with "forced_window_subscribe": [slugs].
    """
    if not isinstance(doc, dict):
        return {"ok": False, "why": "DOC_UNREADABLE"}
    markets = doc.get("markets")
    forced = doc.get("forced_window_subscribe") or []
    if not isinstance(markets, dict) and not isinstance(forced, list):
        return {"ok": False, "why": "DOC_MALFORMED"}
    rows = (markets or {}).get(market) or []
    ts = [t for t in (_ts(r.get("t")) for r in rows if isinstance(r, dict))
          if t is not None]
    subscribed = market in forced
    if not ts and not subscribed:
        return {"ok": False, "why": "MARKET_NOT_ON_TAPE", "market": market}
    if ts:
        age = now - max(ts)
        if age > horizon_s:
            return {"ok": False, "why": "TAPE_STALE", "market": market,
                    "age_s": round(age, 1), "horizon_s": horizon_s}
        return {"ok": True, "why": None, "market": market,
                "age_s": round(age, 1), "ladder_rows": len(ts)}
    # subscribed, no rows yet: acceptable only before the market trades,
    # exactly as check_recorder treats it
    return {"ok": True, "why": None, "market": market,
            "subscribed_only": True}


def _fetch(url: str, timeout: float = 3.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310
        return json.loads(r.read().decode())


def check(market: str, *, now: Optional[float] = None,
          env: Optional[Dict[str, str]] = None,
          fetch: Callable[[str], Any] = _fetch) -> Dict[str, Any]:
    """{"ok": True, "gate": "OFF"} when off; otherwise the fail-closed verdict."""
    e = os.environ if env is None else env
    if not gate_on(e):
        return {"ok": True, "gate": "OFF"}
    url = (e.get(URL_ENV) or "").strip()
    if not url:
        return {"ok": False, "gate": "ON", "why": "URL_UNSET"}
    try:
        doc = fetch(url)
    except Exception as exc:                                   # noqa: BLE001
        return {"ok": False, "gate": "ON",
                "why": "FETCH_FAILED:%s" % type(exc).__name__}
    out = evaluate(doc, market, time.time() if now is None else now,
                   _horizon(e))
    out["gate"] = "ON"
    return out
