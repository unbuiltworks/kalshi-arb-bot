import json,math,random,statistics as st,csv
import os
S=os.environ.get('ECON_DATA','/tmp/claude-0/s/528723647497/scratchpad/')
TH=float(__import__('os').environ.get('THETA','0.095'))
fee=lambda c,p:TH*c*p*(1-p)
O=json.load(open(S+'presets/outcomes.json'))
raw=json.load(open(S+'presets/steps_raw.json'))
Phi=lambda z:0.5*(1+math.erf(z/math.sqrt(2)))
W={}
for m,o in O.items():
    op=json.loads(o['op']) if o['op'] else None
    if not op or op not in (['1','0'],['0','1']): continue
    c={x['timestamp']:float(x['close']) for x in o['candles']}
    K=c.get(o['W0']-1)
    if K is None: continue
    W[m]=dict(y=1 if op[0]=='1' else 0,K=K,c=c,W0=o['W0'],steps=[])
def psettle(w,t):
    """settlement-aware prob from rolling-60s BRTI average up to now (no lookahead)."""
    now=w['W0']+int(t); c=w['c']
    hist=[c[k] for k in range(now-120,now+1) if k in c]
    if len(hist)<30 or now not in c: return None
    d=[b-a for a,b in zip(hist,hist[1:])]
    sig=max(st.pstdev(d)*math.sqrt(60)/1.0,0.5)  # avg of 60 lags spot; diff of rolling avg understates spot vol; approx spot sd/s = sd(dA)*sqrt(60)/sqrt(?)
    sig=max(st.pstdev(d),0.05)*math.sqrt(60/2)*1.25
    tau=300-t; x=c[now]
    var=sig**2*((tau-60)+20) if tau>60 else sig**2*(tau**3/(3*3600)) + 1e-6
    return Phi((x-(w['K']-0.005))/math.sqrt(var))
for s in raw:
    m=s['market']
    if m not in W or s.get('ask') is None or s.get('bid') is None: continue
    d=s.get('depth') or {}
    try: b,a=float(s['bid']),float(s['ask']);bs=float(d.get('bid_shares') or 0);as_=float(d.get('ask_shares') or 0)
    except Exception: continue
    t=s['t_in_window_s']
    if t is None or not(0<a<1 and 0<b<1): continue
    W[m]['steps'].append(dict(t=t,bid=b,ask=a,bs=bs,as_=as_,mid=(a+b)/2,pm=float(s['p_up']) if s.get('p_up') else None))
for w in W.values():
    w['steps'].sort(key=lambda x:x['t'])
    for x in w['steps']: x['ps']=psettle(w,x['t'])
W={m:w for m,w in W.items() if len(w['steps'])>=10}
MK=sorted(W)  # chronological
def quote(x,side):  # executable ask, depth for buying side
    return (x['ask'],x['as_']) if side=='UP' else (round(1-x['bid'],4),x['bs'])
def pside(p,side): return p if side=='UP' else 1-p
SHR=0.9
def ev(x,side,c=1):
    if x['ps'] is None: return None
    a,_=quote(x,side); p=0.5+SHR*(pside(x['ps'],side)-0.5)
    return p-a-fee(1,a)
# ---------------- policies: return list of buys (market,t,side,qty,price)
M=0.02
def lean(x): return 'UP' if x['mid']>=0.5 else 'DOWN'   # market evidence only
def buy(w,x,side,q):
    a,dep=quote(x,side); q=min(q,dep)
    return None if q<=0 else dict(t=x['t'],side=side,q=q,px=a,fee=fee(q,a),step=x)
def pol_a(w):  # SLIP-ME: one early small probe on market lean, late selective adds if EV>M same side
    B=[];prob=None
    for x in w['steps']:
        if prob is None and 20<=x['t']<=60 and abs(x['mid']-0.5)>=0.03:
            e=ev(x,lean(x))
            if e is not None and e>0: prob=buy(w,x,lean(x),1); B.append(prob)
        elif prob and 200<=x['t']<=270 and sum(b['q'] for b in B)<4:
            e=ev(x,prob['side'])
            if e is not None and e>M and lean(x)==prob['side']: B.append(buy(w,x,prob['side'],1))
    return [b for b in B if b]
def pol_b(w):  # Bonereaper-style clipped repeated adds: 1ct clips, >=20s apart, EV>M, max 6
    B=[];last=-99
    for x in w['steps']:
        if x['t']-last<20 or len(B)>=6: continue
        for sd in ('UP','DOWN'):
            e=ev(x,sd)
            if e is not None and e>M and lean(x)==sd:
                b=buy(w,x,sd,1)
                if b: B.append(b);last=x['t']
                break
    return B
