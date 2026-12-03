import csv, json, statistics as st, collections
rows = list(csv.DictReader(open('evchk/analysis/l5/sports/reward_grouping_20261202/rows_116.csv')))
emp = collections.defaultdict(list); qty = collections.defaultdict(list)
for x in rows:
    s = x['marketSlug']; 
    if not s.startswith('aec-') or x['period'] != 'live': continue
    lg = s.split('-')[1]; cm = float(x['rest_contract_min_approx'] or 0)
    if cm <= 0: continue
    emp[lg].append(float(x['reward_usd']) / (cm / 60)); qty[lg].append(float(x['mean_qty'] or 0))
rates = json.load(open('sizing2/rates.json'))
SIZES = (1, 5, 10, 25, 50, 100); FILL = 0.54; COSTS = (0.015, 0.04, 0.077)
print("league  n_hist  hist $/contract-h (median)  hist mean qty | model $/contract-h at hist qty  scale")
res = {}
for lg in ('atp', 'wta', 'atpdb', 'wtadb', 'itfme', 'itfwo', 'nhl', 'utr', 'cs2', 'dota2', 'valorant'):
    rs = rates.get(lg + '|live')
    if not rs: continue
    e = st.median(emp[lg]) if emp[lg] else None
    # model per-contract-hour at $1 (closest to historical 1-2 contracts)
    m1 = st.median(r['row'][0][0] / r['row'][0][1] for r in rs)
    k = min(1.0, e / m1) if e else None
    out = []
    for i, S in enumerate(SIZES):
        rew = st.median(r['row'][i][0] for r in rs) * (k if k is not None else 1.0)
        c = st.median(r['row'][i][1] for r in rs)
        out.append((S, rew, c, [rew - FILL * c * cc for cc in COSTS]))
    res[lg] = dict(n_hist=len(emp[lg]), emp=e, m1=m1, k=k, out=out)
    print("%-8s %3d  %s  %s | %.3f  %s" % (lg, len(emp[lg]), "%.3f" % e if e else "  -  ", "%.2f" % st.median(qty[lg]) if qty[lg] else "-", m1, "%.3f" % k if k else "none (model only)"))
print("\nper LIVE market-hour, history-scaled: S | reward | contracts resting | net at cost 1.5c / 4c / 7.7c per filled contract (fills %.2f/contract-h)" % FILL)
for lg, d in res.items():
    print(lg, "  ".join("$%d: %.2f r, %.0f q, %+.2f/%+.2f/%+.2f" % (S, rw, c, *n) for S, rw, c, n in d['out']))
json.dump(res, open('sizing2/scaled.json', 'w'))
