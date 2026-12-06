"""Fixture tests for the BTC5m lifelines fill study (no evidence files needed). Run: python3 -m pytest -q"""
import json, os, sys

import numpy as np
import pandas as pd
import pytest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import attempts as AT  # noqa: E402
import common as CMN  # noqa: E402
import fillmodel as FMOD  # noqa: E402
import accuracy as ACC  # noqa: E402
import completion as CP  # noqa: E402

SLUG = 'cpc-btc-updown-5m-2026-12-04-1505z'


def step(k, t, bid, ask, placed=(), fills=(), cancelled=(), q_up=0.0, c_up=0.0, q_down=0.0, c_down=0.0,
         why='STRADDLE_RESTING', bs='300', as_='300'):
    return dict(slug=SLUG, step=str(k), t=str(t), bid=str(bid), ask=str(ask), bid_shares=bs, ask_shares=as_,
                why=why, action='OPEN_FAVORITE', q_up=str(q_up), cost_up=str(c_up), q_down=str(q_down),
                cost_down=str(c_down), placed=json.dumps([list(p) for p in placed]),
                fills=json.dumps([list(x) for x in fills]), cancelled=json.dumps(list(cancelled)), up_mid='0.5')


def window_rows():
    return [
        step(0, 5.0, 0.50, 0.51, placed=[('UP', '0.50', '0.05', 'A'), ('DOWN', '0.49', '0.05', 'B')]),
        # A filled (reported here); B rejected (never seen again)
        step(1, 10.5, 0.52, 0.53, fills=[('UP', '0.05', '0.50', 'A')], q_up=0.05, c_up=0.025,
             placed=[('DOWN', '0.47', '0.05', 'C'), ('UP', '0.52', '0.03', 'D')]),
        # C behind (light side), D extension at the touch -> cancelled by policy at step 2
        step(2, 16.0, 0.53, 0.54, q_up=0.05, c_up=0.025, cancelled=['D'],
             placed=[('UP', '0.53', '0.03', 'E')]),
        # E rests to the cutoff; C fills at step 3
        step(3, 21.5, 0.53, 0.54, fills=[('DOWN', '0.05', '0.47', 'C')], q_up=0.05, c_up=0.025, q_down=0.05,
             c_down=0.0235),
    ]


def test_build_window_outcomes_inferred_and_venue():
    rows = window_rows()
    meta = {'post_ord_rejected_up': '0', 'post_ord_rejected_down': '1'}
    att, risk = AT.build_window(SLUG, rows, {}, meta)
    by = {a['oid']: a for a in att}
    assert by['A']['outcome'] == 'FILL_FULL' and by['A']['role'] == 'OPEN' and by['A']['d_ticks'] == 0
    assert by['B']['outcome'] == 'REJECT' and by['B']['outcome_src'] == 'INFERRED'
    assert by['C']['outcome'] == 'FILL_FULL' and by['C']['role'] == 'COMPLETE'
    # DOWN own bid = 1 - ask = 0.47 at step 1 -> C at the touch; D at the UP touch extends the heavy side
    assert by['C']['d_ticks'] == 0 and by['D']['role'] == 'EXTEND'
    assert by['D']['outcome'] == 'CANCEL_POLICY' and by['D']['t_event'] == pytest.approx(5.5)
    assert by['E']['outcome'] == 'EXPIRY_UNFILLED' and by['E']['t_event'] == pytest.approx(270 - 16.0)
    assert by['A']['t_event'] == pytest.approx(5.5) and by['A']['t_event_lo'] == pytest.approx(0.0)
    assert by['C']['pair_cost_if_filled'] == pytest.approx(0.5 + 0.47)
    # rejected orders contribute no at-risk STEPs; a cancelled order stays at risk one STEP after its cancel
    assert not [r for r in risk if r['oid'] == 'B']
    assert [r['j'] for r in risk if r['oid'] == 'D'] == [2, 3]
    assert [r['event'] for r in risk if r['oid'] == 'A'] == [1]