def pol_c(w):  # Bosona economic pairing: buy leg when EV>M; complete other side only if pair cost incl fees <=0.96; residual allowed
    B=[];inv={'UP':0,'DOWN':0};cost={'UP':0,'DOWN':0}
    for x in w['steps']:
        for sd in ('UP','DOWN'):
            o='DOWN' if sd=='UP' else 'UP'
            a,_=quote(x,sd)
            if inv[o]>inv[sd]:
                avg=cost[o]/inv[o]
                if avg+a+fee(1,a)<=0.96:
                    b=buy(w,x,sd,inv[o]-inv[sd])
                    if b: B.append(b);inv[sd]+=b['q'];cost[sd]+=b['q']*b['px']+b['fee']
            elif sum(inv.values())<4:
                e=ev(x,sd)
                if e is not None and e>M and lean(x)==sd and x['t']<240:
                    b=buy(w,x,sd,1)
                    if b: B.append(b);inv[sd]+=1;cost[sd]+=b['px']+b['fee']
    return B
def pol_d(w,lo=200,hi=270,pmin=0.80):  # late high-probability acquisition, EV after fee & tail (shrink) > M
    for x in w['steps']:
        if lo<=x['t']<=hi:
            sd=lean(x);a,_=quote(x,sd)
            if a>=pmin:
                e=ev(x,sd)
                if e is not None and e>M: return [b for b in [buy(w,x,sd,3)] if b]
    return []
def pol_e(w):  # hybrid: Bosona pairing before 240s + late high-prob add if consistent with held side
    B=pol_c(w); held={b['side'] for b in B}
    L=pol_d(w)
    if L and (not held or L[0]['side'] in held): B+=L
    return B
P0={'a_SLIPME':pol_a,'b_clipped':pol_b,'c_pairing':pol_c,'d_latehp':pol_d,'e_hybrid':pol_e,
   'd_late30-60':lambda w:pol_d(w,240,270,0.0),'d_late_any200+':lambda w:pol_d(w,200,270,0.0)}
def settle(buys,y):
    u=sum(b['q'] for b in buys if b['side']=='UP');d=sum(b['q'] for b in buys if b['side']=='DOWN')
    cost=sum(b['q']*b['px']+b['fee'] for b in buys);pay=u*y+d*(1-y);m=min(u,d)
    cu=sum(b['q']*b['px']+b['fee'] for b in buys if b['side']=='UP')/u if u else 0;cd=sum(b['q']*b['px']+b['fee'] for b in buys if b['side']=='DOWN')/d if d else 0
    mp=m*(1-cu-cd) if m else 0
    return dict(pl=pay-cost,matched=mp,resid=pay-cost-mp,rq=abs(u-d),q=u+d,cost=cost,worst=cost-m)
def run(fn):
    R={m:(fn(W[m]),W[m]['y']) for m in MK}; return R
def summ(R):
    agg={k:sum(settle(b,y)[k] for b,y in R.values()) for k in ('pl','matched','resid','rq','q','cost','worst')}
    allb=[(b,y) for bs,y in R.values() for b in bs]
    agg['n']=len(allb);agg['wins']=sum(1 for b,y in allb if (y if b['side']=='UP' else 1-y))
    agg['aq']=sum(b['q']*((y if b['side']=='UP' else 1-y)-b['px'])-b['fee'] for b,y in allb)/agg['q'] if agg['q'] else 0
    agg['rpc']=agg['resid']/agg['rq'] if agg['rq'] else 0
    agg['nwin']=sum(1 for bs,y in R.values() if bs)
    # chronological halves
    h=len(MK)//2;agg['h1']=sum(settle(*R[m])['pl'] for m in MK[:h]);agg['h2']=sum(settle(*R[m])['pl'] for m in MK[h:])
    # adverse: own-side mid 30s after buy minus price
    adv=[]
    for m,(bs,y) in R.items():
        for b in bs:
            later=[x for x in W[m]['steps'] if x['t']>=b['t']+30]
            if later: adv.append(pside(later[0]['mid'],b['side'])-b['px'])
    agg['mk30']=st.mean(adv) if adv else float('nan')
    return agg
def control(R,seed,risk=False):
    rnd=random.Random(seed);C={}
    for m,(bs,y) in R.items():
        cb=[]
        for b in bs:
            x=b['step'];sd=rnd.choice(['UP','DOWN']);a,dep=quote(x,sd)
            q=(b['q']*b['px']+b['fee'])/(a+fee(1,a)) if risk else b['q']
            cb.append(dict(t=x['t'],side=sd,q=q,px=a,fee=fee(q,a),step=x))
        C[m]=(cb,y)
    return C

# ---- code-aligned presets (src/l5_btc5m_dynamic_accum.py constants) ----
EARLY_S=180.0; LATE_T_LEFT=150.0; LATE_P=0.80
def pol_early_probe(w):   # EARLY_PROBE_LATE_RESIDUAL: half-size probes while t_left>=180; later no new first leg when flat
    B=[];held=None
    for x in w['steps']:
        tl=300-x['t']
        if sum(b['q'] for b in B)>=4: break
        sd=lean(x); e=ev(x,sd)
        if e is None or e<=M: continue
        if tl>=EARLY_S:
            if held in (None,sd) and (not B or x['t']-B[-1]['t']>=20):
                b=buy(w,x,sd,0.5)
                if b: B.append(b); held=sd
        elif held==sd and x['t']<=270:
            b=buy(w,x,sd,1)
            if b: B.append(b)
    return B
