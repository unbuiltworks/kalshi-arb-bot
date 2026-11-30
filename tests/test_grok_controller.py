"""Grok decision step: one test group per owner/reviewer defect (1)-(7),
plus the engine hook (PMUS_GROK_ENGINE)."""
from __future__ import annotations

import math
import unittest
from decimal import Decimal as D

from src import pmus_grok_controller as G
from src import pmus_grok_adapter as GA


def ctx(**kw):
    c = dict(yes_bid="0.45", yes_ask="0.50",
             fair={"lo": "0.50", "p": "0.52", "hi": "0.54"},
             pos={"YES": 0, "NO": 0}, cost={"YES": 0, "NO": 0},
             resting=[], reserved=[], resting_s=120, max_new_usd=12,
             max_unpaired_usd=5, max_qty=5,
             capital_cost_usd_per_usd_h="0.001",
             inventory_aversion="0.002")
    c.update(kw)
    return c


M = G.default_model()


class T1Inventory(unittest.TestCase):
    def test_missing_position_refuses(self):
        for bad in (None, {}, {"YES": 0}, {"YES": "x", "NO": 0},
                    {"YES": float("nan"), "NO": 0}):
            r = G.propose(ctx(pos=bad))
            self.assertEqual(r["quotes"], [])
            self.assertTrue(r["why"].startswith("inventory"), r["why"])

    def test_unreadable_orders_refuse(self):
        for k in ("resting", "reserved"):
            self.assertEqual(G.propose(ctx(**{k: None}))["quotes"], [])
            self.assertEqual(G.propose(ctx(**{k: [{"side": "YES"}]})
                                       )["quotes"], [])

    def test_adapter_unreadable_book_is_none(self):
        self.assertIsNone(GA.inventory({"markets": {}}, "m"))
        c = GA.context(inv=None, reserved=[], bbo={"bid": "0.45",
                                                   "ask": "0.5"},
                       tick="0.01", prob={"lo": "0.5", "p": "0.52",
                                          "hi": "0.54"},
                       phase="pregame", max_new_usd=12, max_unpaired_usd=5,
                       min_qty=1, max_qty=5)
        self.assertEqual(G.propose(c)["quotes"], [])


class T2FillModel(unittest.TestCase):
    def test_calibration_loaded_from_tape(self):
        self.assertIsNotNone(M)
        self.assertIn("20261121", str(M.source))

    def test_no_calibration_no_quotes(self):
        G._MODEL[G.CAL_PATH] = None
        try:
            self.assertEqual(G.propose(ctx())["why"], "no_fill_calibration")
        finally:
            G._MODEL.pop(G.CAL_PATH, None)

    def test_monotone_in_depth_queue_size_duration(self):
        p = lambda **k: M.prob(**dict(dict(ticks_behind=0, queue_ahead=D(100),
                                           qty=D(2), flow_300s=D(1000),
                                           resting_s=120.0), **k))
        self.assertGreater(p(), p(ticks_behind=2))
        self.assertGreater(p(), p(queue_ahead=D(100000)))
        self.assertGreaterEqual(p(qty=D(1)), p(qty=D(50000)))
        self.assertGreater(p(resting_s=600.0), p())
        self.assertGreaterEqual(p(), p(queue_ahead=None))   # unknown = worst

    def test_adverse_at_least_production_markout(self):
        self.assertGreaterEqual(M.adverse_usd(0, "live"), D("0.025"))
        self.assertGreaterEqual(M.adverse_usd(0, "pregame"), D("0.0135"))


