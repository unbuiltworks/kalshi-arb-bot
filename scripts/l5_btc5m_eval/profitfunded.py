"""Profit-funded accumulation (REPLAY only; never active in R2).

Once the position holds a guarantee w = min payoff > 0, a further fill may lower the worst outcome only to
    P = min(w, max(M, w - s))
where s is "economically justified surplus" for that leg. That replaces the live fixed dip (floor = w - 0.02).
For w < 0 the floor is w (completion only), as live. Stateless in w, so a controller can implement it in
trajectory_floor; repeated legs can therefore ratchet w down toward M, never below it.

Policies (frozen in FROZEN below BEFORE the FRESH split was evaluated; haircut estimated on EARLY only):
  LIVE       actual fills (live rule, dip 0.02)
  STRICT     M=0, s=0 -> floor = w            (R2 configuration: LOCK_PRESERVE=YES)
  LG_M01     lock-and-grow reference: w>=0.01 -> floor w; 0<=w<0.01 -> w-0.02 (growthreshold.py)
  SPEND_M01  s = w - M, M=0.01 -> floor = M  (spend every cent above M; literal reading of 'w - M')
  EV_M01     s = q*(mid_prev - price - h)+, M=0.01   (leg's own net EV at the pre-fill mid, AS haircut h)
  EV_M00     same, M=0
  RHO25      s = 0.25*w, M=0.01
  RHO50      s = 0.50*w, M=0.01
  (post-hoc, not frozen) SPEND_M00 floor 0; RHO50_M00 floor w/2 -- sensitivity to M only
Fills are dropped or truncated (0.01 steps) only, never invented. Placebo: the same contracts dropped uniformly at
random among the policy's eligible fills (fills seen while w >= 0 with inventory), 200 seeds.

Usage: L5_OPENING_STUDY_DIR=<107-window dataset>/ L5_EVAL_SCRATCH=<dir with logs/ and r1_logfiles.txt>/ \
       python3 scripts/l5_btc5m_eval/profitfunded.py freeze|eval|locksize [outdir]
"""
import io, contextlib, os, sys, json, gzip, random, bisect, collections, statistics as st
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
from classes import split
import growprotect as G

OUT = sys.argv[2] if len(sys.argv) > 2 else 'reports/evidence/profitfunded_20261205/'
FROZEN = OUT + 'frozen.json'
EPS = 1e-12


def held(inv): return inv['UP'][0] + inv['DOWN'][0] > 0


# ---- per-window mid series (UP mid; DOWN = 1 - UP)
MID = {}
for slug, rows in L.S.items():
    ser = []
    for r in rows:
        if r['why'] == 'SYNTHETIC_VENUE_FINAL':
            continue
        t = L.f(r['t']); m = L.f(r['up_mid'])
        if m is None and L.f(r['bid']) is not None and L.f(r['ask']) is not None:
            m = (L.f(r['bid']) + L.f(r['ask'])) / 2
        if t is not None and m is not None:
            ser.append((t, m))
    ser.sort(); MID[slug] = ([a for a, _ in ser], [b for _, b in ser])


def mid_before(slug, t, side):
    ts, ms = MID[slug]
    i = bisect.bisect_left(ts, t) - 1
    if i < 0: return None
    return ms[i] if side == 'UP' else 1 - ms[i]


def mid_at_or_after(slug, t, side):
    ts, ms = MID[slug]
    i = bisect.bisect_left(ts, t)
    if i >= len(ts): return None
    return ms[i] if side == 'UP' else 1 - ms[i]


# ---- sizing why per order id (lane STEP logs), as in mech.py
def sizing_whys():
    SP = os.environ.get('L5_EVAL_SCRATCH', 'reports/evidence/')
    logs = [SP + 'logs/all.jsonl', SP + 'logs/c1800_full.jsonl', SP + 'logs/camp1505.jsonl'] + \
        [l.strip() for l in open(SP + 'r1_logfiles.txt')] + ['reports/evidence/r1_20261205/l5_btc5m_live_r1_logs.jsonl.gz']
    SZ = {}
    for fn in logs:
        if not os.path.exists(fn): continue
        t = (gzip.open(fn, 'rt') if fn.endswith('.gz') else open(fn)).read()
        it = ([d['message'] for d in json.loads(t)['deploy']] if t.lstrip().startswith('{"scope"')
              else [json.loads(l).get('message', '') for l in t.splitlines() if l.startswith('{')])
        for m in it:
            if not m.startswith('L5_BTC5M_STEP '): continue
            d = json.loads(m[len('L5_BTC5M_STEP '):]); ps = (d.get('sizing') or {}).get('payoff_sizing') or {}
            for pl in d.get('placed') or []:
                SZ[pl[3]] = (ps.get(pl[0]) or {}).get('why') or d.get('why')
    return SZ


