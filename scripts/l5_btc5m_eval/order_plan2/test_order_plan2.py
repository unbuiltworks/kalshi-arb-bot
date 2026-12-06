"""Fixture tests for the order-plan selector layer (op_core). Run: python3 -m pytest -q test_order_plan2.py
OPLAN_ROOT = checkout holding src/l5_order_plan_value.py (default /home/user/wt-oplan2)."""
import os
import sys
from decimal import Decimal as D

import pytest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import op_core as O  # noqa: E402

OPLAN_ROOT = os.environ.get('OPLAN_ROOT', '/home/user/wt-oplan2')
BOOK = {'bid': '0.48', 'ask': '0.50', 'bid_shares': '500', 'ask_shares': '400'}
FLAT = {'UP': {'qty': '0', 'cost': '0'}, 'DOWN': {'qty': '0', 'cost': '0'}}


def toy_model(p1=0.4, a=-0.02, p1_aged=0.05, a_aged=-0.03):
    snaps = []
    for age, pp, aa in (('NEW', p1, a), ('AGED', p1_aged, a_aged)):
        for i in range(1000):
            f = i < int(1000 * pp)
            snaps.append(dict(age=age, role='OPEN', dbk='d0', tbk='t200p', pbk='p45', fill=int(f),
                              y_minus_pi=aa if f else 0.0))
    return O.fit(snaps)


def test_scenarios_exact_and_bayes():
    m = toy_model()
    fu = O.feats(BOOK, 'UP', 0.48, FLAT, 10.0, 0.0)
    fd = O.feats(BOOK, 'DOWN', 0.50, FLAT, 10.0, 0.0)
    rows = O.scenarios(m, [('UP', fu), ('DOWN', fd)], 0.49)
    assert sum(r['weight'] for r in rows) == 1
    p1, a = O.lookup(m, fu)
    pu = sum(float(r['weight']) for r in rows if r['fills'][0] == 1)
    assert abs(pu - p1) < 1e-9                     # marginal fill = P1
    pup_fill = sum(float(r['weight'] * r['p_up']) for r in rows if r['fills'][0] == 1) / pu
    assert abs(pup_fill - (0.49 + a)) < 1e-9        # P(UP | UP buy fills) = pi + a


def test_evaluate_plan_ev_equals_sum_of_order_ev():
    opv = O.load_opv(OPLAN_ROOT)
    m = toy_model()
    fu = O.feats(BOOK, 'UP', 0.48, FLAT, 10.0, 0.0)
    fd = O.feats(BOOK, 'DOWN', 0.50, FLAT, 10.0, 0.0)
    rows = O.scenarios(m, [('UP', fu), ('DOWN', fd)], 0.49)
    inv = {'UP': (D(0), D(0)), 'DOWN': (D(0), D(0))}
    r = opv.evaluate_plan(inventory=inv, pending=[], additions=[('UP', D('0.48'), D('0.1')), ('DOWN', D('0.50'), D('0.1'))],
                          scenarios=rows, limits=dict(side_cap='1', total_cap='1', unmatched_cap='1', loss_cap='1'))
    ev = O.order_ev(m, fu, 0.1)[0] + O.order_ev(m, fd, 0.1)[0]
    assert abs(float(r['incremental_ev']) - ev) < 1e-9
    assert 0 < float(r['winwin_probability']) < 1


class FakeC:
    def __init__(self, orders):
        self.orders = orders

    def decide(self, **kw):
        return {'orders': [dict(o) for o in self.orders], 'evaluation': {}}


def kw(resting=()):
    return dict(book=BOOK, t_in_window_s=10.0, inventory=FLAT, resting=list(resting), params=None)


def test_selector_never_adds_risk_and_passes_through():
    opv = O.load_opv(OPLAN_ROOT)
    orders = [{'op': 'PLACE', 'side': 'UP', 'price': D('0.48'), 'qty': D('0.08'), 'post_only': True, 'intent': 'BUY'},
              {'op': 'PLACE', 'side': 'DOWN', 'price': D('0.50'), 'qty': D('0.08'), 'post_only': True, 'intent': 'BUY'},
              {'op': 'PLACE', 'side': 'UP', 'price': D('0.51'), 'qty': D('0.05'), 'post_only': False, 'intent': 'BUY'},
              {'op': 'CANCEL', 'id': 7}]
    for a in (-0.05, 0.0, 0.03):
        s = O.Selector(FakeC(orders), toy_model(a=a), opv, dict(side_cap='1', total_cap='1', unmatched_cap='1',
                                                                 loss_cap='1'))
        s.reset('w')
        out = s.decide(**kw([{'id': 9, 'side': 'UP', 'price': D('0.47'), 'qty': D('0.08'), 'age_s': 5.5}]))
        places = [o for o in out['orders'] if o.get('op', 'PLACE') == 'PLACE' and o.get('post_only', True)]
        for o in places:
            src = [x for x in orders[:2] if x['side'] == o['side']][0]
            assert o['price'] <= src['price'] and o['qty'] == src['qty']
        assert any(o.get('op') == 'CANCEL' and o.get('id') == 7 for o in out['orders'])
        assert any(o.get('post_only') is False for o in out['orders'])
        if a < 0:
            assert not places                       # every buy has negative EV -> dropped
            assert any(o.get('op') == 'CANCEL' and o.get('id') == 9 for o in out['orders'])
        if a > 0:
            assert len(places) == 2


def test_reject_layer_common_random_numbers():
    orders = [{'op': 'PLACE', 'side': 'UP', 'price': D('0.48'), 'qty': D('0.08'), 'post_only': True, 'intent': 'BUY'}]
    res = []
    for _ in range(2):
        o = O.Outer(FakeC(orders), reject_p=0.5)
        o.reset('slug-x')
        res.append([len(o.decide(**dict(kw(), t_in_window_s=t))['orders']) for t in (3.5, 9.0, 14.5, 20.0, 25.5)])
    assert res[0] == res[1]
    o = O.Outer(FakeC(orders), reject_p=0.0)
    o.reset('k')
    assert len(o.decide(**kw())['orders']) == 1


def test_rand_rates_and_off_identity():
    st = {'w': {'places': 10, 'choice_DROP': 4, 'choice_KEEP': 3, 'choice_DEEPER_2': 3, 'resting': 20,
                'cancel_neg_ev': 5}}
    r = O.rand_rates(st)['w']
    assert r['drop'] == 0.4 and r['cancel'] == 0.25 and r['shift'] == [0.5, 0, 0.5, 0]
    orders = [{'op': 'PLACE', 'side': 'UP', 'price': D('0.48'), 'qty': D('0.08'), 'post_only': True, 'intent': 'BUY'}]
    rr = O.Rand(FakeC(orders), {}, 0)
    rr.reset('w')
    assert rr.decide(**kw())['orders'] == orders     # no rates -> identity


def test_lock_floor():
    fl = [dict(side='UP', q=0.1, p=0.45, t_fill=1, fee=0), dict(side='DOWN', q=0.1, p=0.45, t_fill=2, fee=0)]
    assert O.lock_floor(fl) == (True, True)
    fl.append(dict(side='UP', q=0.1, p=0.45, t_fill=3, fee=0))
    assert O.lock_floor(fl) == (True, False)