class T3Reward(unittest.TestCase):
    RW = {"rate_usd_h": "1", "verified": True, "competing_qty": "100",
          "max_spread": "0.05", "two_sided": True}

    def test_set_reward_credited_once(self):
        c = G.validate(ctx(reward=self.RW))
        y = {"side": "YES", "px": D("0.45"), "qty": D("5")}
        n = {"side": "NO", "px": D("0.50"), "qty": D("5")}
        ry = G.evaluate_set(c, [y], M)["reward_incremental_usd"]
        rn = G.evaluate_set(c, [n], M)["reward_incremental_usd"]
        rb = G.evaluate_set(c, [y, n], M)["reward_incremental_usd"]
        self.assertEqual(ry, 0)              # two-sided programme: one
        self.assertEqual(rn, 0)              # side alone does not qualify
        self.assertGreater(rb, 0)
        hours = D(120) / 3600
        self.assertEqual(rb, D(1) * hours * (D(5) / D(105)))

    def test_unverified_reward_is_zero(self):
        c = G.validate(ctx(reward=dict(self.RW, verified=False)))
        self.assertIsNone(c["reward"])
        c = G.validate(ctx(reward=dict(self.RW, competing_qty=None)))
        self.assertIsNone(c["reward"])

    def test_resting_share_not_recredited(self):
        c = G.validate(ctx(reward=self.RW, resting=[
            {"side": "YES", "px": "0.45", "qty": "5"},
            {"side": "NO", "px": "0.50", "qty": "5"}]))
        y = {"side": "YES", "px": D("0.44"), "qty": D("1")}
        self.assertEqual(G.evaluate_set(c, [y], M)["reward_incremental_usd"],
                         0)


class T4Opportunity(unittest.TestCase):
    def test_capital_cost_independent_of_fill(self):
        c = G.validate(ctx(capital_cost_usd_per_usd_h="0.01"))
        deep = {"side": "YES", "px": D("0.42"), "qty": D("5")}
        r = G.evaluate_set(c, [deep], M)
        self.assertAlmostEqual(float(r["opportunity_cost_usd"]),
                               0.42 * 5 * 0.01 * 120 / 3600, places=12)
        # a fill-probability of ~0 still pays the cost
        c2 = G.validate(ctx(capital_cost_usd_per_usd_h="0.01",
                            resting_s=1e-6))
        r2 = G.evaluate_set(c2, [deep], M)
        self.assertGreater(r2["opportunity_cost_usd"], 0)


class T5Joint(unittest.TestCase):
    def test_reserved_and_uncertain_count_toward_worst_case(self):
        big = [{"side": "YES", "px": "0.45", "qty": "11"}]
        r = G.propose(ctx(reserved=big, sides=("YES",)))
        self.assertEqual(r["quotes"], [])
        self.assertEqual(r["why"], "cap_unpaired_worst_case")

    def test_simultaneous_fill_scenario_in_risk(self):
        c = G.validate(ctx(inventory_aversion="0.05"))
        y = {"side": "YES", "px": D("0.45"), "qty": D("5")}
        n = {"side": "NO", "px": D("0.45"), "qty": D("5")}
        both = G.evaluate_set(c, [y, n], M)
        one = G.evaluate_set(c, [y], M)
        other = G.evaluate_set(c, [n], M)
        # the BOTH scenario hedges: the joint risk is below the sum of the
        # two quotes judged alone (they are not scored independently)
        self.assertLess(both["inventory_risk_delta_usd"],
                        one["inventory_risk_delta_usd"] +
                        other["inventory_risk_delta_usd"])

    def test_one_side_alone_is_the_worst_case(self):
        c = G.validate(ctx(max_unpaired_usd="2"))
        y = {"side": "YES", "px": D("0.45"), "qty": D("5")}
        n = {"side": "NO", "px": D("0.45"), "qty": D("5")}
        self.assertFalse(G.evaluate_set(c, [y, n], M)["ok"])

    def test_completion_allowed_over_cap(self):
        c = ctx(pos={"YES": 20, "NO": 0}, cost={"YES": "9", "NO": "0"},
                max_unpaired_usd="5", fair={"lo": "0.40", "p": "0.42",
                                            "hi": "0.44"})
        r = G.propose(c)
        self.assertTrue(r["quotes"])
        self.assertTrue(all(q["side"] == "NO" for q in r["quotes"]))


