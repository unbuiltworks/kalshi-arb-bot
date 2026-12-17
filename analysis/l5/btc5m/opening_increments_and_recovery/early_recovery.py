"""EARLY_RECOVERY: modelled (not live-parity) study of an early cheap-recovery trigger.
Reuses the openstudy TAPE (0.1 s PMUS ladder rows, Dec 10-16, 103 windows) and its lib (read-only).
Usage: python3 early_recovery.py <openstudy_dir>
Opening = seed set 4 ticks behind each own-side best bid at first tradable book (same as openstudy CURRENT).
N=5 contracts, fee = ceil-to-cent(0.11*N*p*(1-p)) for checks and charge (1515z live: 5@0.56 -> 0.14).
Fill = trade-through. React 1 s. Light maker leg keeps resting at its price unless crossed.
BASE  = deployed seed recovery: trigger wait>=30 s from heavy fill OR light bid - resting light px >= 20 ticks;
        cost: all-in pair <= 1.15 and loss/ct <= 0.08; deadline max(120, entry+60) (per-placement, i.e. fixed deadline).
EARLY(eps,W) = additionally, within W s of the heavy fill, cross at once if pair all-in <= 1+eps (and loss/ct<=0.08).
"""
import sys,os,pickle,math,numpy as np
sys.path.insert(0,sys.argv[1]); os.chdir(sys.argv[1])
from lib import book_at,prep_entry,leg,R,boot
W,H=pickle.load(open('data.pkl','rb'))
ws={s:w for s,w in W.items() if w['out_ok'] and w['maxgap']<=6 and w['first_obs']<=5 and w['first_ok']<=10}
N=5; STOP=210.
fee=lambda p: math.ceil(0.11*N*p*(1-p)*100-1e-9)/100
def run(w,early=None,W_=0,wait=30,move=0.20,react=1.0):
    e=prep_entry(w,w['first_ok'])
    if e is None: return None
    pu=R(e['bid']-0.04); pd=R(1-e['ask']-0.04)
    if pu<0.01 or pd<0.01: return None
    _,pu,tu=leg(e,'UP',pu); _,pd,td=leg(e,'DOWN',pd)
    fills=sorted((t,s,p) for t,s,p in ((tu,'UP',pu),(td,'DOWN',pd)) if t is not None)
    up=w['up']
    if not fills: return dict(st='NONE',pnl=0.,first=None)
    tf,Hs,ph=fills[0]; Ls='DOWN' if Hs=='UP' else 'UP'; pl=pd if Hs=='UP' else pu; tl=td if Hs=='UP' else tu
    hwin=(Hs=='UP')==up; r=dict(first=Hs,tf=tf,gap=(tl-tf) if tl is not None else None,path=[])
    dl=min(STOP,max(120.,e['te']+60.))
    for t in np.arange(tf+react,STOP+1e-9,react):
        if tl is not None and t>=tl: break
        b,a=book_at(w,t)
        if np.isnan(b) or np.isnan(a): continue
        la,lb=(a,b) if Ls=='UP' else (R(1-b),R(1-a))
        if t-tf<=30.5: r['path'].append((round(t-tf,1),la))
        c=ph+la+fee(la)/N; lossct=c-1
        if early is not None and t-tf<=W_ and c<=1+early+1e-9 and lossct<=0.08+1e-9:
            r.update(st='TAKER_EARLY',pnl=N*(1-ph-la)-fee(la),tc=t,cost=c); return r
        if t>dl: continue
        trig=(t-tf>=wait) or (lb-pl>=move-1e-9)
        if trig and c<=1.15+1e-9 and lossct<=0.08+1e-9:
            r.update(st='TAKER_BASE',pnl=N*(1-ph-la)-fee(la),tc=t,cost=c); return r
    if tl is not None: r.update(st='PAIR_MAKER',pnl=N*(1-ph-pl),tc=tl,cost=ph+pl); return r
    r.update(st='ONE_SIDED',pnl=N*((1 if hwin else 0)-ph)); return r
