"""Pin the observed opening restriction. No transport or live configuration."""
from decimal import Decimal as D
import os
from unittest import TestCase
from unittest.mock import patch
from src import l5_btc5m_winwin_seed as W

class OpeningGate(TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_heavy_side_blocked_before_pair(self):
        for side, opposite in [('UP','DOWN'),('DOWN','UP')]:
            for amount in (D('.25'), D('.50')):
                with self.subTest(side=side, amount=amount):
                    orders, trace = W.propose_set(
                        qty={side:amount, opposite:D(0)},
                        cost={side:amount*D('.55'), opposite:D(0)},
                        fills=[(side,amount,amount*D('.55'))], pending=[],
                        book=dict(bid='.49', ask='.51'), t_in_window_s=15,
                        cfg=dict(W.DEFAULTS,phased=W.PAIR_MODE,two_sided_open=D(1)))
                    self.assertEqual(trace['initial_pair'], 'PENDING')
                    self.assertEqual(trace['refused'][side], 'INITIAL_PAIR_FIRST')
                    self.assertEqual([o['side'] for o in orders], [opposite])
