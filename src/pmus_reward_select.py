"""Reward-aware market selection (default OFF).

    PMUS_REWARD_SELECT=1        reorder selection candidates by MODELLED
                                credited-reward-adjusted net per hour per
                                dollar of capital (ordering only)
    PMUS_REWARD_SELECT_VETO=1   (needs PMUS_REWARD_SELECT=1) also drop
                                candidates whose modelled net is <= the
                                hurdle. Never drops a held market.

With PMUS_REWARD_SELECT unset the engine never imports or calls this module
and behaves exactly as before.

Why (analysis/l5/sports/reward_select/RESULT.md, venue audit 11 Dec 2026):
the sports loss is the unmatched leg, not the pair. Gross pair margin is
+$0.67 on 1,016.54 pairs (pair cost ~0.9993), fees $4.36, residual settled
-$66.24. The existing reward-adjusted row (pmus_reward_adjusted) prices
inventory risk as a short-horizon adverse markout; it does not price the
SETTLEMENT loss of legs that never complete, it credits the modelled reward
in full although only PAID/(PAID+SKIPPED) of resolved venue reward has ever
been paid, and it ignores fees and a quote pair above $1.

Per candidate, from the engine's existing pmus_reward_adjusted row (after
apply_floor) -- pure arithmetic, no network, no clock, no order path:

    credited_usd_h  = reward_payable_usd_h x paid_fraction
                      (paid_fraction = PAID / (PAID + SKIPPED) from the
                      latest REWARD_CHECK; unknown or stale -> 0, fail closed)
    fills_h         = fills_per_contract_h x 2 x qty
    residual_usd_h  = fills_h x residual_loss_per_filled_contract[phase]
                      (MEASURED from settled history unless overridden)
    exec_usd_h      = fills_h x (fee_per_filled_contract
                      + max(0, yes_px + no_px - 1) / 2)
    net_usd_h       = credited - residual - exec
    net_per_cap_h   = net_usd_h / capital_usd

MODELLED, never realized. Rewards are never used to justify a trade beyond
their credited-share value; a candidate without a usable row keeps its
existing relative order behind every ranked candidate.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Mapping, Optional

LABEL = "MODELLED_REWARD_SELECT_NOT_REALIZED"


def _f(name: str, default: str) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return float(default)


ON = os.getenv("PMUS_REWARD_SELECT", "0").strip() == "1"
VETO = ON and os.getenv("PMUS_REWARD_SELECT_VETO", "0").strip() == "1"
#: residual settlement loss per FILLED contract, by phase. Defaults are the
#: settled history 14-30 Nov (fills x venue settlement, RESULT.md section 4):
#: live -$0.025 / contract over 2,124 contracts, pregame -$0.150 over 62
#: contracts (small n). Lifetime venue audit: 66.24 / 2195.45 = 0.030.
RESID_LIVE = _f("PMUS_REWARD_SELECT_RESID_LIVE_USD", "0.025")
RESID_PRE = _f("PMUS_REWARD_SELECT_RESID_PREGAME_USD", "0.150")
#: fees per filled contract: venue audit $4.36 / 2,195.45 contracts
FEE_PER_FILL = _f("PMUS_REWARD_SELECT_FEE_PER_FILL_USD", "0.002")
#: minimum modelled net per hour for the veto (USD)
HURDLE_USD_H = _f("PMUS_REWARD_SELECT_HURDLE_USD_H", "0")
LIVE_PERIODS = ("live",)


def phase_of(row: Mapping[str, Any]) -> str:
    p = str(row.get("period") or "").lower()
    return "live" if p in LIVE_PERIODS else "pregame"


def score(row: Optional[Mapping[str, Any]],
          paid_fraction: Optional[float]) -> Dict[str, Any]:
    """{"status": "ok"|why, net_usd_h, net_per_cap_h, components}. Never
    raises. Needs a pmus_reward_adjusted row on which apply_floor ran."""
    out: Dict[str, Any] = {"status": "no_row", "label": LABEL}
    try:
        if not row or row.get("status") != "ok" or \
                "reward_payable_usd_h" not in row:
            out["status"] = "row:" + str((row or {}).get("status"))
            return out
        pf = 0.0 if paid_fraction is None else \
            max(0.0, min(1.0, float(paid_fraction)))
        qty = float(row["qty"])
        fills_h = float(row["fills_per_contract_h"]) * 2.0 * qty
        ph = phase_of(row)
        resid = RESID_LIVE if ph == "live" else RESID_PRE
        pair = float(row["yes_px"]) + float(row["no_px"])
        credited = float(row["reward_payable_usd_h"]) * pf
        residual = fills_h * resid
        execc = fills_h * (FEE_PER_FILL + max(0.0, pair - 1.0) / 2.0)
        net = credited - residual - execc
        cap = float(row.get("capital_usd") or 0.0)
        out.update(status="ok", phase=ph,
                   paid_fraction=None if paid_fraction is None
                   else round(pf, 4),
                   credited_usd_h=round(credited, 6),
                   residual_usd_h=round(residual, 6),
                   exec_usd_h=round(execc, 6), pair_px=round(pair, 4),
                   net_usd_h=round(net, 6),
                   net_per_cap_h=round(net / cap, 6) if cap > 0 else 0.0)
    except Exception as exc:                              # noqa: BLE001
        out["status"] = "error:%s" % type(exc).__name__
    return out


def rank(scored: List[Any], scores: Mapping[str, Mapping[str, Any]],
         held: Optional[List[str]] = None, veto: Optional[bool] = None
         ) -> List[Any]:
    """Candidates (tuples whose [2] is the slug) with an "ok" score first,
    best net per capital-hour first; the rest keep their order behind.
    With veto, an "ok" candidate whose net_usd_h <= HURDLE_USD_H is dropped
    (held markets never are). Unscored candidates are never dropped."""
    veto = VETO if veto is None else veto
    held_s = set(held or ())
    ok, rest = [], []
    for i, r in enumerate(scored):
        s = scores.get(r[2]) or {}
        if s.get("status") == "ok":
            if veto and r[2] not in held_s and \
                    float(s["net_usd_h"]) <= HURDLE_USD_H:
                continue
            ok.append((-float(s["net_per_cap_h"]), i, r))
        else:
            rest.append(r)
    ok.sort(key=lambda x: (x[0], x[1]))
    return [r for *_x, r in ok] + rest


def config() -> Dict[str, Any]:
    return {"on": ON, "veto": VETO, "resid_live_usd": RESID_LIVE,
            "resid_pregame_usd": RESID_PRE, "fee_per_fill_usd": FEE_PER_FILL,
            "hurdle_usd_h": HURDLE_USD_H}
