"""PMUS_REWARD_LEDGER on vs off on the runtime harness (config D ladder).

    E='AB_STRESS_LADDER=1 AB_PACE=30 AB_STEPS=400 AB_BOOK_OWN=1'
    env $E AB_LIMITS=expanded AB_OUT=/tmp/off.txt \
        python3 analysis/l5/sports/throughput/flags_on_runtime.py
    env $E AB_LIMITS=expanded AB_OUT=/tmp/on.txt AB_ENV_JSON='{
        "PMUS_REWARD_LEDGER":"1","PMUS_REWARD_LEDGER_LOG_S":"120",
        "PMUS_REWARD_LEDGER_MIN_GAP_S":"0"}' \
        python3 analysis/l5/sports/throughput/flags_on_runtime.py
    python3 analysis/l5/sports/throughput/reward_ledger_compare.py \
        /tmp/off.txt /tmp/on.txt

1. The ORDER / cancel / fill / quote-decision stream must be identical line
   for line (the log stamp `t` removed). Exit 1 otherwise.
2. Every other line is compared after removing the ledger's own lines and
   the heartbeat `reward_ledger` key, floats rounded to 0.1: the harness
   clock advances 1 ms per clock call and each extra log line stamps one,
   so *_s age fields drift by milliseconds (reported, not a failure).
30 Nov 2026, AB_LIMITS current and expanded: stream identical (603 and 326
lines). Theoretical scenario: no venue, no orders, no money."""
import json, re, sys, collections
STREAM = re.compile(r'^(ORDER|ORDER_.*|BEST_BID_.*|FILL|PAIR_LOCKED|.*cancel.*|.*CANCEL.*|order_.*|RN1_QUOTE|released_.*|SAFETY_LATCH)$')
ISO = re.compile(r'20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(\+00:00|Z)?')
def rnd(x):
    if isinstance(x, dict): return {k: rnd(v) for k, v in x.items()}
    if isinstance(x, list): return [rnd(v) for v in x]
    if isinstance(x, float): return round(x, 1)
    if isinstance(x, str) and re.fullmatch(r'-?\d+\.\d{3,}', x): return str(round(float(x), 1))
    return x
def load(fn):
    stream, rest, kinds = [], [], collections.Counter()
    for l in open(fn):
        i = l.find('{')
        if i < 0: continue
        try: d = json.loads(l[i:])
        except Exception: continue
        k = str(d.get('kind')); kinds[k] += 1
        if k.startswith('REWARD_LEDGER'): continue
        d.pop('t', None)
        if k == 'heartbeat': d.pop('reward_ledger', None)
        if STREAM.match(k):
            stream.append(ISO.sub('TS', json.dumps(d, sort_keys=True)))
        rest.append(ISO.sub('TS', json.dumps(rnd(d), sort_keys=True)))
    return stream, rest, kinds
sa, ra, ka = load(sys.argv[1]); sb, rb, kb = load(sys.argv[2])
print('stream kinds:', {k: (ka[k], kb[k]) for k in sorted(ka) if STREAM.match(k)})
print('ledger lines (on):', {k: v for k, v in kb.items() if k.startswith('REWARD_LEDGER')})
ok1 = sa == sb
nd = sum(1 for x, y in zip(ra, rb) if x != y) + abs(len(ra) - len(rb))
print('ORDER/cancel/fill stream: %d lines, %s' % (len(sa), 'IDENTICAL' if ok1 else 'DIFFERENT'))
print('all other lines: %d, differing after ms rounding: %d' % (len(ra), nd))
if not ok1:
    for x, y in zip(sa, sb):
        if x != y: print(x[:500]); print(y[:500]); break
sys.exit(0 if ok1 else 1)
