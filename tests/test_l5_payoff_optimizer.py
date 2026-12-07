"""src/l5_payoff_optimizer: settlement-state payoff vector, floor, quantity/price optimizer and guard (pure)."""
from decimal import Decimal as D

import pytest

from src import l5_payoff_optimizer as O

EXP = '2026-12-07T12:00Z'
LAD = O.ladder_contracts([100000, 101000], EXP)       # states: [below lower, between, above higher]
YES_LO, NO_HI = LAD[('YES', 0)], LAD[('NO', 1)]
FEE = O.theta_fee('0.095')


def leg(c, q, px):
    return O.Leg(c, q, D(str(px)) * q)


def test_owner_fixture_payoff_vector_and_mapping():
    assert YES_LO.payout == (0, 1, 1) and NO_HI.payout == (1, 1, 0)
    legs = [leg(YES_LO, 59, '0.92'), leg(NO_HI, 65, '0.07')]
    assert sum(l.cost for l in legs) == D('58.83')
    vec = O.payoff_vector(legs)
    assert vec == (D('6.17'), D('65.17'), D('0.17'))
    assert O.floor(vec) == D('0.17')


def test_owner_fixture_quantity_interval_and_best_floor():
    held = [leg(YES_LO, 59, '0.92')]
    cand = O.Order(NO_HI, 200, 'maker', '0.07')
    iv = O.profitable_interval(held, cand)
    assert (iv['lo'], iv['hi'], iv['contiguous']) == (59, 67, True)
    assert iv['quantities'] == [D(q) for q in range(59, 68)] and iv['basis'] == O.MODELED
    best = O.best_floor_quantity(held, cand)
    assert best['qty'] == 59 and best['floor'] == D('0.59') and best['basis'] == O.MODELED
    assert best['floor_now'] == D('-54.28')


def test_hundred_hundred_example():
    legs = [leg(YES_LO, 100, '0.92'), leg(NO_HI, 100, '0.07')]
    assert sum(l.cost for l in legs) == D('99.00')
    gross = [sum(l.qty * l.contract.payout[i] for l in legs) for i in range(3)]
    assert gross == [100, 200, 100]
    assert O.payoff_vector(legs) == (D('1.00'), D('101.00'), D('1.00'))


def test_max_admissible_price():
    held = [leg(YES_LO, 59, '0.92')]
    # 59 NO: below-state 59(1-p) - 54.28 > 0 <=> p < 0.08
    assert O.max_admissible_price(held, NO_HI, 59) == D('0.07')
    assert O.max_admissible_price(held, NO_HI, 59, threshold='0.59') == D('0.06')
    assert O.max_admissible_price(held, NO_HI, 10) is None          # too few to cover the below state
    # modelled taker fees lower the admissible price
    assert O.max_admissible_price(held, NO_HI, 59, FEE, kind='taker') == D('0.07')      # fee 0.36 < 0.59
    assert O.max_admissible_price(held, NO_HI, 59, O.theta_fee('0.2'), kind='taker') == D('0.06')


def test_fees_erase_the_floor():
    held = [leg(YES_LO, 59, '0.92')]
    cand = O.Order(NO_HI, 65, 'taker', depth=[('0.07', 500)], book_age_s=0.1)
    assert O.floor(O.payoff_vector(O.after_fill(held, cand, 65))) == D('0.17')
    got, cost, px = O.fill(cand, 65, FEE)          # 0.095*65*0.07*0.93 = 0.4020 -> 0.40
    assert (got, cost, px) == (65, D('4.95'), D('0.07'))
    assert O.floor(O.payoff_vector(O.after_fill(held, cand, 65, FEE))) == D('-0.23')
    heavy = O.theta_fee('1.0')
    assert O.profitable_interval(held, cand, heavy, q_max=80)['quantities'] == []


def test_fee_cent_rounding_is_per_order_and_quantity_dependent():
    assert FEE([(D('0.5'), D(5))], 'taker') == D('0.12')            # 0.11875 -> 0.12
    assert FEE([(D('0.5'), D(1))], 'taker') == D('0.02')            # 0.02375 -> 0.02
    assert FEE([(D('0.5'), D(2)), (D('0.6'), D(3))], 'taker') == D('0.12')   # 0.0475 + 0.0684 = 0.1159
    assert FEE([(D('0.5'), D(5))], 'maker') == 0


