"""Decision boundary at the executor's ladder stage, before placement."""
import os
import unittest
from decimal import Decimal as D
from unittest.mock import Mock, patch
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as W


class GapDifferential(unittest.TestCase):
    @patch.dict(os.environ, {W.WHOLEPOS_SIZING_ENV:'ON', W.WHOLEPOS_SURPLUS_ENV:'ON',
                            W.LOSS_OPEN_RETAIN_ENV:'.05', W.LOT_COMPLEMENT_ENV:'0.98'}, clear=True)
    @patch.dict(W.SURPLUS_STATE, dict(anchor=None, inflight=[], reversals=0, limits={}))
    def test_mixed_rung_after_partial(self):
        ex = Mock()
        ex.params.stale_book_s = 3
        ex.max_live_orders = 1
        ex.live_orders.return_value = []
        ex._step_book = dict(bid='.79', ask='.80', age_s='.1', bid_shares='10', ask_shares='10')
        W.SURPLUS_STATE['book'] = ex._step_book
        fills = [('UP', D('.5'), D('.30')), ('DOWN', D('.5'), D('.21')),
                 ('UP', D('.02'), D('.008'))]
        ex._mh_lots.return_value = [dict(id=str(i), t=str(i), side=s, qty=q, cost=c)
                                    for i,(s,q,c) in enumerate(fills)]
        qty = dict(UP=D('.52'), DOWN=D('.50'))
        cost = dict(UP=D('.308'), DOWN=D('.21'))
        st = dict(qty=qty, cost=cost, fills=fills, pending=[])
        cfg = dict(W.DEFAULTS, add_qty=D('.5'), min_qty=D('.01'), last_add_s=D(210),
                   early_until_s=D(100), late_from_s=D(210), complete_until_s=D(270))
        cl = dict(margins=[D('.17')], rung_qty=D('.12'), min_rung_qty=D('.01'))
        def quote(flag):
            os.environ[W.CAUSAL_LADDER_ENV] = flag
            out, trace = X.Btc5mExecutor._winwin_cheap_ladder(
                ex, 'fixture', [], st, [], [], [], 90, cfg, None, {}, D(0), D(2), cl)
            self.assertEqual(len(out), 1, trace)
            w = out[0]
            self.assertEqual((w['side'],w['price'],w['post_only']), ('DOWN',D('.20'),True))
            return w['qty']
        self.assertEqual(quote('OFF'), D('.12'))
        self.assertEqual(quote('ON'), D('.02'))
