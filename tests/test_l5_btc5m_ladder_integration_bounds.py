"""Integration boundaries on the confirmed-inventory ladder."""
import os
import unittest
from decimal import Decimal as D
from unittest.mock import patch
from src import l5_btc5m_winwin_seed as W
from src import l5_btc5m_asym_accum as AA
from tests.test_l5_btc5m_causal_ladder import ENV, decide, rung


@patch.dict(os.environ, ENV, clear=True)
class TestIntegrationBounds(unittest.TestCase):
    def test_venue_min_rounded_up_after_partial_and_reversals(self):
        for side in ("UP", "DOWN", "UP", "DOWN"):
            other = "UP" if side == "DOWN" else "DOWN"
            for gap, expected in ((".05", []), (".06", [D(".06")])):
                qty = {side: D(".5"), other: D(".5") + D(gap)}
                out, _ = decide(qty, {side: D(".31"), other: D(".31")},
                                [rung(side, ".25", ".90")],
                                book={"min_trade_qty": ".051"})
                self.assertEqual([x["qty"] for x in out], expected)

    def test_later_growth_cannot_override_admission(self):
        legs = [rung("UP", ".05", ".30")]
        args = dict(want=[], qty={}, cost={}, own=[], book={}, t_in_window_s=80,
                    cfg={}, fee=D(0), slots=2, open_lots={}, fits=lambda _: True,
                    cl={}, asym_ctx={})
        with patch.object(W, "_cheap_ladder_base", return_value=(legs, {"why":"OK"})), \
             patch.object(AA, "mode", return_value="ON"), \
             patch.object(AA, "extend", return_value=(legs, {})) as grow:
            out, tr = W.cheap_ladder(**args)
            grow.assert_not_called()
            self.assertEqual(out, legs)
            self.assertEqual(tr["asym"]["why"], "CAUSAL_LADDER_NO_GROWTH")
            os.environ.pop(W.CAUSAL_LADDER_ENV)
            W.cheap_ladder(**args)
            grow.assert_called_once()
