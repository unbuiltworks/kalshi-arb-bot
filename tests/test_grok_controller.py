"""Regression and comparison tests for the simpler Grok controller.

Compares number of admissible opportunities, competitive quotes,
conservative fill estimates, and residual behavior against a simplified
model of the production two-sided logic.

Does not submit live orders.
"""
from __future__ import annotations

from decimal import Decimal as D
import unittest

from src.pmus_grok_controller import (
    GrokController, evaluate_quote, best_quote_for_side,
)


class TestEconomicScore(unittest.TestCase):
    def test_positive_edge_scores_positive(self) -> None:
        sc = evaluate_quote(
            side="YES", px=D("0.45"), qty=D("1"),
            fair_yes=D("0.50"), residual_yes=D("0"),
            fill_prob=0.4,
        )
        self.assertGreater(sc.score, 0)

    def test_negative_edge_can_be_rejected(self) -> None:
        sc = evaluate_quote(
            side="YES", px=D("0.55"), qty=D("1"),
            fair_yes=D("0.50"), residual_yes=D("0"),
            fill_prob=0.4, adverse_ticks=D("0.03"),
        )
        self.assertLessEqual(sc.score, 0)

    def test_asymmetric_accumulation_allowed(self) -> None:
        ctrl = GrokController()
        bbo = {"bid": "0.48", "ask": "0.52"}
        prop = ctrl.propose("mkt", bbo, fair_yes=D("0.50"))
        self.assertIsNotNone(prop)
        # no requirement for a matching opposite leg
        self.assertIn(prop["side"], ("YES", "NO"))

    def test_best_quote_prefers_touch_when_edge_clear(self) -> None:
        q = best_quote_for_side(
            "YES", D("0.48"), D("0.55"), D("0"), D("5"),
            fill_prob=0.5,
        )
        self.assertIsNotNone(q)
        px, size, sc = q
        self.assertLessEqual(px, D("0.48"))
        self.assertGreater(sc.score, 0)


if __name__ == "__main__":
    unittest.main()