class T6Validation(unittest.TestCase):
    def test_bad_inputs_fail_closed(self):
        bad = [dict(yes_bid="0.5", yes_ask="0.5"),
               dict(yes_bid="0.6", yes_ask="0.5"),
               dict(yes_bid="nan"), dict(yes_ask="1.2"),
               dict(fair={"lo": "0.6", "p": "0.5", "hi": "0.7"}),
               dict(fair=None), dict(resting_s=float("inf")),
               dict(resting_s=0), dict(resting_s=-1),
               dict(capital_cost_usd_per_usd_h="-1"),
               dict(cost={"YES": "-1", "NO": 0}),
               dict(max_new_usd="-1"), dict(tick="0"),
               dict(resting=[{"side": "YES", "px": "0.4", "qty": "-1"}]),
               dict(inventory_aversion="inf")]
        for b in bad:
            r = G.propose(ctx(**b))
            self.assertEqual(r["quotes"], [], b)
            self.assertIsNotNone(r["why"], b)

    def test_never_crosses(self):
        r = G.propose(ctx(yes_bid="0.48", yes_ask="0.49",
                          fair={"lo": "0.70", "p": "0.72", "hi": "0.74"}))
        for q in r["quotes"]:
            if q["side"] == "YES":
                self.assertLess(q["px"], D("0.49"))


class T7Rebate(unittest.TestCase):
    def test_rebate_zero_by_default(self):
        c = G.validate(ctx())
        y = {"side": "YES", "px": D("0.45"), "qty": D("5")}
        self.assertEqual(G.evaluate_set(c, [y], M)["rebate_usd"], 0)
        self.assertFalse(GA.context(
            inv=None, reserved=[], bbo={}, tick="0.01", prob=None,
            phase="x", max_new_usd=0, max_unpaired_usd=0, min_qty=1,
            max_qty=1)["rebate_verified"])

    def test_rebate_only_when_verified(self):
        c = G.validate(ctx(rebate_verified=True))
        y = {"side": "YES", "px": D("0.45"), "qty": D("5")}
        self.assertGreaterEqual(G.evaluate_set(c, [y], M)["rebate_usd"], 0)


if __name__ == "__main__":
    unittest.main()


class TEngineHook(unittest.TestCase):
    def _engine(self, td, raw=None):
        import pathlib
        from src import pmus_sports_two_sided as M
        from tests.test_pmus_sports_two_sided import FakeVenue
        p = pathlib.Path(td) / "s.json"
        if raw is not None:
            p.write_text(raw)
        return M, M.Engine(FakeVenue(), M.Book(p))

    def test_flag_default_off(self):
        import os
        from src import pmus_sports_two_sided as M
        if os.getenv("PMUS_GROK_ENGINE", "0") != "1":
            self.assertFalse(M.GROK_ENGINE)

    def test_unreadable_book_refuses(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            M, e = self._engine(td, raw="{not json")
            self.assertTrue(e.b.load_failed)
            self.assertIsNone(GA.inventory(e.b, "aec-nba-a-b-2026-11-30"))
            mk = e.b.m("aec-nba-a-b-2026-11-30")
            got = e.grok_proposal(
                "aec-nba-a-b-2026-11-30", mk, {}, {}, {"bid": D("0.45"),
                                                    "ask": D("0.50")},
                D("0.01"), {"min_qty": D(1)}, "pregame",
                {"lo": D("0.5"), "p": D("0.52"), "hi": D("0.54")}, None)
            self.assertEqual(got["want"], {})
            self.assertTrue(str(got["why"]).startswith("inventory"))

    def test_readable_book_proposes_only(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            M, e = self._engine(td)
            s = "aec-nba-a-b-2026-11-30"
            mk = e.b.m(s)
            n0 = len(e.v.orders) if hasattr(e.v, "orders") else 0
            got = e.grok_proposal(
                s, mk, {}, {}, {"bid": D("0.45"), "ask": D("0.50")},
                D("0.01"), {"min_qty": D(1)}, "pregame",
                {"lo": D("0.50"), "p": D("0.52"), "hi": D("0.54")}, None)
            self.assertTrue(got["want"])
            for tg in got["want"].values():
                self.assertTrue(tg["grok"])
                self.assertIn(tg["role"], ("open", "extend"))
            # a proposal is not an order
            self.assertEqual(len(getattr(e.v, "orders", {})), n0)
