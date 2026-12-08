#!/usr/bin/env python3
"""Marginal economics of a first leg taken from a held lock (BTC5m, offline).

Inputs: the venue-confirmed own-fill tables and the lane's own STEP books
that earlier studies committed (no order id, balance or credential is
printed; output is aggregates only):

  A  reports/evidence/residual_paths_20261205/  at commit d4095a413
     (fills131.pkl.gz, steps_131.csv.gz, windows_131.csv.gz; 131 live
     windows 2026-11-21 .. 2026-12-05 16:55Z, 1,129 fills)
  B  reports/evidence/navd_ab_20261205/frozen_eval/  at commit 641ec7b32
     (fills.pkl, steps.csv.gz, windows.csv; 24 live windows 22:00-23:55Z)

Usage:
  git archive d4095a413 reports/evidence/residual_paths_20261205 | tar -x -C $T
  git archive 641ec7b32 reports/evidence/navd_ab_20261205/frozen_eval | tar -x -C $T
  python3 marginal_economics.py $T/reports/evidence/residual_paths_20261205 \
          $T/reports/evidence/navd_ab_20261205/frozen_eval

Every number is either a count over ACTUAL fills with their SETTLED
outcome, or a SUBSET REPLAY (fills only dropped or truncated, never added
or repriced).  A subset replay is a counterfactual, never a realized
result.  The second half of section 5 alone ADDS inferred taker fills
and says so.
"""
import sys, os, io, gzip, csv, json, pickle, math, random, collections

DIRS = [d.rstrip('/') + '/' for d in sys.argv[1:]]
EPS = 1e-9
CAP = 0.96            # trajectory pair cap (completed pair cost)
CLIP = 0.05           # clip_usd of the current campaign
ALLOW = 0.05          # accumulate-pairs allowance evaluated (= one clip)
REACH = 3             # reach ticks evaluated (the a0bda585 default)
UNMATCHED = 0.10
WINDOW_LOSS = 0.20
WW_BAND = 0.02        # Win-Win fair band p_up +/- 0.02
TAKER_COEF = 0.095    # taker fee 0.095 * p * (1 - p) per contract
TAKER_MARGIN = 0.01   # min margin of the selective taker completion
f = lambda x: float(x) if x not in ('', None, 'None') else None


def _open(p):
    return gzip.open(p, 'rb') if p.endswith('.gz') else open(p, 'rb')


def _first(d, names):
    for n in names:
        if os.path.exists(d + n):
            return d + n
    raise SystemExit('missing one of %s in %s' % (names, d))


F, W = [], {}
STEP_OF = {}          # (slug, order) -> the STEP row that placed it
STEPS = collections.defaultdict(list)
for B in DIRS:
    F += pickle.load(_open(_first(B, ['fills131.pkl.gz', 'fills.pkl'])))
    W.update({r['id_slug']: r for r in csv.DictReader(
        io.TextIOWrapper(_open(_first(B, ['windows_131.csv.gz', 'windows.csv']))))})
    for r in csv.DictReader(io.TextIOWrapper(_open(_first(B, ['steps_131.csv.gz', 'steps.csv.gz'])))):
        if r['why'] == 'SYNTHETIC_VENUE_FINAL':
            continue
        STEPS[r['slug']].append(r)
        for x in json.loads(r['placed'] or '[]'):
            if len(x) >= 4:
                STEP_OF[(r['slug'], x[3])] = r
for k in STEPS:
    STEPS[k].sort(key=lambda r: f(r['t']) or 0)
BY = collections.defaultdict(list)
for x in F:
    BY[x['slug']].append(x)
SPLITS = ('AUDIT93', 'FRESH', 'AB', 'NAVD')


def split(slug):
    c = W[slug]['id_campaign']
    if c >= '2026-12-05_2200z':
        return 'NAVD'
    if c in ('2026-12-05_1500z', '2026-12-05_1655z'):
        return 'AB'
    if c == '2026-12-05_0230z' and slug[-5:-1] >= '0320':
        return 'FRESH'
    return 'AUDIT93'


def mp(inv):
    c = inv['UP'][1] + inv['DOWN'][1]
    return min(inv['UP'][0] - c, inv['DOWN'][0] - c)


