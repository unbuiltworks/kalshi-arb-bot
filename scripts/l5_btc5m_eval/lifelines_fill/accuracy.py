"""Out-of-time fill-model accuracy: the CLS (controller in the loop on the logged STEP books) with the existing fill
rule sets (fill_diag.NAMED: LOW / CAL / HIGH / PESSIMISTIC) vs the same CLS with the conditional fill model
(lifelines_fill/fillmodel.py, fitted on TRAIN windows only, CLS_FILL_MODEL hook), against the ACTUAL live windows.

Split: train = current-build windows starting before 2026-12-05 12:00Z (74), test = later (48: the 12-05 1500z
campaign + NAVD24). NOTE the CLS rule sets were calibrated on all 122 windows (test included), which favours them.
Per split and model: fills/window, capital/window, per-window fill-count error (MAE, RMSE, correlation), fill timing
(share of fills on the first STEP after placement, mean lag in STEPs), and FILL-CONDITIONED COMPLETION: for every
inventory-growing fill (first leg / extension), was the heavy quantity at that moment fully paired before the end;
per-window Brier / log-loss of P(first leg completed | first leg) from the seed frequencies. net/$ is a REPLAY
counterfactual at the venue outcome, not P&L.
usage: python3 -I accuracy.py CONTROLLER_ROOT [--seeds 10] [--model fillmodel_train.json] [--json out.json]
"""
import argparse, collections, json, math, os, sys, zlib
import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'fillmodel'))
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import attempts as AT  # noqa: E402
import cls, ctl, data  # noqa: E402
import fill_diag as FD  # noqa: E402


def completion_states(seq):
    """seq: [(side, qty)] in fill order -> [(kind FIRST|EXT, completed bool)] for each inventory-growing fill:
    completed = the light side later reaches the heavy quantity held right after that fill."""
    inv = {'UP': 0.0, 'DOWN': 0.0}
    st = []
    for i, (s, q) in enumerate(seq):
        b = inv['UP'] - inv['DOWN']
        flat = inv['UP'] <= 1e-9 and inv['DOWN'] <= 1e-9
        inv[s] += q
        a = inv['UP'] - inv['DOWN']
        if abs(a) > abs(b) + 1e-9:
            heavy = 'UP' if a > 0 else 'DOWN'
            light = 'DOWN' if heavy == 'UP' else 'UP'
            target = inv[heavy]
            lq = inv[light]
            done = False
            for s2, q2 in seq[i + 1:]:
                if s2 == light:
                    lq += q2
                    if lq >= target - 1e-9:
                        done = True
                        break
            st.append(('FIRST' if flat else 'EXT', done))
    return st


def actual(WIN, FW, ATT):
    lag = collections.Counter(int(x) for x in ATT if x == x)
    per = {}
    for s in WIN:
        F = FW.get(s, [])
        cs = completion_states([(x['side'], x['q']) for x in F])
        first = [c for k, c in cs if k == 'FIRST']
        per[s] = dict(fills=len(F), capital=sum(x['q'] * x['p'] for x in F),
                      net=sum(x['q'] * ((1.0 if x['won'] else 0.0) - x['p']) for x in F),
                      states=cs, first_done=(float(first[0]) if first else None))
    return per, lag


def simulate(C, P, WIN, STEPS, UPW, seeds):
    per = {}
    lag = collections.Counter()
    for s in WIN:
        acc = dict(fills=0.0, capital=0.0, net=0.0, states=[], first=[], subs=0.0)
        for i in range(seeds):
            r = cls.simulate(C, P, P, STEPS[s], UPW[s], seed=zlib.crc32(('%s|%d' % (s, i)).encode()))
            acc['fills'] += r['fills'] / seeds
            acc['capital'] += r['capital'] / seeds
            acc['net'] += r['net'] / seeds
            acc['subs'] += r['subs'] / seeds
            for L in r.get('fill_lags', []):
                lag[min(L, 6)] += 1 / seeds
            cs = completion_states([(sd, q) for _k, _ro, sd, q, _px in r['fill_log']])
            acc['states'] += [(k, c, 1 / seeds) for k, c in cs]
            fs = [c for k, c in cs if k == 'FIRST']
            if fs:
                acc['first'].append(float(fs[0]))
        acc['p_first_done'] = (sum(acc['first']) / len(acc['first'])) if acc['first'] else None
        acc['p_any_first'] = len(acc['first']) / seeds
        per[s] = acc
    return per, lag


def summarize(keys, act, sim=None):
    a = np.array([act[s]['fills'] for s in keys], float)
    na = sum(act[s].get('attempts', 0) for s in keys)
    out = dict(windows=len(keys), actual_fills_w=float(a.mean()), actual_attempts_w=na / len(keys),
               actual_fills_per_attempt=float(a.sum() / na) if na else None,
               actual_capital_w=float(np.mean([act[s]['capital'] for s in keys])))
    cs = [(k, c) for s in keys for k, c in act[s]['states']]
    for kind in ('FIRST', 'EXT'):
        v = [c for k, c in cs if k == kind]
        out['actual_complete_%s' % kind] = (float(np.mean(v)) if v else None, len(v))
    if sim is None:
        return out
    p = np.array([sim[s]['fills'] for s in keys], float)
    cap = sum(sim[s]['capital'] for s in keys)
    ns = sum(sim[s]['subs'] for s in keys)
    out.update(pred_subs_w=ns / len(keys), pred_fills_per_sub=float(p.sum() / ns) if ns else None,
               pred_fills_w=float(p.mean()), ratio=float(p.mean() / a.mean()), mae=float(np.abs(p - a).mean()),
               rmse=float(np.sqrt(((p - a) ** 2).mean())), corr=float(np.corrcoef(p, a)[0, 1]),
               pred_capital_w=float(cap / len(keys)), replay_net_per_usd=float(sum(sim[s]['net'] for s in keys) / cap))
    for kind in ('FIRST', 'EXT'):
        w = [(c, wt) for s in keys for k, c, wt in sim[s]['states'] if k == kind]
        out['pred_complete_%s' % kind] = (float(sum(c * wt for c, wt in w) / sum(wt for _c, wt in w)) if w else None,
                                          float(sum(wt for _c, wt in w)))
    # per-window probabilistic check: P(first leg completed | first leg), windows where both have a first leg
    yy, pp = [], []
    for s in keys:
        if act[s]['first_done'] is not None and sim[s]['p_first_done'] is not None:
            yy.append(act[s]['first_done'])
            pp.append(min(max(sim[s]['p_first_done'], 0.02), 0.98))
    if yy:
        yy, pp = np.array(yy), np.array(pp)
        out['first_completion_brier'] = float(np.mean((pp - yy) ** 2))
        out['first_completion_logloss'] = float(-np.mean(yy * np.log(pp) + (1 - yy) * np.log(1 - pp)))
        out['first_completion_n'] = int(len(yy))
    return out