def test_venue_states_override_inference():
    rows = window_rows()
    V = {'B': dict(venue_state='ORDER_STATE_REJECTED', venue={'lastTransactTime': '2026-12-04T15:05:05.400Z',
                                                             'createTime': '2026-12-04T15:05:05.400Z'}),
         'E': dict(venue_state='ORDER_STATE_CANCELED', venue={'lastTransactTime': '2026-12-04T15:09:30.000Z'})}
    att, _ = AT.build_window(SLUG, rows, V, None)
    by = {a['oid']: a for a in att}
    assert by['B']['outcome'] == 'REJECT' and by['B']['outcome_src'] == 'VENUE'
    assert by['B']['t_event'] == pytest.approx(0.4, abs=1e-3)
    assert by['E']['outcome'] == 'EXPIRY_UNFILLED' and by['E']['t_event'] == pytest.approx(270 - 16.0, abs=1e-3)


def test_infer_rejects_are_earliest_expiry_latest():
    att = [dict(side='UP', k=k, oid=str(k), outcome=None, t_place=10.0 * k) for k in range(3)]
    AT.infer_unlabelled(att, {'UP': 2, 'DOWN': 0})
    assert [a['outcome'] for a in att] == ['REJECT', 'REJECT', 'EXPIRY_UNFILLED']


def test_partial_fill_classification():
    rows = window_rows()
    rows[1] = dict(rows[1], fills=json.dumps([['UP', '0.02', '0.50', 'A']]))
    rows[2] = dict(rows[2], cancelled=json.dumps(['D', 'A']))
    att, _ = AT.build_window(SLUG, rows, {}, {'post_ord_rejected_up': '0', 'post_ord_rejected_down': '1'})
    a = [x for x in att if x['oid'] == 'A'][0]
    assert a['outcome'] == 'FILL_PARTIAL_THEN_CANCEL' and a['filled_qty'] == pytest.approx(0.02)


def test_book_state_and_own_book():
    r = dict(bid='0.50', ask='0.51')
    assert AT.book_state(r, 'UP', 0.50) == 'TOUCH'
    assert AT.book_state(r, 'UP', 0.49) == 'B1'
    assert AT.book_state(r, 'UP', 0.45) == 'B5'
    assert AT.book_state(r, 'UP', 0.51) == 'CLEARED'
    assert AT.own_book(0.50, 0.51, 'DOWN') == (0.49, 0.50)
    assert AT.book_state(r, 'DOWN', 0.49) == 'TOUCH'


def test_empirical_cif_equals_aalen_johansen_without_censoring():
    from lifelines import AalenJohansenFitter
    rng = np.random.default_rng(0)
    T = rng.exponential(10, 300).round(3) + 0.001
    E = rng.integers(1, 4, 300)
    emp = CMN.empirical_cif(T, E, horizons=(5, 20))
    aj = AalenJohansenFitter(seed=1, jitter_level=1e-6).fit(T, E, event_of_interest=1).cumulative_density_.iloc[:, 0]
    for h, v in zip((5, 20), emp[1]):
        assert aj[aj.index <= h].iloc[-1] == pytest.approx(v, abs=1e-9)


def test_fillmodel_fit_shrinks_and_predicts():
    att = pd.DataFrame(dict(slug=['w1'] * 4, taker=[False] * 4, role=['OPEN', 'OPEN', 'EXTEND', 'COMPLETE'],
                            d_ticks=[0, 0, 0, 7], own_touch_size=[50, 500, 500, 10],
                            outcome=['REJECT', 'FILL_FULL', 'FILL_FULL', 'CANCEL_POLICY']))
    st = pd.DataFrame(dict(slug=['w1'] * 4, state=['CLEARED', 'B5', 'B5', 'TOUCH'], first=[1, 1, 0, 1],
                           role=['OPEN', 'EXTEND', 'COMPLETE', 'COMPLETE'], event=[1, 0, 0, 1]))
    js = FMOD.fit(att, st, {'w1'})
    M = FMOD.Model(js)
    assert 0 < M.p_reject('OPEN', 0, 50) < 1
    assert M.p_reject('COMPLETE', 7, None) < M.p_reject('OPEN', 0, 50)
    h = M.hazard('CLEARED', True, 'OPEN')
    assert js['pooled']['CLEARED|1'] > js['all_state_hazard'] and 0 < h < 1
    assert M.hazard('NOBOOK', False, 'EXTEND') == pytest.approx(js['pooled']['NOBOOK|0'])


