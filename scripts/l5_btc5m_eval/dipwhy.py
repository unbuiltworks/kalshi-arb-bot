"""For each lock-breaking fill, which sizing path placed the order?"""
import json,glob,collections,io,contextlib,sys
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
SP=__import__('os').environ.get('L5_EVAL_SCRATCH','reports/evidence/')
files=[SP+'logs/all.jsonl',SP+'logs/c1800_full.jsonl',SP+'logs/camp1505.jsonl']+[l.strip() for l in open(SP+'r1_logfiles.txt')]
why={}
def msgs(fn):
    t=open(fn).read()
    if t.lstrip().startswith('{"scope"'):
        for d in json.loads(t)['deploy']: yield d['message']
    else:
        for l in t.splitlines():
            try: yield json.loads(l)['message']
            except Exception: pass
for fn in files:
    for m in msgs(fn):
        if not m.startswith('L5_BTC5M_STEP '): continue
        d=json.loads(m[len('L5_BTC5M_STEP '):])
        ps=(d.get('sizing') or {}).get('payoff_sizing') or {}
        for pl in d.get('placed') or []:
            s,px,q,oid=pl[:4]; why[oid]=(ps.get(s) or {}).get('why') or d.get('why')
c=collections.Counter();tot=collections.Counter()
for slug in L.W:
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
    for t,s,q,p,oid in L.fills_of(slug):
        b=L.mp(inv);inv[s][0]+=q;inv[s][1]+=q*p;a=L.mp(inv)
        if b>=0 and a<b-1e-12 and inv['UP'][0]+inv['DOWN'][0]-q>0:
            k=why.get(oid,'UNKNOWN' if oid!='LATE' else 'LATE');c[k]+=1;tot[k]+=b-a
for k,v in c.most_common(): print('%-28s %3d fills  lock reduction $%.4f'%(k,v,tot[k]))
