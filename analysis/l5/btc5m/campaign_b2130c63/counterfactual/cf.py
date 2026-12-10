import csv,json,math,random,statistics as st,datetime as dt
import os
S=os.environ.get('CF_INPUT_DIR','./')  # unpublished inputs carry raw order ids
def ts(u): return dt.datetime.fromisoformat(u.replace('Z','')[:26].rstrip('+00:00') if False else u.replace('Z','+00:00')[:26]+'+00:00')
def side(v,s): return v if s=='UP' else 1-v
# ---------- Friday
steps={};
for r in csv.DictReader(open(S+'fri_steps.csv')):
    if not r['yes_bid'] or not r['yes_ask']: continue
    b,a=float(r['yes_bid']),float(r['yes_ask'])
    steps.setdefault(r['window'],[]).append(dict(t=float(r['t_s']),bid=b,ask=a,mid=(b+a)/2,p=float(r['p_up']) if r['p_up'] else None,ids=r['placed_ids'].split(';'),bsh=float(r['yes_bid_shares'] or 0),ash=float(r['yes_ask_shares'] or 0)))
win={r['window']:r['winner'] for r in csv.DictReader(open(S+'fri_settlement.csv'))}
fset={r['window']:float(r['settled_net_usd']) for r in csv.DictReader(open(S+'fri_settlement.csv'))}
F=[]
for r in csv.DictReader(open(S+'fri_fills.csv')):
    w=r['window'];s=r['side'];oid=r['order_id']
    ps=[x for x in steps.get(w,[]) if oid in x['ids']]
    P=ps[0] if ps else None
    F.append(dict(ds='FRI',w='1204-'+w,t=float(r['t_fill_s']),side=s,px=float(r['own_price']),qty=float(r['qty']),maker=r['liquidity']=='MAKER',fee=float(r['venue_fee']),
      q=(side(P['p'],s) if P and P['p'] is not None else None),mid=(side(P['mid'],s) if P else None),tq=(P['t'] if P else None),win=1.0 if win[w]==s else 0.0,stp=steps.get(w,[]),known=True))
# ---------- today
R=list(csv.DictReader(open(S+'recon/acquisitions.csv')))
Q={r['seq']:r for r in R if r['kind']=='QUOTE'}
out={'1300z':('UP',False),'1325z':('DOWN',False),'1330z':('DOWN',False)}
tsteps={}
for r in R: tsteps.setdefault(r['window'],{})[float(r['t'])]=dict(t=float(r['t']),bid=float(r['bid']),ask=float(r['ask']),mid=float(r['mid_up']),bsh=float(r['bid_sh']),ash=float(r['ask_sh']),p=float(r['p_up']) if r['p_up'] else None)
for w in tsteps: tsteps[w]=sorted(tsteps[w].values(),key=lambda x:x['t'])
for r in R:
    if r['kind']!='FILL': continue
    w=r['window'];s=r['side'];qr=Q[r['seq']]
    o=r['window_outcome'];known=True
    if o.startswith('MATCHED'): o,known=out[w]
    F.append(dict(ds='LIVE',w='1210-'+w,t=float(r['t']),side=s,px=float(r['fill_px']),qty=float(r['filled_qty']),maker=True,fee=0.0,
      q=side(float(qr['p_up']),s) if qr['p_up'] else None,mid=side(float(qr['mid_up']),s),tq=float(qr['t']),win=1.0 if o==s else 0.0,stp=tsteps[w],known=known,obs_lag=True))
F.sort(key=lambda f:(f['w'],f['t']))
W=sorted(set(f['w'] for f in F))
def midat(f,t,before=True):
    c=[x for x in f['stp'] if (x['t']<t if before else x['t']>=t)]
    if not c: return None
    x=c[-1] if before else c[0]; return side(x['mid'],f['side'])
