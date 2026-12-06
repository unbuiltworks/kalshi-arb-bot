"""BTC5m capital and return decomposition by role, price bucket and time-in-window (121 live windows).

Each venue-confirmed fill is split, in time order, against the FIFO book of unmatched lots:
  COMPLETING part  -> paired with the oldest unmatched lot on the other side; pair cost = lot price + price
                      COMP_LE96 (pair cost <= 0.96)  |  COMP_GT96 (> 0.96, i.e. above the live cap)
  EXTENDING part   -> OPEN (the window's opening order) | EXTEND (any later order)
  RECOVERY/TAKER   -> fills of orders placed on a RECOVERY_MAKER or STRADDLE_COMPLETING_CROSS step (whole fill)

Per class: dollars deployed (filled cost), settled leg P&L (q x (won - price); fees were 0 on every fill),
settled return per $, mid markouts per $ at the fill STEP and +60 s, window-clustered bootstrap 95% CIs of
the ratio (5,000 draws). Leg-level settled values add up exactly to the window settled P&L.
Second lens (LOT): each OPEN/EXTEND lot is followed to its end -- matched later (pair P&L 1 - pair cost)
or left as residual (settled directional P&L) -- so the dollars an opening commits are priced by what
they finally became.

REPLAY/SETTLED accounting only: settled leg sums of actual fills, not new P&L.
usage: python3 -I decomp.py [--boot 5000] [--json out.json]
"""
import argparse, collections, json, os, random, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import data  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--boot', type=int, default=5000)
ap.add_argument('--json', default=None)
A = ap.parse_args()
FW, STEPS, WIN, UPW = data.load()
OTHER = {'UP': 'DOWN', 'DOWN': 'UP'}
REC = ('RECOVERY_MAKER', 'STRADDLE_COMPLETING_CROSS')


def pieces(slug):
    """-> list of dict(cls, q, p, won, t, mf, m60, pc (pair cost for completing parts), lot)"""
    Q = {'UP': [], 'DOWN': []}
    out = []
    lots = []
    for x in FW[slug]:
        s, o, q, p = x['side'], OTHER[x['side']], x['q'], x['p']
        rec = x.get('step_why') in REC
        won = 1.0 if x['won'] else 0.0
        base = dict(p=p, won=won, t=x['t'], mf=x.get('m_fill'), m60=x.get('m60'), side=s,
                    tp=x.get('t_place'), sw=x.get('size_why'), stw=x.get('step_why'))
        while q > 1e-9 and Q[o]:
            lot = Q[o][0]
            n = min(q, lot['rem'])
            pc = lot['p'] + p
            cls = 'RECOVERY_TAKER' if rec else ('COMP_LE96' if pc <= 0.96 + 1e-9 else 'COMP_GT96')
            out.append(dict(base, cls=cls, q=n, pc=pc))
            lot['matched'].append((n, pc))
            lot['rem'] -= n
            q -= n
            if lot['rem'] <= 1e-9:
                Q[o].pop(0)
        if q > 1e-9:
            cls = 'RECOVERY_TAKER' if rec else ('OPEN' if x.get('opening_order') else 'EXTEND')
            out.append(dict(base, cls=cls, q=q, pc=None))
            lot = dict(cls=cls, p=p, q=q, rem=q, won=won, matched=[], t=x['t'])
            Q[s].append(lot)
            lots.append(lot)
    return out, lots


def pbucket(p):
    return '%.1f-%.1f' % (min(int(p * 5), 4) / 5, min(int(p * 5), 4) / 5 + 0.2)


def tbucket(t):
    return '%03d-%03ds' % (min(int(t // 60), 4) * 60, min(int(t // 60), 4) * 60 + 60)


PW = {s: pieces(s) for s in WIN}
ALLP = [(s, x) for s in WIN for x in PW[s][0]]
tot_cost = sum(x['q'] * x['p'] for _s, x in ALLP)
tot_pnl = sum(x['q'] * (x['won'] - x['p']) for _s, x in ALLP)


def ratio_ci(per_win, n=A.boot, seed=11):
    """per_win: {slug: (num, den)} -> ratio, (lo, hi) by window-clustered bootstrap over all WIN."""
    keys = WIN
    num = [per_win.get(s, (0.0, 0.0))[0] for s in keys]
    den = [per_win.get(s, (0.0, 0.0))[1] for s in keys]
    R = sum(num) / sum(den) if sum(den) > 0 else float('nan')
    rng = random.Random(seed)
    m = len(keys)
    vals = []
    for _ in range(n):
        a = b = 0.0
        for _k in range(m):
            j = rng.randrange(m)
            a += num[j]
            b += den[j]
        if b > 0:
            vals.append(a / b)
    vals.sort()
    return R, vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals)) - 1]