def test_cls_rule_probabilities():
    assert FMOD.cls_rule_p('CLEARED', True, 0, True, 'LOW') == pytest.approx(1 - 0.497)
    assert FMOD.cls_rule_p('CLEARED', False, 0, False, 'CAL') == pytest.approx(1.0)
    assert FMOD.cls_rule_p('TOUCH', True, 0, True, 'PESSIMISTIC') == pytest.approx(0.234)
    assert FMOD.cls_rule_p('B1', True, 1, False, 'HIGH') == pytest.approx(min(1, 0.220 / 0.675 * 2))
    assert FMOD.cls_rule_p('NOBOOK', True, 0, True, 'CAL') == 0.0


def test_completion_states_sequence():
    seq = [('UP', 0.05), ('UP', 0.03), ('DOWN', 0.05), ('DOWN', 0.03), ('UP', 0.02)]
    st = ACC.completion_states(seq)
    assert st == [('FIRST', True), ('EXT', True), ('EXT', False)]   # balanced but holding: not flat -> EXT


def test_completion_window_states_and_lots():
    F = [dict(side='UP', q=0.05, p=0.50, t=10.0, t_place=5.0, won=True, opening_order=True, step_why='X', size_why=None),
         dict(side='UP', q=0.03, p=0.45, t=20.0, t_place=16.0, won=True, opening_order=False, step_why='X',
              size_why='TRAJECTORY_ADD'),
         dict(side='DOWN', q=0.05, p=0.48, t=40.0, t_place=30.0, won=False, opening_order=False, step_why='X',
              size_why='WIN_WIN')]
    rows = [dict(t='5', bid='0.50', ask='0.51'), dict(t='10', bid='0.52', ask='0.53'),
            dict(t='16', bid='0.45', ask='0.46'), dict(t='20', bid='0.44', ask='0.45')]
    S = CP.states_for_window(SLUG, F, rows)
    assert [s['kind'] for s in S] == ['FIRST', 'EXT']
    assert S[0]['done'] == 1 and S[0]['t_done'] == 40.0
    assert S[1]['done'] == 0                       # 0.05 DOWN never reaches the 0.08 UP held after the extension
    # after the extension: avg UP = (0.025 + 0.0135) / 0.08; DOWN own bid at t=20 = 1 - 0.45 = 0.55
    assert S[1]['gap_ticks'] == int(np.ceil(round((0.0385 / 0.08 + 0.55 - 0.96) / 0.01, 6)))
    L = CP.lots(F)
    assert [l['cls'] for l in L] == ['OPEN', 'EXT_TRAJ']
    assert L[0]['pnl_matched'] == pytest.approx(0.05 * (1 - 0.98))
    assert L[1]['pnl_resid'] == pytest.approx(0.03 * (1 - 0.45))
    tot = sum(l['pnl'] for l in L)
    assert tot == pytest.approx(0.05 * 0.5 + 0.03 * 0.55 - 0.05 * 0.48)   # equals the window settled P&L


def test_ratio_boot_and_metrics():
    r, lo, hi = CMN.ratio_boot({'a': (1.0, 10.0), 'b': (-1.0, 10.0)}, ['a', 'b'], B=200)
    assert r == pytest.approx(0.0) and lo <= r <= hi
    m = FMOD.metrics([1, 0], [0.9, 0.1])
    assert m['brier'] == pytest.approx(0.01)
    assert CP.auc([1, 0, 1, 0], [0.9, 0.1, 0.8, 0.2]) == 1.0
