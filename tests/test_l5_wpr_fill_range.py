import unittest
from decimal import Decimal as D
from src import l5_btc5m_winwin_seed as W

def case(total='1.35', fee='0', pending=(), reverse=False):
    a,b=('DOWN','UP') if reverse else ('UP','DOWN')
    return dict(qty={a:D('1.30'),b:D('2.20')},cost={a:D('.60'),b:D(total)-D('.60')},
                pending=pending,side=a,px=D('.90'),fee=D(fee),min_qty=D('.01'))

class FillRange(unittest.TestCase):
    def test_strict_profit_boundaries(self):
        for kw in [case(),case(reverse=True),case('1.39'),case('1.486'),case(fee='.01'),
                   case(pending=[('DOWN',D('.10'),D('.30'),D('0'))])]:
            tr=W.wpr_fill_range(**kw,amount=D('.90'))
            possible=[]
            for i in range(1,91):
                q=D(i)/100
                side=kw['side']
                qty=kw['qty'].copy()
                cost=kw['cost'].copy()
                qty[side]+=q
                cost[side]+=q*(kw['px']+kw['fee'])
                if W.wpr_worst(qty,cost,kw['pending'])>0:
                    possible.append(q)
            assert tr['first_positive_qty']==(str(min(possible).quantize(D('.01'))) if possible else None)
            assert tr['win_win_if_filled']==(D('.90') in possible)

    def test_real_risk_resize(self):
        kw=case()
        for k in ('side','px','min_qty'):
            kw.pop(k)
        for cap, floor in [('.40','-.01'),('.50','0'),('.51','.001'),('.90','.04')]:
            orders, tr=W._wpr_lot_complement(**kw,want=[],book=dict(bid='.90',ask='.91'),
                cfg=dict(W.DEFAULTS,add_qty=D('.5'),min_qty=D('.01')),
                open_lots={'DOWN':[(D('.9'),D('.15'))]},fits=lambda orders: orders[0]['qty']<=D(cap),
                ceiling=D('.98'),slots_free=1)
            t=tr['whole_position_rebalance']
            assert orders[0]['qty']==D(t['qty'])==D(cap)
            assert D(t['worst_after'])==D(floor)
            assert t['win_win_if_filled']==(D(floor)>0)