# role & features (baseline inventory)
for w in W:
    inv={'UP':0,'DOWN':0}
    for f in [x for x in F if x['w']==w]:
        o='DOWN' if f['side']=='UP' else 'UP'
        f['role']='ACQ' if inv[f['side']]>=inv[o]-1e-9 else 'CMP'
        inv[f['side']]+=f['qty']
        tb=f['t']-(5.6 if f['ds']=='LIVE' else 0)  # LIVE: fill happened after previous step; only info strictly before
        m0=midat(f,tb); m30=[side(x['mid'],f['side']) for x in f['stp'] if tb-30<=x['t']<tb]
        f['adv_move']=(max(m30)-m0) if (m30 and m0 is not None) else None   # drop of own-side mid in prior 30s
        for h in (10,30):
            m=midat(f,f['t']+h,before=False); f['mk%d'%h]=None if m is None else m-f['px']
def pnl(fs):
    res={};tot=0
    for w in W:
        g=[f for f in fs if f['w']==w];u=sum(f['qty'] for f in g if f['side']=='UP');d=sum(f['qty'] for f in g if f['side']=='DOWN')
        cost=sum(f['qty']*f['px']+f['fee'] for f in g);m=min(u,d)
        pay=sum(f['qty']*f['win'] for f in g);pl=pay-cost
        # split: matched pair cost avg
        cu=sum(f['qty']*f['px'] for f in g if f['side']=='UP')/u if u else 0;cd=sum(f['qty']*f['px'] for f in g if f['side']=='DOWN')/d if d else 0
        mp=m*(1-cu-cd);rp=pl-mp
        res[w]=dict(pl=pl,matched=mp,resid=rp,rq=abs(u-d),cost=cost,worst=cost-m,adds=sum(1 for f in g if f.get('role')=='ACQ'),n=len(g))
    return res
def apply(refuse,modeB=True):
    keep=[]
    for w in W:
        inv={'UP':0,'DOWN':0};hit=False
        for f in [x for x in F if x['w']==w]:
            if id(f) in refuse: hit=True; continue
            o='DOWN' if f['side']=='UP' else 'UP'
            g=dict(f)
            if modeB and hit and f['role']=='CMP':
                cap=max(0,inv[o]-inv[f['side']]); g['qty']=min(f['qty'],cap)
                if g['qty']<=1e-9: continue
            inv[f['side']]+=g['qty'];keep.append(g)
    return keep
ACQ=[f for f in F if f['role']=='ACQ' and f['maker']]
def guard(E): return {id(f) for f in ACQ if f['q'] is not None and f['q']-f['mid']>E}
def shrink(w,marg=0.0): return {id(f) for f in ACQ if f['q'] is not None and (f['mid']+(1-w)*(f['q']-f['mid']))-f['px']<marg}
def adv(k): return {id(f) for f in ACQ if f['adv_move'] is not None and f['adv_move']>=k*0.01-1e-9}
V={'baseline':set()}
for E in (0.03,0.05,0.08): V['guard_E%.2f'%E]=guard(E)
for w in (0.5,1.0):
    V['shrink_w%.1f_m0'%w]=shrink(w);V['shrink_w%.1f_m.01'%w]=shrink(w,0.01)
for k in (2,3,5): V['advcancel_k%d'%k]=adv(k)
V['shrink0.5m0+adv3']=V['shrink_w0.5_m0']|adv(3);V['guard.05+adv3']=guard(.05)|adv(3)
BW=[f for f in ACQ if f['win']-f['px']>0]
def metrics(name,ref,mode=True):
    k=apply(ref,mode);r=pnl(k);tot=lambda key,ds=None:sum(v[key] for w,v in r.items() if ds is None or w.startswith(ds))
    ka=[f for f in ACQ if id(f) not in ref];rq=tot('rq')
    rpc=sum(v['resid'] for v in r.values())/rq if rq else 0
    aq=sum(f['qty']*(f['win']-f['px']) for f in ka)/sum(f['qty'] for f in ka)
    mk={h:[f['mk%d'%h] for f in ka if f['mk%d'%h] is not None] for h in (10,30)}
    advf=[f for f in ka if f['mk30'] is not None and f['mk30']<0]
    kw=[f for f in BW if id(f) not in ref]
    return dict(v=name,refused=len(ref),pl=tot('pl'),fri=tot('pl','1204'),live=tot('pl','1210'),matched=tot('matched'),resid=tot('resid'),resid_per_ct=rpc,
      acq_q=aq,mk10=st.mean(mk[10]),mk30=st.mean(mk[30]),win_kept=len(kw)/len(BW),win_kept_usd=sum(f['qty']*(f['win']-f['px']) for f in kw)/sum(f['qty']*(f['win']-f['px']) for f in BW),
      adverse_n=len(advf),adverse_usd=sum(f['qty']*f['mk30'] for f in advf),adds=len(ka),addq=sum(f['qty'] for f in ka),
      eff_gross=tot('pl')/tot('cost'),eff_worst=tot('pl')/tot('worst'),r=r)
