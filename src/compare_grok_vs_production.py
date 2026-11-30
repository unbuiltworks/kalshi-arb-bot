"""Synthetic comparison of Grok controller vs a simplified production-style gate.

Illustrates the increase in economically admissible opportunities when
pair-completion preconditions and multi-penalty stacking are removed.
"""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Dict, List

from src.pmus_grok_controller import GrokController, evaluate_quote


def production_style_admit(yes_edge: D, no_edge: D, residual: D) -> bool:
    """Approximate the older two-sided + residual-cap + pair-bound logic."""
    if abs(residual) >= D("3"):
        return False
    # require both sides to have non-negative edge or force completion
    return yes_edge >= 0 and no_edge >= 0


def run_synthetic(n: int = 100) -> Dict[str, Any]:
    ctrl = GrokController()
    grok_opps = 0
    prod_opps = 0
    grok_quotes: List[Dict] = []
    for i in range(n):
        # synthetic mid-band books with fair around 0.50
        bid = D("0.46") + D(str(i % 5)) * D("0.01")
        ask = bid + D("0.04")
        fair = D("0.50")
        bbo = {"bid": str(bid), "ask": str(ask)}
        prop = ctrl.propose(f"m{i}", bbo, fair_yes=fair, fill_prob=0.35)
        if prop and D(prop["score"]["score"]) > 0:
            grok_opps += 1
            grok_quotes.append(prop)
        # production-style
        yes_e = fair - bid
        no_e = (D("1") - fair) - (D("1") - ask)
        if production_style_admit(yes_e, no_e, D("0")):
            prod_opps += 1
    return {
        "synthetic_markets": n,
        "grok_admissible": grok_opps,
        "production_style_admissible": prod_opps,
        "grok_sample": grok_quotes[:3],
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_synthetic(), indent=2, default=str))