S=sorted(ws); out=[]; P=out.append
base={s:run(ws[s]) for s in S}; base={s:v for s,v in base.items() if v}
S=sorted(base); n=len(S)
opened=[s for s in S if base[s]['first']]; strand=[s for s in opened if base[s]['gap'] is None or base[s]['gap']>0]
P('MODELLED ONLY - TAPE replay has NOT shown parity with live execution. N=%d contracts. windows=%d (Dec10-16).'%(N,n))
st=lambda d,k:sum(1 for s in S if d[s]['st']==k)
P('BASE: opened %d | maker pair %d | base taker %d | one-sided %d | none %d | mean $/win %+.4f | sum %+.2f'%(len(opened),st(base,'PAIR_MAKER'),st(base,'TAKER_BASE'),st(base,'ONE_SIDED'),st(base,'NONE'),np.mean([base[s]['pnl'] for s in S]),sum(base[s]['pnl'] for s in S)))
gaps=[base[s]['gap'] for s in opened if base[s]['gap'] is not None]
P('one-leg-first gap between the two maker fills (s), pct 10/25/50/75/90: %s ; never both (by 210s): %d'%(np.round(np.percentile(gaps,[10,25,50,75,90]),1).tolist(),sum(1 for s in opened if base[s]['gap'] is None)))
# light-ask path relative to its value at t+1s after heavy fill
P('\nLight-side ASK path after heavy fill (ticks vs ask at +1s), windows whose light leg was not yet filled at that time:')
for k in (2,5,10,20,30):
    d=[]
    for s in opened:
        p=base[s]['path']
        if not p: continue
        a0=p[0][1]; v=[x for tt,x in p if abs(tt-k)<0.6]
        if v: d.append(round((v[0]-a0)*100))
    if d: P('  +%2ds n=%3d  pct10/25/50/75/90 %s  share worse(>+2t) %.2f'%(k,len(d),np.percentile(d,[10,25,50,75,90]).tolist(),np.mean(np.array(d)>2)))
c0=[]
for s in opened:
    p=base[s]['path']
    if p: c0.append(round((base[s].get('ph',0) or 0)+0,2))
P('\nARM                 | early  base  maker  one | $/win [95%% CI]            | diff vs BASE [95%% CI]      | gave-up maker surplus | saved (vs base outcome) | sum')
for eps in (0.0,0.01,0.02,0.04,0.08):
    for Wd in (5,10,30):
        a={s:run(ws[s],eps,Wd) for s in S}
        d=np.array([a[s]['pnl']-base[s]['pnl'] for s in S]); pn=np.array([a[s]['pnl'] for s in S])
        gu=sum(-(a[s]['pnl']-base[s]['pnl']) for s in S if a[s]['st']=='TAKER_EARLY' and base[s]['st']=='PAIR_MAKER')
        sv=sum((a[s]['pnl']-base[s]['pnl']) for s in S if a[s]['st']=='TAKER_EARLY' and base[s]['st']!='PAIR_MAKER')
        lo,hi=boot(pn); dl,dh=boot(d)
        P('eps=%.2f W=%2ds      | %4d %5d %6d %4d | %+.4f [%+.4f,%+.4f] | %+.4f [%+.4f,%+.4f] | %7.2f | %+7.2f | %+6.2f'%(eps,Wd,st(a,'TAKER_EARLY'),st(a,'TAKER_BASE'),st(a,'PAIR_MAKER'),st(a,'ONE_SIDED'),pn.mean(),lo,hi,d.mean(),dl,dh,gu,sv,pn.sum()))
# halves
P('\nStability: eps=0.02 W=10 diff vs BASE by day-split (train Dec10-15 / test Dec16)')
a={s:run(ws[s],0.02,10) for s in S}
for lab,ss in (('train',[s for s in S if s[18:28]<'2026-12-16']),('test',[s for s in S if s[18:28]>='2026-12-16'])):
    d=[a[s]['pnl']-base[s]['pnl'] for s in ss]; lo,hi=boot(d); P('  %s n=%d %+.4f [%+.4f,%+.4f]'%(lab,len(ss),np.mean(d),lo,hi))
print('\n'.join(out))
