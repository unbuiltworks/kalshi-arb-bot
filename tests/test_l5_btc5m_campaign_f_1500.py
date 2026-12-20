"""Campaign F, 2026-12-20 15:00 UTC, release 2e76f9333.

Anonymized STEP rows 185..224 ordered by sequence, linked by order ID to
16 accepted post-only orders and 9 terminal fills (zero fees). Seven local
guard refusals did not create working orders. Times are step observations.
The fill ledger is a historical check, not a predictor of new orders.
"""
import os
import unittest
from decimal import Decimal as D
from unittest.mock import patch

from src import l5_btc5m_winwin_seed as WW
from src import l5_btc5m_maker_hybrid as MH
from tests.test_l5_btc5m_lockin_recheck import exercise

# seconds, UP bid/ask, placed [index,side,price,size,kind],
# observed fills [index,size,price], cancellations including raced fills
STEPS = [
    [4.6,"0.4000","0.4100",[[0,"UP","0.35","0.50","OPEN_2S"],[1,"DOWN","0.54","0.50","OPEN_2S"]],[],[]],
    [8.34,"0.3700","0.3800",[],[],[]],
    [15.91,"0.3300","0.3400",[],[[0,"0.5","0.3500"]],[]],
    [22.59,"0.3100","0.3200",[],[],[]],
    [30.47,"0.4600","0.4700",[],[[1,"0.5","0.5400"]],[1]],
    [34.2,"0.4600","0.4700",[[2,"UP","0.29","0.05","LADDER_RUNG"],[3,"UP","0.24","0.05","LADDER_RUNG"]],[],[]],
    [39.99,"0.4500","0.4600",[],[],[]],
    [51.27,"0.4200","0.4300",[],[],[]],
    [57.4,"0.4800","0.4900",[],[],[]],
    [65.05,"0.4400","0.4600",[],[],[]],
    [71.11,"0.5000","0.5100",[],[],[]],
    [77.13,"0.6300","0.6400",[],[],[3,2]],
    [81.09,"0.6400","0.6500",[],[],[]],
    [84.64,"0.7200","0.7300",[],[],[]],
    [95.17,"0.7700","0.7800",[[4,"DOWN","0.2200","0.07","LADDER_RUNG"],[5,"DOWN","0.1700","0.07","LADDER_RUNG"]],[],[]],
    [98.52,"0.7800","0.7900",[[6,"UP","0.7800","0.07","COMPLEMENT"]],[[4,"0.07","0.2200"]],[]],
    [106.15,"0.7800","0.7900",[[7,"UP","0.7800","0.07","COMPLEMENT"]],[[6,"0.07","0.7800"],[5,"0.07","0.1700"]],[]],
    [109.98,"0.8200","0.8300",[],[],[7]],
    [116.46,"0.8300","0.8400",[[8,"UP","0.8300","0.07","COMPLEMENT"]],[],[]],
    [124.11,"0.8700","0.8800",[],[],[]],
    [136.97,"0.9200","0.9300",[[9,"DOWN","0.0700","0.12","LADDER_RUNG"]],[],[]],
    [140.22,"0.9100","0.9300",[],[],[]],
    [145.6,"0.9200","0.9400",[],[[9,"0.12","0.0700"]],[8]],
    [152.28,"0.9300","0.9400",[[10,"UP","0.89","0.19","COMPLEMENT"],[11,"DOWN","0.0600","0.12","LADDER_RUNG"]],[],[]],
    [161.7,"0.9500","0.9600",[],[[11,"0.12","0.0600"]],[]],
    [173.03,"0.9600","0.9700",[],[],[10]],
    [175.38,"0.9500","0.9600",[[12,"UP","0.91","0.31","COMPLEMENT"]],[],[]],
    [182.66,"0.9500","0.9700",[],[],[]],
    [189.19,"0.9400","0.9500",[[13,"DOWN","0.0500","0.12","LADDER_RUNG"]],[[12,"0.31","0.9100"]],[]],
    [196.69,"0.9700","0.9800",[[14,"UP","0.95","0.12","COMPLEMENT"]],[[13,"0.12","0.0500"]],[]],
    [204.06,"0.9800","0.9900",[[15,"DOWN","0.0100","0.12","LADDER_RUNG"]],[],[]],
    [212.06,"0.9800","0.9900",[],[],[15]],
    [223.63,"0.9700","0.9800",[],[],[]],
    [230.02,"0.9700","0.9800",[],[],[]],
    [237.13,"0.9800","0.9900",[],[],[]],
    [243.25,None,None,[],[],[14]],
    [249.38,None,None,[],[],[]],
    [255.83,None,None,[],[],[]],
    [262.97,None,None,[],[],[]],
    [268.87,None,None,[],[],[]],
]
# Three recovery decisions and the post-cancellation refresh.
BOOKS = [
    {"age_s":"0.08","ask":"0.3400","ask_shares":"243.6200","bid":"0.3300","bid_shares":"1236.4300"},
    {"age_s":"0.055","ask":"0.3200","ask_shares":"96.5500","bid":"0.3100","bid_shares":"648.4400"},
    {"age_s":"0.015","ask":"0.4700","ask_shares":"252.6300","bid":"0.4600","bid_shares":"680.0500"},
    {"age_s":"0.03","ask":"0.4900","ask_shares":"1050.0000","bid":"0.4800","bid_shares":"1115.9300"},
]


