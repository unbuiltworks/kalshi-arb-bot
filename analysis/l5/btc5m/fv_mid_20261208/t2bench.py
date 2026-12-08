"""Task 2: MID vs MODEL fair value, offline, chronological holdout (12-08 recorder tapes, split 17:00Z).
MODEL = today's p_up (src/l5_btc_reference.probability_up on the venue settlement index, reproduced by
fv-model base.existing). MID = UP book mid at the step. Fills: calibrated at-bid model (order at price p
fills on an at-or-through print within 5 s; holdout 31/33 on live orders, ceaf729b)."""
import sys,os,json,math,statistics as st,random,pickle
FVMID='/home/user/kalshi-arb-bot/.claude/worktrees/fv-mid'
sys.path.insert(0,FVMID)
from src import l5_btc_reference, l5_btc5m_controller as C, l5_winwin_decide as WW
sys.path.insert(0,'/home/user/kalshi-arb-bot/.claude/worktrees/fv-model/analysis/l5/btc5m/fv_model_20261208')
os.chdir('/home/user/kalshi-arb-bot/.claude/worktrees/fv-model/analysis/l5/btc5m/fv_model_20261208')
import base as BS
from decimal import Decimal as D
sim=BS.sim; M=BS.M
DD='/tmp/claude-0/s/528723647497/scratchpad/opening2/'
T={**json.load(open(DD+'tape_train.json')),**json.load(open(DD+'tape_hold.json'))}
SPLIT=BS.wsof('2026-12-08','1700z')
Q=0.08; SIDE=0.30; UNM=0.10; WL=0.20; STEP=5
PRM=C.Params()
def bk(Tw,t):
    b=sim.book(Tw,t)
    if not b or not (0<b[0]<b[1]<1): return None
    return round(b[0],2),round(b[1],2)
def mk(Tw,t,side,h):
    b=sim.book(Tw,t+h)
    if not b: return None
    m=(b[0]+b[1])/2; return m if side=='UP' else 1-m
def fair(p,band=D('0.02')):
    if p is None: return None,None
    return max(D('0.01'),p-band),min(D('0.99'),p+band)
class Inv:
    def __init__(s): s.q={'UP':0.0,'DOWN':0.0}; s.c={'UP':0.0,'DOWN':0.0}; s.n=0
    def add(s,side,q,p): s.q[side]+=q; s.c[side]+=q*p; s.n+=1
    def ok_after(s,side,q,p):
        n=Inv(); n.q=dict(s.q); n.c=dict(s.c); n.add(side,q,p)
        hv='UP' if n.q['UP']>=n.q['DOWN'] else 'DOWN'; ex=n.q[hv]-n.q['DOWN' if hv=='UP' else 'UP']
        unm=ex*(n.c[hv]/n.q[hv]) if n.q[hv] else 0
        worst=min(n.q[k]-n.c['UP']-n.c['DOWN'] for k in n.q)
        return n.c[side]<=SIDE+1e-9 and unm<=UNM+1e-9 and worst>=-WL-1e-9
    def settle(s,y): return s.q['UP' if y==1 else 'DOWN']-s.c['UP']-s.c['DOWN']
def ww_px(inv,side,px,p,role):
    lo,hi=fair(p)
    r=WW.decide(semantics='binary',inventory={'YES':(D(str(inv.q['UP'])),D(str(round(inv.c['UP'],6)))),
                'NO':(D(str(inv.q['DOWN'])),D(str(round(inv.c['DOWN'],6))))},outstanding=[],
                candidates=[{'side':'YES' if side=='UP' else 'NO','px':D(str(px)),'qty':D(str(Q)),'role':role}],
                fair_yes_lo=lo,fair_yes_hi=hi,tick='0.01',min_qty='0.01',px_min='0.01',maker_fee_rate='0')
    return float(r['kept'][0]['px']) if r['kept'] else None
def lone(side,px,p):
    v=C.one_sided_verdict(side=side,price=D(str(px)),qty=D(str(Q)),inv={'UP':(D(0),D(0)),'DOWN':(D(0),D(0))},
        rest=[],partner_open=False,p_up=p,p_source='X',p_age_s=0.0,params=PRM)
    return v['allowed']
