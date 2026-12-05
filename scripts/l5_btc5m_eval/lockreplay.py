"""Subset replay: drop/truncate actual fills that would break a lock floor. Never adds fills."""
import csv,gzip,json,collections,sys,math
D=__import__('os').environ.get('L5_OPENING_STUDY_DIR','reports/evidence/btc5m_opening_study/')
W={r['id_slug']:r for r in csv.DictReader(open(D+'windows.csv'))}
S=collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D+'steps.csv.gz','rt')): S[r['slug']].append(r)
f=lambda x: float(x) if x not in ('',None,'None') else None
def fills_of(slug):
    st=sorted(S[slug],key=lambda r:(r['why']=='SYNTHETIC_VENUE_FINAL',f(r['step']) or 0))
    out=[];inv={'UP':[0,0],'DOWN':[0,0]}
    for r in st:
        if r['why']=='SYNTHETIC_VENUE_FINAL':
            for s,qk,ck in (('UP','q_up','cost_up'),('DOWN','q_down','cost_down')):
                dq=round(f(r[qk])-inv[s][0],6); dc=f(r[ck])-inv[s][1]
                if dq>1e-9: out.append((f(r['t']) or 300,s,dq,dc/dq,'LATE'))
            continue
        for s,q,p,oid in json.loads(r['fills'] or '[]'):
            q=float(q);p=float(p);out.append((f(r['t']),s,q,p,oid));inv[s][0]+=q;inv[s][1]+=q*p
    return out
def mp(inv): c=inv['UP'][1]+inv['DOWN'][1]; return min(inv['UP'][0]-c,inv['DOWN'][0]-c)
def run(slug,mode,F=0.0):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};locked=False;dropped=0.0
    for t,s,q,p,oid in fills_of(slug):
        cur=mp(inv)
        if cur>=0 and (inv['UP'][0]+inv['DOWN'][0])>0: locked=True
        floor=None
        if mode=='lock0' and cur>=0 and locked: floor=F
        if mode=='lockkeep' and cur>=0 and locked: floor=cur  # never reduce guaranteed profit
        if mode=='ever0' and locked: floor=min(F,cur) if cur<F else F
        if floor is not None:
            # max qty in 0.01 steps keeping mp>=floor
            ok=0.0;k=int(round(q*100))
            for n in range(k,0,-1):
                qq=n/100; t2={a:b[:] for a,b in inv.items()}; t2[s][0]+=qq;t2[s][1]+=qq*p
                if mp(t2)>=floor-1e-12: ok=qq;break
            if mode=='ever0' and cur<F and ok==0: ok=0  # once broken (late) only allow repairs
            dropped+=q-ok;q=ok
        if q>0: inv[s][0]+=q;inv[s][1]+=q*p
    return inv,dropped
def pnl(inv,up): c=inv['UP'][1]+inv['DOWN'][1]; return (inv['UP'][0] if up else inv['DOWN'][0])-c
res=collections.defaultdict(lambda: collections.Counter())
per=[]
for slug,w in sorted(W.items()):
    up=w['out_up_won']=='True'; fee=f(w['out_venue_fees_usd']) or 0
    base,_=run(slug,'base'); b=pnl(base,up)-fee
    row={'slug':slug,'camp':w['id_campaign'],'actual':f(w['out_settled_pnl']),'base':b}
    for m in ('lock0','lockkeep','ever0'):
        inv,dr=run(slug,m); row[m]=pnl(inv,up)-fee; row[m+'_drop']=dr; row[m+'_cap']=inv['UP'][1]+inv['DOWN'][1]
    row['base_cap']=base['UP'][1]+base['DOWN'][1]
    per.append(row)
    c=res[w['id_campaign']]
    for k in ('actual','base','lock0','lockkeep','ever0','base_cap','lock0_cap','lock0_drop'): c[k]+=row[k]
    c['n']+=1
    for m in ('base','lock0','lockkeep','ever0'): c[m+'_neg']+=row[m]<-1e-9; c[m+'_lossum']+=min(row[m],0)
json.dump(per,open(sys.argv[1] if len(sys.argv)>1 else "/dev/null","w"),indent=0)
print('%-17s %3s %8s %8s %8s %8s %8s | neg b/l0/lk  lossum b/l0  cap b/l0'%('camp','n','actual','base','lock0','lockkeep','ever0'))
T=collections.Counter()
for k,c in sorted(res.items()):
    T.update(c)
for k,c in sorted(res.items())+[('TOTAL',T)]:
    print('%-17s %3d %8.4f %8.4f %8.4f %8.4f %8.4f | %2d/%2d/%2d  %7.4f/%7.4f  %6.3f/%6.3f'%(k,c['n'],c['actual'],c['base'],c['lock0'],c['lockkeep'],c['ever0'],c['base_neg'],c['lock0_neg'],c['lockkeep_neg'],c['base_lossum'],c['lock0_lossum'],c['base_cap'],c['lock0_cap']))
