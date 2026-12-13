import json, glob, pickle, sys
out = {}
for f in sorted(glob.glob(sys.argv[1] + '/calib/*.jsonl')):
    for l in open(f):
        if '"model"' not in l: continue
        r = json.loads(l)
        if r.get('kind') != 'model' or 'btc-updown-5m' not in r.get('slug', ''): continue
        out.setdefault(r['slug'], []).append((r['recv_t'], r['event_ts'], r['a_now'], r['strike'], r['sigma_per_s'], r['seconds_left']))
for k in out: out[k].sort()
pickle.dump(out, open(sys.argv[2], 'wb'))
print(len(out), sum(len(v) for v in out.values()))
