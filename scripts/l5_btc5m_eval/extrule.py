"""Ex-ante extension rules (objective 4, residual losses; objective 2, accumulation quality).
Subset replay: an EXTENDING fill (raises |UP-DOWN|) that matches the rule is dropped; any later fill that was a
COMPLETION in the original sequence is truncated so it does not over-complete the now-smaller residual (the controller
sizes completions to the residual). Nothing is added. Placebo: block the same number of contracts drawn at random from
all extending fills (same truncation), 200 seeds. A rule is only 'better decisions' if it beats its placebo."""
import io,contextlib,os,sys,random,statistics as st,collections
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
    import mech as M
from classes import split
FL={s:L.fills_of(s) for s in L.W}
def annotate(slug):
    inv={'UP':0.0,'DOWN':0.0};out=[]
    for t,s,q,p,o in FL[slug]:
        b=inv['UP']-inv['DOWN'];inv[s]+=q;a=inv['UP']-inv['DOWN']
        out.append(dict(t=t,s=s,q=q,p=p,why='LATE' if o=='LATE' else M.SZ.get(o,('NOLOG',None))[0],ext=abs(a)>abs(b)+1e-9))
    return out
AN={s:annotate(s) for s in L.W}
def replay(slug,block):  # block: dict idx->qty to remove from extending fills
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
    for i,x in enumerate(AN[slug]):
        q=x['q']-block.get(i,0.0)
        if not x['ext']:
            imb=inv['UP'][0]-inv['DOWN'][0];need=max(0.0,(imb if x['s']=='DOWN' else -imb))
            q=min(q,round(need,6)) if need>1e-9 else 0.0
        if q>1e-9: inv[x['s']][0]+=q;inv[x['s']][1]+=q*x['p']
    return inv
RULES={
 'ext_p<0.20':lambda x:x['p']<0.20,
 'ext_dog_t>=60':lambda x:x['p']<0.5 and x['t']>=60,
 'ext_dog_t>=120':lambda x:x['p']<0.5 and x['t']>=120,
 'ext_t>=180':lambda x:x['t']>=180,
 'ext_traj_dog_t>=60':lambda x:x['why']=='TRAJECTORY_ADD' and x['p']<0.5 and x['t']>=60,
 'ext_traj_all':lambda x:x['why']=='TRAJECTORY_ADD',
 'ext_fav':lambda x:x['p']>=0.5,
 'ext_traj_p<0.30_t>=60':lambda x:x['why']=='TRAJECTORY_ADD' and x['p']<0.30 and x['t']>=60,
}
def pnl(slug,inv):
    w=L.W[slug];return L.pnl(inv,w['out_up_won']=='True')-(L.f(w['out_venue_fees_usd']) or 0)
BASE={s:pnl(s,replay(s,{})) for s in L.W}
def ev(rule,seeds):
    res={}
    for sp in ('EARLY','OOS','FRESH'):
        sl=[s for s in L.W if split(s)==sp];d=[];blocked={};cap=0;bcap=0;loss=0;bloss=0
        for s in sl:
            blk={i:x['q'] for i,x in enumerate(AN[s]) if x['ext'] and RULES[rule](x)};blocked[s]=sum(blk.values())
            inv=replay(s,blk);p=pnl(s,inv);d.append(p-BASE[s]);cap+=inv['UP'][1]+inv['DOWN'][1]
            b=replay(s,{});bcap+=b['UP'][1]+b['DOWN'][1];loss+=min(p,0);bloss+=min(BASE[s],0)
        pl=[]
        for seed in range(seeds):
            rng=random.Random(seed);tot=0
            for s in sl:
                units=[(i,n) for i,x in enumerate(AN[s]) if x['ext'] for n in range(int(round(x['q']*100)))]
                k=min(len(units),int(round(blocked[s]*100)));c=collections.Counter(i for i,_ in rng.sample(units,k))
                tot+=pnl(s,replay(s,{i:v/100 for i,v in c.items()}))-BASE[s]
            pl.append(tot)
        n=len(d);se=st.stdev(d)/n**.5 or 1e-9
        res[sp]=(sum(d),sum(d)/n/se,sum(x>1e-9 for x in d),sum(x<-1e-9 for x in d),st.mean(pl),sum(x<sum(d) for x in pl)/len(pl),cap,bcap,loss,bloss,sum(blocked.values()))
    return res
if __name__=='__main__':
    for r in RULES:
        o=ev(r,int(os.environ.get('SEEDS','200')))
        print('%-22s '%r+' | '.join('%s d%+.4f t%+.2f +%d/-%d plc%+.4f pct%.2f cap %.2f/%.2f loss %+.3f/%+.3f blk %.2f'%((sp,)+v) for sp,v in o.items()),flush=True)