WS=sorted(w for w in T if BS.wsof('2026-12-08',w) in M)
# ---------- 1. calibration + per-fill admit/block over every calibrated at-bid fill
CAL=[];FL=[]
for w in WS:
    Tw=T[w]; ws=BS.wsof('2026-12-08',w); y=M[ws]['y']; t=ws+5
    while t<ws+285:
        b=bk(Tw,t)
        if b:
            pm=BS.existing(ws,t); mid=(b[0]+b[1])/2
            if pm is not None:
                CAL.append(dict(ws=ws,t=t-ws,y=y,pm=pm,mid=mid))
                P={'MODEL':D(str(round(pm,6))),'MID':D(str(mid))}
                for side,px in (('UP',b[0]),('DOWN',round(1-b[1],2))):
                    if px<0.02: continue
                    g={}
                    for a,p in P.items():
                        k=ww_px(Inv(),side,px,p,'open'); g[a+'_ww']=k; g[a+'_lone']=lone(side,px,p)
                    for key in list(g):
                        if key.endswith('_ww') and g[key] is not None:
                            kp=g[key]; tf=sim.fills(Tw,side,kp,t,t+STEP,False)
                            g[key+'_fill']=None if tf is None else dict(set=((1 if (y==1)==(side=='UP') else 0)-kp),
                                m5=(lambda m:None if m is None else m-kp)(mk(Tw,tf,side,5)),
                                m60=(lambda m:None if m is None else m-kp)(mk(Tw,tf,side,60)))
                    tf=sim.fills(Tw,side,px,t,t+STEP,False)
                    if tf is not None:
                        FL.append(dict(ws=ws,t=t-ws,side=side,px=px,set=(1 if (y==1)==(side=='UP') else 0)-px,
                            m5=(lambda m:None if m is None else m-px)(mk(Tw,tf,side,5)),
                            m60=(lambda m:None if m is None else m-px)(mk(Tw,tf,side,60)),**g))
                    else:
                        FL.append(dict(ws=ws,t=t-ws,side=side,px=px,set=None,**g))
        t+=STEP
# ---------- 2. window replay: Win-Win step + caps, MODEL vs MID vs NOFV(caps only)
def replay(w,arm):
    Tw=T[w]; ws=BS.wsof('2026-12-08',w); y=M[ws]['y']; inv=Inv(); t=ws+10; fills=[]
    while t<ws+285:
        b=bk(Tw,t)
        if b:
            pm=BS.existing(ws,t)
            p={'MODEL':None if pm is None else D(str(round(pm,6))),'MID':D(str((b[0]+b[1])/2)),'NOFV':None}[arm]
            for side,px in (('UP',b[0]),('DOWN',round(1-b[1],2))):
                if px<0.02: continue
                o='DOWN' if side=='UP' else 'UP'
                role='complete' if inv.q[o]>inv.q[side] else ('open' if inv.q[side]==0 else 'extend')
                kp=px if arm=='NOFV' else ww_px(inv,side,px,p,role)
                if kp is None or not inv.ok_after(side,Q,kp): continue
                tf=sim.fills(Tw,side,kp,t,t+STEP,False)
                if tf is not None:
                    inv.add(side,Q,kp); m5=mk(Tw,tf,side,5)
                    fills.append(dict(set=(1 if (y==1)==(side=='UP') else 0)-kp,m5=None if m5 is None else m5-kp,role=role))
        t+=STEP
    return dict(ws=ws,net=inv.settle(y),n=inv.n,fills=fills,cost=inv.c['UP']+inv.c['DOWN'])
RP={a:[replay(w,a) for w in WS] for a in ('MODEL','MID','NOFV')}
pickle.dump((CAL,FL,RP,SPLIT),open('/tmp/claude-0/s/528723647497/scratchpad/fvmid/t2.pkl','wb'))
print(len(CAL),len(FL),len(WS))