def thin(n,seed,mode=True):
    rnd=random.Random(seed); return {id(f) for f in rnd.sample(ACQ,n)}
out_rows=[];OUT={}
base=pnl(F)
chk={w:base[w]['pl'] for w in W}
for name,ref in V.items():
    for mode in (True,False):
        m=metrics(name,ref,mode)
        if ref:
            th=[metrics('t',thin(len(ref),s),mode)['pl'] for s in range(300)]
            m['thin_mean']=st.mean(th);m['thin_pctile']=sum(x<m['pl'] for x in th)/len(th)
        m['bound']='B_trimCMP' if mode else 'A_dropOnly'
        OUT[name+'|'+m['bound']]=m
with open(S+'cf/variants.csv','w') as fh:
    keys=[k for k in list(OUT.values())[2].keys() if k!='r']
    wr=csv.DictWriter(fh,keys);wr.writeheader()
    for m in OUT.values(): wr.writerow({k:(round(v,4) if isinstance(v,float) else v) for k,v in m.items() if k!='r'})
with open(S+'cf/per_window.csv','w') as fh:
    wr=csv.writer(fh);vs=[k for k in OUT if k.endswith('B_trimCMP')];wr.writerow(['window','venue_settled']+vs)
    for w in W: wr.writerow([w,fset.get(w[5:]) if w.startswith('1204') else '']+[round(OUT[v]['r'][w]['pl'],4) for v in vs])