def lag_summary(lag):
    n = sum(lag.values())
    return dict(n=float(n), share_lag1=float(lag.get(1, 0) / n) if n else None,
                mean_lag=float(sum(k * v for k, v in lag.items()) / n) if n else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('root')
    ap.add_argument('--seeds', type=int, default=10)
    ap.add_argument('--model', default=os.path.join(AT.OUT, 'fillmodel_train.json'))
    ap.add_argument('--json')
    A = ap.parse_args()
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    split = {s: ('test' if s[-16:] >= AT.SPLIT else 'train') for s in WIN}
    keys = {sp: [s for s in WIN if split[s] == sp] for sp in ('train', 'test')}
    import pandas as pd
    att = pd.read_csv(os.path.join(AT.OUT, 'attempts.csv.gz'))
    att = att[att['current_build'] & att['outcome'].str.startswith('FILL')]
    act, _ = actual(WIN, FW, [])
    allatt = pd.read_csv(os.path.join(AT.OUT, 'attempts.csv.gz'))
    nat = allatt[allatt['current_build']].groupby('slug').size().to_dict()
    for s in WIN:
        act[s]['attempts'] = int(nat.get(s, 0))
    out = {'split': AT.SPLIT, 'windows': {k: len(v) for k, v in keys.items()}, 'actual': {}, 'models': {}}
    for sp in ('train', 'test'):
        sl = att[att['slug'].isin(keys[sp])]
        lagc = collections.Counter(min(int(x), 6) for x in sl['fill_report_lag_steps'].dropna())
        out['actual'][sp] = dict(summarize(keys[sp], act), lag=lag_summary(lagc))
    C = ctl.load(A.root)
    models = list(FD.NAMED.items()) + [('FILLMODEL', 'FM')]
    for name, M in models:
        if M == 'FM':
            FD.set_model(FD.NAMED['LOW'])          # base rules irrelevant while FM is on (taker path unchanged)
            cls.set_fill_model(A.model)
            P = ctl.params(C, **ctl.TAKER_KW)
        else:
            cls.set_fill_model(None)
            FD.set_model(M)
            P = ctl.params(C, **(ctl.TAKER_KW if M['taker'] else {}))
        sim, lag = simulate(C, P, WIN, STEPS, UPW, A.seeds)
        out['models'][name] = {}
        for sp in ('train', 'test'):
            # lags per split: rerun counts only for that split is costly; report pooled lags
            out['models'][name][sp] = summarize(keys[sp], act, sim)
        out['models'][name]['lag_all'] = lag_summary(lag)
    cls.set_fill_model(None)
    print('== fills per window, out-of-time (train < %s <= test); CLS %d seeds' % (AT.SPLIT, A.seeds))
    for sp in ('train', 'test'):
        a = out['actual'][sp]
        print('-- %s: %d windows; ACTUAL attempts/window %.2f fills/attempt %.3f fills/window %.2f capital/window %.4f; completion FIRST %.3f (n %d) EXT %.3f (n %d); '
              'first-STEP fill share %.2f' % (sp, a['windows'], a['actual_attempts_w'], a['actual_fills_per_attempt'], a['actual_fills_w'], a['actual_capital_w'],
                                              a['actual_complete_FIRST'][0], a['actual_complete_FIRST'][1],
                                              a['actual_complete_EXT'][0], a['actual_complete_EXT'][1], a['lag']['share_lag1']))
        for name in out['models']:
            m = out['models'][name][sp]
            print('   %-12s subs/w %.2f fills/sub %.3f | fills/w %.2f (x%.2f) MAE %.2f RMSE %.2f r %.2f | cap/w %.4f | complete FIRST %.3f EXT %.3f | '
                  'first-leg completion Brier %.3f logloss %.3f (n %d) | replay net/$ %+.2fc' % (
                      name, m['pred_subs_w'], m['pred_fills_per_sub'], m['pred_fills_w'], m['ratio'], m['mae'], m['rmse'], m['corr'], m['pred_capital_w'],
                      m['pred_complete_FIRST'][0], m['pred_complete_EXT'][0], m['first_completion_brier'],
                      m['first_completion_logloss'], m['first_completion_n'], 100 * m['replay_net_per_usd']))
    print('-- fill timing (all windows): share of fills on the first STEP after placement / mean lag (STEPs)')
    for name in out['models']:
        l = out['models'][name]['lag_all']
        print('   %-12s %.2f / %.2f' % (name, l['share_lag1'], l['mean_lag']))
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
