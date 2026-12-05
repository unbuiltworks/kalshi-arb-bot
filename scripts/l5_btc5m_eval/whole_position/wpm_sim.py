"""BTC5m whole-position dynamic management: step-by-step counterfactual trajectory simulator.

Pre-registration: reports/l5_btc5m_whole_position_dynamic_preregistration_20261205.md (committed before any
outcome). REPLAY only: nothing here is shadow, live or realized.

Each current-build window is replayed STEP by STEP from the logged state (book with displayed sizes, our
venue-confirmed fills at the STEP that reported them, the venue outcome). A policy adds ONE overlay order (or
one taker fill) per decision step on top of the logged controller. The decisions are made by the RELEASE's
own engines, imported read-only from the release checkout (no bytecode written):
  pmus_l5_payoff.state / buy_plan      (payoff engine: J = q*e + risk*min(outcomes))
  l5_action_value.evaluate             (action evaluator: best / best_guarantee)

Divergence bounds (the controller's reaction to a changed position is not observable):
  COUPLED   logged completing parts shrink by as much as the counterfactual deficit (net of the overlay's
            working quantity on that side) is smaller than the actual one; extending parts kept  [primary]
  ADDITIVE  every logged fill kept
  FREEZE    no logged fill after the first overlay fill
Maker fills of overlay orders: CONSERVATIVE = a later STEP's side ask strictly below our price (traded through);
OPTIMISTIC = ask <= our price (queue ignored). Taker: ask + 1 tick, <= 0.75 x displayed size, <= $0.10,
fee k*p*(1-p)*q. Cancel->ack is 0.17 s median / 0.30 s p99 (cancel_lat.py) against ~5.5 s steps: an order
replaced at step k+1 is fillable through the k+1 snapshot and not after.

usage: python3 -I wpm_sim.py [--release /home/user/wt-navd] [--seeds 200] [--boot 5000] [--json out.json]
"""
import argparse, collections, csv, gzip, json, os, pickle, random, sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
EVD = os.path.join(ROOT, 'reports', 'evidence', 'residual_paths_20261205')
ap = argparse.ArgumentParser()
ap.add_argument('--release', default='/home/user/wt-navd')
ap.add_argument('--seeds', type=int, default=200)
ap.add_argument('--boot', type=int, default=5000)
ap.add_argument('--json', default=None)
ap.add_argument('--quick', action='store_true', help='skip controls/sensitivities (smoke test)')
A = ap.parse_args()
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(A.release, 'src'))
import pmus_l5_payoff as PO          # noqa: E402  (release, read-only)
import l5_action_value as AV         # noqa: E402  (release, read-only)

TICK = 0.01
T_END = 270.0
PER_DAY = 288
LIM = dict(side_cap=0.30, window_loss=0.20, taker_max_usd=0.10, unmatched_cap=0.10)
f = lambda v: float(v) if v not in ('', None, 'None') else None
OTHER = {'UP': 'DOWN', 'DOWN': 'UP'}

# ---------------------------------------------------------------- data
F = pickle.load(gzip.open(os.path.join(EVD, 'fills131.pkl.gz'), 'rb'))
FW = collections.defaultdict(list)
for x in F:
    FW[x['slug']].append(x)
for k in FW:
    FW[k].sort(key=lambda x: x['i'])
STEPS = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(os.path.join(EVD, 'steps_131.csv.gz'), 'rt')):
    if r['why'] == 'SYNTHETIC_VENUE_FINAL' or f(r['t']) is None:
        continue
    STEPS[r['slug']].append(r)
for k in STEPS:
    STEPS[k].sort(key=lambda r: f(r['t']))
WIN = sorted(s for s in FW if s[-16:] >= '2026-12-04-1405z')
UPW = {s: (FW[s][0]['won'] if FW[s][0]['side'] == 'UP' else not FW[s][0]['won']) for s in WIN}
H1 = set(WIN[:48])
FRESH = set(s for s in WIN if '2026-12-05' in s)


def book(r):
    b, a = f(r['bid']), f(r['ask'])
    if b is None or a is None or not (0 < b < a < 1) or r['armed'] != 'True':
        return None
    return dict(bid=b, ask=a, bs=f(r['bid_shares']) or 0.0, as_=f(r['ask_shares']) or 0.0)


