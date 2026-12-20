"""Confirmed-inventory ladder experiment. Only new-seed ladder admission changes."""
import os
import unittest
from decimal import Decimal as D
from unittest.mock import patch
from src import l5_btc5m_winwin_seed as W
from tests.test_l5_btc5m_campaign_f_1500 import STEPS

ENV = {W.WHOLEPOS_SIZING_ENV: "ON", W.CAUSAL_LADDER_ENV: "ON"}
MIN = {"min_qty": D(".01")}


def rung(s, q, px):
    return {"side": s, "price": D(px), "qty": D(q), "post_only": True,
            "kind": "LADDER_RUNG", "class": "NEW_EXPOSURE"}


def tuple_(w, fee=D(0)):
    return w["side"], w["qty"], w["price"], w["qty"] * fee


def decide(qty, cost, rungs, *, pending=(), keep=(), fee=D(0), book=None, fits=None):
    return W.causal_ladder(rungs=rungs, keep=list(keep), qty=qty, cost=cost,
                           pending=pending, book=book, cfg=MIN, fee=fee,
                           ceiling=D(".98"), stale_s=D("3"),
                           fits=fits or (lambda legs: W.subset_risk(qty, cost,
                               list(pending) + [tuple_(w, fee) for w in legs], {})["ok"]))


