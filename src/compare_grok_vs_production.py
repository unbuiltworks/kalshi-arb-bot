"""Held-out style comparison harness (synthetic until real tape is wired).

In production this should load a recorded sports tape and call both:
- the real production decision path (pmus_sports_two_sided select / quote)
- GrokAdapter.propose_for_market

on identical BBO + fair + residual snapshots.

Reports:
- economically admissible opportunities
- competitive quotes (0-2 ticks)
- conservative fill estimates
- resting contract-hours
- capital utilization
- residual exposure
- trading P&L (modeled)
- modeled rewards (separate from credited)
"""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Dict, List

from src.pmus_grok_adapter import GrokAdapter


def synthetic_tape(n: int = 50) -> List[Dict[str, Any]]:
    rows = []
    for i in range(n):
        bid = D("0.45") + D(str(i % 7)) * D("0.01")
        rows.append({
            "slug": f"m{i % 5}",
            "bid": str(bid),
            "ask": str(bid + D("0.04")),
            "fair": "0.50",
            "residual": str((i % 11) - 5),
            "reward_h": "0.02" if i % 3 == 0 else "0",
        })
    return rows


def run_comparison(tape: List[Dict[str, Any]]) -> Dict[str, Any]:
    adapter = GrokAdapter()
    admissible = 0
    competitive = 0
    total_score = D("0")
    worst_residual = D("0")
    for row in tape:
        quotes = adapter.propose_for_market(
            slug=row["slug"],
            bbo={"bid": row["bid"], "ask": row["ask"]},
            fair_yes=row["fair"],
            residual_yes=row["residual"],
            reward_usd_per_hour=row["reward_h"],
        )
        if quotes:
            admissible += 1
            for q in quotes:
                if q["depth_ticks"] <= 2:
                    competitive += 1
                total_score += D(q["score"]["score"])
        worst_residual = max(worst_residual, abs(D(row["residual"])))
    return {
        "tape_rows": len(tape),
        "admissible_markets": admissible,
        "competitive_quotes_0_2_ticks": competitive,
        "sum_score": str(total_score),
        "worst_residual_seen": str(worst_residual),
        "notes": (
            "Synthetic tape. Replace with held-out recorded BBO + fair "
            "snapshots and call the real production decision path for "
            "a head-to-head. Modeled rewards are not credited incentives. "
            "Fill probability is depth/size/flow conditional and conservative."
        ),
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_comparison(synthetic_tape()), indent=2))