def side_quote(bk, s):
    """(bid, ask, ask_size, mid) of side s from the UP book."""
    if s == 'UP':
        return bk['bid'], bk['ask'], bk['as_'], (bk['bid'] + bk['ask']) / 2
    return round(1 - bk['ask'], 6), round(1 - bk['bid'], 6), bk['bs'], 1 - (bk['bid'] + bk['ask']) / 2


def fl2(x):
    return int(round(x * 100 + 1e-9) // 1) / 100 if x > 0 else 0.0


def floor2(x):
    return int(x * 100 + 1e-9) / 100 if x > 0 else 0.0

# ---------------------------------------------------------------- state helpers


class Pos:
    def __init__(s):
        s.q = {'UP': 0.0, 'DOWN': 0.0}
        s.c = {'UP': 0.0, 'DOWN': 0.0}
        s.fee = 0.0
        s.fills = []            # (side, q, unit cost incl fee, kind)
        s.ov = []               # overlay fills: (side, q, unit cost incl fee, side mid at the step)
        s.ext_dropped = 0.0     # extending contracts removed by a resize rule or a forced drop

    def add(s, side, q, px, fee=0.0, kind='LOG'):
        if q <= 1e-9:
            return
        s.q[side] += q
        s.c[side] += q * px + fee
        s.fee += fee
        s.fills.append((side, q, px + (fee / q if q else 0), kind))

    def payoffs(s):
        c = s.c['UP'] + s.c['DOWN']
        return s.q['UP'] - c, s.q['DOWN'] - c

    def worst(s):
        return min(s.payoffs())

    def short(s):
        a, b = s.payoffs()
        if abs(a - b) < 1e-12:
            return None
        return 'UP' if a < b else 'DOWN'

    def gap(s):
        return abs(s.q['UP'] - s.q['DOWN'])

    def decs(s):
        pos = {'YES': D(str(round(s.q['UP'], 6))), 'NO': D(str(round(s.q['DOWN'], 6)))}
        cost = {'YES': D(str(round(s.c['UP'], 8))), 'NO': D(str(round(s.c['DOWN'], 8)))}
        return pos, cost


def taker_fee(k, p, q):
    return k * p * (1 - p) * q


def metrics(P, up):
    qu, qd = P.q['UP'], P.q['DOWN']
    settled = (qu if up else qd) - P.c['UP'] - P.c['DOWN']
    mq = min(qu, qd)
    au = P.c['UP'] / qu if qu > 1e-12 else 0.0
    ad = P.c['DOWN'] / qd if qd > 1e-12 else 0.0
    matched = mq * (1 - au - ad) if mq > 1e-12 else 0.0
    # FIFO pairs completed above $1
    Q = {'UP': [], 'DOWN': []}
    above = 0.0
    for s, q, p, _k in P.fills:
        o = OTHER[s]
        while q > 1e-9 and Q[o]:
            t = min(q, Q[o][0][0])
            if Q[o][0][1] + p >= 1 - 1e-9:
                above += t * (1 - Q[o][0][1] - p)
            Q[o][0][0] -= t
            q -= t
            if Q[o][0][0] <= 1e-9:
                Q[o].pop(0)
        if q > 1e-9:
            Q[s].append([q, p])
    return dict(settled=settled, matched=matched, residual=settled - matched, above1=above, fees=P.fee,
                contracts=qu + qd, matched_q=mq, capital=P.c['UP'] + P.c['DOWN'],
                ov_q=sum(q for _s, q, _p, k in P.fills if k != 'LOG'),
                ov_n=sum(1 for *_x, k in P.fills if k != 'LOG'),
                # mechanism: the overlay legs' own settled value and their value at the step's mid
                ov_settled=sum(q * ((1.0 if (s == 'UP') == up else 0.0) - c) for s, q, c, _m in P.ov),
                ov_ev_mid=sum(q * (m - c) for s, q, c, m in P.ov),
                ext_dropped=P.ext_dropped)

# ---------------------------------------------------------------- policies
# A policy is called at each decision step: pol(ctx) -> list of actions
#   ('TAKER', side, qty)  |  ('MAKER', side, price, qty)  |  ('CANCEL',)  |  None (keep as is)

PAYOFF_CFG = {'risk': D('0.25'), 'open_risk': D('0'), 'keep': D('0.5'), 'hedge_max_cost': D('0.05'),
              'min_gain': D('0')}


def taker_room(ctx, side, px):
    P, bk = ctx['P'], ctx['bk']
    _b, _a, asz, _m = side_quote(bk, side)
    lim = min(0.75 * asz, LIM['taker_max_usd'] / px, max(0.0, (LIM['side_cap'] - P.c[side])) / px)
    return floor2(lim)


def maxworst_qty(P, side, px, fk, top):
    best_q, best_w = 0.0, P.worst()
    n = int(round(top * 100))
    for i in range(1, n + 1):
        q = i / 100
        fee = taker_fee(fk, px, q)
        a, b = P.payoffs()
        dc = q * px + fee
        a2, b2 = a - dc + (q if side == 'UP' else 0), b - dc + (q if side == 'DOWN' else 0)
        w = min(a2, b2)
        if w > best_w + 1e-12 and w >= -LIM['window_loss']:
            best_q, best_w = q, w
    return best_q


def pol_P1(ctx):
    """Escape hatch (registered 12-04): first step with mark at mid <= -0.01, max-worst taker hedge, once."""
    st = ctx['mem']
    if st.get('done'):
        return None
    P, bk = ctx['P'], ctx['bk']
    a, b = P.payoffs()
    mu = (bk['bid'] + bk['ask']) / 2
    mark = mu * a + (1 - mu) * b
    if mark > -0.01:
        return None
    st['done'] = True
    s = P.short()
    if s is None:
        return None
    _bd, ask, _sz, _m = side_quote(bk, s)
    px = round(ask + TICK, 2)
    if px >= 1:
        return None
    q = maxworst_qty(P, s, px, ctx['fk'], taker_room(ctx, s, px))
    return [('TAKER', s, q)] if q >= 0.01 else None


def pol_P2(ctx):
    """Payoff engine taker hedge every step: buy_plan on the short side at ask + tick."""
    P, bk, fk = ctx['P'], ctx['bk'], ctx['fk']
    s = P.short()
    if s is None or P.gap() < 0.01:
        return None
    _bd, ask, _sz, mid = side_quote(bk, s)
    px = round(ask + TICK, 2)
    if px >= 1:
        return None
    top = taker_room(ctx, s, px)
    if top < 0.01:
        return None
    pos, cost = P.decs()
    fee_ps = fk * px * (1 - px)
    side = 'YES' if s == 'UP' else 'NO'
    r = PO.buy_plan(pos, cost, side, D(str(px)), D(str(top)), D(str(round(mid - px - fee_ps, 8))), PAYOFF_CFG,
                    fee_fn=lambda p, q: D(str(fk)) * p * (1 - p) * q)
    ctx['mem'].setdefault('why', collections.Counter())[r['why']] += 1
    q = float(r['qty'] or 0)
    return [('TAKER', s, q)] if q >= 0.01 else None


EVAL_MODEL = {'risk_tiebreak': True, 'guarantee_ev_tolerance': '0'}


def pol_P3(ctx):
    """Evaluator maker hedge every step: best if not HOLD, else best_guarantee (risk tiebreak, tol 0)."""
    P, bk = ctx['P'], ctx['bk']
    inv = {'UP': (D(str(round(P.q['UP'], 6))), D(str(round(P.c['UP'], 8)))),
           'DOWN': (D(str(round(P.q['DOWN'], 6))), D(str(round(P.c['DOWN'], 8))))}
    out = AV.evaluate(inv=inv, book={'bid': str(bk['bid']), 'ask': str(bk['ask']),
                                     'bid_shares': str(bk['bs']), 'ask_shares': str(bk['as_'])},
                      working=[], t=ctx['t'],
                      limits={'side_cap_usd': '0.30', 'unmatched_cap_usd': '0.10', 'window_loss_usd': '0.20'},
                      model=EVAL_MODEL)
    best = out.get('best') or {}
    ctx['mem'].setdefault('why', collections.Counter())[best.get('kind', 'NONE') + ':' +
                                                         str(best.get('chosen_for', ''))] += 1
    if best.get('kind') == 'MAKER':
        return [('MAKER', best['side'], float(best['price']), float(best['qty']))]
    if best.get('kind') == 'TAKER':
        return [('TAKER', best['side'], float(best['qty']))]
    return [('CANCEL',)]


def p4_resize(P, x, comp, ext):
    """Payoff-engine sizing of a logged fill's extending part (edge 0, risk 0.25); openings kept."""
    if ext <= 1e-9 or x.get('opening_order'):
        return ext
    pos, cost = P.decs()
    side = 'YES' if x['side'] == 'UP' else 'NO'
    pos, cost = PO.after_buy(pos, cost, side, D(str(x['p'])), D(str(round(comp, 6))))
    r = PO.buy_plan(pos, cost, side, D(str(x['p'])), D(str(round(ext, 6))), D('0'),
                    {'risk': D('0.25'), 'open_risk': D('0'), 'keep': D('0.5'), 'hedge_max_cost': D('0'),
                     'min_gain': D('0')})
    return min(ext, float(r['qty'] or 0))

# ---------------------------------------------------------------- simulator


def simulate(slug, pol=None, coupling='COUPLED', fill='CONS', fk=0.11, lat='NOW', resize=None,
             forced_drop=None, cands_out=None):
    up = UPW[slug]
    steps = STEPS[slug]
    tix = {f(r['t']): k for k, r in enumerate(steps)}
    by_step = collections.defaultdict(list)
    late = []
    for x in FW[slug]:
        k = tix.get(x['t'])
        (by_step[k].append(x) if k is not None else late.append(x))
    P = Pos()
    work = None            # overlay working order: dict(side, price, qty, k)
    mem = {}
    frozen = False
    first_seen = False

    def log_fill(x):
        nonlocal frozen
        if coupling == 'FREEZE' and frozen:
            return
        s, o, q = x['side'], OTHER[x['side']], x['q']
        imb = x['imb_before']
        d0 = max(0.0, -imb if s == 'UP' else imb)
        comp = min(q, d0)
        ext = round(q - comp, 6)
        if coupling == 'COUPLED':
            d1 = max(0.0, P.q[o] - P.q[s])
            if work and work['side'] == s:
                d1 = max(0.0, d1 - work['qty'])
            comp = max(0.0, round(comp - max(0.0, d0 - d1), 6))
            # a completing part never overshoots the counterfactual balance into new excess
        if resize is not None:
            ext2 = resize(P, x, comp, ext)
            if cands_out is not None and ext > 1e-9 and not x.get('opening_order'):
                cands_out.append((x['i'], ext))
            P.ext_dropped += max(0.0, ext - ext2)
            ext = ext2
        if forced_drop is not None and ext > 1e-9:
            if cands_out is not None and not x.get('opening_order'):
                cands_out.append((x['i'], ext))
            e2 = max(0.0, round(ext - forced_drop.get(x['i'], 0.0), 6))
            P.ext_dropped += ext - e2
            ext = e2
        P.add(s, comp + ext, x['p'])

    for k, r in enumerate(steps):
        t = f(r['t'])
        for x in by_step.get(k, []):
            log_fill(x)
            first_seen = True
        bk = book(r)
        # overlay maker fill: traded through since placement
        if work is not None and bk is not None and k > work['k']:
            _b, ask, _sz, _m = side_quote(bk, work['side'])
            hit = ask < work['price'] - 1e-9 if fill == 'CONS' else ask <= work['price'] + 1e-9
            if hit:
                P.add(work['side'], work['qty'], work['price'], 0.0, 'OV_MAKER')
                P.ov.append((work['side'], work['qty'], work['price'], side_quote(bk, work['side'])[3]))
                mem['maker_fills'] = mem.get('maker_fills', 0) + 1
                work = None
                frozen = True
        if t >= T_END:
            work = None
            continue
        if pol is None or bk is None or not first_seen or P.q['UP'] + P.q['DOWN'] <= 1e-9:
            continue
        acts = pol(dict(P=P, bk=bk, t=t, k=k, fk=fk, mem=mem, work=work, steps=steps))
        for a in acts or ():
            if a[0] == 'CANCEL':
                if work is not None:
                    mem['cancels'] = mem.get('cancels', 0) + 1
                work = None
            elif a[0] == 'MAKER':
                _, s, px, q = a
                q = floor2(min(q, max(0.0, LIM['side_cap'] - P.c[s]) / px))
                if q < 0.01:
                    work = None
                    continue
                bid, ask, _sz, _m = side_quote(bk, s)
                if px >= ask - 1e-9:          # post-only would cross: venue rejects
                    work = None
                    continue
                if work and work['side'] == s and abs(work['price'] - px) < 1e-9 and abs(work['qty'] - q) < 1e-9:
                    continue                  # decision unchanged: keep the order (and its queue place)
                mem['places'] = mem.get('places', 0) + 1
                if work is not None:
                    mem['replaces'] = mem.get('replaces', 0) + 1
                work = dict(side=s, price=px, qty=q, k=k)
            elif a[0] == 'TAKER':
                _, s, q = a
                _b, ask, _sz, _m = side_quote(bk, s)
                px = round(ask + TICK, 2)
                if lat == 'PESS' and k + 1 < len(steps):
                    bk2 = book(steps[k + 1])
                    if bk2 is not None:
                        px = round(max(ask, side_quote(bk2, s)[1]) + TICK, 2)
                if px >= 1 or q < 0.01:
                    continue
                q = min(q, floor2(max(0.0, LIM['side_cap'] - P.c[s]) / px))
                if q < 0.01:
                    continue
                P.add(s, q, px, taker_fee(fk, px, q), 'OV_TAKER')
                P.ov.append((s, q, px + taker_fee(fk, px, 1.0), side_quote(bk, s)[3]))
                frozen = True
    for x in late:
        log_fill(x)
    m = metrics(P, up)
    m['mem'] = mem
    return m

# ---------------------------------------------------------------- random-timing controls


def control_policy(form, qtys, rng, steps_elig):
    """Same number of hedge fills with the same quantities, at uniformly random eligible steps."""
    starts = sorted(rng.sample(steps_elig, min(len(qtys), len(steps_elig)))) if steps_elig else []
    plan = list(zip(starts, qtys))

    def pol(ctx):
        st = ctx['mem']
        P = ctx['P']
        # MAKER: an episode ends with its fill, so episodes done = overlay fills so far; TAKER: counted here
        i = sum(1 for *_x, kk in P.fills if kk != 'LOG') if form == 'MAKER' else st.get('i', 0)
        idle = [('CANCEL',)] if form == 'MAKER' else None
        if i >= len(plan) or ctx['k'] < plan[i][0]:
            return idle
        s = P.short()
        if s is None or P.gap() < 0.01:
            return idle                       # defer until there is excess
        q = floor2(min(plan[i][1], P.gap()))
        if q < 0.01:
            return idle
        if form == 'TAKER':
            _b, ask, _sz, _m = side_quote(ctx['bk'], s)
            px = round(ask + TICK, 2)
            if px >= 1:
                return None
            q = min(q, taker_room(ctx, s, px))
            if q < 0.01:
                return None
            st['i'] = i + 1
            return [('TAKER', s, q)]
        bid, _a, _sz, _m = side_quote(ctx['bk'], s)
        return [('MAKER', s, bid, q)]
    return pol


def eligible_steps(slug):
    out, seen = [], False
    tset = set(x['t'] for x in FW[slug])
    for k, r in enumerate(STEPS[slug]):
        t = f(r['t'])
        if t in tset:
            seen = True
        if seen and t < T_END and book(r) is not None:
            out.append(k)
    return out

# ---------------------------------------------------------------- stats


def boot_ci(d, n, seed=7):
    rng = random.Random(seed)
    m = len(d)
    vals = sorted(sum(d[rng.randrange(m)] for _ in range(m)) / m for _ in range(n))
    return vals[int(0.025 * n)], vals[int(0.975 * n) - 1]


KEYS = ('settled', 'matched', 'residual', 'above1', 'fees', 'contracts', 'matched_q', 'capital', 'ov_q', 'ov_n')


def run_all(**kw):
    return {s: simulate(s, **kw) for s in WIN}


def summarize(name, base, res, boot=A.boot, wins=None):
    wins = wins or WIN
    row = dict(policy=name, n=len(wins))
    for key in ('settled', 'matched', 'residual', 'above1', 'fees'):
        d = [res[s][key] - base[s][key] for s in wins]
        mu = sum(d) / len(d)
        lo, hi = boot_ci(d, boot)
        row['d_' + key] = (mu * PER_DAY, lo * PER_DAY, hi * PER_DAY)
        row[key] = sum(res[s][key] for s in wins) / len(wins) * PER_DAY
        for hn, hs in (('H1', [s for s in wins if s in H1]), ('H2', [s for s in wins if s not in H1])):
            if hs:
                row['d_%s_%s' % (key, hn)] = sum(res[s][key] - base[s][key] for s in hs) / len(hs) * PER_DAY
    for key in ('contracts', 'matched_q', 'capital', 'ov_q', 'ov_n', 'ov_settled', 'ov_ev_mid', 'ext_dropped'):
        row[key] = sum(res[s].get(key, 0.0) for s in wins)
        row['base_' + key] = sum(base[s].get(key, 0.0) for s in wins)
    return row


def fmt(r):
    def c(k):
        m, lo, hi = r['d_' + k]
        return '%+.2f [%+.2f, %+.2f]' % (m, lo, hi)
    return ('%-26s Δnet %s | Δresid %s | Δmatched %s | Δabove$1 %+.2f | Δfees %+.3f | halves Δnet %+.2f / %+.2f'
            ' | contracts %.2f/%.2f (%.0f%%) matchedQ %.2f/%.2f (%.0f%%) capital $%.2f | overlay %d fills %.2f ct'
            % (r['policy'], c('settled'), c('residual'), c('matched'), r['d_above1'][0], r['d_fees'][0],
               r.get('d_settled_H1', 0), r.get('d_settled_H2', 0), r['contracts'], r['base_contracts'],
               100 * r['contracts'] / max(1e-9, r['base_contracts']), r['matched_q'], r['base_matched_q'],
               100 * r['matched_q'] / max(1e-9, r['base_matched_q']), r['capital'], r['ov_n'], r['ov_q']))


def verdict(r, ctrl_pct, add_row):
    chk = collections.OrderedDict()
    chk['1 residual >= +0.50/day, CI>0'] = r['d_residual'][0] >= 0.50 and r['d_residual'][1] > 0
    chk['2 matched CI low > -0.50'] = r['d_matched'][1] > -0.50
    chk['3 net > 0 both halves'] = r.get('d_settled_H1', -1) > 0 and r.get('d_settled_H2', -1) > 0
    chk['4 net >= p90 of random'] = ctrl_pct is not None and ctrl_pct >= 0.90
    chk['5 volume >= 80%'] = (r['matched_q'] >= 0.8 * r['base_matched_q'] and r['contracts'] >= 0.8 * r['base_contracts'])
    chk['6 ADDITIVE net>0, resid>0'] = add_row is not None and add_row['d_settled'][0] > 0 and add_row['d_residual'][0] > 0
    return all(chk.values()), chk


def main():
    out = {'population': len(WIN), 'H1': len(H1), 'fresh': len(FRESH)}
    base = run_all()
    tot = {k: sum(base[s][k] for s in WIN) for k in ('settled', 'matched', 'residual', 'above1', 'contracts', 'matched_q', 'capital')}
    print('== BASELINE identity replay, %d windows: settled %+.4f matched %+.4f residual %+.4f above$1 %+.4f | '
          'contracts %.2f matched %.2f capital $%.2f' % (len(WIN), tot['settled'], tot['matched'], tot['residual'],
                                                       tot['above1'], tot['contracts'], tot['matched_q'], tot['capital']))
    print('   per day: settled %+.2f matched %+.2f residual %+.2f' % tuple(tot[k] / len(WIN) * PER_DAY for k in ('settled', 'matched', 'residual')))
    out['baseline'] = tot
    elig = {s: eligible_steps(s) for s in WIN}
    POL = collections.OrderedDict([('P1', (pol_P1, 'TAKER')), ('P2', (pol_P2, 'TAKER')), ('P3', (pol_P3, 'MAKER'))])
    rows = {}
    for name, (pol, form) in POL.items():
        res = run_all(pol=pol)
        r = summarize(name, base, res)
        why = collections.Counter()
        for s in WIN:
            why.update(res[s]['mem'].get('why', {}))
        if why:
            print('   %s engine decisions: %s' % (name, dict(why.most_common(8))))
        add = summarize(name + ' ADDITIVE', base, run_all(pol=pol, coupling='ADDITIVE'))
        frz = summarize(name + ' FREEZE', base, run_all(pol=pol, coupling='FREEZE'))
        sens = []
        if not A.quick:
            if form == 'MAKER':
                sens.append(summarize(name + ' OPTIMISTIC fill', base, run_all(pol=pol, fill='OPT')))
            else:
                sens.append(summarize(name + ' fee 0.0695', base, run_all(pol=pol, fk=0.0695)))
                sens.append(summarize(name + ' fee 0', base, run_all(pol=pol, fk=0.0)))
                sens.append(summarize(name + ' pess. latency', base, run_all(pol=pol, lat='PESS')))
        # random-timing controls
        pct = None
        ctrl_mean = None
        if not A.quick and A.seeds > 0:
            pol_d = sum(res[s]['settled'] - base[s]['settled'] for s in WIN)
            pol_r = sum(res[s]['residual'] - base[s]['residual'] for s in WIN)
            cds, crs = [], []
            for seed in range(A.seeds):
                rng = random.Random(1000 + seed)
                tot_d = tot_r = 0.0
                for s in WIN:
                    qs = [q for _s, q, _p, kk in _ov_fills(s, pol) if kk != 'LOG']
                    if not qs:
                        continue
                    c = simulate(s, pol=control_policy(form, qs, rng, elig[s]))
                    tot_d += c['settled'] - base[s]['settled']
                    tot_r += c['residual'] - base[s]['residual']
                cds.append(tot_d)
                crs.append(tot_r)
            pct = (sum(1 for v in cds if v < pol_d - 1e-12) + 0.5 * sum(1 for v in cds if abs(v - pol_d) <= 1e-12)) / len(cds)
            ctrl_mean = (sum(cds) / len(cds) / len(WIN) * PER_DAY, sum(crs) / len(crs) / len(WIN) * PER_DAY)
        ok, chk = verdict(r, pct, add)
        rows[name] = dict(main=r, additive=add, freeze=frz, sens=sens, ctrl_pct=pct, ctrl_mean=ctrl_mean,
                          passed=ok, checks=chk)
        print('\n## %s  %s' % (name, 'PASS' if ok else 'FAIL'))
        for rr in [r, add, frz] + sens:
            print('  ' + fmt(rr))
        if ctrl_mean:
            print('  random-timing control (%d seeds): mean Δnet %+.2f/day, Δresid %+.2f/day | policy Δnet beats %.1f%%'
                  % (A.seeds, ctrl_mean[0], ctrl_mean[1], 100 * pct))
        print('  checks: ' + ', '.join('%s=%s' % (k, 'ok' if v else 'NO') for k, v in chk.items()))
        n = len(WIN)
        print('  mechanism (COUPLED): overlay legs own settled %+.2f/day, their value at the step mid %+.2f/day '
              '(= expected cost of the hedges), displaced/changed logged fills %+.2f/day'
              % (r['ov_settled'] / n * PER_DAY, r['ov_ev_mid'] / n * PER_DAY,
                 r['d_settled'][0] - r['ov_settled'] / n * PER_DAY))
        mg = collections.Counter()
        for s in WIN:
            mg.update({k: v for k, v in res[s]['mem'].items() if isinstance(v, int)})
        if mg:
            print('  order management: %s' % dict(mg))
        rows[name]['mgmt'] = dict(mg)
        if form == 'MAKER':
            # LIVE-VALUE bound: the overlay maker legs revalued at the live-measured settled value of our
            # touch completions, -3.8c/ct [-11.1, +3.9] (dynamic execution audit v2, depth_by_reason.txt),
            # instead of the snapshot fill model's own value. Displaced logged fills keep the simulated value.
            lv = {}
            for lab, v in (('low', -0.111), ('central', -0.038), ('high', 0.039)):
                lv[lab] = r['d_settled'][0] - r['ov_settled'] / n * PER_DAY + r['ov_q'] * v / n * PER_DAY
            print('  LIVE-VALUE bound on Δnet (maker legs at -11.1 / -3.8 / +3.9 c/ct): %+.2f / %+.2f / %+.2f per day'
                  % (lv['low'], lv['central'], lv['high']))
            rows[name]['live_value_bound'] = lv
        if name == 'P1':
            fr = summarize('P1 fresh 12-05', base, res, wins=sorted(FRESH))
            print('  ' + fmt(fr))
            rows[name]['fresh'] = fr
    # P4: payoff-engine sizing of accumulation (subtractive reference)
    res4, cands = {}, {}
    for s in WIN:
        co = []
        res4[s] = simulate(s, resize=p4_resize, cands_out=co)
        cands[s] = co
    r4 = summarize('P4', base, res4)
    add4 = summarize('P4 ADDITIVE', base, {s: simulate(s, resize=p4_resize, coupling='ADDITIVE') for s in WIN})
    pct4 = None
    if not A.quick and A.seeds > 0:
        p4d = sum(res4[s]['settled'] - base[s]['settled'] for s in WIN)
        cds = []
        for seed in range(A.seeds):
            rng = random.Random(5000 + seed)
            tot_d = 0.0
            for s in WIN:
                dropped = round(res4[s]['ext_dropped'], 6)   # the same EXTENDING contracts P4 removed
                if dropped <= 1e-9:
                    tot_d += res4[s]['settled'] - base[s]['settled']
                    continue
                units = [i for i, q in cands[s] for _ in range(int(round(q * 100)))]
                pick = rng.sample(units, min(int(round(dropped * 100)), len(units)))
                fd = {i: n / 100 for i, n in collections.Counter(pick).items()}
                c = simulate(s, forced_drop=fd)
                tot_d += c['settled'] - base[s]['settled']
            cds.append(tot_d)
        ties4 = sum(1 for v in cds if abs(v - p4d) <= 1e-12)
        pct4 = (sum(1 for v in cds if v < p4d - 1e-12) + 0.5 * ties4) / len(cds)
    ok4, chk4 = verdict(r4, pct4, add4)
    rows['P4'] = dict(main=r4, additive=add4, ctrl_pct=pct4, passed=ok4, checks=chk4)
    print('\n## P4  %s' % ('PASS' if ok4 else 'FAIL'))
    print('  ' + fmt(r4))
    print('  ' + fmt(add4))
    if pct4 is not None:
        print('  equal-volume random drop (%d seeds): policy Δnet percentile %.1f%% (ties %d: the engine removes every '
              'candidate extending contract, so the control is the rule itself -- no selectivity)' % (A.seeds, 100 * pct4, ties4))
    print('  checks: ' + ', '.join('%s=%s' % (k, 'ok' if v else 'NO') for k, v in chk4.items()))
    print('  extending contracts removed by the engine %.2f (of %.2f filled); the rest of the volume loss is '
          'completions that no longer had a deficit to complete' % (r4['ext_dropped'], r4['base_contracts']))
    # Oracle upper bound: best single taker hedge per window, knowing the winner (reference only)
    if not A.quick:
        orc = {}
        for s in WIN:
            best = base[s]
            for k in elig[s]:
                def one(ctx, k=k):
                    if ctx['k'] != k:
                        return None
                    P = ctx['P']
                    sd = P.short()
                    if sd is None:
                        return None
                    _b, ask, _sz, _m = side_quote(ctx['bk'], sd)
                    px = round(ask + TICK, 2)
                    if px >= 1:
                        return None
                    q = maxworst_qty(P, sd, px, ctx['fk'], taker_room(ctx, sd, px))
                    return [('TAKER', sd, q)] if q >= 0.01 else None
                m = simulate(s, pol=one)
                if m['settled'] > best['settled']:
                    best = m
            orc[s] = best
        ro = summarize('ORACLE (hindsight, bound)', base, orc)
        print('\n## ORACLE (upper bound only, not a policy)')
        print('  ' + fmt(ro))
        rows['ORACLE'] = dict(main=ro)
    if A.json:
        def clean(o):
            if isinstance(o, dict):
                return {k: clean(v) for k, v in o.items() if k != 'mem'}
            if isinstance(o, (list, tuple)):
                return [clean(v) for v in o]
            return o
        out['rows'] = clean(rows)
        json.dump(out, open(A.json, 'w'), indent=1, default=str)


_OVC = {}


def _ov_fills(slug, pol):
    key = (slug, id(pol))
    if key not in _OVC:
        P_fills = _sim_fills(slug, pol)
        _OVC[key] = P_fills
    return _OVC[key]


def _sim_fills(slug, pol):
    # re-run to capture the overlay fill list (simulate returns metrics only)
    global _CAPTURE
    _CAPTURE = []
    orig = Pos.add

    def cap(self, side, q, px, fee=0.0, kind='LOG'):
        if kind != 'LOG' and q > 1e-9:
            _CAPTURE.append((side, q, px, kind))
        return orig(self, side, q, px, fee, kind)
    Pos.add = cap
    try:
        simulate(slug, pol=pol)
    finally:
        Pos.add = orig
    return list(_CAPTURE)


if __name__ == '__main__':
    main()
