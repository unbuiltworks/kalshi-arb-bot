import numpy as np
import hbt_adapter as A
import hbt_benchmark as B
import synth_tape


def _prep(seed=11):
    slug, l2, tr, info = synth_tape.day(n=1, seed=seed)[0]
    start = info['start_ns']
    ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * A.NS, t_to_ns=start + 330 * A.NS)
    return slug, l2, tr, info, start, ev, applied


def test_end_to_end_simple_policy_hbt_and_cls_same_tape():
    slug, l2, tr, info, start, ev, applied = _prep()
    path = B.Path(applied)
    pol = B.SimpleStraddle()
    r = B.run_hbt(ev, start, pol, None, info['settle_up'], path, queue='RA', latency='OBS')
    assert r['fills'] > 0 and r['subs'] <= 50 and r['net'] is not None
    for f in r['fill_log']:
        assert f['t_fill'] >= f['t_place'] and 0 < f['p'] < 1 and not f['taker']
    # capital bound: max side $0.30 per side (+ one clip of slack for in-flight orders)
    assert r['cost']['UP'] <= 0.36 and r['cost']['DOWN'] <= 0.36
    steps = B.step_rows(path, start)
    assert len(steps) == 54 and steps[0]['t'] == '3.50'
    c = B.run_cls(B._SimpleAsController(pol), None, steps, info['settle_up'], 'CAL', seeds=2, key=slug)
    assert c['fills'] > 0 and c['net'] is not None


def test_settlement_inference_labels():
    slug, l2, tr, info, start, ev, applied = _prep()
    up, lab = B.infer_settlement(B.Path(applied), start)
    assert lab.startswith('INFERRED') or lab.startswith('AMBIGUOUS')
    if up is not None:
        assert up == info['settle_up']


def test_virtual_queue_table_and_attempt_application():
    slug, l2, tr, info, start, ev, applied = _prep()
    rows = B.virtual_queue_table(applied, A.normalize_trades(tr, 'UP'), start, grid_s=10.0)
    assert rows and {r['gap'] for r in rows} == {0, 1, 2, 3}
    tab = B.calib_table(rows)
    t0 = tab['0|ALL|5.5']
    assert 0 <= t0['p_ra_fill'] <= 1 and t0['trades_per_s'] >= 0
    # deeper orders never fill more often than touch orders over the same horizon (same placements)
    assert tab['3|ALL|120']['p_ra_fill'] <= tab['0|ALL|120']['p_ra_fill'] + 1e-9
    att = [dict(gap=0, Q=50.0, life_s=6.0, filled=True), dict(gap=2, Q=None, life_s=40.0, filled=False),
           dict(gap=-1, Q=0.0, life_s=3.0, filled=True)]
    out = B.apply_calibration(att, tab)
    assert out['gap0']['n'] == 1 and out['gap2']['n'] == 1 and 'gap-1' not in out


def test_settlement_one_sided_final_book_and_conflict():
    class P:
        pass
    p = P()
    s = 0
    p.t = np.array([s + 295 * A.NS], dtype=np.int64)
    p.bb, p.ba = np.array([0.99]), np.array([np.nan])
    p.mid = (p.bb + p.ba) / 2
    p.at = lambda ns: 0 if ns >= p.t[0] else None
    assert B.infer_settlement(p, s) == (True, 'INFERRED_FINAL_BOOK_BID_ONLY')
    assert B.infer_settlement(p, s, last_trade_px=0.02)[0] is None
    p.bb, p.ba = np.array([np.nan]), np.array([0.01])
    assert B.infer_settlement(p, s) == (False, 'INFERRED_FINAL_BOOK_ASK_ONLY')
    p.bb, p.ba = np.array([0.40]), np.array([0.42])
    assert B.infer_settlement(p, s)[1].startswith('AMBIGUOUS_FINAL_TWO_SIDED')


def test_kaplan_meier_fill_curve():
    km = B.km_fill([dict(life_s=1, filled=True), dict(life_s=2, filled=False), dict(life_s=3, filled=True),
                    dict(life_s=40, filled=False)], at=(1.5, 5, 30))
    assert km['F_1.5'] == 0.25 and km['F_5'] == 0.625 and km['n'] == 4


def test_virtual_fill_mechanisms_through_vs_consumed():
    import pandas as pd
    from test_hbt_adapter import row, trade
    # touch 0.40 with 100 ahead: a 0.5-lot trade at 0.40 (no fill), then a sell through at 0.39 -> 'through'
    l2 = pd.DataFrame([row(0, [(0.40, 100.0), (0.39, 50.0)], [(0.42, 50.0)]),
                       row(3, [(0.40, 99.5), (0.39, 50.0)], [(0.42, 50.0)]),
                       row(6, [(0.39, 40.0)], [(0.42, 50.0)])])
    tr = pd.DataFrame([trade(3, 0.40, 0.5), trade(6, 0.39, 10.0)])
    ev, rep, applied = A.build_events(l2, tr, 'UP')
    start = applied[0]['exch']
    rows = B.virtual_queue_table(applied, A.normalize_trades(tr, 'UP'), start, horizons=(5.5, 30.0), gaps=(0,),
                                 sides=('UP',), grid_s=300.0, up_won=False)
    r30 = [r for r in rows if r['h'] == 30.0][0]
    r5 = [r for r in rows if r['h'] == 5.5][0]
    assert r30['mech'] == 'through' and r30['ra_fill'] and not r5['ra_fill'] and r30['mk_settle'] == -0.40
