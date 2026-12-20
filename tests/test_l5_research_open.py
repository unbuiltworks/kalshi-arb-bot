"""Offline only. No transport. Amounts are Decimal USD. Pending fees are totals."""
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import patch
import os
from src import l5_btc5m_winwin_seed as W
from tests.test_l5_btc5m_campaign_f_1500 import STEPS

def opening(offset,ask='.44',bid='.40',fee='0',held='0',limits=None):
    return W.propose_set(qty=dict(UP=D(held),DOWN=D(0)),cost=dict(UP=D(held)*D(bid),DOWN=D(0)),
        pending=[],fills=[],book=dict(bid=bid,ask=ask),t_in_window_s=5,
        cfg=dict(W.DEFAULTS,phased=W.PAIR_MODE,two_sided_open=D(1),maker_fee_per_share=D(fee)),
        limits=limits,research_offset=offset)

def assess(qty,cost,pending,side,price,maximum,fee_total,allowed,anchor,minimum=D('.01')):
    """Evaluate a single proposed buy with an externally maintained high-water mark.
    Re-run on every event. Never submit. Fee callback must cover fragmented fills.
    No credit for speculative completion. Preserve half a positive high-water mark.
    """
    before=W.reserved(qty,cost,pending)
    floor=min(before.values())
    budget=max(anchor,floor)/2 if max(anchor,floor)>0 else floor
    results=[]
    for i in range(1,int(maximum/W.TICK)+1):
        q=i*W.TICK
        fee=fee_total(q,price)
        leg=(side,q,price,fee)
        if q<minimum or not allowed(pending+[leg]):
            continue
        after=W.reserved(qty,cost,pending)
        delta=W.contrib(*leg)
        low=min(after[s]+delta[s] for s in W.SIDES)
        if low>=budget and (floor>0 or low>floor):
            results.append((low,q))
    return dict(best=max(results,default=None),first_positive=next((q for low,q in results if low>0),None),
                max_surplus_qty=max((q for _,q in results),default=None))

@patch.dict(os.environ,{W.OPEN_TOUCH_TICKS_ENV:'2'},clear=True)
class Research(TestCase):
    def test_exact(self):
        for off,prices in [(0,['.40','.56']),(1,['.39','.55']),(None,['.38','.54'])]:
            orders,_=opening(off)
            self.assertEqual([o['price'] for o in orders],list(map(D,prices)))
            self.assertTrue(all(o['post_only'] for o in orders))
    def test_skips(self):
        for off in [0,1]:
            self.assertEqual(opening(off,'.41')[1]['why'],'OPEN_TOUCH_PAIR_ABOVE_MAX')
        self.assertFalse(opening(0,fee='.01')[0])
        self.assertFalse(opening(0,limits={'window_loss_usd':D('.01')})[0])
    def test_partial_preserves_original(self):
        for off in [0,1]:
            self.assertEqual(opening(off,held='.25'),opening(None,held='.25'))
    def test_no_touch_cap_does_not_raise_target(self):
        del os.environ[W.OPEN_TOUCH_TICKS_ENV]
        self.assertFalse(opening(1)[0])
    def test_90_cent_and_fee(self):
        args=[dict(UP=D('1.30'),DOWN=D('2.20')),dict(UP=D('.6'),DOWN=D('.75')),[],
            'UP',D('.90'),D('.90'),lambda q,p:D('0'),lambda legs:True,D('0')]
        self.assertEqual(assess(*args)['first_positive'],D('.51'))
        args[6]=lambda q,p:D('.01')
        self.assertEqual(assess(*args)['first_positive'],D('.61'))
        args[2]=[('DOWN',D('.10'),D('.50'),D('0'))]
        self.assertIsNone(assess(*args)['first_positive'])
    def test_surplus_and_refusal(self):
        a=[dict(UP=D(1),DOWN=D(1)),dict(UP=D('.45'),DOWN=D('.45')),[],
            'UP',D('.25'),D('.5'),lambda q,p:D(0),lambda legs:True,D('.10')]
        self.assertEqual(assess(*a)['max_surplus_qty'],D('.20'))
        a[7]=lambda legs:False
        self.assertIsNone(assess(*a)['best'])
    def test_independent_flat_snapshots(self):
        rows=[(a,b) for t,b,a,*_ in STEPS if t<90]
        self.assertEqual(len(rows),14)
        self.assertEqual([sum(bool(opening(n,a,b)[0]) for a,b in rows) for n in (0,1,None)],[0,1,14])
