"""Paced, public, unsigned GET helper for the crypto-opportunity research.

READ-ONLY. Reuses src.pmus_sports_collector.http_get_json (GET only, public
gateway, no credentials, no auth headers). A process-wide pacer keeps the
request rate at or below MAX_RPS (default 2/s). Nothing here can place,
cancel or sign anything.
"""
from __future__ import annotations

import os
import sys
import threading
import time

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from src.pmus_sports_collector import http_get_json  # noqa: E402

MAX_RPS = float(os.getenv("CRYPTO_EVAL_MAX_RPS", "2"))
_lock = threading.Lock()
_last = [0.0]
COUNT = {"n": 0, "err": 0}


def get(path: str, timeout: float = 15.0):
    gap = 1.0 / MAX_RPS
    with _lock:
        wait = _last[0] + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    COUNT["n"] += 1
    try:
        return http_get_json(path, timeout=timeout)
    except Exception:
        COUNT["err"] += 1
        raise


def safe(path: str):
    try:
        return get(path)
    except Exception as exc:  # noqa: BLE001
        return {"_err": f"{type(exc).__name__}: {str(exc)[:160]}"}