def freeze():
    """Haircut h from EARLY only: mean 30 s adverse drift of fills that lowered a non-negative guarantee."""
    SZ = sizing_whys()
    rows = []
    for slug in L.W:
        if split(slug) != 'EARLY': continue
        inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}
        for t, s, q, p, o in L.fills_of(slug):
            before = L.mp(inv); h0 = held(inv)
            inv[s][0] += q; inv[s][1] += q * p
            if not (h0 and before >= -EPS and L.mp(inv) < before - EPS): continue
            m0 = mid_before(slug, t, s); m30 = mid_at_or_after(slug, t + 30, s)
            if m0 is None or m30 is None: continue
            rows.append(dict(why=SZ.get(o, '?'), q=q, edge=m0 - p, drift=m0 - m30, mark30=m30 - p))
    def agg(rs):
        qq = sum(r['q'] for r in rs)
        return dict(n=len(rs), contracts=round(qq, 4),
                    edge_at_mid=sum(r['q'] * r['edge'] for r in rs) / qq,
                    drift30=sum(r['q'] * r['drift'] for r in rs) / qq,
                    markout30=sum(r['q'] * r['mark30'] for r in rs) / qq)
    ta = [r for r in rows if r['why'] == 'TRAJECTORY_ADD']
    fr = dict(split_used='EARLY', all_lock_lowering=agg(rows), trajectory_add=agg(ta) if ta else None)
    #: h = the qty-weighted 30 s drift against us of TRAJECTORY_ADD lock-lowering fills (all lock-lowering if none)
    fr['haircut_per_contract'] = round(max(0.0, (fr['trajectory_add'] or fr['all_lock_lowering'])['drift30']), 4)
    fr['policies'] = ['LIVE', 'STRICT', 'LG_M01', 'SPEND_M01', 'EV_M01', 'EV_M00', 'RHO25', 'RHO50']
    fr['note'] = 'frozen before any FRESH evaluation of these policies; M=0.01 matches the frozen lock-and-grow threshold'
    os.makedirs(OUT, exist_ok=True); json.dump(fr, open(FROZEN, 'w'), indent=1)
    print(json.dumps(fr, indent=1))


def floor_for(pol, slug, w, t, s, q, p, h):
    """Floor that this fill must respect, or None (no constraint)."""
    if pol == 'STRICT': return w
    if pol == 'LG_M01': return w if w >= 0.01 - EPS else None   # below M: live fills untouched (growthreshold.py)
    if pol == 'SPEND_M01': return min(w, 0.01)
    if pol == 'SPEND_M00': return min(w, 0.0)
    if pol == 'RHO50_M00': return min(w, max(0.0, 0.5 * w))
    if pol in ('EV_M01', 'EV_M00'):
        M = 0.01 if pol == 'EV_M01' else 0.0
        m0 = mid_before(slug, t, s)
        ev = max(0.0, q * ((m0 - p) - h)) if m0 is not None else 0.0
        return min(w, max(M, w - ev))
    if pol in ('RHO25', 'RHO50'):
        rho = 0.25 if pol == 'RHO25' else 0.5
        return min(w, max(0.01, w - rho * w))
    raise ValueError(pol)


def run(slug, pol, h):
    inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}; drop = 0.0; elig = []; peak = None; first = None
    for i, (t, s, q, p, o) in enumerate(L.fills_of(slug)):
        w = L.mp(inv)
        if pol != 'LIVE' and held(inv) and w >= -EPS:
            fl = floor_for(pol, slug, w, t, s, q, p, h)
        else:
            fl = None
        if fl is not None:
            elig.append(i); ok = 0.0
            for n in range(int(round(q * 100)), 0, -1):
                qq = n / 100; t2 = {a: b[:] for a, b in inv.items()}; t2[s][0] += qq; t2[s][1] += qq * p
                if L.mp(t2) >= fl - EPS: ok = qq; break
            drop += q - ok; q = ok
        if q > EPS: inv[s][0] += q; inv[s][1] += q * p
        w = L.mp(inv)
        if held(inv) and w >= -EPS:
            if first is None: first = w
            peak = max(peak if peak is not None else w, w)
    return inv, drop, elig, peak, first


