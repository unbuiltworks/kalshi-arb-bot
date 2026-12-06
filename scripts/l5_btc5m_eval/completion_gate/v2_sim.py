"""BTC5m completion-gate v2: the frozen value-policy arms in the controller-in-the-loop simulator (SIMULATED).

Pre-registration: reports/l5_btc5m_completion_gate_v2_preregistration_20261206.md (this file is frozen with it).
Arms (overlays on the release controller's decision via cls.simulate(policy=...)):
  C   control (the controller unchanged);
  B   block: an EXTEND candidate with V < 0 is not placed this step (WAIT);
  S   value-tiered size: every OPEN / EXTEND candidate's qty x {0 if V<0, 0.5 if V<v_lo, 1 if V<v_hi, 1.5} with the
      tier cut points of its kind; an up-size that would breach a cap (side $0.30, unmatched $0.10, worst-case
      window loss $0.20, all counted with every resting order assumed filled) keeps the controller's qty;
  RS  same-volume random allocation: the same multipliers drawn at random with S's train tier frequencies
      (1/3 each; P(0) = rho = 0), same caps, own RNG (common random numbers for the fill draws are kept).
V per share = P_fill * (P_c * (1 - x - c) + (1 - P_c) * (m_h - x - AS)), decision-time inputs only
(v2_fit.value). Candidates: maker BUY, reason not recovery/completion, window flat (OPEN) or the order's side
holding >= the other (EXTEND). Fill model: CLS_FILL_MODEL = lifelines fillmodel_train.json (train-only).
Metrics per window (mean over seeds): settled net, matched-pair profit, residual, matched contracts, capital.
usage: python3 -I v2_sim.py CONTROLLER_TREE MODEL.json --windows {all,train,test,new:<list>} [--seeds 5] [--json]
"""
import argparse, json, math, os, random, sys, zlib
from decimal import Decimal as D
import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import cls, ctl, data  # noqa: E402
import v2_fit as V2  # noqa: E402

SIDE_CAP, UNMATCHED_CAP, LOSS_CAP = 0.30, 0.10, 0.20
MULTS = (0.5, 1.0, 1.5)
ARMS = ('C', 'B', 'S', 'RS')


def caps_ok(side, x, q, pos, cost, rest):
    oth = 'DOWN' if side == 'UP' else 'UP'
    rq = {s: sum(o['qty'] for o in rest if o['side'] == s) for s in ('UP', 'DOWN')}
    rn = {s: sum(o['qty'] * o['px'] for o in rest if o['side'] == s) for s in ('UP', 'DOWN')}
    if cost[side] + rn[side] + q * x > SIDE_CAP + 1e-12:
        return False
    q_side = pos[side] + rq[side] + q
    avg = (cost[side] + rn[side] + q * x) / q_side
    if (q_side - pos[oth] - rq[oth]) * max(avg, x) > UNMATCHED_CAP + 1e-12:
        return False
    tot = cost['UP'] + cost['DOWN'] + rn['UP'] + rn['DOWN'] + q * x
    qq = {s: pos[s] + rq[s] for s in ('UP', 'DOWN')}
    qq[side] += q
    return tot - min(qq.values()) <= LOSS_CAP + 1e-12


def make_policy(model, arm, seed, stats):
    rng = random.Random(seed ^ 0x5EED)

    def pol(out, ctx):
        if arm == 'C':
            return out
        pos, cost, rest, book, bid, ask = ctx['pos'], ctx['cost'], ctx['rest'], ctx['book'], ctx['bid'], ctx['ask']
        inv = {'UP': 0.0, 'DOWN': 0.0}
        grows = 0
        for _k, _role, s, q, _p in ctx['fill_log']:
            b = inv['UP'] - inv['DOWN']
            inv[s] += q
            grows += abs(inv['UP'] - inv['DOWN']) > abs(b) + 1e-9
        orders = []
        for o in out['orders']:
            side = o.get('side')
            oth = 'DOWN' if side == 'UP' else 'UP'
            cand = (o.get('op', 'PLACE') == 'PLACE' and o.get('intent', 'BUY') == 'BUY'
                    and o.get('post_only', True) is True
                    and o.get('reason') not in ('STRADDLE_RECOVERY', 'STRADDLE_COMPLETION')
                    and side in ('UP', 'DOWN') and (ctx['flat'] or pos[side] >= pos[oth] - 1e-12))
            if not cand:
                orders.append(o)
                continue
            x, q = float(o['price']), float(o['qty'])
            ob, oa = cls.own(bid, ask, side)
            touch = data.f(book.get('bid_shares') if side == 'UP' else book.get('ask_shares'))
            v = V2.value(model, side, x, q, pos[side], cost[side], pos[oth], ob, oa, ctx['t'], grows, touch)[0]
            ext = not ctx['flat']
            stats['cand_' + ('EXT' if ext else 'OPEN')] += 1
            lo, hi = (model['v_lo'], model['v_hi']) if ext else (model['v_lo_open'], model['v_hi_open'])
            if arm == 'B':
                if ext and v < 0:
                    stats['blocked'] += 1
                    continue
                orders.append(o)
                continue
            if arm == 'S':
                m = 0.0 if v < 0 else (0.5 if v < lo else (1.0 if v < hi else 1.5))
            else:
                m = 0.0 if rng.random() < model['rho_block'] else MULTS[rng.randrange(3)]
            if m == 0.0:
                stats['blocked'] += 1
                continue
            q2 = math.floor(q * m / 0.01 + 1e-9) * 0.01
            q2 = max(q2, 0.01)
            if m > 1 and not caps_ok(side, x, q2, pos, cost, rest):
                q2 = q
                stats['upsize_capped'] += 1
            stats['m_%.1f' % m] += 1
            orders.append(dict(o, qty=D('%.2f' % q2)))
        return dict(out, orders=orders)
    return pol


