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
