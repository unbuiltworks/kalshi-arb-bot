from rep import *
from live import LC
import random
LBASE=0.06+statistics.median(LC)
def run(vars_,lat=LBASE,life=5.0):
    rows=[]
    for slug in sorted(BOOK):
        if 'updown-5m' not in slug: continue
        y=outcome(slug)
        if y is None: continue
        w0=A.window_start(slug)
        for k in range(10,240,5):
            t0=w0+k
            for side in ('UP','DOWN'):
                b=book_at(slug,t0,side)
                if not b or b[0] is None or b[1] is None or not (0.05<b[0]<0.95): continue
                if t0-BOOK[slug][bisect.bisect_right(BT[slug],t0)-1][0]>5: continue
                px=b[0]; fill=None
                for t,p,q,s in own_prints(slug,t0,t0+life,side):
                    if s and p<=px+1e-9: fill=t;break
                if fill is None: continue
                mo=mid_after(slug,fill+5,side); mo60=mid_after(slug,fill+60,side)
                pay=y if side=='UP' else 1-y
                r=dict(slug=slug,test=w0>=A.ts('2026-12-08T21:00:00Z'),mo5=None if mo is None else mo-px,
                       mo60=None if mo60 is None else mo60-px,settle=pay-px)
                for v in vars_:
                    tr=first_trigger(slug,side,px,t0,fill,v)
                    r[v]=tr is not None and tr+lat<fill
                rows.append(r)
    return rows
if __name__=='__main__':
    V=['T1a','T1b','T2a','T2b','T4a','T4b','T5a','T5b']
    out={}
    for lat in (0.05,LBASE,0.5,1.0):
        R=run(V,lat); 
        for part in (False,True):
            P=[r for r in R if r['test']==part]
            m=lambda L,k:(round(statistics.mean([x[k] for x in L if x[k] is not None]),4) if L else None)
            print(f"lat={lat:.3f} {'TEST' if part else 'TRAIN'} n_fills={len(P)} windows={len(set(r['slug'] for r in P))} base mo5={m(P,'mo5')} mo60={m(P,'mo60')} settle={m(P,'settle')}")
            for v in V:
                av=[r for r in P if r[v]];kp=[r for r in P if not r[v]]
                # placebo: random subset of same size: mean mo5 of kept
                rng=random.Random(3);vals=[r['mo5'] for r in P if r['mo5'] is not None]
                print(f"   {v}: avoided {len(av)} ({len(av)/max(1,len(P)):.0%}) mo5 av={m(av,'mo5')} kept={m(kp,'mo5')} | mo60 av={m(av,'mo60')} kept={m(kp,'mo60')} | settle av={m(av,'settle')} kept={m(kp,'settle')}")