def test_binary_two_states_and_asymmetric_open_allowed():
    up, dn = O.binary_contracts(EXP, 'UP', 'DOWN')
    assert O.payoff_vector([leg(up, 5, '0.45')]) == (D('2.75'), D('-2.25'))
    # opening fill: no positive floor required, no completion forced
    g = O.guard([], [], O.Order(up, 5, 'maker', '0.45'))
    assert g['accept'] and g['secured_floor'] == 0 and g['worst_floor_modeled'] is None
    g = O.guard([leg(up, 5, '0.45')], [], O.Order(up, 5, 'maker', '0.44'), loss_cap=5)
    assert g['accept'] and g['worst_floor_modeled'] == D('-4.45')
    assert not O.guard([leg(up, 5, '0.45')], [], O.Order(up, 5, 'maker', '0.44'), loss_cap=4)['accept']


def test_guard_protects_secured_floor_alone_and_in_combination():
    up, dn = O.binary_contracts(EXP, 'UP', 'DOWN')
    held = [leg(up, 10, '0.40'), leg(dn, 5, '0.30')]                # vector (4.5, -0.5): not secured
    assert O.floor(O.payoff_vector(held)) == D('-0.5')
    locked = held + [leg(dn, 5, '0.50')]                            # (2, 2): secured floor 2
    assert O.floor(O.payoff_vector(locked)) == 2
    g = O.guard(locked, [], O.Order(up, 5, 'maker', '0.40'))
    assert not g['accept'] and g['reasons'] == ['LOWERS_SECURED_FLOOR'] and g['secured_floor'] == 2
    assert g['worst_floor_modeled'] == 0
    # 12 UP / 10 DOWN, cost 7.2 -> (4.8, 2.8): an expensive DOWN add takes the UP state below the secured 2.8
    lop = [leg(up, 12, '0.35'), leg(dn, 10, '0.30')]
    assert O.floor(O.payoff_vector(lop)) == D('2.8')
    assert not O.guard(lop, [], O.Order(dn, 5, 'maker', '0.90'))['accept']      # UP state -> 0.3
    lop2 = [leg(up, 12, '0.30'), leg(dn, 10, '0.30')]                # (5.4, 3.4)
    ok = O.guard(lop2, [], O.Order(dn, 2, 'maker', '0.40'))          # full: (4.6, 4.6); partial 1: (5.0, 4.0)
    assert ok['accept'] and ok['worst_floor_modeled'] == D('3.4')
    # ...but not when an outstanding same-book order could ALSO fill: combination lowers the secured floor
    out = [O.Order(up, 5, 'maker', '0.60')]
    comb = O.guard(lop2, out, O.Order(dn, 2, 'maker', '0.40'))
    assert not comb['accept'] and 'LOWERS_SECURED_FLOOR' in comb['reasons']


def test_partial_fill_scenarios():
    up, dn = O.binary_contracts(EXP, 'UP', 'DOWN')
    held = [leg(up, 5, '0.40')]
    sc = O.scenarios(held, [O.Order(dn, 5, 'maker', '0.50'), O.Order(up, 2, 'maker', '0.39')])
    assert sc['exhaustive'] and len(sc['outcomes']) == 6 * 3 and sc['basis'] == O.MODELED
    by = {s['fills']: s['floor'] for s in sc['outcomes']}
    assert by[(0, 0)] == D('-2') and by[(5, 0)] == D('0.5') and by[(3, 0)] == D('-0.5')
    assert by[(5, 2)] == D('-0.28') and sc['worst_floor'] == D('-2.78') and sc['best_floor'] == D('0.5')
    big = O.scenarios(held, [O.Order(dn, 500, 'maker', '0.50'), O.Order(up, 200, 'maker', '0.39')],
                      max_scenarios=100)
    assert not big['exhaustive'] and len(big['outcomes']) == 4
    # taker partial: only 3 of 5 displayed within the limit
    tk = O.Order(dn, 5, 'taker', '0.50', depth=[('0.50', 3), ('0.55', 10)], book_age_s=0)
    assert O.fill(tk, 5)[:2] == (3, D('1.50'))
    assert O.best_floor_quantity(held, tk)['qty'] == 3
    # guaranteed vs modeled labels
    assert O.best_floor_quantity(held, O.Order(dn, 5, 'maker', '0.99'))['basis'] == O.MODELED
    assert O.best_floor_quantity([leg(up, 5, '0.40'), leg(dn, 5, '0.40')],
                                 O.Order(dn, 5, 'maker', '0.50'))['basis'] == O.GUARANTEED     # qty 0 chosen


