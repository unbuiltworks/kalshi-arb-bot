"""MIN-POR 2 Dec: trend-aware accumulation counterfactual on the recorded
tape (OFFLINE, SIMULATED). Fill model as the reconstruction (A1): a kept
order fills exactly as observed, a suppressed one never fills, nothing is
invented; a SMALLER order at the same price/time fills min(new qty, actual
filled); hedges capped at the counterfactual unpaired quantity (A2), with
the pair-cap sensitivity. Deeper / larger orders are UNEVALUABLE (counted).
Fair / book series = logged change points (LIVE_FAIR ~33 s, BEST_BID_QUOTE
change-logged, RN1_CANCEL fair_mid, jump_pause / FILL_MARKOUT books)."""
import sys, json, collections, csv, os
# MINPOR_SCRIPTS: the reconstruction's scripts/ (cf.py, recon.py, parse.py
# and raw.jsonl one level up; see MINPOR_20261202_RECONSTRUCTION.md). Run
# from the repository root. MINPOR_TREND_OUT: where the CSV / JSON go.
sys.path.insert(0, os.environ["MINPOR_SCRIPTS"])
sys.path.insert(0, os.getcwd())
import io, contextlib
with contextlib.redirect_stdout(io.StringIO()):
    import cf
from cf import ORD, OL, ev, D
from src import pmus_directional_alloc as DA
OUT = os.environ.get("MINPOR_TREND_OUT", "analysis/l5/sports/minpor_trend") + "/"

# ---------------------------------------------------------------- series
fair, book = [], []
for j in ev:
    k, t = j['_kind'], j['_t']
    if k == 'LIVE_FAIR' and j.get('ok') and j.get('p'):
        fair.append((t, D(j['p'])))
    elif k == 'BEST_BID_QUOTE':
        fp = (j.get('acq') or {}).get('fair_p')
        if fp:
            fair.append((t, D(fp)))
        if j.get('bid') and j.get('ask'):
            book.append((t, (D(j['bid']) + D(j['ask'])) / 2))
    elif k == 'RN1_CANCEL' and j.get('fair_mid') is not None and \
            float(j.get('fair_age_s') or 99) <= 15:
        fair.append((t, D(str(j['fair_mid']))))
    elif k == 'jump_pause':
        book.append((t, (D(j['new']['bid']) + D(j['new']['ask'])) / 2))
    elif k == 'FILL_MARKOUT':
        bb = j.get('book_before') or {}
        if bb.get('bid') and bb.get('ask'):
            book.append((t - float(bb.get('age_s') or 0),
                         (D(str(bb['bid'])) + D(str(bb['ask']))) / 2))
fair.sort(); book.sort()
H = sorted([(t, f, None) for t, f in fair] + [(t, None, b) for t, b in book],
           key=lambda x: x[0])


def state(t, side, cfg):
    return DA.trend_state([x for x in H if x[0] <= t], side, t, cfg)


def classify(cfg):
    """State at the decision that placed each order, plus -- the engine
    re-checks resting bids every pass -- the first time a block would have
    cancelled it while it rested (before its fill / end)."""
    out = {}
    times = [x[0] for x in H]
    for oid, o in OL:
        st = dict(state(o['dec_t'] if o.get('dec_t') else o['t'], o['side'],
                        cfg))
        end = o['fill']['_t'] if 'fill' in o else o['end']
        st['cancel_t'] = None
        if not st['block'] and end is not None:
            for t in times:
                if o['t'] < t <= end and state(t, o['side'], cfg)['block']:
                    st['cancel_t'] = t
                    break
        out[oid] = st
    return out


