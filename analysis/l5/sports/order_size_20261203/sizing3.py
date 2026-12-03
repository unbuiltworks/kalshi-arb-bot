import json, sys, statistics as st
sys.path.insert(0, 'evchk')
from src import pmus_sports_rewards as R, pmus_reward_campaign as RC
books = json.load(open('sizing/books.json')); progs = json.load(open('sizing2/programs.json'))
TICK, CAL = 0.01, RC.CAL
SIZES = (1, 5, 10, 25, 50, 100)
PERIOD_H = {'live': 3.0, 'day_of': 24.0}     # per-second pool rate convention (engine default live 3 h)
def pad(lv, isb, tgt):
    lv = [list(x) for x in lv if 0 < x[0] < 1]; tot = sum(q for _, q in lv)
    if lv and tot < tgt:
        nx = round(lv[-1][0] + (-TICK if isb else TICK), 4)
        if 0 < nx < 1: lv.append([nx, tgt - tot])
        else: lv[-1][1] += tgt - tot
    return lv
out = {}
for slug, b in books.items():
    p = progs.get(slug)
    if not p or not b.get('bids') or not b.get('asks'): continue
    bb, ba = b['bids'][0][0], b['asks'][0][0]
    for tp in p['timePeriods']:
        if tp.get('status') != 'active': continue
        per = tp['period']; tgt = float(tp['targetSize'])
        PER = {"df": float(tp['discountFactor']), "targetSize": tgt, "maxSpread": tp.get('maxSpread'),
               "pool_rate_usd_s": float(tp['rewardPool']) / (PERIOD_H.get(per, 24.0) * 3600)}
        md = {"bids": [{"px": x, "qty": q} for x, q in pad(b['bids'], True, tgt)],
              "offers": [{"px": x, "qty": q} for x, q in pad(b['asks'], False, tgt)]}
        row = []
        for S in SIZES:
            qy, qn = S / max(bb, .05), S / max(1 - ba, .05)
            est = R.ladder_quote_estimate(md, PER, [(bb, qy)], [(round(1 - ba, 4), qn)], TICK, [], [])
            row.append((est['rate_usd_s'] * 3600 * CAL, qy + qn, est.get('max_spread_ok')))
        out.setdefault((b['lg'], per), []).append(dict(slug=slug, spread=round(ba - bb, 3), ms=tp.get('maxSpread'), tgt=tgt, pool=tp['rewardPool'], row=row))
for (lg, per), rs in sorted(out.items()):
    med = [st.median(r['row'][i][0] for r in rs) for i in range(len(SIZES))]
    print("%-9s %-6s n=%d pool=%s tgt=%s ms=%s spread_med=%.2f  cons $/h at $%s: %s" % (lg, per, len(rs), rs[0]['pool'], int(rs[0]['tgt']), rs[0]['ms'], st.median(r['spread'] for r in rs), "/".join(map(str, SIZES)), " ".join("%.3f" % m for m in med)))
json.dump({"%s|%s" % k: v for k, v in out.items()}, open('sizing2/rates.json', 'w'))