def test_stale_book_rejected():
    up, dn = O.binary_contracts(EXP, 'UP', 'DOWN')
    held = [leg(up, 5, '0.40')]
    mk = lambda age: O.Order(dn, 5, 'taker', '0.50', depth=[('0.50', 10)], book_age_s=age)   # noqa: E731
    assert O.guard(held, [], mk(0.2), max_book_age_s=3)['accept']
    assert O.guard(held, [], mk(4.0), max_book_age_s=3)['reasons'] == ['STALE_BOOK']
    assert O.guard(held, [], mk(None), max_book_age_s=3)['reasons'] == ['STALE_BOOK']


def test_different_expiries_rejected():
    up, _ = O.binary_contracts(EXP, 'UP', 'DOWN')
    _, dn2 = O.binary_contracts('2026-12-07T12:05Z', 'UP', 'DOWN')
    with pytest.raises(ValueError, match='EXPIRY_MISMATCH'):
        O.payoff_vector([leg(up, 5, '0.40'), leg(dn2, 5, '0.40')])
    g = O.guard([leg(up, 5, '0.40')], [], O.Order(dn2, 5, 'maker', '0.40'))
    assert not g['accept'] and g['reasons'] == ['EXPIRY_MISMATCH']
    with pytest.raises(ValueError, match='EXPIRY_MISMATCH'):
        O.profitable_interval([leg(up, 5, '0.40')], O.Order(dn2, 5, 'maker', '0.40'))
    g = O.guard([leg(up, 5, '0.40')], [], O.Order(YES_LO, 5, 'maker', '0.40'))
    assert not g['accept']                                  # other family: expiry and state count differ


def test_overlapping_strikes():
    for bad in ([100, 100], [101, 100], []):
        with pytest.raises(ValueError):
            O.ladder_contracts(bad, EXP)
    lad = O.ladder_contracts([100, 101, 102], EXP)          # 4 interval states
    assert lad[('YES', 1)].payout == (0, 0, 1, 1) and lad[('NO', 1)].payout == (1, 1, 0, 0)
    # overlapping YES legs (both pay above the higher strike) are summed per state, not double-booked
    legs = [leg(lad[('YES', 0)], 10, '0.70'), leg(lad[('YES', 2)], 4, '0.20'), leg(lad[('NO', 1)], 6, '0.45')]
    assert O.payoff_vector(legs) == (D('-4.5'), D('5.5'), D('-0.5'), D('3.5'))
    # nested range: YES(lower) + NO(higher) on non-adjacent strikes pays 2 across both middle intervals
    legs = [leg(lad[('YES', 0)], 1, '0.70'), leg(lad[('NO', 2)], 1, '0.60')]
    assert O.payoff_vector(legs) == (D('-0.3'), D('0.7'), D('0.7'), D('-0.3'))


def test_no_arbitrage_ladder_yields_no_opportunity():
    # consistent asks: P(above lower) = 0.60, P(above higher) = 0.30 -> YES(lower) 0.61, NO(higher) 0.71
    held = [leg(YES_LO, 59, '0.61')]
    cand = O.Order(NO_HI, 300, 'taker', depth=[('0.71', 1000)], book_age_s=0)
    for fee in (O.no_fee, FEE):
        assert O.profitable_interval(held, cand, fee)['quantities'] == []
        assert O.best_floor_quantity(held, cand, fee)['floor'] <= 0
    assert O.max_admissible_price(held, NO_HI, 59) == D('0.38')      # far below the 0.71 ask
    # and from flat, no quantity of either leg alone has a positive floor
    assert O.profitable_interval([], cand)['quantities'] == []