# --------------------------------------------------------------- simulate
def run(cls, mode, cap_hedge=False, edge_size=None, fresh='bound',
        hedge_sel=False, avg_R=None):
    """mode: 'actual' | 'trend'. avg_R: also the averaging-down gate
    (bound-fresh age, net >= R)."""
    pos = {'YES': D(0), 'NO': D(0)}; cost = {'YES': D(0), 'NO': D(0)}
    evs = []
    for oid, o in OL:
        evs.append((o['t'], 1, 'O', oid))
        if 'fill' in o:
            evs.append((o['fill']['_t'], 0, 'F', oid))
        if o['end'] is not None:
            evs.append((o['end'], 2, 'E', oid))
    evs.sort()
    kept, rest, series, fills, dec = {}, {}, [], [], []
    smaller = 0

    def snap(t):
        ry = sum((q * p for s, p, q in rest.values() if s == 'YES'), D(0))
        rn = sum((q * p for s, p, q in rest.values() if s == 'NO'), D(0))
        c = cost['YES'] + cost['NO']
        series.append((t, max(c + rn - pos['YES'], c + ry - pos['NO']),
                       max(c - pos['YES'], c - pos['NO'])))
    for t, _, typ, oid in evs:
        o = ORD[oid]; s = o['side']; oth = 'NO' if s == 'YES' else 'YES'
        if typ == 'O':
            avg = cost[s] / pos[s] if pos[s] > 0 else None
            avgdown = (not o['hedge']) and avg is not None and o['px'] < avg
            st = cls[oid]
            keep, q = True, o['qty']
            if mode == 'trend' and not o['hedge'] and st['block']:
                keep = False
            if mode == 'trend' and not o['hedge'] and st['cancel_t']:
                keep = False   # cancelled while resting, before its fill
            age = o['logged_age_sub']
            if age is None and fresh == 'bound':
                age = o['age_ub_sub']
            net = None if o['fair'] is None else \
                o['fair'] - o['px'] - o['fee'] - o['as']
            if keep and avg_R is not None and avgdown:
                keep = age is not None and age <= 5 and net is not None and \
                    net >= o['min_edge'] + avg_R
            if keep and mode == 'trend' and edge_size is not None and \
                    not o['hedge'] and net is not None:
                ex = net - o['min_edge']
                if age is None or age > 5:
                    nq = min(q, D('0.01'))
                else:
                    nq = DA.edge_scaled_qty(q, ex, edge_size, '0.01')
                if nq < q:
                    smaller += 1
                q = nq
            if keep and o['hedge']:
                if mode == 'trend' and hedge_sel and pos[oth] > pos[s]:
                    ho = cost[oth] / pos[oth]
                    fo = (1 - o['fair']) if o['fair'] is not None else None
                    # held side's conservative fair ~ 1 - YES hi; with the
                    # band symmetric, fair_cons(NO) = 1 - (2p - lo)
                    if o['fp'] is not None and o['fair'] is not None:
                        hi = 2 * o['fp'] - o['fair'] if s == 'YES' else None
                        fo = (1 - hi) if hi is not None else None
                    sto = state(o['t'], oth, CFG)
                    own = net is not None and net >= o['min_edge']
                    if fo is not None and fo - ho >= 0 and \
                            sto['state'] != 'unknown' and not sto['block'] \
                            and not own:
                        keep = False
                if keep and cap_hedge and pos[oth] > 0 and \
                        o['px'] + cost[oth] / pos[oth] > D('0.97') + D('1e-7'):
                    keep = False
                if keep:
                    q = min(q, max(D(0), pos[oth] - pos[s]))
            dec.append((oid, avgdown, keep, st['state'], q))
            if keep:
                kept[oid] = q
                if q > 0:
                    rest[oid] = (s, o['px'], q)
        elif typ == 'F':
            if oid in kept:
                aq = D(o['fill']['qty'])
                q = min(aq, kept[oid])
                if o['hedge']:
                    q = min(q, max(D(0), pos[oth] - pos[s]))
                if q > 0:
                    pos[s] += q; cost[s] += q * o['px']; fills.append((oid, s, o['px'], q))
                rest.pop(oid, None)
        else:
            rest.pop(oid, None)
        snap(t)
    Y, N = pos['YES'], pos['NO']
    m = min(Y, N)
    aY = cost['YES'] / Y if Y else D(0); aN = cost['NO'] / N if N else D(0)
    total = Y - cost['YES'] - cost['NO']   # YES won
    matched = m * (1 - aY - aN)
    unp = abs(Y - N) * (aN if N > Y else aY)
    return dict(total=total, pair=matched, resid=total - matched,
                fills=len(fills), Y=Y, N=N,
                max_worst=max(x[1] for x in series),
                max_worst_fills=max(x[2] for x in series), smaller=smaller,
                dec=dec, fl=fills)


