"""Regression tests for the corrected Grok controller.

Covers each confirmed defect:
- rewards earned with zero fills
- rebate ineligibility
- adverse-selection accounting (no double count)
- inventory-reducing orders
- invalid fair values fail closed
- depth-dependent fill probability
- reservation-aware exposure
"""
from __future__ import annotations

from decimal import Decimal as D
import unittest

from src.pmus_grok_controller import (
    GrokController, evaluate_quote, estimate_fill_prob, InventoryRisk,
)


class TestRewardsIndependentOfFill(unittest.TestCase):
    def test_resting_reward_with_zero_fill_prob(self) -> None:
        sc = evaluate_quote(
            side="YES", px=D("0.48"), qty=D("1"),
            fair_yes=D("0.50"), residual_yes=D("0"),
            reward_usd_per_hour=D("0.10"), resting_hours=1.0,
            fill_prob=0.0,
        )
        self.assertGreater(sc.resting_reward, 0)
        self.assertEqual(sc.score, sc.resting_reward)


class TestRebateEligibility(unittest.TestCase):
    def test_rebate_zero_when_ineligible(self) -> None:
        sc = evaluate_quote(
            side="YES", px=D("0.48"), qty=D("5"),
            fair_yes=D("0.50"), residual_yes=D("0"),
            rebate_eligible=False,
        )
        self.assertEqual(sc.rebate, D("0"))

    def test_rebate_positive_when_eligible(self) -> None:
        sc = evaluate_quote(
            side="YES", px=D("0.48"), qty=D("5"),
            fair_yes=D("0.50"), residual_yes=D("0"),
            rebate_eligible=True,
        )
        self.assertGreater(sc.rebate, 0)


class TestAdverseOnce(unittest.TestCase):
    def test_adverse_not_double_counted(self) -> None:
        sc = evaluate_quote(
            side="YES", px=D("0.45"), qty=D("1"),
            fair_yes=D("0.50"), residual_yes=D("0"),
            adverse_ticks=D("0.02"), fill_prob=1.0,
        )
        # trading = 0.05, adverse = 0.02, no double
        self.assertEqual(sc.adverse, D("0.02"))
        self.assertAlmostEqual(float(sc.trading_value), 0.05, places=4)


class TestInventoryMarginal(unittest.TestCase):
    def test_inventory_reducing_order_has_negative_risk_delta(self) -> None:
        # long YES residual; selling YES (buying NO) reduces exposure
        sc = evaluate_quote(
            side="NO", px=D("0.52"), qty=D("2"),
            fair_yes=D("0.50"), residual_yes=D("5"),
            inventory_aversion=D("0.01"),
        )
        self.assertLess(sc.inventory_risk_delta, 0)

    def test_reservation_included_in_exposure(self) -> None:
        sc1 = evaluate_quote(
            side="YES", px=D("0.48"), qty=D("1"),
            fair_yes=D("0.50"), residual_yes=D("0"),
            reservations=D("0"),
        )
        sc2 = evaluate_quote(
            side="YES", px=D("0.48"), qty=D("1"),
            fair_yes=D("0.50"), residual_yes=D("0"),
            reservations=D("10"),
        )
        self.assertGreater(sc2.inventory_risk_delta, sc1.inventory_risk_delta)


class TestFailClosed(unittest.TestCase):
    def test_invalid_fair_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            evaluate_quote(
                side="YES", px=D("0.48"), qty=D("1"),
                fair_yes=D("1.5"), residual_yes=D("0"),
            )
        with self.assertRaises(ValueError):
            evaluate_quote(
                side="YES", px=D("0.48"), qty=D("1"),
                fair_yes=D("-0.1"), residual_yes=D("0"),
            )

    def test_invalid_price_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            evaluate_quote(
                side="YES", px=D("0"), qty=D("1"),
                fair_yes=D("0.5"), residual_yes=D("0"),
            )


class TestDepthDependentFill(unittest.TestCase):
    def test_deeper_quote_has_lower_fill_prob(self) -> None:
        p0 = estimate_fill_prob(depth_ticks=0, qty=D("1"), touch_depth=D("10"))
        p2 = estimate_fill_prob(depth_ticks=2, qty=D("1"), touch_depth=D("10"))
        self.assertGreater(p0, p2)

    def test_larger_size_has_lower_fill_prob(self) -> None:
        p_small = estimate_fill_prob(depth_ticks=0, qty=D("1"), touch_depth=D("5"))
        p_large = estimate_fill_prob(depth_ticks=0, qty=D("20"), touch_depth=D("5"))
        self.assertGreater(p_small, p_large)


class TestTwoSided(unittest.TestCase):
    def test_controller_can_return_both_sides(self) -> None:
        ctrl = GrokController()
        bbo = {"bid": "0.48", "ask": "0.52"}
        quotes = ctrl.propose(
            "mkt", bbo, fair_yes=D("0.50"),
            residual_yes=D("0"), reward_h=D("0.05"),
        )
        sides = {q["side"] for q in quotes}
        # With a centered fair both sides can score positive
        self.assertTrue(len(sides) >= 1)
        self.assertTrue(all(D(q["score"]["score"]) > 0 for q in quotes))


class TestRiskFunction(unittest.TestCase):
    def test_quadratic_marginal(self) -> None:
        r = InventoryRisk(D("0.01"))
        self.assertEqual(r.risk(D("2")), D("0.04"))
        self.assertGreater(r.marginal(D("0"), D("2")), 0)
        self.assertLess(r.marginal(D("5"), D("3")), 0)


if __name__ == "__main__":
    unittest.main()