def test_depth_limits():
    up, dn = O.binary_contracts(EXP, 'UP', 'DOWN')
    held = [leg(up, 10, '0.40')]
    depth = [('0.45', 4), ('0.50', 3), ('0.70', 50)]
    cand = O.Order(dn, 10, 'taker', '0.50', depth=depth, book_age_s=0)
    assert O.executable_depth(cand) == 7
    assert [q for q, *_ in O.floor_by_quantity(held, cand)] == [D(q) for q in range(1, 8)]
    g = O.guard(held, [], cand)
    assert g['reasons'] == ['EXCEEDS_EXECUTABLE_DEPTH'] and g['executable_qty'] == 7
    assert O.guard(held, [], O.Order(dn, 7, 'taker', '0.50', depth=depth, book_age_s=0))['accept']
    assert O.guard(held, [], O.Order(dn, 7, 'taker', '0.40', depth=depth))['reasons'] == ['NO_EXECUTABLE_DEPTH']
    # without a limit the walk reaches the 0.70 level: 10 = 4@.45 + 3@.50 + 3@.70 -> cost 5.4, floor 0.6
    free = O.Order(dn, 10, 'taker', depth=depth, book_age_s=0)
    best = O.best_floor_quantity(held, free)
    assert (best['qty'], best['floor'], best['limit_price']) == (10, D('0.6'), D('0.70'))
    assert O.best_floor_quantity(held, free, FEE)['floor'] == D('0.37')    # fee 0.2313 -> 0.23


def test_inventory_capital_and_increment_limits():
    up, dn = O.binary_contracts(EXP, 'UP', 'DOWN')
    held = [leg(up, 25, '0.40')]
    assert O.guard(held, [], O.Order(up, 5, 'maker', '0.40'), max_position=30)['accept']
    assert O.guard(held, [], O.Order(up, 6, 'maker', '0.40'), max_position=30)['reasons'] == ['INVENTORY_LIMIT']
    out = [O.Order(up, 5, 'maker', '0.39')]
    assert O.guard(held, out, O.Order(up, 1, 'maker', '0.40'), max_position={'UP': 30})['reasons'] == [
        'INVENTORY_LIMIT']
    assert O.guard(held, out, O.Order(dn, 30, 'maker', '0.40'), max_position={'UP': 30})['accept']
    assert O.guard(held, [], O.Order(dn, 5, 'maker', '0.50'), capital_cap='12.5')['accept']
    assert O.guard(held, [], O.Order(dn, 5, 'maker', '0.51'), capital_cap='12.5')['reasons'] == ['CAPITAL_CAP']
    assert O.guard(held, [], O.Order(dn, '2.5', 'maker', '0.50'))['reasons'] == ['BAD_QUANTITY_INCREMENT']
    assert O.guard(held, [], O.Order(dn, '2.5', 'maker', '0.50'), increment='0.5')['accept']
    assert O.profitable_interval(held, O.Order(dn, 30, 'maker', '0.50'), increment=5)['quantities'] == [
        D(25)]


def test_marginal_ev_and_reward_never_credited_to_floor():
    up, dn = O.binary_contracts(EXP, 'UP', 'DOWN')
    locked = [leg(up, 5, '0.40'), leg(dn, 5, '0.50')]               # secured floor 0.5
    cand = O.Order(up, 5, 'maker', '0.40')
    m = O.marginal_economics(locked, cand, 5, state_probs=['0.9', '0.1'], reward='10')
    assert m['marginal_ev'] == D('2.5') and m['reward_modeled'] == 10 and m['credited_to_floor'] is False
    assert m['floor_before'] == D('0.5') and m['floor_after'] == D('-1.5') and m['basis'] == O.MODELED
    # positive EV and a large reward estimate do not get the order past the guard
    assert O.guard(locked, [], cand)['reasons'] == ['LOWERS_SECURED_FLOOR']
    with pytest.raises(ValueError):
        O.marginal_economics(locked, cand, 5, state_probs=['0.9', '0.2'])


def test_linear_fee_matches_lane_fee_model_unrounded():
    from decimal import Decimal as _D
    from src import l5_payoff_optimizer as _O
    f = _O.linear_fee(maker_rate='0.01', taker_rate='0.095')
    assert f([(_D('0.40'), _D('3'))], 'taker') == _D('0.095') * 3 * _D('0.40') * _D('0.60')
    assert f([(_D('0.40'), _D('3'))], 'maker') == _D('0.01') * 3 * _D('0.40') * _D('0.60')
    assert _O.linear_fee()([(_D('0.5'), _D('1'))], 'maker') == 0