CFG = dict(DA.TREND_DEFAULTS)
if __name__ == '__main__':
    res = {}
    cls = classify(CFG)
    # ---- class counts
    ad = run(cls, 'actual')
    counts = collections.Counter(); fcounts = collections.Counter()
    filled = {f[0] for f in ad['fl']}
    rows = []
    for oid, avgdown, keep, st, q in ad['dec']:
        o = ORD[oid]
        c = cls[oid]
        cat = 'hedge' if o['hedge'] else ('avgdown' if avgdown else 'open/ext>=avg')
        counts[(cat, st)] += 1
        if c['cancel_t'] is not None and not o['hedge']:
            counts[(cat, st + '+cancelled_while_resting')] += 1
        if oid in filled:
            fcounts[(cat, st)] += 1
        rows.append(dict(oid=oid, t=o['ts'][11:19], side=o['side'],
                         px=str(o['px']), cat=cat, state=st,
                         cancelled_resting=c['cancel_t'] is not None,
                         fair_d=c['fair_d'], book_d=c['book_d'],
                         stable=c['stable'], span=c['span_s'],
                         filled=oid in filled))
    with open(OUT + 'minpor_trend_orders.csv', 'w') as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    print('orders by (class, trend state) [filled]:')
    for k in sorted(counts):
        print('  %-14s %-22s %3d  [%d filled]' % (k[0], k[1], counts[k], fcounts[k]))
    print('fair samples', len(fair), 'book samples', len(book))
    V = collections.OrderedDict()
    V['actual'] = lambda c: run(c, 'actual')
    V['avg-down gate bound R=0.01 (ref)'] = lambda c: run(c, 'actual', avg_R=D('0.01'))
    V['trend'] = lambda c: run(c, 'trend')
    V['trend + pair-cap hedge sens.'] = lambda c: run(c, 'trend', cap_hedge=True)
    V['trend + edge size 0.02 (bound age)'] = lambda c: run(c, 'trend', edge_size='0.02')
    V['trend + edge size 0.02 (logged age only)'] = lambda c: run(c, 'trend', edge_size='0.02', fresh='logged')
    V['trend + selective hedge'] = lambda c: run(c, 'trend', hedge_sel=True)
    V['trend + avg-down gate R=0.01'] = lambda c: run(c, 'trend', avg_R=D('0.01'))
    V['actual, pair-cap hedge sens.'] = lambda c: run(c, 'actual', cap_hedge=True)
    print('\n| variant | settled | pair | residual | fills | YES/NO | max worst (fills) | max worst (+resting) | smaller orders |')
    print('|---|---|---|---|---|---|---|---|---|')
    for nm, fn in V.items():
        r = fn(cls)
        res[nm] = {k: (str(v) if isinstance(v, D) else v) for k, v in r.items() if k not in ('dec', 'fl')}
        print('| %s | %+.4f | %+.4f | %+.4f | %d | %s / %s | %.4f | %.4f | %d |' % (
            nm, r['total'], r['pair'], r['resid'], r['fills'], r['Y'], r['N'],
            r['max_worst_fills'], r['max_worst'], r['smaller']))
    print('\nsensitivity (trend only): window / fair_move / stable_s')
    print('| window s | fair move | stable s | blocked NO adds | blocked avg-down | settled | pair | residual | fills | max worst (+resting) |')
    print('|---|---|---|---|---|---|---|---|---|---|')
    sens = []
    for w in (60, 120, 180, 300):
        for fm in ('0.01', '0.02', '0.03'):
            for ss in (30, 60):
                cfg = dict(CFG, window_s=float(w), min_span_s=min(60.0, w / 2),
                           fair_move=fm, stable_s=float(ss))
                c = classify(cfg)
                r = run(c, 'trend')
                nb = sum(1 for oid, o in OL if not o['hedge'] and
                         (c[oid]['block'] or c[oid]['cancel_t']))
                na = sum(1 for oid, avd, k, st, q in ad['dec'] if avd and
                         (c[oid]['block'] or c[oid]['cancel_t']))
                sens.append(dict(w=w, fm=fm, ss=ss, blocked=nb, blocked_avg=na, total=str(r['total'])))
                print('| %d | %s | %d | %d | %d | %+.4f | %+.4f | %+.4f | %d | %.4f |' % (
                    w, fm, ss, nb, na, r['total'], r['pair'], r['resid'], r['fills'], r['max_worst']))
    json.dump(dict(variants=res, sens=sens,
                   counts={'%s|%s' % k: v for k, v in counts.items()},
                   filled_counts={'%s|%s' % k: v for k, v in fcounts.items()}),
              open(OUT + 'minpor_trend_result.json', 'w'), indent=1)
