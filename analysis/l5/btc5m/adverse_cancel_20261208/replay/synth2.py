from synth import *
import pickle
def pairable(slug,side,px,tf,target=0.96):
    opp='DOWN' if side=='UP' else 'UP'; close=A.window_start(slug)+300
    lim=round(target-px,4)
    for t,p,q,s in own_prints(slug,tf+0.001,close-10,opp):
        if s and p<=lim+1e-9: return True
    return False
V=['T1a','T1b','T2a','T2b','T4a','T4b','T5a','T5b']
if __name__=='__main__':
    allr={}
    for lat in (0.05,LBASE,0.2,0.5,1.0):
        R=run(V,lat); allr[lat]=R
    # pairable is independent of lat; compute once on LBASE rows (same fills order)
    import synth as S
    base=allr[LBASE]
    # recompute pairable using a fresh pass with fill info
    rows=[]
    for slug in sorted(BOOK):
        if 'updown-5m' not in slug or outcome(slug) is None: continue
        w0=A.window_start(slug)
        for k in range(10,240,5):
            t0=w0+k
            for side in ('UP','DOWN'):
                b=book_at(slug,t0,side)
                if not b or b[0] is None or b[1] is None or not (0.05<b[0]<0.95): continue
                if t0-BOOK[slug][bisect.bisect_right(BT[slug],t0)-1][0]>5: continue
                px=b[0];fill=None
                for t,p,q,s in own_prints(slug,t0,t0+5,side):
                    if s and p<=px+1e-9: fill=t;break
                if fill is None: continue
                rows.append((pairable(slug,side,px,fill),px))
    assert len(rows)==len(base)
    for lat,R in allr.items():
        for r,(pb,px) in zip(R,rows): r['pair']=pb; r['val']=0.04 if pb else r['settle']
    pickle.dump(allr,open('synth.pkl','wb'))
    print(len(base))