def state_at_placement(x):
    """Book and model at the STEP that placed the order."""
    r = STEP_OF.get((x['slug'], x['oid']))
    if r is None:
        return None
    bid, ask, pu = f(r['bid']), f(r['ask']), f(r['p_up'])
    if bid is None or ask is None:
        return None
    s = x['side']
    side_bid = bid if s == 'UP' else 1 - ask
    partner_bid = (1 - ask) if s == 'UP' else bid
    plan = min(math.floor((CAP - x['p']) * 100 + 1e-6) / 100, partner_bid)
    p_side = None if pu is None else (pu if s == 'UP' else 1 - pu)
    return dict(spread=round((ask - bid) * 100), side_bid=side_bid, partner_bid=partner_bid,
                plan=plan, reach=round((partner_bid - plan) * 100), p_side=p_side,
                edge=None if p_side is None else p_side - x['p'], t_place=f(r['t']))


def taker_fee(p):
    return TAKER_COEF * p * (1 - p)


def taker_completion_seen(r):
    """After the leg filled, did any of the lane's own STEP books show the
    partner's ASK at a price where leg + ask + taker fee <= 1 - margin?
    INFERRED from ~5 s top-of-book snapshots: not a fill."""
    for row in STEPS[r['slug']]:
        t, bid, ask = f(row['t']), f(row['bid']), f(row['ask'])
        if t is None or t <= r['t'] or bid is None or ask is None:
            continue
        pa = (1 - bid) if r['side'] == 'UP' else ask          # partner's ask
        if not 0 < pa < 1:
            continue
        allin = r['p'] + pa + taker_fee(pa)
        if allin <= 1 - TAKER_MARGIN + 1e-9:
            return allin, t                                   # the FIRST time, causal
    return None


# ---------------------------------------------------------------- per leg
def dips():
    """Every ACTUAL fill that lowered a held lock (worst outcome >= 0 with
    inventory held), with FIFO completion from the own fills that followed."""
    out = []
    for slug, fl in BY.items():
        inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}
        Q = {'UP': [], 'DOWN': []}          # FIFO queues of [leg or None, qty]
        recs = []
        for x in fl:
            b = mp(inv)
            had = inv['UP'][0] + inv['DOWN'][0] > 0
            s, o = x['side'], ('DOWN' if x['side'] == 'UP' else 'UP')
            inv[s][0] += x['q']
            inv[s][1] += x['q'] * x['p']
            a = mp(inv)
            rec = None
            if b >= 0 and a < b - 1e-12 and had:
                rec = dict(slug=slug, split=split(slug), side=s, q=x['q'], p=x['p'], t=x['t'],
                           won=bool(x['won']), size_why=x['size_why'], m0=b, m1=a, matched=[],
                           st=state_at_placement(x), restored_t=None,
                           first_in_cycle=not any(r['restored_t'] is None for r in recs))
                recs.append(rec)
            q = x['q']
            while q > EPS and Q[o]:
                take = min(q, Q[o][0][1])
                if Q[o][0][0] is not None:
                    Q[o][0][0]['matched'].append((take, x['p'], x['t']))
                Q[o][0][1] -= take
                q -= take
                if Q[o][0][1] <= EPS:
                    Q[o].pop(0)
            if q > EPS:
                Q[s].append([rec, q])
            for r in recs:
                if r is not rec and r['restored_t'] is None and a >= r['m0'] - 1e-12:
                    r['restored_t'] = x['t']
        for r in recs:
            mq = sum(m[0] for m in r['matched'])
            r['mq'], r['sq'] = mq, max(0.0, r['q'] - mq)
            r['pair_cost'] = (r['p'] + sum(m[0] * m[1] for m in r['matched']) / mq) if mq > EPS else None
            r['mq96'] = sum(m[0] for m in r['matched'] if r['p'] + m[1] <= CAP + 1e-9)
            r['complete'] = r['sq'] <= EPS
            r['complete96'] = r['complete'] and r['mq96'] >= r['q'] - EPS
            r['t_done'] = max(m[2] for m in r['matched']) if r['complete'] else None
            r['v_matched'] = sum(m[0] * (1 - r['p'] - m[1]) for m in r['matched'])
            r['v_strand'] = r['sq'] * ((1.0 if r['won'] else 0.0) - r['p'])
            r['value'] = r['v_matched'] + r['v_strand']
        out += recs
    return out


