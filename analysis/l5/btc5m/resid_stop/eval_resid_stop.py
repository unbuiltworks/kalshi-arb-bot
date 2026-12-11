"""MODELLED counterfactual of L5_BTC5M_WINWIN_RESID_STOP_QTY on the fcv campaign
fills (venue-reported). Usage: python eval_resid_stop.py FILLS.json [OUT.json]
Outcomes: last-STEP UP mid per window (from fcv_analysis.md section 1); 0605z
is pending at the venue and takes its last-mid outcome (UP)."""
import json, random, sys, collections
LAST_MID = {'0550z': .985, '0555z': .015, '0605z': .965, '0610z': .075, '0615z': .04,
 '0620z': .98, '0625z': .985, '0630z': .985, '0635z': .985, '0640z': .985, '0645z': .955,
 '0650z': .015, '0655z': .025, '0700z': .905, '0705z': .015, '0710z': .985, '0715z': .015,
 '0720z': .98, '0725z': .27, '0730z': .015, '0735z': .015, '0740z': .015, '0745z': .015}
OUT = {w: ('UP' if m > .5 else 'DOWN') for w, m in LAST_MID.items()}
OTH = {'UP': 'DOWN', 'DOWN': 'UP'}
f = json.load(open(sys.argv[1]))
byw = collections.defaultdict(list)
for x in f: byw[x['w']].append(x)
for w in byw: byw[w].sort(key=lambda x: x['seq'])
val = lambda x, q: q * ((1.0 if x['side'] == OUT[x['w']] else 0.0) - x['px'])

def sim(block_fn):
    """block_fn(fill, cf_unmatched_of_its_side) -> bool (ww_directional only).
    Completions are trimmed by the completion deficit the removals created."""
    res = {}
    for w, fills in byw.items():
        act = {'UP': 0.0, 'DOWN': 0.0}; cf = dict(act)
        pnl = 0.0; blocked = []; lost = []
        for x in fills:
            s, o, q = x['side'], OTH[x['side']], x['qty']
            keep = q
            if x['role'] == 'ww_directional':
                if block_fn(x, round(cf[s] - cf[o], 6)):
                    keep = 0.0; blocked.append(x)
            elif x['role'].startswith('completion'):
                deficit = max(0.0, (act[o] - act[s]) - (cf[o] - cf[s]))
                cut = min(q, deficit)
                if cut > 1e-9:
                    keep = q - cut; lost.append((x, cut))
            act[s] += q; cf[s] += keep
            pnl += val(x, keep)
        res[w] = dict(pnl=pnl, blocked=blocked, lost=lost)
    return res

base = sim(lambda x, u: False)
B0 = sum(r['pnl'] for r in base.values())
ww = [x for x in f if x['role'] == 'ww_directional']
out = {'base_modelled_total': round(B0, 4), 'n_ww': len(ww), 'rules': {}}
rng = random.Random(20261211)
for thr in (0.10, 0.20, 0.30):
    r = sim(lambda x, u, t=thr: u >= t - 1e-9)
    tot = sum(v['pnl'] for v in r.values())
    blk = [x for v in r.values() for x in v['blocked']]
    lost = [(x, c) for v in r.values() for x, c in v['lost']]
    n = len(blk); draws = []
    for _ in range(5000):
        ids = set(id(x) for x in rng.sample(ww, n))
        rr = sim(lambda x, u: id(x) in ids)
        draws.append(sum(v['pnl'] for v in rr.values()) - B0)
    draws.sort()
    d = tot - B0
    out['rules'][str(thr)] = {
        'blocked': [[x['w'], x['side'], x['qty'], x['px'], round(x['tin']), round(val(x, x['qty']), 4)] for x in blk],
        'blocked_settled_value': round(sum(val(x, x['qty']) for x in blk), 4),
        'lost_completions': [[x['w'], x['side'], round(c, 4), x['px'], round(val(x, c), 4)] for x, c in lost],
        'lost_completion_value': round(sum(val(x, c) for x, c in lost), 4),
        'delta_total': round(d, 4),
        'per_window_delta': {w: round(r[w]['pnl'] - base[w]['pnl'], 4) for w in r if abs(r[w]['pnl'] - base[w]['pnl']) > 1e-9},
        'random_mean': round(sum(draws) / len(draws), 4),
        'random_p5_p95': [round(draws[250], 4), round(draws[4750], 4)],
        'P_random_ge_rule': round(sum(1 for x in draws if x >= d - 1e-12) / len(draws), 3)}
s = json.dumps(out, indent=1); print(s)
if len(sys.argv) > 2: open(sys.argv[2], 'w').write(s)