class TestCausalLadder(unittest.TestCase):
    def setUp(self):
        self.saved = dict(W.SURPLUS_STATE)
        W.SURPLUS_STATE.update(anchor=None, heavy=None, reversals=0,
                               p=(None, None), limits={}, book=None, inflight=[])

    def tearDown(self):
        W.SURPLUS_STATE.clear()
        W.SURPLUS_STATE.update(self.saved)

    @patch.dict(os.environ, ENV, clear=True)
    def test_gap_only_when_mixed_rung_not_justified(self):
        q = {"UP": D(".55"), "DOWN": D(".50")}
        c = {"UP": D(".32"), "DOWN": D(".26")}
        # The full .50 at .90 would erase substantially more than the gap;
        # no affordable complement and no surplus. The .05 covered by held
        # inventory is a risk-reducing maker buy.
        out, doc = decide(q, c, [rung("DOWN", ".50", ".90")])
        self.assertEqual(out[0]["qty"], D(".05"))
        self.assertEqual(out[0]["class"], "COMPLEMENT")
        self.assertTrue(doc[0]["why"].startswith("GAP_ONLY:"))

    @patch.dict(os.environ, ENV, clear=True)
    def test_no_credited_higher_rung_fill(self):
        q = {"UP": D(".60"), "DOWN": D(".50")}
        c = {"UP": D(".30"), "DOWN": D(".23")}
        # The full gap may already fill via the higher resting bid; do not
        # grant a second .10 of confirmed coverage to the deeper bid.
        out, doc = decide(q, c, [rung("DOWN", ".10", ".80"),
                                 rung("DOWN", ".10", ".70")])
        self.assertEqual([x["qty"] for x in out], [D(".10")])
        self.assertEqual(doc[1]["confirmed_gap_free"], "0.00")

    @patch.dict(os.environ, {**ENV, W.WHOLEPOS_SURPLUS_ENV: "ON"}, clear=True)
    def test_funded_qty_uses_anchor_and_actual_pending(self):
        q = {"UP": D(".50"), "DOWN": D(".50")}
        c = {"UP": D(".175"), "DOWN": D(".270")}
        book = {"bid": D(".77"), "ask": D(".78"), "age_s": D(".1")}
        W.SURPLUS_STATE.update(anchor=D(".055"), book=book)
        out, doc = decide(q, c, [rung("DOWN", ".12", ".22"),
                                 rung("DOWN", ".12", ".17")], book=book)
        self.assertEqual([w["qty"] for w in out], [D(".12")])
        # .0264 spend leaves .0011 before crossing the .0275 retained floor.
        self.assertEqual(min(W.reserved(q, c, [tuple_(w) for w in out]).values()),
                         D(".0286"))
        # A new clip .10 costs .022, leaving .0055 available. At .17, .03
        # remains affordable; no assumed completed maker pair replenishes it.
        out, doc = decide(q, c, [rung("DOWN", ".10", ".22"),
                                 rung("DOWN", ".12", ".17")], book=book)
        self.assertEqual([w["qty"] for w in out], [D(".10"), D(".03")])
        self.assertIn("RESIZED", doc[1]["why"])

    @patch.dict(os.environ, {**ENV, W.WHOLEPOS_SURPLUS_ENV: "ON"}, clear=True)
    def test_inflight_partial_and_reversal(self):
        book = {"bid": D(".77"), "ask": D(".78"), "age_s": D(".1")}
        q = {"UP": D(".60"), "DOWN": D(".50")}
        c = {"UP": D(".32"), "DOWN": D(".24")}
        W.SURPLUS_STATE.update(inflight=[("DOWN", D(".08"), D(".90"), D(0))], book=book)
        out, doc = decide(q, c, [rung("DOWN", ".50", ".90")])
        self.assertEqual(out[0]["qty"], D(".02"))
        self.assertEqual(doc[0]["confirmed_gap_free"], "0.02")
        # Reconcile the prior .08 and then a further .12 DOWN fill.
        q["DOWN"] += D(".20")
        c["DOWN"] += D(".18")
        W.SURPLUS_STATE.update(inflight=[])
        out, doc = decide(q, c, [rung("UP", ".50", ".90")])
        self.assertEqual(out[0]["qty"], D(".10"))
        self.assertEqual(doc[0]["confirmed_gap_free"], "0.10")

    @patch.dict(os.environ, ENV, clear=True)
    def test_pending_fees_and_existing_risk_still_bind(self):
        q = {"UP": D(".55"), "DOWN": D(".5")}
        c = {"UP": D(".25"), "DOWN": D(".25")}
        out, doc = decide(q, c, [rung("DOWN", ".20", ".90")],
                          fee=D(".01"), fits=lambda ls: not ls)
        self.assertFalse(out)
        self.assertEqual(doc[0]["why"], "SET_DOES_NOT_FIT")
        self.assertFalse(W.causal_ladder_on({W.CAUSAL_LADDER_ENV: "ON"}))
        self.assertFalse(W.causal_ladder_on({W.WHOLEPOS_SIZING_ENV: "ON"}))

    @patch.dict(os.environ, {**ENV, W.WHOLEPOS_SURPLUS_ENV: "ON"}, clear=True)
    def test_1500_historical_rungs_still_admissible(self):
        # Historical holdings and still-working orders, from accepted orders
        # and actual fills. This checks admission of the observed quotes
        # with default surplus fraction .5, not whether they would refill
        # under a changed trajectory or the exact service environment.
        qty = {"UP": D(0), "DOWN": D(0)}
        cost = qty.copy()
        working = {}
        anchor = D(0)
        tested = 0
        for when, bid, ask, orders, fills, cancels in STEPS:
            for key, size, px in fills:
                w = working.pop(key)
                qty[w["side"]] += D(size)
                cost[w["side"]] += D(size) * D(px)
                anchor = max(anchor, W.floor(qty, cost))
            for key in cancels:
                working.pop(key, None)
            legs = [rung(s, q, px) for _, s, px, q, k in orders if k == "LADDER_RUNG"]
            other = [dict(rung(s, q, px), kind=k) for _, s, px, q, k in orders
                     if k != "LADDER_RUNG"]
            if legs:
                pend = [tuple_(w) for w in working.values()]
                bk = {"bid": D(bid), "ask": D(ask), "age_s": D(".1")}
                W.SURPLUS_STATE.update(anchor=anchor, book=bk)
                out, doc = decide(qty, cost, legs, pending=pend, keep=other, book=bk)
                self.assertEqual([tuple_(w) for w in out],
                                 [tuple_(w) for w in legs], (when, doc))
                tested += len(legs)
            for key, s, px, q, k in orders:
                working[key] = dict(rung(s, q, px), kind=k)
        self.assertGreater(tested, 5)

    @patch.dict(os.environ, ENV, clear=True)
    def test_route_calls_guard_after_top_rung_size(self):
        q = {"UP": D(".50"), "DOWN": D(".55")}
        c = {"UP": D(".26"), "DOWN": D(".30")}
        cfg = dict(W.DEFAULTS, seed_qty=D(".50"), min_qty=D(".01"))
        # Directly exercise the real ladder sizing branch to prove it sizes
        # and passes the final set through the new guard (not an orphan helper).
        def build(rs, size):
            return [rung("UP", str(size), str(px)) for px, _ in rs]
        out, tr = W._wholepos_ladder(rungs=[(D(".90"), D(".02"))], build=build,
            keep=[], base=[], fits=lambda _: True, qty=q, cost=c,
            pending=[], book=None, cfg=cfg, fee=D(0), c="UP", unmatched=D(".05"),
            lo_n=1, hi_n=20, tr={}, stale_s=D(3))
        self.assertEqual([x["qty"] for x in out], [D(".05")])
        self.assertIn("causal_ladder", tr["wholepos_sizing"])


if __name__ == "__main__":
    unittest.main()
