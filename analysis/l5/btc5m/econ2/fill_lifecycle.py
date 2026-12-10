"""Lifecycle classification of MARKET_DOMINANCE (8c8a9dc8+) directional fills
on the recorded replay (owner #251 19:32Z). OFFLINE; no tuning.

Every DIRECTIONAL fill (order role != COMPLETE) gets exactly one class:
  1 WRONG_SIDE   at submit the side mid < 0.5 or the side was flagged falling
  2 STALE_N      not 1; rested > N s and the side mid just before the fill was
                 >= 1 tick below the mid at submit
  3 ADVERSE      not 1/2; settle - px < 0
  4 GOOD         not 1/2; settle - px >= 0
Per-fill matched/residual split: a fill's settled P&L q*(settle-px) is split
by its side's end-of-window matched fraction (sums to the window pair P&L).
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deterioration_sim as S                       # noqa: E402
from src import l5_btc5m_dynamic_accum as DA        # noqa: E402

TICK = 0.01


def side_mid(w, ts, side):
    m = S.mid_at(w, ts)
    return None if m is None else (m if side == 'UP' else 1 - m)


def main():
    WS = [w for w in S.windows() if w['K'] is not None]
    integ = DA.IntegConfig(cycle=True)
    rows = []
    for w in WS:
        r = S.run_window(w, ticks=0, det=None, integ=integ, dom=True)
        up = sum(f['q'] for f in r['fills'] if f['side'] == 'UP')
        dn = sum(f['q'] for f in r['fills'] if f['side'] == 'DOWN')
        m = min(up, dn)
        for f in r['fills']:
            if f['role'] == 'COMPLETE':
                continue
            tot = up if f['side'] == 'UP' else dn
            mf = m / tot if tot else 0.0
            pnl = f['q'] * f['val']
            pre = side_mid(w, f['ts'] - 0.05, f['side'])
            rows.append(dict(f, w=w, mf=mf, pnl=pnl, spend=f['q'] * f['px'],
                             rest=f['ts'] - f['tp'],
                             against=(pre is not None and pre <= f['mid0'] - TICK + 1e-9)))
    out = ['# Directional fill lifecycle (MARKET_DOMINANCE, recorded replay, SIMULATED BACK fills)',
           'directional fills %d (completions excluded)' % len(rows)]
    for N in (5, 15, 30):
        def cls(x):
            if x['mid0'] < 0.5 or x['falling']:
                return '1 WRONG_SIDE'
            if x['rest'] > N and x['against']:
                return '2 STALE'
            return '3 ADVERSE' if x['val'] < 0 else '4 GOOD'
        out.append('\n## N = %d s' % N)
        out.append('%-13s %5s %7s %8s %9s %9s %9s %8s %8s %8s %7s' % (
            'class', 'fills', 'ct', 'spend', 'matched', 'residual', 'net', 'mk1', 'mk5', 'mk15', 'rest_s'))
        for c in ('1 WRONG_SIDE', '2 STALE', '3 ADVERSE', '4 GOOD'):
            g = [x for x in rows if cls(x) == c]
            if not g:
                out.append('%-13s %5d' % (c, 0)); continue
            q = sum(x['q'] for x in g)
            def mk(k):
                v = [(x[k], x['q']) for x in g if x[k] is not None]
                return sum(a * b for a, b in v) / sum(b for _, b in v) if v else float('nan')
            out.append('%-13s %5d %7.2f %8.4f %+9.4f %+9.4f %+9.4f %+8.4f %+8.4f %+8.4f %7.1f' % (
                c, len(g), q, sum(x['spend'] for x in g), sum(x['pnl'] * x['mf'] for x in g),
                sum(x['pnl'] * (1 - x['mf']) for x in g), sum(x['pnl'] for x in g),
                mk('mk1'), mk('mk5'), mk('mk15'), sum(x['rest'] for x in g) / len(g)))
    # diagnostics for the defect question
    late = [x for x in rows if x['against']]
    out.append('\nfills where the side mid was >= 1 tick below submit mid just before the fill: %d '
               '(rested <= 5 s: %d, i.e. inside one 5 s decision step)' % (
                   len(late), sum(x['rest'] <= 5.0 for x in late)))
    short = [x for x in rows if x['role'] in ('SWITCH',) or x['pre'] is None]
    out.append('wrong-side split: mid<0.5 %d, falling flag %d, early(<60 s) %d' % (
        sum(x['mid0'] < 0.5 for x in rows), sum(bool(x['falling']) for x in rows),
        sum(x['tp'] - x['w']['W0'] < 60 for x in rows if x['mid0'] < 0.5)))
    txt = '\n'.join(out)
    print(txt)
    open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fill_lifecycle_out.txt'), 'w').write(txt + '\n')


if __name__ == '__main__':
    main()
