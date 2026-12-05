"""Rule test: a resting maker buy whose side mid has FALLEN >= X since placement is cancelled before it can fill
(event-conditioned requote). Replay = drop the fills it would have prevented (their settled value removed).
Grid fixed in advance: X = 1, 2, 3 c. Control: drop the same filled quantity at random from the other fills,
matched by kind (completion / extension), 2,000 draws. Splits: by day. Overlap with the completion depth cap
(>= 10 ticks below the side's bid at placement) reported, and the increment over it.
usage: L5_OPENING_STUDY_DIR=... python3 moved_against_grid.py fills131.pkl [CURRENT|ALL]"""
import os, sys, runpy, random, collections
sys.argv = [sys.argv[0]] + sys.argv[1:]
import io, contextlib
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    G = runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'event_conditioned.py'))
rows = G['rows']; F = {(x['slug'], x['t'], x['p'], x['q']): x for x in G['F']}
S = G['S']
def side_bid_at_place(r, x):
    import bisect
    st = S[r['slug']]; T = [y[0] for y in st]
    i = bisect.bisect_right(T, x['t_place']) - 1
    while i >= 0 and (st[i][1] is None or st[i][2] is None): i -= 1
    if i < 0: return None
    return st[i][1] if x['side'] == 'UP' else 1 - st[i][2]
def first_trigger(r, x, X):
    """first step strictly after placement and strictly before the fill where side mid <= placement mid - X
    (the step a real cancel would act on). Path-based: also catches falls that recovered before the fill."""
    st = S[r['slug']]; m0 = None
    for (t, b, a, _) in st:
        if b is None or a is None: continue
        m = (b + a) / 2 if x['side'] == 'UP' else 1 - (b + a) / 2
        if t <= x['t_place']: m0 = m; continue
        if t >= x['t']: break
        if m0 is not None and m <= m0 - X + 1e-12: return t
    return None
for r in rows:
    x = F.get((r['slug'], r['t'], r['p'], r['q'])); r['x'] = x
    sb = side_bid_at_place(r, x) if x else None
    r['deep10'] = bool(x and x['cmp'] and sb is not None and round((sb - r['p']) * 100) >= 10)
rng = random.Random(9)
def test(lab, drop, pool):
    gain = -sum(r['q'] * (r['won'] - r['p']) for r in drop); q = sum(r['q'] for r in drop)
    if not drop: print('  %-34s none' % lab); return
    ctl = []
    by = collections.defaultdict(list)
    for r in pool: by[r['kind']].append(r)
    need = collections.Counter()
    for r in drop: need[r['kind']] += r['q']
    for _ in range(2000):
        v = 0.0
        for k, qq in need.items():
            pp = by[k][:]; rng.shuffle(pp); acc = 0.0
            for r in pp:
                if acc >= qq - 1e-9: break
                t = min(r['q'], qq - acc); v += -(r['won'] - r['p']) * t; acc += t
        ctl.append(v)
    ctl.sort()
    print('  %-34s drop %3d fills %5.2f ct %2d windows | gain $%+.3f (%+5.1fc/ct) | control median $%+.3f [%+.3f,%+.3f] | beats %5.1f%%'
          % (lab, len(drop), q, len({r['slug'] for r in drop}), gain, 100 * gain / q, ctl[1000], ctl[50], ctl[1950],
             100 * sum(1 for v in ctl if gain > v) / len(ctl)))
for X in (0.01, 0.02, 0.03):
    for r in rows: r['trig'] = first_trigger(r, r['x'], X) if r['x'] else None
    gaps = sorted(r['t'] - r['trig'] for r in rows if r['trig'] is not None)
    if gaps: print('== PATH rule X=%dc: %d fills prevented; seconds from triggering step to fill: min %.1f p10 %.1f median %.1f'
                   % (round(X * 100), len(gaps), gaps[0], gaps[len(gaps) // 10], gaps[len(gaps) // 2]))
    for lab, sub in (('PATH all days', rows),) + tuple(('PATH ' + d, [r for r in rows if r['day'] == d]) for d in sorted({r['day'] for r in rows})):
        drop = [r for r in sub if r['trig'] is not None]
        test(lab, drop, [r for r in sub if r not in drop])
    for lab, gmin in (('PATH, gap >= 3 s only', 3.0), ('PATH, gap >= 6 s only', 6.0)):
        drop = [r for r in rows if r['trig'] is not None and r['t'] - r['trig'] >= gmin]
        test(lab, drop, [r for r in rows if r not in drop])
    drop = [r for r in rows if r['trig'] is not None and not r['deep10']]
    test('PATH increment over depth cap', drop, [r for r in rows if r not in drop and not r['deep10']])
    print('== side mid fell >= %dc while resting (endpoint version)' % round(X * 100))
    for lab, sub in (('all days', rows),) + tuple((d, [r for r in rows if r['day'] == d]) for d in sorted({r['day'] for r in rows})):
        drop = [r for r in sub if r['d_mid'] <= -X + 1e-12]
        test(lab, drop, [r for r in sub if r not in drop])
    drop = [r for r in rows if r['d_mid'] <= -X + 1e-12 and not r['deep10']]
    test('increment over depth cap (all)', drop, [r for r in rows if r not in drop and not r['deep10']])
    print('  overlap with depth cap: %d of %d dropped fills are deep10 completions'
          % (sum(1 for r in rows if r['d_mid'] <= -X + 1e-12 and r['deep10']), sum(1 for r in rows if r['d_mid'] <= -X + 1e-12)))

# ---- REQUOTE BOUNDS. A cancel is followed by the controller's own requote at the side bid of the triggering step.
# optimistic: the requote never fills (all above).  pessimistic: it fills the same quantity with the same outcome,
# at min(p, side bid at the trigger) -- gain is only the price improvement.  Plus kind split.
print('== REQUOTE BOUNDS (PATH rule)')
for X in (0.01, 0.02):
    for r in rows: r['trig'] = first_trigger(r, r['x'], X) if r['x'] else None
    drop = [r for r in rows if r['trig'] is not None]
    pess = 0.0
    for r in drop:
        st = S[r['slug']]
        b1 = None
        for (t, b, a, _) in st:
            if t == r['trig']: b1 = b if r['x']['side'] == 'UP' else 1 - a
        b1 = r['p'] if b1 is None else min(r['p'], b1)
        pess += r['q'] * (r['p'] - b1)
    opt = -sum(r['q'] * (r['won'] - r['p']) for r in drop); q = sum(r['q'] for r in drop)
    print('  X=%dc: %d fills %.2f ct | optimistic $%+.3f (%+.1fc/ct) | pessimistic (requote fills, same outcome) $%+.3f (%+.1fc/ct)'
          % (round(X * 100), len(drop), q, opt, 100 * opt / q, pess, 100 * pess / q))
    for k in ('completion', 'extension', 'neutral'):
        d = [r for r in drop if r['kind'] == k]
        if d: print('    %-10s %3d fills %.2f ct optimistic $%+.3f (%+.1fc/ct)' % (k, len(d), sum(r['q'] for r in d),
              -sum(r['q'] * (r['won'] - r['p']) for r in d), -100 * sum(r['q'] * (r['won'] - r['p']) for r in d) / sum(r['q'] for r in d)))
