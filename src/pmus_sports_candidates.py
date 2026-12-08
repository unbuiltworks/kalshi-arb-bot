"""Sports candidate set, shared between the sports lane and the full-book
recorder (dev/sports-recorder-coverage, 2026-12-08). READ-ONLY EVIDENCE.

The full-book recorder (src/pmus_ws_evidence_recorder*.py) subscribes to a
fixed / independently discovered market list, so the books the Sports lane
actually priced were often not recorded. This module closes that gap
without any new request or service:

  * WRITER (sports lane, PMUS_SPORTS_CANDIDATES_FILE=<path>; unset = off):
    after each selection pass the lane writes, atomically and at most once
    per WRITE_GAP_S, {"v":1, "t", "candidates":[slug...], "tracked":[slug...]}
    -- the slate targets it screened this pass and the markets it holds or
    works. Nothing here touches an order.
  * READER (recorder, PMUS_WS_CANDIDATES_FILE=<same path>; unset = off):
    recorder_targets() returns discover_universe()-shaped targets from a
    FRESH file (age <= PMUS_WS_CANDIDATES_MAX_AGE_S, default 600), tracked
    first, bounded to PMUS_WS_CANDIDATES_MAX (default 200); None when off,
    missing, stale or malformed, so the recorder falls back to its own
    discovery. protected() returns the tracked slugs (never lose a seat).

The file is a plain path: both services must see the same volume (or the
operator copies it). The recorder never trusts the file for anything but
which public market streams to subscribe to.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

WRITE_ENV = "PMUS_SPORTS_CANDIDATES_FILE"
READ_ENV = "PMUS_WS_CANDIDATES_FILE"
MAX_AGE_ENV = "PMUS_WS_CANDIDATES_MAX_AGE_S"
MAX_ENV = "PMUS_WS_CANDIDATES_MAX"
WRITE_GAP_S = 30.0
_SLUG_MAX = 200

_last_write = {"t": -1e18, "sig": None}


def _clean(slugs: Iterable[Any]) -> List[str]:
    out, seen = [], set()
    for s in slugs or []:
        s = str(s or "").strip()
        if s and len(s) <= _SLUG_MAX and s not in seen and \
                all(c.isalnum() or c in "-_." for c in s):
            seen.add(s)
            out.append(s)
    return out


def write(candidates: Iterable[Any], tracked: Iterable[Any] = (),
          path: Optional[str] = None, now: Optional[float] = None,
          force: bool = False) -> bool:
    """Atomic write (tmp + rename). Throttled; True when written. Never
    raises."""
    try:
        path = path if path is not None else os.getenv(WRITE_ENV, "").strip()
        if not path:
            return False
        now = time.time() if now is None else now
        c, tr = _clean(candidates), _clean(tracked)
        sig = (tuple(c), tuple(tr))
        if not force and now - _last_write["t"] < WRITE_GAP_S and \
                sig == _last_write["sig"]:
            return False
        if not force and now - _last_write["t"] < 1.0:
            return False
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({"v": 1, "t": round(now, 3),
                                   "candidates": c, "tracked": tr},
                                  separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, p)
        _last_write.update(t=now, sig=sig)
        return True
    except Exception:                                     # noqa: BLE001
        return False


def read(path: Optional[str] = None, now: Optional[float] = None
         ) -> Optional[Dict[str, Any]]:
    """The fresh candidate document, or None (off/missing/stale/bad)."""
    try:
        path = path if path is not None else os.getenv(READ_ENV, "").strip()
        if not path:
            return None
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("v") != 1:
            return None
        now = time.time() if now is None else now
        max_age = float(os.getenv(MAX_AGE_ENV, "600") or 600)
        age = now - float(doc.get("t"))
        if age < -60 or age > max_age:
            return None
        return {"t": float(doc["t"]), "age_s": round(age, 1),
                "candidates": _clean(doc.get("candidates")),
                "tracked": _clean(doc.get("tracked"))}
    except Exception:                                     # noqa: BLE001
        return None


def recorder_targets(path: Optional[str] = None,
                     now: Optional[float] = None) -> Optional[List[dict]]:
    """discover_universe()-shaped targets: tracked first, then candidates,
    bounded to PMUS_WS_CANDIDATES_MAX. None = fall back to discovery."""
    doc = read(path, now)
    if doc is None:
        return None
    try:
        cap = max(1, int(os.getenv(MAX_ENV, "200") or 200))
    except ValueError:
        cap = 200
    tr = set(doc["tracked"])
    slugs = _clean(doc["tracked"] + doc["candidates"])[:cap]
    if not slugs:
        return None
    return [{"slug": s, "league": None,
             "why": "sports_tracked" if s in tr else "sports_candidate",
             "event_state": None, "prop": False,
             "market_meta": {"candidates_age_s": doc["age_s"]}}
            for s in slugs]


def protected(path: Optional[str] = None,
              now: Optional[float] = None) -> List[str]:
    doc = read(path, now)
    return list(doc["tracked"]) if doc else []


def recorder_cap(cap: int, path: Optional[str] = None,
                 now: Optional[float] = None) -> int:
    """Seats: at least the candidate count (bounded by the MAX), so the
    recorder covers the whole Sports set instead of a fixed number."""
    t = recorder_targets(path, now)
    return max(int(cap), len(t)) if t else int(cap)