def table(keyfn, title, rows_out):
    print('\n== %s' % title)
    print('  %-22s %7s %8s %6s %9s %24s %20s %20s %6s' % ('class', 'n', 'qty', '$dep', '%$', 'settled/$ [95% CI]',
                                                        'mid@fill/$ [CI]', 'mid+60s/$ [CI]', 'wins'))
    groups = collections.defaultdict(lambda: collections.defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0]))
    cnt = collections.Counter()
    qty = collections.Counter()
    for s, x in ALLP:
        k = keyfn(x)
        if k is None:
            continue
        c = x['q'] * x['p']
        g = groups[k][s]
        g[0] += x['q'] * (x['won'] - x['p'])
        g[1] += c
        if x['mf'] is not None:
            g[2] += x['q'] * (x['mf'] - x['p'])
        if x['m60'] is not None:
            g[3] += x['q'] * (x['m60'] - x['p'])
        cnt[k] += 1
        qty[k] += x['q']
    for k in sorted(groups):
        pw = groups[k]
        r, lo, hi = ratio_ci({s: (v[0], v[1]) for s, v in pw.items()})
        rm, mlo, mhi = ratio_ci({s: (v[2], v[1]) for s, v in pw.items()})
        r6, l6, h6 = ratio_ci({s: (v[3], v[1]) for s, v in pw.items()})
        dep = sum(v[1] for v in pw.values())
        pnl = sum(v[0] for v in pw.values())
        print('  %-22s %7d %8.2f %6.2f %8.1f%% %+7.1fc [%+6.1f,%+6.1f] %+6.1fc [%+5.1f,%+5.1f] %+6.1fc [%+5.1f,%+5.1f] %6d'
              % (k, cnt[k], qty[k], dep, 100 * dep / tot_cost, 100 * r, 100 * lo, 100 * hi, 100 * rm, 100 * mlo,
                 100 * mhi, 100 * r6, 100 * l6, 100 * h6, len(pw)))
        rows_out.append(dict(table=title, cls=str(k), n=cnt[k], qty=qty[k], dollars=dep, pnl=pnl,
                             settled_per_usd=r, ci=(lo, hi), mid_fill_per_usd=rm, mid_fill_ci=(mlo, mhi),
                             mid60_per_usd=r6, mid60_ci=(l6, h6), windows=len(pw)))


def lot_lens(rows_out):
    """Follow every OPEN / EXTEND lot to its end."""
    print('\n== LOT lens: what each extending dollar finally became (pair P&L split evenly per matched contract '
          'between its two legs is NOT used; the lot gets the whole pair value 1 - pc minus its partner cost, i.e. '
          'its own leg: won - p. Here we show matched fraction and the pair value it locked.)')
    print('  %-10s %8s %7s %10s %10s %14s %14s %16s' % ('class', 'lots', '$dep', 'matched%', 'pc<=.96%',
                                                       'pair $ locked', 'resid settled', 'resid $/$ resid'))
    for cls in ('OPEN', 'EXTEND', 'RECOVERY_TAKER'):
        L = [(s, l) for s in WIN for l in PW[s][1] if l['cls'] == cls]
        dep = sum(l['q'] * l['p'] for _s, l in L)
        mq = sum(n for _s, l in L for n, _pc in l['matched'])
        q = sum(l['q'] for _s, l in L)
        cheap = sum(n for _s, l in L for n, pc in l['matched'] if pc <= 0.96 + 1e-9)
        pair = sum(n * (1 - pc) for _s, l in L for n, pc in l['matched'])
        rq = sum(l['rem'] for _s, l in L)
        rdep = sum(l['rem'] * l['p'] for _s, l in L)
        rset = sum(l['rem'] * (l['won'] - l['p']) for _s, l in L)
        print('  %-10s %8d %7.2f %9.1f%% %9.1f%% %+14.4f %+14.4f %+15.1fc' % (
            cls, len(L), dep, 100 * mq / q if q else 0, 100 * cheap / q if q else 0, pair, rset,
            100 * rset / rdep if rdep else 0))
        rows_out.append(dict(table='LOT', cls=cls, lots=len(L), dollars=dep, matched_frac=mq / q if q else 0,
                             cheap_frac=cheap / q if q else 0, pair_locked=pair, resid_settled=rset,
                             resid_dollars=rdep))


def main():
    out = []
    print('population: %d windows (%d S97 + %d NAVD24), %d fills, %d pieces' % (
        len(WIN), sum(1 for s in WIN if FW[s][0]['src'] == 'S97'), sum(1 for s in WIN if FW[s][0]['src'] == 'NAVD24'),
        sum(len(FW[s]) for s in WIN), len(ALLP)))
    print('total capital deployed $%.4f, settled %+.4f -> %+.2fc per $ (per window %.4f / %+.5f)' % (
        tot_cost, tot_pnl, 100 * tot_pnl / tot_cost, tot_cost / len(WIN), tot_pnl / len(WIN)))
    table(lambda x: x['cls'], 'ROLE', out)
    table(lambda x: pbucket(x['p']), 'PRICE BUCKET (fill price)', out)
    table(lambda x: tbucket(x['t']), 'TIME IN WINDOW (fill t)', out)
    table(lambda x: (x['cls'], pbucket(x['p'])), 'ROLE x PRICE', out)
    table(lambda x: (x['cls'], tbucket(x['t'])), 'ROLE x TIME', out)
    table(lambda x: (x['cls'], 'pc<=0.90' if x['pc'] <= 0.90 + 1e-9 else ('pc<=0.96' if x['pc'] <= 0.96 + 1e-9 else
          ('pc<1.00' if x['pc'] < 1 - 1e-9 else 'pc>=1.00'))) if x['pc'] is not None else None,
          'COMPLETING parts by pair cost', out)
    table(lambda x: ('S97' if FW[_slug_of(x)][0]['src'] == 'S97' else 'NAVD24', x['cls']), 'ROLE by source', out)
    lot_lens(out)
    if A.json:
        json.dump(dict(windows=len(WIN), capital=tot_cost, settled=tot_pnl, rows=out), open(A.json, 'w'), indent=1)


_SLUG = {}
for _s, _x in ALLP:
    _SLUG[id(_x)] = _s


def _slug_of(x):
    return _SLUG[id(x)]


if __name__ == '__main__':
    main()
