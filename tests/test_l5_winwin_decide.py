"""Shared Win-Win decision step (src/l5_winwin_decide.py): flag-on behaviour on pure inputs."""
from decimal import Decimal as D

from src import l5_winwin_decide as W


def dec(cands, inv=None, outstanding=(), lo='0.50', hi='0.52', **kw):
    return W.decide(semantics=kw.pop('semantics', 'binary'), inventory=inv or {},
                    outstanding=list(outstanding), candidates=list(cands), fair_yes_lo=lo, fair_yes_hi=hi,
                    tick='0.01', min_qty='1', **kw)


def c(side, px, qty, role='open'):
    return {'side': side, 'px': D(px), 'qty': D(qty), 'role': role}


def test_asymmetric_extend_kept_when_conservative_ev_positive_no_pairing_required():
    # heavy YES, extend YES again: allowed (no forced pairing), payoff in the YES state improves
    r = dec([c('YES', '0.45', '2', 'extend')], inv={'YES': (D(6), D('2.70'))})
    assert [d['action'] for d in r['decisions']] == ['keep']
    d = r['decisions'][0]
    assert D(d['ev_trading_usd']) == D('0.10')        # 2 x (0.50 - 0.45)
    assert D(d['vector_after_full'][0]) > D(r['vector_now'][0])


def test_no_freeze_at_first_positive_floor():
    # positive secured floor (6 pairs at 0.90): a positive-EV same-side add is still allowed by default
    r = dec([c('YES', '0.45', '1', 'extend')], inv={'YES': (D(6), D('2.70')), 'NO': (D(6), D('2.70'))})
    assert D(r['secured_floor']) > 0
    assert r['decisions'][0]['action'] == 'keep'
    # only the optional (rejected-as-profit-rule) policy would refuse it
    r2 = dec([c('YES', '0.45', '1', 'extend')], inv={'YES': (D(6), D('2.70')), 'NO': (D(6), D('2.70'))},
             cfg={'keep_secured_floor': True})
    assert r2['decisions'][0]['why'] == 'floor_policy'


def test_reward_alone_never_justifies_an_add():
    # bid above the conservative fair: negative trading EV; a large credited reward changes nothing
    r = dec([c('YES', '0.55', '2')], credited_reward_usd='100', cfg={'reward_weight': '1', 'max_reprice_ticks': 0})
    d = r['decisions'][0]
    assert d['action'] == 'drop' and d['why'] == 'no_positive_conservative_ev'
    assert d['reward_term_usd'] == '100'
    # default weight is 0
    r = dec([c('YES', '0.45', '2')], credited_reward_usd='100')
    assert r['decisions'][0]['reward_term_usd'] == '0'


def test_conservative_side_of_band_is_used():
    # NO judged against fair_yes_hi: NO fair = 0.48; NO at 0.48 is not positive
    r = dec([c('NO', '0.48', '1')], cfg={'max_reprice_ticks': 0})
    assert r['decisions'][0]['action'] == 'drop'
    r = dec([c('NO', '0.47', '1')], cfg={'max_reprice_ticks': 0})
    assert r['decisions'][0]['action'] == 'keep'


def test_dynamic_price_only_lowers_onto_the_tick_grid():
    r = dec([c('YES', '0.505', '1')])                   # off-grid -> floored to 0.50 -> EV 0 -> 0.49
    d = r['decisions'][0]
    assert d['action'] == 'reprice' and d['px'] == '0.49'
    assert r['kept'][0]['px'] == D('0.49')


def test_quantity_only_shrinks_onto_the_venue_grid():
    r = dec([c('YES', '0.45', '2.7')])
    assert r['kept'][0]['qty'] == D('2')
    r = dec([c('YES', '0.45', '0.5')])
    assert r['decisions'][0]['why'] == 'venue_invalid' and not r['kept']


def test_outstanding_and_uncertain_orders_count_in_worst_case():
    inv = {'YES': (D(2), D('0.90'))}
    out = [{'side': 'YES', 'px': '0.45', 'qty': '4'},                       # resting
           {'side': 'YES', 'px': '0.45', 'qty': '4', 'uncertain': True}]    # uncertain submission
    r = dec([c('YES', '0.45', '2', 'extend')], inv=inv, outstanding=out, cfg={'floor_min_usd': '-4'})
    # worst case: every YES order fills and NO wins -> -(0.90 + 3.60 + 0.90) = -5.40 < -4
    assert r['decisions'][0]['why'] == 'floor_policy'
    r = dec([c('YES', '0.45', '2', 'extend')], inv=inv, outstanding=out[:1], cfg={'floor_min_usd': '-4'})
    assert r['decisions'][0]['action'] == 'keep'
    assert D(r['decisions'][0]['worst_floor_modeled']) == D('-3.60')


def test_partial_fill_inventory_and_remaining_quantity():
    # a 5-lot that filled 2: inventory 2, remaining 3 outstanding
    r = dec([c('NO', '0.40', '1', 'complete')], inv={'YES': (D(2), D('0.90'))},
            outstanding=[{'side': 'YES', 'px': '0.45', 'qty': '3'}])
    assert r['decisions'][0]['why'] == 'completion_passthrough'


