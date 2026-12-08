"""Four-arm replay on 2026-12-08 recorder tapes (UP trade px + UP book at trade). Maker fills only:
resting bid fills on a later trade through it (strict px<b) or at it (optim px<=b). Queue unknown.
Clip q=0.08 sh. Caps: side $0.30, unmatched $0.10, window worst-case loss $0.20. No rejects modelled."""
import json,sys,math
sys.path.insert(0,__import__('os').environ['L5_ACCUM_DATA']+'/opening2/tools'); import sim
D=__import__('os').environ['L5_ACCUM_DATA']+'/opening2/'
T={**json.load(open(D+'tape_train.json')),**json.load(open(D+'tape_hold.json'))}
WS=[w for w in sorted(T) if sim.settle(T[w],sim.t0(w)) is not None]
Q=0.08; CAP=0.96; STEP=5.0; SIDE=0.30; UNM=0.10; WL=0.20
def bk(Tw,t):
    b=sim.book(Tw,t); return None if not b else (round(b[0],2),round(1-b[1],2))  # UP bid, DOWN bid
class Inv:
    def __init__(s): s.q={'UP':0.0,'DOWN':0.0}; s.c={'UP':0.0,'DOWN':0.0}
    def add(s,side,q,p): s.q[side]+=q; s.c[side]+=q*p
    def cost(s): return s.c['UP']+s.c['DOWN']
    def pay(s): return {k:s.q[k]-s.cost() for k in s.q}
    def ok_after(s,side,q,p):
        n=Inv(); n.q=dict(s.q); n.c=dict(s.c); n.add(side,q,p)
        hv='UP' if n.q['UP']>=n.q['DOWN'] else 'DOWN'; ex=n.q[hv]-n.q['DOWN' if hv=='UP' else 'UP']
        unm=ex*(n.c[hv]/n.q[hv]) if n.q[hv] else 0
        return n.c[side]<=SIDE+1e-9 and unm<=UNM+1e-9 and min(n.pay().values())>=-WL-1e-9
    def settle(s,y):
        w='UP' if y==1 else 'DOWN'; return s.q[w]-s.cost()
    def split(s,y):
        m=min(s.q.values()); a={k:(s.c[k]/s.q[k] if s.q[k] else 0) for k in s.q}
        matched=m*(1-a['UP']-a['DOWN']); return matched, s.settle(y)-matched
def other(x): return 'DOWN' if x=='UP' else 'UP'
def fillt(Tw,side,p,ta,tb,st): return sim.fills(Tw,side,p,ta,tb,st)

def baseline(w,st,flex=False,recov=None,repeat=False):
    Tw=T[w]; T0=sim.t0(w); y=sim.settle(Tw,T0); inv=Inv(); t=T0+10; ev=dict(n_pair=0,strand=0)
    while t<T0+285:
        b=bk(Tw,t)
        if not b: t+=STEP; continue
        if inv.q['UP']==inv.q['DOWN']:
            if inv.q['UP']>0 and not repeat: break
            mid=(b[0]+1-b[1])/2; side='UP' if mid>=0.5 else 'DOWN'
            p=b[0] if side=='UP' else b[1]
            if not inv.ok_after(side,Q,p): break
            tf=fillt(Tw,side,p,t,t+STEP,st)
            if tf: inv.add(side,Q,p); t=tf
            else: t+=STEP
            continue
        hv='UP' if inv.q['UP']>inv.q['DOWN'] else 'DOWN'; o=other(hv); need=round(inv.q[hv]-inv.q[o],6)
        ah=inv.c[hv]/inv.q[hv]; cp=round(CAP-ah,2); ob=b[0] if o=='UP' else b[1]
        if recov and (b[0] if hv=='UP' else b[1])<=ah-0.15:  # deep stop (recovery-policy family); maker at opposite bid, or taker
            if recov=='taker':
                oa=round(1-(b[1] if o=='UP' else b[0]),2); fee=0.095*oa*(1-oa)
                inv.add(o,need,oa+fee); ev['recov']=1; break
            cp=ob   # maker: join opposite bid even above cap
        if flex and ob<cp:
            # flexible: 1/3 at cap, 2/3 at current opposite bid, repriced each step
            got=False
            for qq,pp in ((need/3,cp),(need*2/3,ob)):
                tf=fillt(Tw,o,pp,t,t+STEP,st)
                if tf: inv.add(o,qq,pp); got=True
            t+=STEP; continue
        tf=fillt(Tw,o,min(cp,0.99),t,t+STEP,st)
        if tf: inv.add(o,need,min(cp,0.99)); t=tf
        else: t+=STEP
    return inv,y

def accum(w,st,comp_only=False):
    """(d) continuous maker accumulation: every step a clip at each side's bid, within caps; replenish after fills.
    comp_only: heavy side may not add (only the light side / flat state)."""
    Tw=T[w]; T0=sim.t0(w); y=sim.settle(Tw,T0); inv=Inv(); t=T0+10
    while t<T0+285:
        b=bk(Tw,t)
        if b:
            for side,p in (('UP',b[0]),('DOWN',b[1])):
                if p<=0.01: continue
                if comp_only and inv.q[side]>inv.q[other(side)]: continue
                if not inv.ok_after(side,Q,p): continue
                if fillt(Tw,side,p,t,t+STEP,st): inv.add(side,Q,p)
        t+=STEP
    return inv,y

ARMS={'a_baseline':lambda w,s:baseline(w,s),
 'a2_baseline+repeat':lambda w,s:baseline(w,s,repeat=True),
 'b_flex_completion':lambda w,s:baseline(w,s,flex=True),
 'c_recovery_maker15':lambda w,s:baseline(w,s,recov='maker'),
 'c_recovery_taker15(ref,forbidden)':lambda w,s:baseline(w,s,recov='taker'),
 'd_continuous_accum':lambda w,s:accum(w,s),
 'd2_accum_light_side_only':lambda w,s:accum(w,s,True)}
base={}
for st in (True,False):
    print('\n== fill bound', 'STRICT' if st else 'OPTIMISTIC', 'windows', len(WS))
    for name,f in ARMS.items():
        R={w:f(w,st) for w in WS}; nets={w:i.settle(y) for w,(i,y) in R.items()}
        if name=='a_baseline': base[st]=nets
        sp=[i.split(y) for i,y in R.values()]; act=[w for w in WS if R[w][0].cost()>0]
        dv=[nets[w]-base[st][w] for w in WS]
        sac=sum(1 for w in WS if base[st][w]>0 and nets[w]<base[st][w]-1e-9)
        n=len(WS); s=sorted(nets.values())
        print(f"{name:34s} active {len(act):2d} net {sum(nets.values()):+.4f} /win {sum(nets.values())/n:+.5f} matched {sum(a for a,_ in sp):+.4f} resid {sum(b for _,b in sp):+.4f} worst {s[0]:+.4f} worst3 {sum(s[:3]):+.4f} vsBase {sum(dv):+.4f} sacrificed {sac} cost {sum(R[w][0].cost() for w in WS):.3f}")
