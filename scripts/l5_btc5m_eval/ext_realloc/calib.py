"""Joint-path-value tables for the extension-reallocation test, fitted on TRAIN actual fills ONLY
(pre-registration reports/l5_btc5m_extension_reallocation_preregistration_20261206.md, section 4).

FIFO lots as in the sequence lens: each fill first completes the oldest opposite lots; its unmatched remainder
opens a lot. Lot classes (AMENDMENT A, as the sequence lens): EXT = lot from a fill sized TRAJECTORY_ADD (not an opening
order, not recovery/crossing); ACQ = lot from an opening order, or opened at balance otherwise; else OTHER. Sequence value per share of a lot =
[sum matched n (1 - pair cost) + unmatched (won - p)] / lot qty. Cells: minute (0-4) x price class
(cheap < 0.40 <= mid <= 0.60 < rich); a cell with < 10 TRAIN lots takes its class's pooled mean (qty-weighted).
Completion value per completed share = TRAIN mean of (won_side - px) over completing pieces with pair cost <= 0.96.
usage: python3 -I calib.py [--json out.json]   (prints the tables; writes them for xr.py)
"""
import argparse, collections, json, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import data  # noqa: E402

OTHER = {'UP': 'DOWN', 'DOWN': 'UP'}
MIN_LOTS = 10


def pclass(p):
    return 'cheap' if p < 0.40 else ('rich' if p > 0.60 else 'mid')


def splits():
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    S97 = [s for s in WIN if SRC[s] == 'S97']
    NAV = [s for s in WIN if SRC[s] == 'NAVD24']
    return dict(FW=FW, STEPS=STEPS, WIN=WIN, UPW=UPW, TRAIN=S97[:len(S97) // 2],
                TEST=S97[len(S97) // 2:] + NAV, LATEST=NAV)


def lots_of(fills):
    Q = {'UP': [], 'DOWN': []}
    pos = {'UP': 0.0, 'DOWN': 0.0}
    lots, comp = [], []
    for x in fills:
        s, o, q, p = x['side'], OTHER[x['side']], x['q'], x['p']
        won = 1.0 if x['won'] else 0.0
        balanced = abs(pos['UP'] - pos['DOWN']) < 0.01 - 1e-12
        while q > 1e-9 and Q[o]:
            lot = Q[o][0]
            n = min(q, lot['rem'])
            pc = lot['p'] + p
            lot['matched'].append((n, pc))
            lot['rem'] -= n
            q -= n
            comp.append(dict(n=n, pc=pc, edge=won - p))
            if lot['rem'] <= 1e-9:
                Q[o].pop(0)
        if q > 1e-9:
            #: AMENDMENT A (pre-registration section 9): classes follow the sequence lens -- EXT is a lot from a fill
            #: the controller sized TRAJECTORY_ADD (not an opening order, not recovery/crossing); ACQ is a lot from
            #: an opening order or opened at balance otherwise; anything else is OTHER.
            rec = x.get('step_why') in ('RECOVERY_MAKER', 'STRADDLE_COMPLETING_CROSS')
            if not rec and not x.get('opening_order') and x.get('size_why') == 'TRAJECTORY_ADD':
                cls = 'EXT'
            elif not rec and (x.get('opening_order') or balanced):
                cls = 'ACQ'
            else:
                cls = 'OTHER'
            lot = dict(cls=cls, p=p, q=q, rem=q, won=won, matched=[], minute=min(4, int(x['t'] // 60)))
            Q[s].append(lot)
            lots.append(lot)
        pos[s] += x['q']
    for l in lots:
        l['value'] = sum(n * (1 - pc) for n, pc in l['matched']) + l['rem'] * (l['won'] - l['p'])
    return lots, comp


def fit(windows, FW):
    L, CP = [], []
    for s in windows:
        fl = sorted(FW.get(s, []), key=lambda x: x['t'])
        a, b = lots_of(fl)
        L += a
        CP += b
    tables = {}
    for cls in ('ACQ', 'EXT'):
        ls = [l for l in L if l['cls'] == cls]
        pool = {}
        for pc in ('cheap', 'mid', 'rich'):
            xs = [l for l in ls if pclass(l['p']) == pc]
            pool[pc] = (sum(l['value'] for l in xs) / sum(l['q'] for l in xs)) if xs else 0.0
        allv = sum(l['value'] for l in ls) / sum(l['q'] for l in ls) if ls else 0.0
        cells, info = {}, {}
        for m in range(5):
            for pc in ('cheap', 'mid', 'rich'):
                xs = [l for l in ls if l['minute'] == m and pclass(l['p']) == pc]
                if len(xs) >= MIN_LOTS:
                    v, src = sum(l['value'] for l in xs) / sum(l['q'] for l in xs), 'CELL'
                else:
                    v, src = (pool[pc] if any(pclass(l['p']) == pc for l in ls) else allv), 'POOLED'
                cells['%d:%s' % (m, pc)] = {'p_complete': '1', 'edge': '%.6f' % v}
                info['%d:%s' % (m, pc)] = dict(n=len(xs), src=src, value=v)
        tables[cls] = dict(continuation=cells, info=info, n_lots=len(ls), qty=sum(l['q'] for l in ls),
                           value_per_share=allv,
                           cents_per_usd=100 * sum(l['value'] for l in ls) / sum(l['q'] * l['p'] for l in ls)
                           if ls else 0.0)
    ce = [c for c in CP if c['pc'] <= 0.96 + 1e-9]
    comp_edge = sum(c['n'] * c['edge'] for c in ce) / sum(c['n'] for c in ce) if ce else 0.0
    return dict(tables=tables, completion_edge='%.6f' % comp_edge, n_completion_pieces=len(ce),
                completion_qty=sum(c['n'] for c in ce),
                lot_counts=dict(collections.Counter(l['cls'] for l in L)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', default=os.path.join(HERE, 'calib_train.json'))
    A = ap.parse_args()
    S = splits()
    out = fit(S['TRAIN'], S['FW'])
    out['train_windows'] = len(S['TRAIN'])
    print('== TRAIN (%d windows) lot counts %s' % (len(S['TRAIN']), out['lot_counts']))
    for cls, t in out['tables'].items():
        print('  %s: %d lots, qty %.2f, sequence value %+.4f per share (%+.2f c/$)'
              % (cls, t['n_lots'], t['qty'], t['value_per_share'], t['cents_per_usd']))
        for k, v in t['info'].items():
            print('     %-8s n=%3d %-6s %+.4f' % (k, v['n'], v['src'], v['value']))
    print('  completion (pair cost <= 0.96): %d pieces, qty %.2f, value per completed share %s'
          % (out['n_completion_pieces'], out['completion_qty'], out['completion_edge']))
    json.dump(out, open(A.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