def evaluate():
    fr = json.load(open(FROZEN)); h = fr['haircut_per_contract']
    seeds = int(os.environ.get('SEEDS', '200'))
    # strict replay per window, for "delta vs R2" and "accumulation permitted beyond strict"
    strict = {s: run(s, 'STRICT', h) for s in L.W}
    lines = ['REPLAY. haircut h=%.4f/contract (EARLY only). Fills dropped/truncated only, never invented.' % h,
             'cols: settled delta vs LIVE [placebo pct] | delta vs STRICT(R2) | losing windows (live->pol) | end guarantee |'
             ' give-back (peak-end, locked windows) | capital $ | extra contracts vs STRICT | extra $ vs STRICT']
    res = {}
    #: POST-HOC sensitivity rows (NOT frozen; added after seeing EARLY/OOS/FRESH): M = 0
    for pol in fr['policies'] + ['SPEND_M00', 'RHO50_M00']:
        parts = []; T = collections.Counter()
        for sp in ('EARLY', 'OOS', 'FRESH'):
            sl = [s for s in L.W if split(s) == sp]; c = collections.Counter(); cache = []; d = []
            for s in sl:
                w = L.W[s]; up = w['out_up_won'] == 'True'; b = L.f(w['out_settled_pnl'])
                inv, dr, el, pk, first = run(s, pol, h); p = L.pnl(inv, up); si = strict[s][0]
                d.append(p - b); c['dlive'] += p - b; c['dstrict'] += p - L.pnl(si, up)
                c['neg'] += p < -1e-9; c['bneg'] += b < -1e-9
                end = L.mp(inv); c['guar'] += max(end, 0) if pk is not None else 0
                if pk is not None: c['giveback'] += pk - max(end, 0)
                c['cap'] += inv['UP'][1] + inv['DOWN'][1]
                c['xq'] += (inv['UP'][0] + inv['DOWN'][0]) - (si['UP'][0] + si['DOWN'][0])
                c['xusd'] += (inv['UP'][1] + inv['DOWN'][1]) - (si['UP'][1] + si['DOWN'][1])
                c['n'] += 1; cache.append((s, up, b, el, dr))
            pct = None
            if pol not in ('LIVE',):
                pl = []
                for seed in range(seeds):
                    rng = random.Random(seed); pl.append(sum(L.pnl(G.placebo(s, el, dr, rng), up) - b for s, up, b, el, dr in cache))
                tot = sum(d)
                pct = (sum(x < tot - 1e-9 for x in pl) + 0.5 * sum(abs(x - tot) <= 1e-9 for x in pl)) / len(pl)
                c['placebo_mean'] = st.mean(pl)
            res.setdefault(pol, {})[sp] = dict(c, pct=pct)
            T.update({k: v for k, v in c.items() if k != 'placebo_mean'})
            parts.append('%s d%+.4f[%s] vsR2 %+.4f losing %d->%d guar %.3f gb %.3f cap %.2f +q %.2f +$ %.2f' % (
                sp, c['dlive'], '-' if pct is None else '%.2f' % pct, c['dstrict'], c['bneg'], c['neg'], c['guar'],
                c['giveback'], c['cap'], c['xq'], c['xusd']))
        res[pol]['ALL'] = dict(T)
        lines.append('%-9s | %s || ALL d%+.4f vsR2 %+.4f losing %d->%d guar %.3f gb %.3f cap %.2f +q %.2f +$ %.2f' % (
            pol, ' | '.join(parts), T['dlive'], T['dstrict'], T['bneg'], T['neg'], T['guar'], T['giveback'], T['cap'], T['xq'], T['xusd']))
    os.makedirs(OUT, exist_ok=True)
    open(OUT + 'eval.txt', 'w').write('\n'.join(lines) + '\n'); json.dump(res, open(OUT + 'eval.json', 'w'), indent=1)
    print('\n'.join(lines))


def locksize():
    """Lock size vs the guarantee cost of one typical leg: can a lock fund even one more leg?"""
    first = []; peak = []; leg = []
    for slug in L.W:
        inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}; f0 = None; pk = None
        for t, s, q, p, o in L.fills_of(slug):
            b = L.mp(inv); h0 = held(inv)
            inv[s][0] += q; inv[s][1] += q * p; a = L.mp(inv)
            if h0 and b >= -EPS and a < b - EPS: leg.append(b - a)
            if held(inv) and a >= -EPS:
                f0 = a if f0 is None else f0; pk = a if pk is None else max(pk, a)
        if f0 is not None: first.append(f0); peak.append(pk)
    q = lambda v, x: sorted(v)[min(len(v) - 1, int(x * len(v)))]
    out = ['REPLAY/observed, 107 windows. Guarantee $ at first lock and at peak; guarantee cost of one lock-lowering fill.']
    for name, v in (('first-lock w', first), ('peak w', peak), ('one lock-lowering fill cost', leg)):
        out.append('%-28s n=%3d p10 %.4f p25 %.4f median %.4f p75 %.4f p90 %.4f max %.4f' % (
            name, len(v), q(v, .1), q(v, .25), q(v, .5), q(v, .75), q(v, .9), max(v)))
    ml = st.median(leg)
    for thr in (0.01, ml, 0.02):
        out.append('locks whose PEAK exceeds %.4f + M(0.01): %d/%d' % (thr, sum(x > thr + 0.01 for x in peak), len(peak)))
    os.makedirs(OUT, exist_ok=True); open(OUT + 'locksize.txt', 'w').write('\n'.join(out) + '\n'); print('\n'.join(out))


if __name__ == '__main__':
    {'freeze': freeze, 'eval': evaluate, 'locksize': locksize}[sys.argv[1]]()