def admit_static(r, ww):
    """Would a0bda585 have sized this actual lock-breaking leg, judged on the
    ACTUAL state it was placed in?  (admit, reason)."""
    st = r['st']
    if st is None:
        return False, 'NO_PLACEMENT_BOOK'
    if st['plan'] < 0.01:
        return False, 'PAIR_COST_ABOVE_CAP'
    if st['reach'] > REACH:
        return False, 'COMPLETION_NOT_REACHABLE'
    if ww and st['edge'] is None:
        return False, 'NO_MODEL'
    if ww and st['edge'] <= WW_BAND:
        return False, 'WINWIN_EV_NOT_POSITIVE'
    return True, 'ADMIT'


def clip_qty(p, partner_bid):
    return math.floor(CLIP / max(p, partner_bid) * 100 + 1e-6) / 100


# ---------------------------------------------------------------- replay
def replay(slug, policy, ww=True, strict_one=False, min_px=None):
    """Subset replay of one window: 'actual' | 'lockkeep' | 'acc'.
    lockkeep = once a lock is held no fill may lower it (the 2026-12-05
    audit's rule).  acc = lockkeep plus the a0bda585 allowance: from a held
    lock one clip-bounded maker leg may dip it by <= ALLOW when the capped
    completion is within REACH ticks; while the worst outcome is below zero
    after a lock, only fills that do not lower it are kept."""
    inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}
    n_dip, dip_open, ever = 0, False, False
    for x in BY[slug]:
        s, q, p = x['side'], x['q'], x['p']
        cur = mp(inv)
        held = inv['UP'][0] + inv['DOWN'][0] > 0
        if held and cur >= 0:
            ever = True
        floor, cap_q, dipping = None, q, False
        if policy != 'actual' and held and ever:
            floor = cur
            if policy == 'acc' and cur >= 0:
                st = state_at_placement(x)
                ok = (st is not None and st['plan'] >= 0.01 and st['reach'] <= REACH
                      and x['step_why'] != 'STRADDLE_COMPLETING_CROSS' and x['oid'] != 'LATE')
                if ok and ww and (st['edge'] is None or st['edge'] <= WW_BAND):
                    ok = False
                if ok and strict_one and dip_open:
                    ok = False
                if ok and min_px is not None and p < min_px:
                    ok = False
                if ok:
                    floor = max(cur - ALLOW, -WINDOW_LOSS)
                    cap_q = min(q, clip_qty(p, st['partner_bid']))
                    dipping = True
        if floor is not None:
            ok_q = 0.0
            for n in range(int(round(cap_q * 100)), 0, -1):
                qq = n / 100
                t2 = {a: b[:] for a, b in inv.items()}
                t2[s][0] += qq
                t2[s][1] += qq * p
                w2 = mp(t2)
                if w2 < floor - 1e-12:
                    continue
                if dipping and w2 < cur - 1e-12:
                    ex = t2['UP'][0] - t2['DOWN'][0]
                    hs = 'UP' if ex > 0 else 'DOWN'
                    if abs(ex) * (t2[hs][1] / t2[hs][0] if t2[hs][0] > 0 else 0) > UNMATCHED + 1e-9:
                        continue
                ok_q = qq
                break
            q = ok_q
        if q > 0:
            inv[s][0] += q
            inv[s][1] += q * p
            after = mp(inv)
            if policy == 'acc' and held and cur >= 0 and after < cur - 1e-12:
                n_dip += 1
                dip_open = True
            elif after >= cur - 1e-12 and after >= 0:
                dip_open = False
    up = W[slug]['out_up_won'] == 'True'
    c = inv['UP'][1] + inv['DOWN'][1]
    return dict(pnl=(inv['UP'][0] if up else inv['DOWN'][0]) - c, floor=mp(inv), cap=c, n_dip=n_dip)


# ---------------------------------------------------------------- stats
def boot_ci(vals, n=20000, seed=7):
    rnd = random.Random(seed)
    k = len(vals)
    sums = sorted(sum(vals[rnd.randrange(k)] for _ in range(k)) for _ in range(n))
    return sums[int(0.025 * n)], sums[int(0.975 * n)]


def tstat(vals):
    k = len(vals)
    m = sum(vals) / k
    sd = math.sqrt(sum((v - m) ** 2 for v in vals) / (k - 1)) if k > 1 else float('nan')
    return m, sd, (m / (sd / math.sqrt(k)) if sd and sd > 0 else float('nan'))


def pct(vals, q):
    v = sorted(vals)
    i = q * (len(v) - 1)
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return v[lo] + (v[hi] - v[lo]) * (i - lo)