def test_completion_passthrough_by_default_selective_when_enabled():
    inv = {'YES': (D(2), D('0.90'))}
    r = dec([c('NO', '0.60', '2', 'complete')], inv=inv)
    assert r['decisions'][0]['action'] == 'keep'          # off by default: unchanged
    r = dec([c('NO', '0.60', '2', 'complete')], inv=inv, cfg={'selective_completion': True})
    assert r['decisions'][0]['why'] == 'completion_pair_cost_above_cap'   # pair 1.05
    r = dec([c('NO', '0.50', '5', 'complete')], inv=inv, cfg={'selective_completion': True})
    d = r['decisions'][0]
    assert d['action'] == 'shrink' and d['qty'] == '2'    # floor-maximising, never above the original


def test_completion_is_fee_aware_when_selective():
    inv = {'YES': (D(2), D('0.90'))}
    r = dec([c('NO', '0.54', '2', 'complete')], inv=inv, cfg={'selective_completion': True},
            maker_fee_rate='0.10')
    # 0.45 + 0.54 + fee 0.10*0.54*0.46 = 1.0148 > 1: refused only because of the fee
    assert r['decisions'][0]['why'] == 'completion_pair_cost_above_cap'
    r = dec([c('NO', '0.54', '2', 'complete')], inv=inv, cfg={'selective_completion': True})
    assert r['decisions'][0]['action'] == 'keep'


def test_unsupported_settlement_fails_closed_for_every_candidate():
    r = dec([c('YES', '0.45', '1'), c('NO', '0.40', '1', 'complete')], semantics='multi_outcome_group')
    assert not r['kept'] and not r['semantics_ok']
    assert all(d['why'].startswith('unsupported_settlement') for d in r['decisions'])


def test_void_state_semantics_supported():
    r = dec([c('YES', '0.45', '1')], semantics='binary_void_half')
    assert r['decisions'][0]['action'] == 'keep'
    assert len(r['decisions'][0]['vector_after_full']) == 3


def test_missing_fair_fails_closed_for_adds_only():
    r = dec([c('YES', '0.45', '1'), c('NO', '0.40', '1', 'complete')], inv={'YES': (D(1), D('0.45'))},
            lo=None, hi=None)
    assert [d['action'] for d in r['decisions']] == ['drop', 'keep']


def test_never_raises_price_or_quantity_or_adds():
    cands = [c('YES', '0.45', '2'), c('NO', '0.44', '3')]
    r = dec(cands)
    assert len(r['kept']) <= len(cands)
    for k_, c_ in zip(r['kept'], cands):
        assert k_['px'] <= c_['px'] and k_['qty'] <= c_['qty']


def test_single_action_keeps_best_ev_only():
    r = dec([c('YES', '0.45', '2'), c('NO', '0.40', '2')], cfg={'single_action': True})
    assert len(r['kept']) == 1 and r['kept'][0]['side'] == 'NO'


# ------------------------------------------------------------------ proposer
def pr(adm, touch, lo='0.50', hi='0.52', inv=None, **kw):
    return W.propose(semantics=kw.pop('semantics', 'binary'), inventory=inv or {}, outstanding=[],
                     admitted=adm, touch=touch, fair_yes_lo=lo, fair_yes_hi=hi, tick='0.01', min_qty='1',
                     px_min='0.20', **kw)


def test_propose_raises_to_highest_positive_ev_maker_price_never_above_touch():
    (p,) = pr([c('YES', '0.44', '2')], {'YES': D('0.47')})
    assert p['px'] == D('0.47') and p['proposed_from'] == D('0.44') and p['qty'] == D('2')
    (p,) = pr([c('YES', '0.44', '2')], {'YES': D('0.55')})
    assert p['px'] == D('0.49')                       # fair_lo 0.50: EV must stay > 0


def test_propose_never_creates_a_side_or_raises_qty_and_needs_fair():
    out = pr([c('NO', '0.40', '1')], {'YES': D('0.45'), 'NO': D('0.47')}, lo=None, hi=None)
    assert len(out) == 1 and out[0]['why'] == 'propose:no_conservative_fair' and 'proposed_from' not in out[0]


def test_propose_completion_only_when_enabled_and_within_pair_cap():
    inv = {'YES': (D(2), D('0.90'))}
    (p,) = pr([c('NO', '0.40', '2', 'complete')], {'NO': D('0.55')}, inv=inv)
    assert p['why'] == 'propose:completion_unchanged'
    (p,) = pr([c('NO', '0.40', '2', 'complete')], {'NO': D('0.55')}, inv=inv, completions=True,
              pair_cap='0.97')
    assert p['px'] == D('0.52')                       # 0.45 + 0.52 = 0.97


def test_propose_unsupported_semantics_proposes_nothing():
    assert pr([c('YES', '0.44', '1')], {'YES': D('0.47')}, semantics='x') == []
