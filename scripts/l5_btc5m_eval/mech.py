"""Objective 3: classify every fill that LOWERED a non-negative guaranteed floor (min payoff) by the
mechanism that let the order exist: the order's placement step (why, time, floor at placement) and whether
it had been cancelled before it filled. Dollar impact = floor reduction caused by that fill."""
import io,contextlib,os,sys,json,collections
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
f=L.f
def placements(slug):
    P={};C={}
    for r in sorted(L.S[slug],key=lambda r:f(r['step']) or 0):
        if r['why']=='SYNTHETIC_VENUE_FINAL': continue
        t=f(r['t']);mpv=f(r['min_payoff'])
        for x in json.loads(r['placed'] or '[]'):
            if len(x)>=4: P[x[3]]=(t,r['why'],x[0],float(x[1]),float(x[2]),mpv,r['action'])
        for x in json.loads(r['cancelled'] or '[]'):
            oid=x[-1] if isinstance(x,list) else x
            C.setdefault(oid,t)
    return P,C
SP=os.environ.get('L5_EVAL_SCRATCH','reports/evidence/')
import gzip,glob
LOGS=[SP+'logs/all.jsonl',SP+'logs/c1800_full.jsonl',SP+'logs/camp1505.jsonl']+[l.strip() for l in open(SP+'r1_logfiles.txt')]+['reports/evidence/r1_20261205/l5_btc5m_live_r1_logs.jsonl.gz']
SZ={}
def msgs(fn):
    if not os.path.exists(fn): return
    t=(gzip.open(fn,'rt') if fn.endswith('.gz') else open(fn)).read()
    if t.lstrip().startswith('{"scope"'):
        for d in json.loads(t)['deploy']: yield d['message']
    else:
        for l in t.splitlines():
            try: yield json.loads(l)['message']
            except Exception: pass
for fn in LOGS:
    for m in msgs(fn):
        if not m.startswith('L5_BTC5M_STEP '): continue
        d=json.loads(m[len('L5_BTC5M_STEP '):]);ps=(d.get('sizing') or {}).get('payoff_sizing') or {}
        for pl in d.get('placed') or []:
            SZ[pl[3]]=((ps.get(pl[0]) or {}).get('why') or d.get('why'),ps.get(pl[0]))
rows=[];agg=collections.defaultdict(lambda:[0,0.0]);camp_of={}
for slug,w in L.W.items():
    P,C=placements(slug);inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};peak=None
    for t,s,q,p,oid in L.fills_of(slug):
        before=L.mp(inv);held=inv['UP'][0]+inv['DOWN'][0]>0
        inv[s][0]+=q;inv[s][1]+=q*p;after=L.mp(inv)
        if not(held and before>=-1e-12 and after<before-1e-12): continue
        red=before-max(after,-1e9)
        pl=P.get(oid)
        if oid=='LATE': m='LATE_VENUE_FILL(after last step)';why='LATE'
        elif pl is None: m='UNKNOWN_PLACEMENT';why='?'
        else:
            pt,why,ps,pp,pq,pmp,act=pl
            why=SZ.get(oid,('NOLOG:'+why,None))[0]
            locked_at_place=pmp is not None and pmp>=-1e-12 and pt is not None
            if oid in C and C[oid]<=t: m='FILLED_AFTER_CANCEL_SENT(cancel race)'
            elif not locked_at_place: m='PRE_LOCK_ORDER_STILL_RESTING'
            else: m='%s_PLACED_WHILE_LOCKED'%why
        k=(m,why);agg[k][0]+=1;agg[k][1]+=min(red,before) if after<0 else red
        rows.append(dict(slug=slug,camp=w['id_campaign'],t=t,side=s,q=q,p=p,why=why,mech=m,before=before,after=after,
                         place_t=pl[0] if pl else None,place_mp=pl[5] if pl else None,cancel_t=C.get(oid)))
json.dump(rows,open(os.environ.get('L5_EVAL_OUT','/dev/null'),'w'),indent=0)
tot=sum(v[1] for v in agg.values())
print('lock-reducing fills %d, floor reduction $%.4f'%(len(rows),tot))
for (m,why),(n,d) in sorted(agg.items(),key=lambda x:-x[1][1]): print('%-52s %-18s %3d fills $%.4f %4.1f%%'%(m,why,n,d,100*d/tot))
# cross: of those that dropped below zero (lock destroyed)
br=[r for r in rows if r['after']<0]
print('fills that took floor from >=0 to <0: %d, by mech:'%len(br),collections.Counter(r['mech'] for r in br).most_common())
