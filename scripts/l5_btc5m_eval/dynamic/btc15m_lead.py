"""Related-market lead: does the BTC15m book (recorder ladder tape) move before OUR BTC5m maker fills, and does
that predict which fills are bad -- in particular BEFORE the BTC5m book itself has moved?
Both markets settle on the same BTC index, so a BTC15m UP-mid move is a direction signal for BTC5m.

For each venue-confirmed BTC5m fill (fills131.pkl) inside the tape span (15:00-17:05Z 5 Dec):
  x15_rest = BTC15m UP-mid change from placement to the last BTC5m step before the fill, in the FILLED SIDE's
             terms (DOWN fill: sign flipped);   x15_10 / x15_30 = the same over the last 10 s / 30 s before that step
  d_mid    = BTC5m side mid change over the same span (from event_conditioned.py)
Question asked of every split: settled value per contract (won - price), +60 s markout, window-clustered CIs.
usage: L5_OPENING_STUDY_DIR=... python3 btc15m_lead.py fills131.pkl btc15m_touch.csv.gz"""
import os, sys, csv, gzip, bisect, io, contextlib, runpy, collections
tape = sys.argv[2]
sys.argv = [sys.argv[0], sys.argv[1], 'CURRENT']
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    G = runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'event_conditioned.py'))
rows, S, line = G['rows'], G['S'], G['line']
F = {(x['slug'], x['t'], x['p'], x['q']): x for x in G['F']}
T15 = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(tape, 'rt')):
    T15[r['slug']].append((float(r['t']), (float(r['bid']) + float(r['ask'])) / 2))
for k in T15: T15[k].sort()
lo_t = min(v[0][0] for v in T15.values()); hi_t = max(v[-1][0] for v in T15.values())
def m15(t):
    """BTC15m UP mid at t: the live 15m window containing t (slug by start time), last tape row at or before t,
    no older than 15 s; None otherwise."""
    import datetime as dt
    st = dt.datetime.fromtimestamp(t, dt.timezone.utc)
    start = st.replace(minute=st.minute - st.minute % 15, second=0, microsecond=0)
    slug = 'cpc-btc-updown-15m-' + start.strftime('%Y-%m-%d-%H%Mz')
    v = T15.get(slug)
    if not v: return None
    i = bisect.bisect_right([a for a, _ in v], t) - 1
    if i < 0 or t - v[i][0] > 15: return None
    return v[i][1], slug
def last_step_before(r):
    st = S[r['slug']]; T = [y[0] for y in st]
    i = bisect.bisect_left(T, r['t']) - 1
    return st[i][0] if i >= 0 else None
import datetime as _dt
def w0(slug):
    """BTC5m window start epoch from the slug (step/fill times are seconds into the window)."""
    return _dt.datetime.strptime(slug[-16:], '%Y-%m-%d-%H%Mz').replace(tzinfo=_dt.timezone.utc).timestamp()
out = []
for r in rows:
    x = F.get((r['slug'], r['t'], r['p'], r['q']))
    if not x: continue
    if not (lo_t + 30 <= w0(r['slug']) + x['t_place'] and w0(r['slug']) + r['t'] <= hi_t): continue
    tb = last_step_before(r)
    if tb is None or tb < x['t_place']: tb = x['t_place']
    tb += w0(r['slug']); tp = w0(r['slug']) + x['t_place']
    sg = 1 if x['side'] == 'UP' else -1
    a, b, c10, c30 = m15(tp), m15(tb), m15(tb - 10), m15(tb - 30)
    if None in (a, b) or a[1] != b[1]: continue     # same BTC15m window only (no rollover jumps)
    r = dict(r); r['x15_rest'] = sg * (b[0] - a[0])
    r['x15_10'] = None if c10 is None or c10[1] != b[1] else sg * (b[0] - c10[0])
    r['x15_30'] = None if c30 is None or c30[1] != b[1] else sg * (b[0] - c30[0])
    out.append(r)
print('== %d BTC5m fills inside the BTC15m tape (15:00-17:05Z 5 Dec), %d windows' % (len(out), len({r['slug'] for r in out})))
line('all', out)
for key, lab in (('x15_rest', 'BTC15m move while resting'), ('x15_30', 'BTC15m move, last 30 s'), ('x15_10', 'BTC15m move, last 10 s')):
    print('-- %s (filled side terms)' % lab)
    z = [r for r in out if r[key] is not None]
    line('against >= 1c', [r for r in z if r[key] <= -.01])
    line('flat (+-1c)', [r for r in z if -.01 < r[key] < .01])
    line('for >= 1c', [r for r in z if r[key] >= .01])
print('-- LEAD TEST: BTC5m book NOT yet moved against us (d_mid > -1c)')
z = [r for r in out if r['d_mid'] > -.01]
for key in ('x15_rest', 'x15_30', 'x15_10'):
    zz = [r for r in z if r[key] is not None]
    line('%s against >= 1c' % key, [r for r in zz if r[key] <= -.01])
    line('%s not against' % key, [r for r in zz if r[key] > -.01])
print('-- BTC5m book already moved against (d_mid <= -1c), for reference')
line('d_mid <= -1c', [r for r in out if r['d_mid'] <= -.01])
print('-- completions only, BTC5m book not yet moved')
z = [r for r in out if r['kind'] == 'completion' and r['d_mid'] > -.01]
line('x15_rest against >= 1c', [r for r in z if r['x15_rest'] <= -.01])
line('x15_rest not against', [r for r in z if r['x15_rest'] > -.01])
