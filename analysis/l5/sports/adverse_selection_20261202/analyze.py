import json, os, statistics as st, collections
S = os.path.dirname(os.path.abspath(__file__))
U = json.load(open(os.path.join(S, 'fills_unified.json')))
def summ(rows, key):
    v = [r[key] for r in rows if r.get(key) is not None]
    if not v: return 'n=0'
    v.sort(); n = len(v)
    return 'n=%d mean=%+.4f med=%+.4f p10=%+.4f p90=%+.4f neg=%d' % (n, st.mean(v), v[n//2], v[int(.1*(n-1))], v[int(.9*(n-1))], sum(x < -1e-9 for x in v))
def table(title, groups):
    print('\n##', title)
    print('| group | fills | mk5 mean | mk30 mean (n) | mk120 mean | mk300 mean (n) | share mk30<0 | settled $/contract (n) | settled $ sum |')
    print('|---|---|---|---|---|---|---|---|---|')
    for g, rows in groups:
        def m(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return (st.mean(v), len(v)) if v else (None, 0)
        def fm(x): return '-' if x[0] is None else '%+.4f' % x[0]
        m30 = m('mk30'); m300 = m('mk300')
        neg = [r for r in rows if r.get('mk30') is not None]
        sh = '-' if not neg else '%d/%d' % (sum(r['mk30'] < -1e-9 for r in neg), len(neg))
        sp = [r for r in rows if r.get('settled_pnl') is not None]
        pc = '-' if not sp else '%+.4f (%d)' % (sum(r['settled_pnl'] for r in sp) / sum(r['qty'] for r in sp), len(sp))
        ss = '-' if not sp else '%+.2f' % sum(r['settled_pnl'] for r in sp)
        print('| %s | %d | %s | %s (%d) | %s | %s (%d) | %s | %s | %s |' % (g, len(rows), fm(m('mk5')), fm(m30), m30[1], fm(m('mk120')), fm(m300), m300[1], sh, pc, ss))
mk = [r for r in U if r.get('mk30') is not None]
print('fills', len(U), 'with markout', len(mk), 'with settlement', sum(r['settled_pnl'] is not None for r in U))
print('fair_before present', sum(r.get('fair_before') is not None for r in U), 'book_before present', sum(r.get('bbid') is not None for r in U))
for k in ('mk5', 'mk30', 'mk120', 'mk300', 'evm', 'fair_before', 'bage', 'seen_late', 'move'):
    print(k, summ(U, k))
table('All fills', [('all', U), ('with markout', mk)])
roles = ['opening', 'reopen', 'add_at_or_above_avg', 'avg_down', 'hedge']
table('By role (all fills)', [(r_, [r for r in U if r['role'] == r_]) for r_ in roles])
table('By role x favourite (px>=0.5)', [(r_ + (' fav' if f_ else ' dog'), [r for r in U if r['role'] == r_ and r['fav'] == f_]) for r_ in roles for f_ in (True, False)])
table('Pause context (jump_pause/VOL_PAUSE/reactive_pull within 30 s before .. 2 s after)', [
    ('pause nearby', [r for r in U if r['pause_ctx'] is True]), ('calm', [r for r in U if r['pause_ctx'] is False]),
    ('undeterminable', [r for r in U if r['pause_ctx'] is None])])
table('Book move around fill (side mid before -> +5 s)', [
    ('moved against >=0.02', [r for r in U if r['move'] is not None and r['move'] >= 0.02]),
    ('moved against 0.01', [r for r in U if r['move'] is not None and 0.0099 < r['move'] < 0.02]),
    ('flat/for us', [r for r in U if r['move'] is not None and r['move'] <= 0.0099]),
    ('no data', [r for r in U if r['move'] is None])])
table('Fair at fill-seen time vs our price (fair_before = intl side fair - px)', [
    ('fair_before <= 0 (fair already at/below our price)', [r for r in U if r.get('fair_before') is not None and r['fair_before'] <= 1e-9]),
    ('0 < fair_before <= 0.01', [r for r in U if r.get('fair_before') is not None and 1e-9 < r['fair_before'] <= 0.0101]),
    ('fair_before > 0.01', [r for r in U if r.get('fair_before') is not None and r['fair_before'] > 0.0101]),
    ('no fair logged', [r for r in U if r.get('fair_before') is None])])
fresh = {'nba', 'nhl', 'nfl', 'cfb', 'cbb'}
table('Sport class (fair-age proxy: intl age p90 1.1-1.6 s for NBA/NHL/NFL vs 4.2-5.2 s tennis/soccer)', [
    ('US team sports', [r for r in U if r['sport'] in fresh]), ('tennis/soccer/other', [r for r in U if r['sport'] not in fresh])])
table('Residual-side fills (side that ended long)', [('residual side', [r for r in U if r.get('residual_side_fill')]), ('other', [r for r in U if not r.get('residual_side_fill')])])
table('Residual-side fills by stale/moved proxies', [
    ('resid & fair_before<=0', [r for r in U if r.get('residual_side_fill') and r.get('fair_before') is not None and r['fair_before'] <= 1e-9]),
    ('resid & fair_before>0', [r for r in U if r.get('residual_side_fill') and r.get('fair_before') is not None and r['fair_before'] > 1e-9]),
    ('resid & move>=0.02', [r for r in U if r.get('residual_side_fill') and r['move'] is not None and r['move'] >= 0.02]),
    ('resid & move<0.02', [r for r in U if r.get('residual_side_fill') and r['move'] is not None and r['move'] < 0.02]),
    ('resid & pause nearby', [r for r in U if r.get('residual_side_fill') and r['pause_ctx'] is True]),
    ('resid & calm', [r for r in U if r.get('residual_side_fill') and r['pause_ctx'] is False])])
table('By campaign', [(c, [r for r in U if r['camp'] == c]) for c in sorted(set(r['camp'] for r in U))])
