"""SHADOW-ONLY logging of the category unpaired-cap policy (issue #251).

Flag: PMUS_SPORTS_UNPAIRED_CAPS_SHADOW=1 (default OFF). When on, Engine.place
emits one `unpaired_caps_shadow` log line per would-be BUY saying what
src/l5_sports_unpaired_caps would have ALLOWED / SHRUNK / BLOCKED and why.
It reads a copy of the book's pos/cost, never mutates them, never raises
into the caller, and never changes the order that is sent (tests prove the
venue call is byte-identical with the flag on vs off).

Adaptive mode (PMUS_SPORTS_ADAPTIVE_INVENTORY=1) shrinks/stops by the
current residual only; loss tightening needs settled residual P&L, which the
shadow does not have, so it is applied offline
(analysis/l5/sports_economics/unpaired_shadow_join.py).
"""
from __future__ import annotations

import os
from decimal import Decimal as D
from typing import Any, Dict, Mapping, Optional

from src import l5_sports_unpaired_caps as U

FLAG = "PMUS_SPORTS_UNPAIRED_CAPS_SHADOW"
LABEL = "SHADOW: what the unpaired-cap policy would have done; the order " \
        "sent is unchanged; not a fill, not realized"


def enabled(env: Mapping[str, str] = os.environ) -> bool:
    return (env.get(FLAG) or "0").strip().lower() in ("1", "true", "yes", "on")


def _policy(env: Mapping[str, str]) -> U.UnpairedPolicy:
    # caps are evaluated in shadow even when PMUS_SPORTS_UNPAIRED_CAPS is off
    e = dict(env)
    e[U.FLAG_CAPS] = "1"
    return U.policy_from_env(e)


def _side_map(x: Any) -> Dict[str, D]:
    x = x if isinstance(x, Mapping) else {}
    return {s: D(str(x.get(s) or 0)) for s in ("YES", "NO")}


def record(slug: str, side: str, px: Any, qty: Any, stage: str,
           mk: Optional[Mapping[str, Any]],
           env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    pol = _policy(env)
    pos = _side_map((mk or {}).get("pos"))
    cost = _side_map((mk or {}).get("cost"))
    sport = U.sport_of(slug)
    q = D(str(qty))
    allow, why = pol.allowed_add(sport, pos, cost, side, px, q)
    verdict = "ALLOW" if allow >= q else "SHRINK" if allow > 0 else "BLOCK"
    held, opp = (pos["YES"], pos["NO"]) if side == "YES" else (pos["NO"], pos["YES"])
    qcap, ucap, key = pol.cap(sport)
    return {"slug": slug, "sport": sport, "category": U.category_of(sport),
            "side": side, "px": str(px), "qty": str(q), "stage": stage,
            "verdict": verdict, "would_allow_qty": str(allow), "why": why,
            "cap_qty": str(qcap), "cap_usd": str(ucap), "cap_key": key,
            "adaptive": pol.adaptive,
            "unpaired_before": str(abs(pos["YES"] - pos["NO"])),
            "adds_to_heavy_side": held >= opp,
            "pos": {k: str(v) for k, v in pos.items()},
            "label": LABEL}


def maybe_log(log_fn, slug, side, px, qty, stage, mk,
              env: Mapping[str, str] = os.environ) -> None:
    """Never raises; never touches mk."""
    if not enabled(env):
        return
    try:
        log_fn("unpaired_caps_shadow", **record(slug, side, px, qty, stage,
                                                mk, env))
    except Exception as exc:                              # noqa: BLE001
        try:
            log_fn("unpaired_caps_shadow_error", slug=slug,
                   err=type(exc).__name__)
        except Exception:                                 # noqa: BLE001
            pass
