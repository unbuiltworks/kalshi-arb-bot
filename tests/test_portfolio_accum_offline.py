from unittest import TestCase
from research.portfolio_accum import Bid, D, ZERO, select, ww


def bid(s, p, q='.12', fee='0', value='.50'):
    return Bid(s,D(q),D(p),D(fee),D(value),D('.5'))


class TestPortfolio(TestCase):
    def setUp(self):
        self.qty = dict(UP=D('.50'), DOWN=D('.50'))
        self.cost = dict(UP=D('.12'), DOWN=D('.325'))
        self.peak = D('.055')
        self.limits = ww.bound_limits()
        self.up, self.down = bid('UP','.21'), bid('DOWN','.19')

    def choose(self,*bids,rest=(),ready=True,budget=ZERO):
        return select(self.qty,self.cost,self.peak,rest,bids,self.limits,
                      ready=ready,risk_left=budget)

    def fill(self,b):
        self.qty[b.side] += b.qty
        self.cost[b.side] += b.qty*b.price+b.fee
        self.peak = max(self.peak,ww.floor(self.qty,self.cost))

    def test_reversal(self):
        # Historical 05:50 prices. Values here are synthetic, not fitted.
        for b in [self.up,bid('DOWN','.69',value='.72'),
                  bid('UP','.24'),bid('DOWN','.64',value='.7'),
                  bid('UP','.27'),bid('DOWN','.67',value='.7'),bid('DOWN','.31'),
                  bid('UP','.35')]:
            self.assertEqual(self.choose(b),(b,))
            self.fill(b)
        self.assertEqual(ww.floor(self.qty,self.cost),D('.1294'))

    def test_repeat_and_one_way(self):
        self.fill(self.up)
        self.assertFalse(self.choose(bid('UP','.10')))
        tiny = bid('UP','.10','.01')
        self.assertEqual(self.choose(tiny),(tiny,))
        self.fill(tiny)
        self.assertFalse(self.choose(bid('UP','.05','.04')))

    def test_joint_reserve(self):
        a,b = bid('UP','.45','.05'), bid('DOWN','.43','.05')
        self.assertEqual(self.choose(a,b),(a,b))
        self.assertEqual(self.choose(a,b,rest=[a]),(b,))
        self.assertFalse(self.choose(self.up,rest=[self.up]))

    def test_repair_budget(self):
        self.cost=dict(UP=D('.245'),DOWN=D('.265'))
        self.peak=ZERO
        self.assertFalse(self.choose(self.up))
        self.assertEqual(self.choose(self.up,budget=D('.03')),(self.up,))
        self.fill(self.up)
        leg=bid('DOWN','.60',value='.62')
        self.assertEqual(self.choose(leg),(leg,))
        self.fill(leg)
        self.assertEqual(ww.floor(self.qty,self.cost),D('.0128'))

    def test_no_credit(self):
        self.assertFalse(self.choose(bid('UP','.21',fee='.01')))
        self.assertFalse(self.choose(bid('UP','.21',value='.20')))
        self.assertFalse(self.choose(self.up,ready=False))
        self.assertFalse(self.choose(self.up._replace(price=D('NaN'))))
        self.assertFalse(self.choose(self.up._replace(fill_probability=ZERO)))
        self.limits['exposure_usd']=D('.46')
        self.assertFalse(self.choose(self.up))

    def test_stranded(self):
        self.qty['DOWN']=self.cost['DOWN']=ZERO
        self.assertFalse(self.choose(self.up,self.down))


class TestNegativeFloor(TestCase):
    """Added 2026-12-21 at the owner's direction (#251 7922736995). Protected profit is max(0, peak, floor);
    risk_left stays ZERO. Prices only, no forecast: values are placeholders above the price, not fitted."""
    def setUp(self):
        self.limits = ww.bound_limits()

    def choose(self, qty, cost, *bids, peak=ZERO):
        return select(qty, cost, peak, (), bids, self.limits, ready=True, risk_left=ZERO)

    def test_negative_peak_is_refused_before_any_bid(self):
        qty, cost = dict(UP=D('.61'), DOWN=D('.50')), dict(UP=D('.25'), DOWN=D('.28'))
        gap = bid('DOWN', '.40', '.11', value='.45')
        self.assertFalse(self.choose(qty, cost, gap, peak=ww.floor(qty, cost)))

    def test_uneven_losing_inventory_takes_a_floor_raising_gap_reduction(self):
        qty, cost = dict(UP=D('.61'), DOWN=D('.50')), dict(UP=D('.25'), DOWN=D('.28'))
        self.assertLess(ww.floor(qty, cost), ZERO)
        gap = bid('DOWN', '.40', '.11', value='.45')
        self.assertEqual(self.choose(qty, cost, gap), (gap,))

    def test_balanced_losing_inventory_refuses_any_fresh_buy_that_adds_downside(self):
        qty, cost = dict(UP=D('.50'), DOWN=D('.50')), dict(UP=D('.25'), DOWN=D('.28'))
        self.assertLess(ww.floor(qty, cost), ZERO)
        for b in (bid('UP', '.21'), bid('DOWN', '.19'), bid('UP', '.05', '.01')):
            self.assertFalse(self.choose(qty, cost, b))