def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - h) / d, (c + h) / d


def summarize(rs, label):
    n = len(rs)
    if n == 0:
        print('%-30s n=  0' % label)
        return
    comp = sum(r['complete'] for r in rs)
    c96 = sum(r['complete96'] for r in rs)
    q = sum(r['q'] for r in rs)
    lo, hi = wilson(c96, n)
    strand = [r for r in rs if r['sq'] > EPS]
    val = sum(r['value'] for r in rs)
    print('%-30s n=%3d | completed %3d %5.1f%% | at pair<=0.96 %3d %5.1f%% (95%% %4.1f-%4.1f) | qty matched %5.1f%% | '
          'stranded legs %3d settled %+7.4f | value %+7.4f %+5.2fc/ct'
          % (label, n, comp, 100 * comp / n, c96, 100 * c96 / n, 100 * lo, 100 * hi,
             100 * sum(r['mq'] for r in rs) / q, len(strand), sum(r['v_strand'] for r in strand), val, 100 * val / q))


def main():
    R = dips()
    nw = len(BY)
    print('== DATA: %d live windows (%d with fills), %d venue-confirmed fills, settled total %+.4f'
          % (len(W), nw, len(F), sum(f(w['out_settled_pnl']) or 0 for w in W.values())))
    for sp in SPLITS:
        rs = [r for r in R if r['split'] == sp]
        print('  %-8s windows with fills %3d | lock-reducing fills from a held lock %3d | TRAJECTORY_ADD %3d'
              % (sp, sum(1 for s in BY if split(s) == sp), len(rs), sum(r['size_why'] == 'TRAJECTORY_ADD' for r in rs)))
    print('  total lock-reducing fills %d in %d windows' % (len(R), len(set(r['slug'] for r in R))))

    print('\n== (1) COMPLETION of actual lock-breaking legs (FIFO against the later own fills)')
    summarize(R, 'all')
    for sp in SPLITS:
        summarize([r for r in R if r['split'] == sp], ' split ' + sp)
    summarize([r for r in R if r['size_why'] == 'TRAJECTORY_ADD'], ' TRAJECTORY_ADD')
    summarize([r for r in R if r['size_why'] != 'TRAJECTORY_ADD'], ' other sizing paths')
    summarize([r for r in R if r['first_in_cycle']], ' first leg of a cycle')
    summarize([r for r in R if not r['first_in_cycle']], ' stacked on an open leg')
    S = [r for r in R if r['st'] is not None]
    print(' -- legs with a placement book: %d of %d' % (len(S), len(R)))
    print(' -- by spread at placement')
    for k in (1, 2, 3):
        summarize([r for r in S if (r['st']['spread'] == k if k < 3 else r['st']['spread'] >= 3)],
                  ' spread %s tick' % (k if k < 3 else '>=3'))
    print(' -- by reach ticks = partner bid - completion price capped at pair 0.96')
    for k in (0, 1, 2, 3, 4):
        summarize([r for r in S if (r['st']['reach'] == k if k < 4 else r['st']['reach'] >= 4)],
                  ' reach %s' % (k if k < 4 else '>=4'))
    print('    reach == 4 - spread for %d of %d legs (the leg rests at its own bid)'
          % (sum(r['st']['reach'] == 4 - r['st']['spread'] for r in S), len(S)))
    print(' -- by time left in the window at placement')
    for lo, hi in ((240, 301), (180, 240), (120, 180), (60, 120), (0, 60)):
        summarize([r for r in S if lo <= 300 - r['st']['t_place'] < hi], ' %3d-%3d s left' % (lo, min(hi, 300)))
    print(' -- by model minus price (p_side - leg price); the Win-Win step needs > +0.02')
    for lo, hi, lab in ((-9, -0.05, '<= -0.05'), (-0.05, 0.0, '-0.05..0'), (0.0, 0.02, '0..+0.02'),
                        (0.02, 0.05, '+0.02..+0.05'), (0.05, 9, '> +0.05')):
        summarize([r for r in S if r['st']['edge'] is not None and lo < r['st']['edge'] <= hi], ' edge ' + lab)
    print(' -- by leg price and side')
    for lo, hi in ((0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.01)):
        summarize([r for r in R if lo <= r['p'] < hi], ' price %.1f-%.1f' % (lo, min(hi, 1.0)))
    summarize([r for r in R if r['side'] == 'UP'], ' side UP')
    summarize([r for r in R if r['side'] == 'DOWN'], ' side DOWN')
    print(' -- post-hoc cell "leg price >= 0.60", by chronological split (NOT a tested rule)')
    for sp in SPLITS:
        summarize([r for r in R if r['p'] >= 0.6 and r['split'] == sp], ' >=0.60 ' + sp)
        summarize([r for r in R if r['p'] < 0.6 and r['split'] == sp], ' < 0.60 ' + sp)
    done = [r['t_done'] - r['t'] for r in R if r['complete']]
    print(' -- seconds from leg fill to full completion: median %.0f  p75 %.0f  p90 %.0f  (n=%d)'
          % (pct(done, .5), pct(done, .75), pct(done, .9), len(done)))
    pc = [r['pair_cost'] for r in R if r['pair_cost'] is not None]
    print(' -- pair cost of the matched part: p25 %.3f  median %.3f  p75 %.3f | <=0.96 %.1f%%  0.96-1.00 %.1f%%  >1.00 %.1f%%  (n=%d)'
          % (pct(pc, .25), pct(pc, .5), pct(pc, .75), 100 * sum(c <= CAP + 1e-9 for c in pc) / len(pc),
             100 * sum(CAP + 1e-9 < c <= 1 + 1e-9 for c in pc) / len(pc), 100 * sum(c > 1 + 1e-9 for c in pc) / len(pc), len(pc)))
    rest = sum(r['restored_t'] is not None for r in R)
    print(' -- worst outcome back to at least its pre-leg level later in the window: %d of %d (%.1f%%)'
          % (rest, len(R), 100 * rest / len(R)))

    print('\n== (2) STRANDED part of those legs (never matched), SETTLED')
    ST = [r for r in R if r['sq'] > EPS]
    v = [r['v_strand'] for r in ST]
    print('  legs with a stranded part %d of %d (%.1f%%) | contracts %.2f of %.2f (%.1f%%) | settled %+.4f | won %d (%.1f%%)'
          % (len(ST), len(R), 100 * len(ST) / len(R), sum(r['sq'] for r in ST), sum(r['q'] for r in R),
             100 * sum(r['sq'] for r in ST) / sum(r['q'] for r in R), sum(v), sum(r['won'] for r in ST),
             100 * sum(r['won'] for r in ST) / len(ST)))
    print('  per stranded leg ($): mean %+.4f | min %+.4f p10 %+.4f p25 %+.4f median %+.4f p75 %+.4f p90 %+.4f max %+.4f'
          % (sum(v) / len(v), min(v), pct(v, .1), pct(v, .25), pct(v, .5), pct(v, .75), pct(v, .9), max(v)))
    los, win = [x for x in v if x < 0], [x for x in v if x > 0]
    print('  losers %d sum %+.4f mean %+.4f | winners %d sum %+.4f mean %+.4f | mean stranded price %.3f'
          % (len(los), sum(los), sum(los) / len(los), len(win), sum(win), sum(win) / max(1, len(win)),
             sum(r['sq'] * r['p'] for r in ST) / sum(r['sq'] for r in ST)))
    print('  stranded loss per stranded contract %+.3f ; matched margin per matched contract %+.4f'
          % (sum(v) / sum(r['sq'] for r in ST), sum(r['v_matched'] for r in R) / sum(r['mq'] for r in R)))
    for sp in SPLITS:
        s2 = [r for r in ST if r['split'] == sp]
        if s2:
            print('   %-8s stranded legs %3d | settled %+.4f | won %4.1f%%'
                  % (sp, len(s2), sum(r['v_strand'] for r in s2), 100 * sum(r['won'] for r in s2) / len(s2)))

    print('\n== (3) FEES')
    fees = sum(f(w['out_venue_fees_usd']) or 0 for w in W.values())
    tk = sum(int(w['post_ord_taker_fills_up'] or 0) + int(w['post_ord_taker_fills_down'] or 0) for w in W.values())
    print('  venue fees recorded over all %d windows: $%.4f (fees-complete flag true in %d); taker fills %d; '
          'lock-breaking legs that were taker: %d' % (len(W), fees, sum(w['out_venue_fees_complete'] == 'True' for w in W.values()),
                                                     tk, sum(1 for r in R if r['size_why'] is None)))
    print('  modelled taker fee 0.095*p*(1-p): at p=0.50 %.4f/contract = $%.5f on a 0.10-contract clip (venue rounds a fill fee to the cent)'
          % (taker_fee(0.5), taker_fee(0.5) * 0.10))

    print('\n== (4a) VALUE of the actual lock-breaking legs = matched margin + stranded settlement (window-cluster bootstrap)')
    for lab, rs in [('all', R)] + [(sp, [r for r in R if r['split'] == sp]) for sp in SPLITS] + \
            [('not AUDIT93', [r for r in R if r['split'] != 'AUDIT93'])]:
        byw = collections.defaultdict(float)
        for r in rs:
            byw[r['slug']] += r['value']
        vals = list(byw.values())
        m, sd, t = tstat(vals)
        ci = boot_ci(vals)
        print('  %-11s legs %3d in %3d windows | matched %+7.4f stranded %+7.4f total %+7.4f | per leg %+.5f | '
              'per window %+.5f sd %.4f t %+.2f | 95%% CI of total [%+.3f, %+.3f]'
              % (lab, len(rs), len(vals), sum(r['v_matched'] for r in rs), sum(r['v_strand'] for r in rs),
                 sum(r['value'] for r in rs), sum(r['value'] for r in rs) / len(rs), m, sd, t, ci[0], ci[1]))

    print('\n== (4b) HOW a0bda585 FILTERS the actual lock-breaking legs (allowance $%.2f, reach %d, clip $%.2f)' % (ALLOW, REACH, CLIP))
    for lab, rs in (('93-window audit', [r for r in R if r['split'] == 'AUDIT93']), ('all windows', R)):
        for ww in (False, True):
            ad = [r for r in rs if admit_static(r, ww)[0]]
            why = collections.Counter(admit_static(r, ww)[1] for r in rs)
            print(' %s, Win-Win step %s: admitted %d of %d %s' % (lab, 'ON' if ww else 'OFF', len(ad), len(rs), dict(why)))
            summarize(ad, '  admitted')
            summarize([r for r in rs if not admit_static(r, ww)[0]], '  refused')
            print('  admitted legs above the clip bound (would be truncated, not refused): %d; drop below lock > allowance: %d'
                  % (sum(r['q'] > clip_qty(r['p'], r['st']['partner_bid']) + EPS for r in ad),
                     sum(r['m0'] - r['m1'] > ALLOW + 1e-9 for r in ad)))
        ta = [r for r in rs if r['size_why'] == 'TRAJECTORY_ADD']
        print('  of the %d TRAJECTORY_ADD legs: admitted with Win-Win OFF %d, ON %d'
              % (len(ta), sum(admit_static(r, False)[0] for r in ta), sum(admit_static(r, True)[0] for r in ta)))

    print('\n== (4c) SUBSET REPLAY per window vs the lock-preserving baseline (counterfactual, not realized)')
    slugs = sorted(BY)
    POL = (('actual', {}), ('lockkeep', {}),
           ('acc', dict(ww=False)), ('acc_one_dip', dict(ww=False, strict_one=True)),
           ('acc+winwin', dict(ww=True)), ('acc+winwin_one_dip', dict(ww=True, strict_one=True)),
           ('acc_one_dip_px>=0.60', dict(ww=False, strict_one=True, min_px=0.60)))
    P = {s: {n: replay(s, n.split('_')[0].split('+')[0] if n.startswith('acc') else n, **kw) for n, kw in POL} for s in slugs}
    for lab, sel in (('all', slugs), ('AUDIT93', [s for s in slugs if split(s) == 'AUDIT93']),
                     ('after the audit (FRESH+AB+NAVD)', [s for s in slugs if split(s) != 'AUDIT93'])):
        print(' %s: %d windows' % (lab, len(sel)))
        for pol, _ in POL:
            x = [P[s][pol]['pnl'] for s in sel]
            m0, sd0, _t = tstat(x)
            line = '  %-22s settled %+8.4f | losing windows %3d | loss sum %+8.4f | worst window %+.4f | per-window sd %.4f' % (
                pol, sum(x), sum(v < -1e-9 for v in x), sum(min(v, 0) for v in x), min(x), sd0)
            if pol.startswith('acc'):
                d = [P[s][pol]['pnl'] - P[s]['lockkeep']['pnl'] for s in sel]
                nd = sum(P[s][pol]['n_dip'] for s in sel)
                m, sd, t = tstat(d)
                ci = boot_ci(d)
                line += ('\n      vs lockkeep: legs %3d in %3d windows | delta %+8.4f | per window %+.5f sd %.4f t %+.2f | '
                         '95%% CI of delta [%+.3f, %+.3f] | better %d worse %d | per leg %+.5f | worst window delta %+.4f'
                         % (nd, sum(P[s][pol]['n_dip'] > 0 for s in sel), sum(d), m, sd, t, ci[0], ci[1],
                            sum(v > 1e-9 for v in d), sum(v < -1e-9 for v in d), sum(d) / nd if nd else float('nan'), min(d)))
            print(line)

    print('\n== (5) SELECTIVE TAKER COMPLETION, no forced hedge')
    on = [s for s in W if W[s]['id_campaign'] >= '2026-12-04_1405z']
    ron = [r for r in R if W[r['slug']]['id_campaign'] >= '2026-12-04_1405z']
    print('  ACTUAL: campaigns from 2026-12-04 14:05Z had taker fills (%d in %d windows); their lock-breaking legs: %d, '
          'stranded %d (%.1f%%), value %+.4f.  Earlier campaigns (no taker fills): %d legs, stranded %d (%.1f%%)'
          % (sum(int(W[s]['post_ord_taker_fills_up'] or 0) + int(W[s]['post_ord_taker_fills_down'] or 0) for s in on), len(on),
             len(ron), sum(r['sq'] > EPS for r in ron), 100 * sum(r['sq'] > EPS for r in ron) / len(ron),
             sum(r['value'] for r in ron), len(R) - len(ron), sum(r['sq'] > EPS for r in R) - sum(r['sq'] > EPS for r in ron),
             100 * (sum(r['sq'] > EPS for r in R) - sum(r['sq'] > EPS for r in ron)) / (len(R) - len(ron))))
    print('  INFERRED (adds fills; ~5 s STEP books, no latency): cross the partner ask the FIRST time leg + ask + fee <= %.2f' % (1 - TAKER_MARGIN))
    for lab, rs in (('all', R), ('AUDIT93', [r for r in R if r['split'] == 'AUDIT93']),
                    ('after the audit', [r for r in R if r['split'] != 'AUDIT93'])):
        new, n_tk, n_str, worse = 0.0, 0, 0, 0
        for r in rs:
            b = taker_completion_seen(r)
            if b is None:
                new += r['value']
                n_str += r['sq'] > EPS
                continue
            allin, T = b
            v, rem = 0.0, r['q']
            for q, px, t in r['matched']:
                if t <= T:
                    v += q * (1 - r['p'] - px)
                    rem -= q
            if rem > EPS:
                v += rem * (1 - allin)
                n_tk += 1
            new += v
            worse += v < r['value'] - 1e-9
        print('   %-16s legs %3d | value actual %+.4f | with the inferred taker completion %+.4f | taker used on %3d '
              '(%d of them ended worse than they actually did) | still stranded %d'
              % (lab, len(rs), sum(r['value'] for r in rs), new, n_tk, worse, n_str))

    print('\n== (6) SAMPLE SIZE for a live alternating-window comparison (two-sided 5%, power 80%)')
    base = [P[s]['lockkeep']['pnl'] for s in slugs]
    on = [P[s]['acc_one_dip']['pnl'] for s in slugs]
    sd_b, sd_o = tstat(base)[1], tstat(on)[1]
    act = tstat([f(w['out_settled_pnl']) or 0 for w in W.values()])[1]
    print('  per-window settled sd: lock-preserving replay %.4f | accumulate replay %.4f | actual live windows %.4f' % (sd_b, sd_o, act))
    for eff in (0.0010, 0.0018, 0.0036):
        n = (1.96 + 0.84) ** 2 * (sd_b ** 2 + sd_o ** 2) / eff ** 2
        print('  to detect a true difference of $%.4f per window: %5.0f windows per arm (%5.0f in total, %.1f days at 288 windows/day)'
              % (eff, n, 2 * n, 2 * n / 288))
    for n in (12, 24, 48, 144):
        print('  with %3d windows per arm the 95%% half-width on the per-window difference is $%.4f (campaign total +/- $%.3f)'
              % (n, 1.96 * math.sqrt((sd_b ** 2 + sd_o ** 2) / n), n * 1.96 * math.sqrt((sd_b ** 2 + sd_o ** 2) / n)))


if __name__ == '__main__':
    main()
