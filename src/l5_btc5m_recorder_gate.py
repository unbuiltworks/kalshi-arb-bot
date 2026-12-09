"""Recorder prerequisite for BTC5m arming (post-campaign 2026-12-09, D1).

DEFAULT OFF. With `L5_BTC5M_RECORDER_GATE=ON` the lane refuses to arm the
transport for a market unless the read-only recorder has a FRESH tape for
that exact market. The rule is `analysis/l5/btc5m/exp40/analyze.py`
`check_recorder`, TIGHTENED for BTC5m: the market must carry ladder rows
(subscription alone is refused, SUBSCRIBED_NO_LADDER_ROWS) and the newest
must be no older than the horizon. The recorder's GET /freshness document
(kind "recorder_freshness") is read; `per_market[slug]` (ladder_rows,
last_ladder_age_s) is preferred, `markets[slug]` rows are the fallback.
Optional bearer token: L5_BTC5M_RECORDER_FRESHNESS_TOKEN (never logged).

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
TOKEN_ENV = "L5_BTC5M_RECORDER_FRESHNESS_TOKEN"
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
    pm = doc.get("per_market")
    pm = pm.get(market) if isinstance(pm, dict) else None
    if isinstance(pm, dict) and "ladder_rows" in pm:
        # the server's own summary (recorder /freshness contract). When the
        # server states freshness it is authoritative: a failed write, a
        # missing or stale book, or no subscription is refused here.
        if "fresh" in pm and pm.get("fresh") is not True:
            return {"ok": False, "market": market,
                    "why": "RECORDER_NOT_FRESH:" + str(pm.get("why"))}
        try:
            n = int(pm.get("ladder_rows") or 0)
        except (TypeError, ValueError):
            return {"ok": False, "why": "DOC_MALFORMED", "market": market}
        age = pm.get("last_ladder_age_s")
        try:
            age = None if age is None else float(age)
        except (TypeError, ValueError):
            return {"ok": False, "why": "DOC_MALFORMED", "market": market}
    else:
        rows = (markets or {}).get(market) or []
        ts = [t for t in (_ts(r.get("t")) for r in rows
                          if isinstance(r, dict)) if t is not None]
        n = len(ts)
        age = (now - max(ts)) if ts else None
    if n <= 0:
        # BTC5m REQUIRES ladder rows: a subscription alone proves nothing
        # about the tape we will need for markouts and outcomes
        return {"ok": False, "market": market,
                "why": ("SUBSCRIBED_NO_LADDER_ROWS" if market in forced
                        else "MARKET_NOT_ON_TAPE")}
    if age is None or age > horizon_s:
        return {"ok": False, "why": "TAPE_STALE", "market": market,
                "age_s": None if age is None else round(age, 1),
                "horizon_s": horizon_s}
    return {"ok": True, "why": None, "market": market,
            "age_s": round(age, 1), "ladder_rows": n}


def _request(url: str, token: Optional[str]) -> urllib.request.Request:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    return req


def _fetch(url: str, timeout: float = 3.0, token: Optional[str] = None) -> Any:
    # any non-200 (the server answers 503 when disconnected or stale)
    # raises HTTPError, which `check` turns into FETCH_FAILED
    with urllib.request.urlopen(_request(url, token),            # noqa: S310
                                timeout=timeout) as r:
        if getattr(r, "status", 200) != 200:
            raise OSError("HTTP %s" % r.status)
        return json.loads(r.read().decode())


def _takes_token(fn: Callable) -> bool:
    import inspect
    try:
        return "token" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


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
    token = (e.get(TOKEN_ENV) or "").strip() or None
    try:
        # the token is passed through, never logged or returned
        doc = fetch(url, token=token) if fetch is _fetch else (
            fetch(url, token=token) if _takes_token(fetch) else fetch(url))
    except Exception as exc:                                   # noqa: BLE001
        return {"ok": False, "gate": "ON",
                "why": "FETCH_FAILED:%s" % type(exc).__name__}
    out = evaluate(doc, market, time.time() if now is None else now,
                   _horizon(e))
    out["gate"] = "ON"
    return out