print('baseline check FRI',round(sum(v for w,v in chk.items() if w.startswith('1204')),4),'venue',round(sum(fset.values()),4),'LIVE',round(sum(v for w,v in chk.items() if w.startswith('1210')),4))
print('n fills',len(F),'acq maker',len(ACQ),'with q',sum(f['q'] is not None for f in ACQ),'windows',len(W),'BW',len(BW))
for k,m in OUT.items(): print(k,{x:(round(y,3) if isinstance(y,float) else y) for x,y in m.items() if x not in('r','v','bound')})
# ---------- calibration (all fills with q, chronological split by window)
C=[f for f in F if f['q'] is not None]
half=W[:len(W)//2];
def brier(p,y): return st.mean((a-b)**2 for a,b in zip(p,y))
def ll(p,y): return -st.mean(b*math.log(min(max(a,1e-3),1-1e-3))+(1-b)*math.log(1-min(max(a,1e-3),1-1e-3)) for a,b in zip(p,y))
cal={}
tr=[f for f in C if f['w'] in half];te=[f for f in C if f['w'] not in half]
# Platt fit on train
a,b=1.0,0.0
for _ in range(3000):
    ga=gb=0
    for f in tr:
        x=math.log(max(f['q'],1e-3)/max(1-f['q'],1e-3));p=1/(1+math.exp(-(a*x+b)));ga+=(p-f['win'])*x;gb+=p-f['win']
    a-=0.05*ga/len(tr);b-=0.05*gb/len(tr)
pl_=lambda q:1/(1+math.exp(-(a*math.log(max(q,1e-3)/max(1-q,1e-3))+b)))
for nm,g in [('train_all',tr),('test_all',te),('test_ACQ',[f for f in te if f['role']=='ACQ']),('test_CMP',[f for f in te if f['role']=='CMP']),('LIVE_all',[f for f in C if f['ds']=='LIVE']),('ALL_q-mid>0.05',[f for f in C if f['q']-f['mid']>0.05])]:
    y=[f['win'] for f in g]
    cal[nm]=dict(n=len(g),windows=len(set(f['w'] for f in g)),outcome=st.mean(y),mean_q=st.mean(f['q'] for f in g),mean_mid=st.mean(f['mid'] for f in g),mean_px=st.mean(f['px'] for f in g),
      brier_q=brier([f['q'] for f in g],y),brier_mid=brier([f['mid'] for f in g],y),brier_platt=brier([pl_(f['q']) for f in g],y),ll_q=ll([f['q'] for f in g],y),ll_mid=ll([f['mid'] for f in g],y))
cal['platt']=dict(a=a,b=b,train_windows=len(half))
json.dump(cal,open(S+'cf/calibration.json','w'),indent=1)
for k,v in cal.items(): print(k,{x:round(y,3) for x,y in v.items()})
# ---------- task 4 taker completion at each post-fill imbalanced state
T=[];theta=0.095
for w in W:
    g=[x for x in F if x['w']==w];inv={'UP':0,'DOWN':0};cst={'UP':0,'DOWN':0}
    for f in g:
        inv[f['side']]+=f['qty'];cst[f['side']]+=f['qty']*f['px']
        h='UP' if inv['UP']>inv['DOWN'] else 'DOWN';l='DOWN' if h=='UP' else 'UP';d=inv[h]-inv[l]
        if d<1e-9: continue
        x=[s for s in f['stp'] if s['t']<=f['t']+(0 if f['ds']=='LIVE' else 1)]
        if not x: continue
        s=x[-1];askl=s['ask'] if l=='UP' else 1-s['bid'];dep=s['ash'] if l=='UP' else s['bsh']
        fee_r=round(theta*d*askl*(1-askl)+1e-12,2);fee_u=0.11*d*askl*(1-askl)
        ql=side(s['p'],l) if s['p'] is not None else None;ml=side(s['mid'],l)
        avgh=cst[h]/inv[h]
        lock=(cst['UP']+cst['DOWN']+d*askl+fee_u) <= max(inv['UP'],inv['DOWN'])  # min payout after completion >= cost
        wnr=g[0]["side"] if g[0]["win"]==1.0 else ("DOWN" if g[0]["side"]=="UP" else "UP"); wl=1.0 if wnr==l else 0.0
        realized=d*(wl-askl)-fee_u; lockv=max(inv['UP'],inv['DOWN'])-(cst['UP']+cst['DOWN']+d*askl+fee_u)
        T.append(dict(w=w,t=f['t'],d=d,ask=askl,depth=dep,q_l=ql,mid_l=ml,ev_q=None if ql is None else d*(ql-askl)-fee_u,ev_mid=d*(ml-askl)-fee_u,locked=lock,lockv=lockv,realized_vs_hold=realized,ds=f['ds']))
json.dump(T,open(S+'cf/taker_states.json','w'),indent=0)
for nm,sel in [('all',lambda t:True),('ev_q>0',lambda t:t['ev_q'] is not None and t['ev_q']>0),('ev_mid>0',lambda t:t['ev_mid']>0),('locked',lambda t:t['locked'])]:
    g=[t for t in T if sel(t)]
    print('TAKER',nm,len(g),len(set(t['w'] for t in g)),'sum realized vs hold',round(sum(t['realized_vs_hold'] for t in g),4),'locked',sum(t['locked'] for t in g),'depth_ok',sum(t['depth']>=t['d'] for t in g),'mean lock value',round(st.mean([t['lockv'] for t in g]),4) if g else 0)
# first-state-per-window policy (one completion per window, earliest state meeting rule)
for nm,sel in [('ev_q>0',lambda t:t['ev_q'] is not None and t['ev_q']>0),('locked',lambda t:t['locked']),('first_imbalance',lambda t:True)]:
    s=0;n=0
    for w in W:
        g=[t for t in T if t['w']==w and sel(t)]
        if g: s+=g[0]['realized_vs_hold'];n+=1;print('   ',nm,w,round(g[0]['t']),'lockv',round(g[0]['lockv'],4),'vs hold',round(g[0]['realized_vs_hold'],4)) if nm!='first_imbalance' else None
    print('TAKER first-per-window',nm,n,round(s,4),'(upper-ish: ignores later adds after completion)')
