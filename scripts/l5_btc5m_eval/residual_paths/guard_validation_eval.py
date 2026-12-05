"""Evaluation of the 2-hour GUARD VALIDATION (guard on in EVERY window; no control arm).
Plan: reports/l5_btc5m_guard_2h_validation_20261205.md. The comparison is EXISTING live data, not a
new control arm: the current-build baseline (OOS + FRESH + AB windows of fills131.pkl) as (A) actual,
(L) lock-and-grow replay and (G) guard + lock-and-grow replay -- the last is what the campaign should
look like if the room the guard frees is NOT re-spent.

usage: python3 guard_validation_eval.py BASELINE_fills.pkl CAMPAIGN_fills.pkl CAMPAIGN_windows.csv

V1 fidelity (decisive): extending contracts bought below our last same-side fill (placement anchor),
   recovery excluded, in ANY campaign window. Pass: <= 0.01 contracts in total.
V2 redirection (the economic question): per-window campaign means against the baseline, with the
   resolution a 24-window campaign has (2 standard errors of the baseline spread):
     capital deployed, matched contracts, at/above-anchor extension, completion contracts.
   REDIRECTED if matched contracts or at/above-anchor extension exceed G by >= 2 SE (the freed room
   was spent on accumulation that the replay cannot create); NOT REDIRECTED if both are within 2 SE of
   G; reported with the capital and settled-per-$ deltas either way.
V3 economics (reported, labelled underpowered): settled, matched and residual P&L per window
   against A / L / G, settled per $ deployed.
V4 pooled: the campaign windows appended to the baseline, attribution re-run (blocker.py tables)."""
import os, sys, csv, math, pickle, statistics as st, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
base_pkl, camp_pkl, camp_csv = sys.argv[1:4]
sys.argv = sys.argv[:2]; os.environ.setdefault('SEEDS', '1')
import evaluate as E, replay as R, validation_baseline as VB, marginal as M
TICK = 0.005
CAMP = collections.defaultdict(list)
for x in pickle.load(open(camp_pkl, 'rb')): CAMP[x['slug']].append(x)
rows = list(csv.DictReader(open(camp_csv)))
# ---------------------------------------------------------------- V1
allf = [x for v in CAMP.values() for x in v]
M.state(allf)
viol, ext = [], 0.0
for x in allf:
    s = x['side']
    d0 = max(0.0, -x['imb_before'] if s == 'UP' else x['imb_before'])
    e = 0.0 if x['cmp'] else max(0.0, x['q'] - d0)
    ext += e
    lp = x.get('last_same_p')
    if e > 1e-9 and lp is not None and x['p'] < lp - TICK and x.get('step_why') != 'RECOVERY_MAKER':
        viol.append((x['slug'][-16:], s, x['p'], lp, round(e, 4), x.get('step_why')))
vq = sum(v[4] for v in viol)
print('V1 fidelity: extending contracts below the placement anchor %.4f of %.4f in %d fills -> %s'
      % (vq, ext, len(viol), 'PASS' if vq <= 0.01 + 1e-12 else 'FAIL'))
for v in viol[:20]: print('   ', v)
# ---------------------------------------------------------------- baseline
B = {a: [] for a in VB.arms}
for slug, fl in sorted(E.W.items()):
    if E.split(slug) == 'EARLY': continue
    for a, (rule, lock) in VB.arms.items(): B[a].append(VB.per_window(fl, E.UPW[slug], rule, lock))
camp = []
for slug, fl in sorted(CAMP.items()):
    up = fl[0]['won'] if fl[0]['side'] == 'UP' else not fl[0]['won']
    camp.append(VB.per_window(fl, up, None, None))       # actual campaign fills
n = len(camp)
print('campaign windows with fills %d; armed windows in windows.csv %d' % (n, len(rows)))
if not n:
    sys.exit(0)
def mean(v, k): return st.mean(w[k] for w in v)
def se(v, k, m): return st.stdev(w[k] for w in v) / math.sqrt(m)
# ---------------------------------------------------------------- V2
A, L, G = (B[a] for a in VB.arms)
print('V2 per-window means: campaign | A actual | L lock replay | G guard+lock replay (2 SE at n=%d)' % n)
for k in ('capital', 'matched_ct', 'ext_at_above', 'ext_below', 'completion_ct', 'win_win', 'unbalanced'):
    print('   %-14s %+8.4f | %+8.4f | %+8.4f | %+8.4f (+-%.4f)' % (k, mean(camp, k), mean(A, k), mean(L, k), mean(G, k), 2 * se(G, k, n)))
red = [k for k in ('matched_ct', 'ext_at_above') if mean(camp, k) >= mean(G, k) + 2 * se(G, k, n)]
flat = all(abs(mean(camp, k) - mean(G, k)) < 2 * se(G, k, n) for k in ('matched_ct', 'ext_at_above'))
if vq > 0.01 + 1e-12:
    print('V2 verdict: NOT READ -- V1 failed, so below-anchor buys feed matched contracts and would fake a redirection')
else:
  print('V2 verdict: %s' % ('REDIRECTED (%s above the no-redirection replay by >= 2 SE)' % ','.join(red) if red
                            else ('NOT REDIRECTED (within 2 SE of the no-redirection replay)' if flat else 'INCONCLUSIVE')))
# ---------------------------------------------------------------- V3
print('V3 per-window (UNDERPOWERED; settled = fills at settlement, realized only once cash-confirmed):')
for k in ('settled', 'matched', 'residual'):
    print('   %-9s campaign %+8.4f | A %+8.4f | L %+8.4f | G %+8.4f (2 SE %.4f)' % (k, mean(camp, k), mean(A, k), mean(L, k), mean(G, k), 2 * se(G, k, n)))
cs, cc = sum(w['settled'] for w in camp), sum(w['capital'] for w in camp)
print('   settled per $: campaign %+.4f | A %+.4f | G %+.4f' % (cs / cc if cc else 0, sum(w['settled'] for w in A) / sum(w['capital'] for w in A),
                                                            sum(w['settled'] for w in G) / sum(w['capital'] for w in G)))
v = [float(r['out_settled_pnl'] or 0) for r in rows]
if v: print('   windows.csv armed windows %d: settled sum %+.4f mean %+.5f' % (len(v), sum(v), st.mean(v)))
# ---------------------------------------------------------------- V4
pooled = pickle.load(open(base_pkl, 'rb')) + allf
out = os.path.join(os.path.dirname(os.path.abspath(camp_pkl)), 'pooled_fills.pkl')
pickle.dump(pooled, open(out, 'wb'))
print('V4 pooled fill table written: %s (%d fills, %d windows). Re-run: blocker.py, blocker_tables.py, incr_control.py on it.'
      % (out, len(pooled), len({x['slug'] for x in pooled})))
