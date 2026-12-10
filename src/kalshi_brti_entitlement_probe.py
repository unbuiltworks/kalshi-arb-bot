"""READ-ONLY Kalshi CF Benchmarks (BRTI) entitlement probe. Default OFF.

Owner direction 2026-12-10: no plaintext private keys in Railway variables;
use existing secured infrastructure. This runs only on the self-hosted
`kalshi-bot` runner (same host and key file as kalshi-prod-auth-check),
via the owner-issue-triggered workflow kalshi-brti-entitlement-probe.yml.

Hard guarantees (tested):
  * refuses to run unless KALSHI_BRTI_PROBE=1;
  * one HTTP method (GET) and one exact REST path are allowed; anything else,
    including every account or order path, raises before signing;
  * output is a single JSON line of status code, cadence, value and
    timestamp lag. Never the key id, signature, headers, body text,
    account id or balance. Exceptions are reported by type name only.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

PROD_REST = "https://api.elections.kalshi.com/trade-api/v2"
PROD_WS = "wss://api.elections.kalshi.com/trade-api/ws/v2"

ALLOWED_METHOD = "GET"
ALLOWED_PATH = "/trade-api/v2/cfbenchmarks/values"
ALLOWED_PARAMS = {"id": "BRTI"}
WS_SIGN_PATH = "/trade-api/ws/v2"
WS_CHANNEL = "cfbenchmarks_value"
WS_MAX_SECONDS = 120.0


class ProbeRefused(RuntimeError):
    pass


def check_request(method: str, path: str) -> None:
    """Exact allowlist. Raises ProbeRefused for anything but GET values."""
    if method.upper() != ALLOWED_METHOD or path != ALLOWED_PATH:
        raise ProbeRefused("refused")


def _now_ms() -> int:
    return int(time.time() * 1000)


def _extract_ts_ms(obj: Any) -> Optional[int]:
    """Best-effort index timestamp (ms) from a CF Benchmarks payload."""
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return None
    if isinstance(obj, list) and obj:
        obj = obj[-1]
    if not isinstance(obj, dict):
        return None
    for k in ("time", "timestamp", "ts", "source_ts_ms"):
        v = obj.get(k)
        if isinstance(v, (int, float)) and v > 0:
            return int(v if v > 1e12 else v * 1000)
    for k in ("payload", "data"):
        if k in obj:
            r = _extract_ts_ms(obj[k])
            if r is not None:
                return r
    return None


def _extract_value(obj: Any) -> Optional[float]:
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return None
    if isinstance(obj, list) and obj:
        obj = obj[-1]
    if not isinstance(obj, dict):
        return None
    v = obj.get("value")
    try:
        if v is not None:
            return float(v)
    except (TypeError, ValueError):
        pass
    for k in ("payload", "data"):
        if k in obj:
            r = _extract_value(obj[k])
            if r is not None:
                return r
    return None


async def rest_probe(client: Any) -> Dict[str, Any]:
    """One signed GET. `client` is src.auth.KalshiClient (or a test double)."""
    check_request("GET", ALLOWED_PATH)
    out: Dict[str, Any] = {"path": ALLOWED_PATH, "status": None}
    t0 = _now_ms()
    try:
        r = await client.request("GET", ALLOWED_PATH, params=dict(ALLOWED_PARAMS))
        out["status"] = r.status_code
        out["latency_ms"] = _now_ms() - t0
        if r.status_code == 200:
            try:
                body = r.json()
            except ValueError:
                body = None
            ts = _extract_ts_ms(body)
            out["value"] = _extract_value(body)
            out["index_ts_lag_ms"] = (_now_ms() - ts) if ts else None
    except Exception as exc:  # noqa: BLE001
        out["error"] = type(exc).__name__
    return out


async def ws_probe(private_key: Any, api_key_id: str, seconds: float,
                   connect: Any = None) -> Dict[str, Any]:
    """Subscribe to cfbenchmarks_value for BRTI only; log value/timestamps."""
    from src.auth import auth_headers

    seconds = max(0.0, min(float(seconds), WS_MAX_SECONDS))
    out: Dict[str, Any] = {"channel": WS_CHANNEL, "ticks": 0, "error": None}
    if connect is None:
        import websockets
        connect = websockets.connect
    headers = auth_headers(private_key, "GET", WS_SIGN_PATH, api_key_id)
    recv_ms: List[int] = []
    lags: List[int] = []
    last_value = None
    try:
        async with connect(PROD_WS, additional_headers=headers) as ws:
            await ws.send(json.dumps({"id": 1, "cmd": "subscribe", "params": {
                "channels": [WS_CHANNEL], "index_ids": ["BRTI"]}}))
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), deadline - time.monotonic())
                except asyncio.TimeoutError:
                    break
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                typ = m.get("type")
                if typ == "error":
                    out["error"] = "ws_error_code_%s" % (m.get("msg") or {}).get("code")
                    break
                msg = m.get("msg") or {}
                if typ != WS_CHANNEL and "index_id" not in msg:
                    continue
                now = _now_ms()
                recv_ms.append(now)
                ts = _extract_ts_ms(msg.get("data"))
                if ts:
                    lags.append(now - ts)
                v = _extract_value(msg.get("data"))
                if v is not None:
                    last_value = v
    except Exception as exc:  # noqa: BLE001
        out["error"] = type(exc).__name__
    out["ticks"] = len(recv_ms)
    if len(recv_ms) > 1:
        gaps = [b - a for a, b in zip(recv_ms, recv_ms[1:])]
        out["median_interval_ms"] = sorted(gaps)[len(gaps) // 2]
    if lags:
        out["median_lag_ms"] = sorted(lags)[len(lags) // 2]
        out["max_lag_ms"] = max(lags)
    out["last_value"] = last_value
    return out


async def main_async() -> Dict[str, Any]:
    report: Dict[str, Any] = {"kind": "KALSHI_BRTI_ENTITLEMENT_PROBE",
                              "read_only": True, "order_entry": False,
                              "utc_ms": _now_ms()}
    if os.getenv("KALSHI_BRTI_PROBE", "") != "1":
        report["skipped"] = "KALSHI_BRTI_PROBE!=1"
        return report
    client = None
    try:
        from src.auth import KalshiClient
        client = KalshiClient(base_url=PROD_REST)
        report["rest"] = await rest_probe(client)
        ws_s = float(os.getenv("KALSHI_BRTI_PROBE_WS_SECONDS", "0") or 0)
        if ws_s > 0 and report["rest"].get("status") == 200:
            report["ws"] = await ws_probe(client._private_key, client.api_key_id, ws_s)
    except Exception as exc:  # noqa: BLE001
        report["error"] = type(exc).__name__
    finally:
        if client is not None:
            try:
                await client.close()
            except Exception:  # noqa: BLE001
                pass
    return report


def main() -> int:
    report = asyncio.run(main_async())
    print(json.dumps(report, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