def pol_clipped(w):       # CLIPPED_REPEAT: half-size clips while EV stays positive
    B=[];last=-99
    for x in w['steps']:
        if x['t']-last<20 or len(B)>=8: continue
        sd=lean(x);e=ev(x,sd)
        if e is not None and e>M:
            b=buy(w,x,sd,0.5)
            if b: B.append(b);last=x['t']
    return B
def pol_latehp(w):        # LATE_HIGH_PROB: OPEN/EXTEND only t_left<=150 and p_side>=0.80 (lane stops ~t=267)
    B=[]
    for x in w['steps']:
        if 300-x['t']<=LATE_T_LEFT and x['t']<=267 and sum(b['q'] for b in B)<3:
            sd=lean(x)
            if x['ps'] is None or pside(x['ps'],sd)<LATE_P: continue
            e=ev(x,sd)
            if e is not None and e>M and (not B or B[-1]['side']==sd):
                b=buy(w,x,sd,1)
                if b: B.append(b)
    return B
def pol_hybrid(w):        # SETTLE_HYBRID: settle filter + payoff sizing, pairing completion allowed, late adds only on held side
    B=pol_c(w);held={b['side'] for b in B}
    L=pol_latehp(w)
    if L and (not held or L[0]['side'] in held): B+=L
    return B
P={'EARLY_PROBE_LATE_RESIDUAL':pol_early_probe,'CLIPPED_REPEAT':pol_clipped,'ECONOMIC_PAIRING':pol_c,
   'LATE_HIGH_PROB':pol_latehp,'SETTLE_HYBRID':pol_hybrid}
def thin_control(R,seed,risk=False,leanonly=False):
    """random thinning: in each window that traded, the same number of buys at
    uniformly random steps (from the same window) on a random side; vol=same
    contracts, risk=same $ cost."""
    rnd=random.Random(seed);C={}
    for m,(bs,y) in R.items():
        cb=[]
        for b in bs:
            x=rnd.choice(W[m]['steps']);sd=lean(x) if leanonly else rnd.choice(['UP','DOWN']);a,dep=quote(x,sd)
            q=(b['q']*b['px']+b['fee'])/(a+fee(1,a)) if risk else b['q']
            cb.append(dict(t=x['t'],side=sd,q=q,px=a,fee=fee(q,a),step=x))
        C[m]=(cb,y)
    return C
NC=int(os.environ.get('NCTL','500'))
res={}
for k,fn in P.items():
    R=run(fn);s=summ(R)
    for lab,cf,rk in (('vol',thin_control,False),('risk',thin_control,True),('side',control,False),('lean',lambda R,i,r:thin_control(R,i,False,True),False)):
        cs=[summ(cf(R,i,rk))['pl'] for i in range(NC)]
        cs.sort();s['ctl_'+lab]=st.mean(cs);s['pct_'+lab]=sum(c<s['pl'] for c in cs)/len(cs)
        s['ctlci_'+lab]=(cs[int(.025*NC)],cs[int(.975*NC)])
    per=[settle(*R[m])['pl'] for m in MK];bsl=[];rnd=random.Random(1)
    for i in range(2000): bsl.append(sum(rnd.choice(per) for _ in per))
    bsl.sort();s['ci']=(bsl[50],bsl[1950])
    res[k]=s
print('theta',TH,'windows',len(MK),'steps',sum(len(W[m]['steps']) for m in MK),'controls',NC)
print('preset|buys|windows|contracts|cost|worst|PL|matched|resid|resid/ct|h1|h2|CI95|thin_vol mean,pct,band|thin_risk mean,pct,band|randside pct|lean-thin mean,pct')
for k,s in res.items():
    print('%s|%d|%d|%.1f|%.2f|%.2f|%+.3f|%+.3f|%+.3f|%+.3f|%+.2f|%+.2f|(%+.2f,%+.2f)|%+.2f,%.2f,(%+.1f,%+.1f)|%+.2f,%.2f,(%+.1f,%+.1f)|%.2f|%+.2f,%.2f'%(k,s['n'],s['nwin'],s['q'],s['cost'],s['worst'],s['pl'],s['matched'],s['resid'],s['rpc'],s['h1'],s['h2'],s['ci'][0],s['ci'][1],s['ctl_vol'],s['pct_vol'],*s['ctlci_vol'],s['ctl_risk'],s['pct_risk'],*s['ctlci_risk'],s['pct_side'],s['ctl_lean'],s['pct_lean']))
