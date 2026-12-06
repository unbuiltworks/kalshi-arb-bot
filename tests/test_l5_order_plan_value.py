from decimal import Decimal as D
from itertools import product
import random
import pytest
from src.l5_order_plan_value import evaluate_plan

FLAT={'UP':('0','0'),'DOWN':('0','0')}
LIMITS=dict(side_cap='1',total_cap='2',unmatched_cap='1',loss_cap='1')

def run(additions, scenarios, pending=(), inventory=FLAT, **caps):
    return evaluate_plan(inventory=inventory,pending=pending,additions=additions,
                         scenarios=scenarios,limits=dict(LIMITS,**caps))

def row(w,p,*fills): return dict(weight=w,p_up=p,fills=fills)

def test_joint_fill_and_conditional_adverse_selection():
    orders=[('UP','.45','1'),('DOWN','.45','1')]
    r=run(orders,[row('.4','.5',1,1),row('.3','.1',1,0),row('.3','.9',0,1)])
    assert r['incremental_ev']==D('-.17')
    assert r['winwin_probability']==D('.4')
    assert r['worst_after']==D('-.45')
    assert not r['eligible_positive']

def test_both_filled_positive_not_guaranteed():
    r=run([('UP','.45','1'),('DOWN','.45','1')],[row(1,'.5',1,1)])
    assert r['incremental_ev']==D('.10') and r['eligible_positive']
    assert r['worst_after']==D('-.45')

def test_pending_completions_overlap():
    r=run([('DOWN','.5','.1')],[row(1,'.5',1,1)],pending=[('DOWN','.4','.1')],
          inventory={'UP':('.1','.045'),'DOWN':('0','0')},unmatched_cap='.03')
    assert r['worst_unmatched']['DOWN']==D('.045')
    assert 'UNMATCHED_CAP' in r['blocks']

def test_hold_no_incremental_ev():
    r=run([], [row('.5','.8',1),row('.5','.2',0)],pending=[('UP','.4','1')])
    assert r['incremental_ev']==0 and r['worst_before']==r['worst_after']

def test_missing_or_invalid_scenarios():
    with pytest.raises(ValueError): run([],[])
    with pytest.raises(ValueError): run([], [row(1,'1.1')])
    with pytest.raises(ValueError): run([('UP','.4','1')],[row(1,'.5',2)])

def test_floor_blocks_even_positive_ev():
    r=run([('UP','.4','1')],[row(1,'.8',1)],floor='0')
    assert r['incremental_ev']>0 and not r['eligible_positive']
    assert 'LOCK_FLOOR' in r['blocks']

def test_partial_fill_stress_matches_brute_force():
    rng=random.Random(71)
    for _ in range(100):
        os=[(rng.choice(('UP','DOWN')),D(rng.randrange(1,100))/100,D(rng.randrange(1,11))/100) for _ in range(4)]
        r=run(os,[row(1,'.5',0,0,0,0)])
        expected=min(sum(((D(1) if s==win else D(0))-p)*q*f for (s,p,q),f in zip(os,fs))
                     for win in ('UP','DOWN') for fs in product((D(0),D('.5'),D(1)),repeat=4))
        assert r['worst_after']==expected
