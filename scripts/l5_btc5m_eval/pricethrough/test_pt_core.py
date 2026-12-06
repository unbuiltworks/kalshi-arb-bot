"""Unit tests for the price-through gate (research code). python3 -I -m pytest -q test_pt_core.py"""
import os
import sys
from decimal import Decimal as D

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pt_core as P  # noqa: E402
import rules as RL  # noqa: E402


class FakeC:
    def __init__(self, orders):
        self.orders = orders

    def decide(self, **kw):
        return {'orders': [dict(o) for o in self.orders], 'action': 'X', 'why': 'Y', 'evaluation': {'k': 1}}


BOOK = {'bid': '0.4500', 'ask': '0.4600', 'bid_shares': '1500.0', 'ask_shares': '20.0', 'age_s': 0.05}


def inv(u, d):
    return {'UP': {'qty': '%.6f' % u, 'cost': '%.8f' % (u * 0.45)}, 'DOWN': {'qty': '%.6f' % d, 'cost': '%.8f' % (d * 0.5)}}


def place(side, px, post_only=True):
    return {'op': 'PLACE', 'side': side, 'price': D(px), 'qty': D('0.10'), 'reason': 'STRADDLE_LEG',
            'post_only': post_only, 'intent': 'BUY'}


def call(g, inventory, t=10.0, resting=()):
    return g.decide(book=dict(BOOK), t_in_window_s=t, inventory=inventory, resting=list(resting), params=None)


def test_off_is_identity():
    os_ = [place('UP', '0.45'), place('DOWN', '0.54'), {'op': 'CANCEL', 'id': 3}]
    C = FakeC(os_)
    g = P.Gate(C, rule=None)
    assert call(g, inv(0, 0)) == C.decide()


def test_roles():
    assert P.role_of('UP', inv(0, 0)) == 'OPEN'
    assert P.role_of('UP', inv(0.1, 0)) == 'EXTEND'
    assert P.role_of('UP', inv(0.1, 0.1)) == 'EXTEND'
    assert P.role_of('DOWN', inv(0.1, 0)) == 'COMPLETE'


def test_features_own_view():
    f = P.features(BOOK, None, 'UP', 0.45)
    assert f['qb'] == 1500.0 and f['qa'] == 20.0 and f['gap'] == 0 and f['spread'] == 1
    f = P.features(BOOK, None, 'DOWN', 0.54)
    assert abs(f['ob'] - 0.54) < 1e-9 and f['qb'] == 20.0 and f['qa'] == 1500.0


def test_r1_skips_open_extend_never_complete_or_taker():
    g = P.Gate(FakeC([place('UP', '0.45'), place('DOWN', '0.54')]), rule=RL.RULES['R1'])
    out = call(g, inv(0, 0))                 # flat: both OPEN; UP touch 1500 >= 1000 fires, DOWN touch 20 does not
    assert [o['side'] for o in out['orders']] == ['DOWN']
    g = P.Gate(FakeC([place('UP', '0.45')]), rule=RL.RULES['R1'])
    out = call(g, inv(0, 0.2))               # UP is the deficit side: COMPLETE, never touched
    assert len(out['orders']) == 1
    g = P.Gate(FakeC([place('UP', '0.47', post_only=False)]), rule=RL.RULES['R1'])
    out = call(g, inv(0.1, 0))               # a taker order is never touched
    assert len(out['orders']) == 1
    assert out['evaluation'] == {'k': 1}


def test_skip_only_never_cancels_resting():
    g = P.Gate(FakeC([]), rule=RL.RULES['R3'])
    rest = [{'id': 9, 'side': 'UP', 'price': D('0.45'), 'qty': D('0.1'), 'age_s': 5.5, 'reason': 'STRADDLE_LEG'}]
    out = call(g, inv(0.1, 0), resting=rest)
    assert out['orders'] == [] and g.n_elig == 0


def test_random_removal_rate():
    g = P.Gate(FakeC([place('UP', '0.45')]), rr_p={'w1': 0.5}, seed=3, name='RRx')
    g.reset('w1')
    for k in range(400):
        call(g, inv(0.1, 0), t=float(k))
    assert g.n_elig == 400 and 150 < g.n_fire < 250


def test_rules_frozen_thresholds():
    assert RL.RULE_Q == {'R1': 1000, 'R2': 500, 'R3': 300}
    assert abs(RL.ALPHA - 0.05 / 3) < 1e-12


def test_decompose():
    d = P.decompose({'UP': 2.0, 'DOWN': 1.0}, {'UP': 0.8, 'DOWN': 0.5}, 0.01, True)
    assert abs(d['net'] - (2.0 - 1.3 - 0.01)) < 1e-12
    assert abs(d['matched_pnl'] - 1.0 * (1 - 0.4 - 0.5)) < 1e-12
    assert abs(d['matched_pnl'] + d['residual_pnl'] - d['fees'] - d['net']) < 1e-12