def main():
    import collections
    ap = argparse.ArgumentParser()
    ap.add_argument('tree')
    ap.add_argument('model')
    ap.add_argument('--windows', default='all')
    ap.add_argument('--seeds', type=int, default=5)
    ap.add_argument('--fill-model', default=os.path.join(HERE, '..', '..', '..', 'reports', 'evidence',
                                                       'btc5m_lifelines_20261206', 'fillmodel_train.json'))
    ap.add_argument('--json')
    A = ap.parse_args()
    model = json.load(open(A.model))
    cls.set_fill_model(A.fill_model)
    C = ctl.load(A.tree)
    P = ctl.params(C, **ctl.TAKER_KW)
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    if A.windows == 'train':
        WIN = [s for s in WIN if s[-16:] < V2.SPLIT]
    elif A.windows == 'test':
        WIN = [s for s in WIN if s[-16:] >= V2.SPLIT]
    elif A.windows.startswith('new:'):
        WIN = [s for s in WIN if s in set(A.windows[4:].split(','))]
    res = {a: {} for a in ARMS}
    stats = {a: collections.Counter() for a in ARMS}
    for s in WIN:
        for a in ARMS:
            acc = np.zeros(5)
            for i in range(A.seeds):
                seed = zlib.crc32(('%s|%d' % (s, i)).encode())
                r = cls.simulate(C, P, P, STEPS[s], UPW[s], seed=seed, policy=make_policy(model, a, seed, stats[a]))
                acc += np.array([r['net'], r['matched'], r['residual'] - r['fees'], r['mq'], r['capital']])
            res[a][s] = acc / A.seeds
    keys = ('net', 'matched_pair', 'residual', 'matched_contracts', 'capital')
    out = dict(windows=len(WIN), seeds=A.seeds, arms={}, stats={a: dict(v) for a, v in stats.items()})
    rng = np.random.default_rng(20261206)
    idx = [rng.integers(0, len(WIN), len(WIN)) for _ in range(4000)]
    print('== v2 value arms, SIMULATED (CLS + train-only fill model), %d windows x %d seeds, window set %s' % (
        len(WIN), A.seeds, A.windows))
    for a in ARMS:
        M = np.array([res[a][s] for s in WIN])
        tot = M.sum(axis=0)
        cell = {k: float(v) for k, v in zip(keys, tot)}
        cell['net_per_usd'] = float(tot[0] / tot[4]) if tot[4] else None
        if a != 'C':
            Mc = np.array([res['C'][s] for s in WIN])
            for ref, Mr in (('C', Mc),) + ((('RS', np.array([res['RS'][s] for s in WIN])),) if a == 'S' else ()):
                Dl = M - Mr
                d = {}
                for j, k in enumerate(keys):
                    bs = [Dl[ix, j].sum() for ix in idx]
                    d[k] = [float(Dl[:, j].sum()), float(np.nanquantile(bs, .025)), float(np.nanquantile(bs, .975))]
                bs = [M[ix, 0].sum() / M[ix, 4].sum() - Mr[ix, 0].sum() / Mr[ix, 4].sum() for ix in idx]
                d['net_per_usd'] = [cell['net_per_usd'] - float(Mr[:, 0].sum() / Mr[:, 4].sum()),
                                    float(np.nanquantile(bs, .025)), float(np.nanquantile(bs, .975))]
                cell['minus_' + ref] = d
        out['arms'][a] = cell
        print('  %-3s net %+.4f  pair %+.4f  resid %+.4f  matched ct %.3f  capital %.3f  net/$ %+.2fc' % (
            a, cell['net'], cell['matched_pair'], cell['residual'], cell['matched_contracts'], cell['capital'],
            100 * cell['net_per_usd']))
        for ref in ('C', 'RS'):
            d = cell.get('minus_' + ref)
            if d:
                print('      minus %-2s: net %+.4f [%+.4f,%+.4f]  pair %+.4f [%+.4f,%+.4f]  resid %+.4f [%+.4f,%+.4f]  '
                      'matched ct %+.3f [%+.3f,%+.3f]  capital %+.3f  net/$ %+.2fc [%+.2f,%+.2f]' % (
                          ref, *d['net'], *d['matched_pair'], *d['residual'], *d['matched_contracts'], d['capital'][0],
                          100 * d['net_per_usd'][0], 100 * d['net_per_usd'][1], 100 * d['net_per_usd'][2]))
        print('      overlay stats %s' % dict(stats[a]))
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