class TestCampaignF1500(unittest.TestCase):
    def test_first_fill_wait_then_cancel_race(self):
        for i, when in enumerate(("15.91", "22.59", "30.47")):
            tr, ex = exercise(heavy=".35", reverse=True, race=".50",
                              recorded=(when, BOOKS[i], BOOKS[-1]))
            ex._place.assert_not_called()
            if i < 2:
                self.assertEqual(tr["outcome"], "WAITING_MAKER")
                ex._cancel.assert_not_called()
            else:
                self.assertTrue(tr["eval"]["by_lockin"])
                ex._cancel.assert_called_once()
                self.assertEqual(tr["lockin_after_withdraw"]["plan_reason"], "NO_GAP")

    def test_early_protection_changes_the_path(self):
        # Never award the historical .54 maker fill to a changed order.
        for mode, qty in (("25", ".12"), ("50", ".25"), ("75", ".37")):
            _, ex = exercise(heavy=".35", reverse=True, pct=mode,
                             recorded=("15.91", BOOKS[0], BOOKS[0]))
            ex._place.assert_called_once()
            self.assertEqual(ex._place.call_args.args[1]["qty"], D(qty))

    @patch.dict(os.environ, {}, clear=True)
    def test_recorded_inventory_and_reservations(self):
        qty = dict(UP=D(0), DOWN=D(0))
        cost = qty.copy()
        working, lots, floors, kinds = {}, [], [], []
        self.assertEqual(len(STEPS), 40)
        for t, bid, ask, orders, fills, cancels in STEPS:
            for key, size, px in fills:
                side, limit, requested, kind = working.pop(key)
                self.assertEqual(D(size), requested)
                self.assertLessEqual(D(px), limit)
                qty[side] += D(size)
                cost[side] += D(size)*D(px)
                lots.append(dict(id=key, side=side, qty=D(size),
                                 cost=D(size)*D(px), t=f"{t:07.2f}"))
                floors.append(WW.floor(qty, cost))
                kinds.append(kind)
            for key in cancels:
                if key == 1:
                    self.assertEqual(t, 30.47)
                    self.assertNotIn(key, working)
                else:
                    working.pop(key)
            for key, side, px, size, kind in orders:
                self.assertNotIn(key, working)
                working[key] = side, D(px), D(size), kind
            self.assertLessEqual(len(working), 2)
            pending = [(s, q, p, D(0)) for s, p, q, _ in working.values()]
            risk = WW.subset_risk(qty, cost, pending, {})
            self.assertTrue(risk["ok"], (t, risk))
        self.assertFalse(working)
        self.assertEqual(floors, list(map(D, [
            "-.175", ".055", ".0396", ".055", ".0431", ".0347",
            ".0275", ".0554", ".0494"])))
        self.assertEqual(kinds[-2:], ["COMPLEMENT", "LADDER_RUNG"])
        self.assertEqual(qty, dict(UP=D(".88"), DOWN=D("1")))
        self.assertEqual(sum(cost.values()), D(".8306"))
        self.assertEqual(WW.payoffs(qty, cost), dict(UP=D(".0494"), DOWN=D(".1694")))
        ledger = MH.pair_ledger(lots)
        self.assertEqual(ledger["unmatched"]["DOWN"]["qty"], D(".12"))
        self.assertEqual(ledger["unmatched"]["UP"]["qty"], D("0"))

    def test_one_sided_first_checks(self):
        # Initial book only. Reusing it for the refresh is an optimistic
        # scenario. A real later book could already be outside the cap.
        cases = [
            ("38.02", "38.0", ".73", ".25", False, {"age_s":"0.09","ask":"0.7900","ask_shares":"135.0100","bid":"0.7800","bid_shares":"1243.0100"}),
            ("16.97", "17.0", ".52", ".29", True, {"age_s":"0.004","ask":"0.2900","ask_shares":"70.7400","bid":"0.2800","bid_shares":"377.3700"}),
            ("31.71", "31.7", ".52", ".29", False, {"age_s":"0.041","ask":"0.7200","ask_shares":"437.2300","bid":"0.7100","bid_shares":"255.0000"}),
        ]
        for when, stamp, ref, heavy, reverse, book in cases:
            with self.subTest(when=when):
                args = dict(heavy=heavy, reverse=reverse,
                            recorded=(when, book, book, stamp, ref))
                tr, ex = exercise(**args)
                self.assertEqual(tr["outcome"], "WAITING_MAKER")
                ex._cancel.assert_not_called()
                tr, ex = exercise(pct="50", **args)
                self.assertTrue(tr["eval"].get("by_partial_protection"), tr)
                self.assertEqual(ex._place.call_args.args[1]["qty"], D(".25"))

    def test_1520_rounded_stamp_is_not_a_general_clock_override(self):
        book = {"age_s":"0.004","ask":"0.2900","ask_shares":"70.7400","bid":"0.2800","bid_shares":"377.3700"}
        late = {"age_s":"0.024","ask":"0.2100","ask_shares":"146.9400","bid":"0.2000","bid_shares":"411.0700"}
        for stamp, refreshed in (("17.1", book), ("17.0", late)):
            tr, ex = exercise(pct="50", heavy=".29", reverse=True,
                              recorded=("16.97", book, refreshed, stamp, ".52"))
            ex._place.assert_not_called()
            if stamp == "17.1":
                ex._cancel.assert_not_called()
            else:
                ex._cancel.assert_called_once()
                self.assertEqual(tr["protection_after_withdraw"]["why"],
                                 "LOSS_ABOVE_PER_CONTRACT")
