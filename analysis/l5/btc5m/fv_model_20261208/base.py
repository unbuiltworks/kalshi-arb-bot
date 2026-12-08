import json,sys,math,datetime as dt,csv,os
SP=__import__('os').environ.get('L5_ACCUM_DATA','/tmp/claude-0/s/528723647497/scratchpad')+'/'
sys.path.insert(0,SP+'opening2/tools'); import sim
sys.path.insert(0,'/home/user/kalshi-arb-bot/.claude/worktrees/fv-model'); from src import l5_btc_reference as REF
I={};M={}
for d in ('2026-12-04','2026-12-08'):
    I.update({int(k):v for k,v in json.load(open(f'{SP}fv/data/idx_{d}.json')).items()})
    for s,m in json.load(open(f'{SP}fv/data/meta_{d}.json')).items():
        if m['ptb'] and m['settle']:
            ws=int(dt.datetime.fromisoformat(m['ws'].replace('Z','+00:00')).timestamp())
            M[ws]=dict(slug=s,K=float(m['ptb']),S=float(m['settle']),y=int(float(m['settle'])>=float(m['ptb'])))
LAG=1.7
def series(b,n=1200): return [(t,I[t]) for t in range(b-n,b+1) if t in I]
def existing(ws,now):
    b=int(math.floor(now-LAG)); 
    if b not in I: return None
    r=REF.probability_up(series=series(b),strike=M[ws]['K'],window_end=ws+300,now=now)
    return r['p_up'] if r.get('ok') else None
def Phi(z): return 0.5*math.erfc(-z/math.sqrt(2))
def sig_raw(b,look=900):
    d2=[(60*(I[t]-I[t-1]))**2 for t in range(b-look,b+1) if t in I and t-1 in I]
    return math.sqrt(sum(d2)/len(d2)/60) if len(d2)>=300 else None
def clean(ws,now,k=1.0,catch=True,look=900):
    """driftless normal on the 60s-average settlement value, exact variance, realized index vol (no floor/inflation) x k"""
    b=int(math.floor(now-LAG)); a=I.get(b); ap=I.get(b-1)
    if a is None or ap is None: return None
    s=sig_raw(b,look); 
    if not s: return None
    tau=ws+299-b
    if tau<=0: return float(a>=M[ws]['K'])
    tc=min(tau,60.0); mean=a+((a-ap)*tc*(119-tc)/120 if catch else 0)
    var=(tau-39.5+5) if tau>=60 else tau*(tau+1)*(2*tau+1)/21600+REF.past_window_residual_var(tau)
    return Phi((mean-M[ws]['K'])/(k*s*math.sqrt(var)))
def lg(p): p=min(1-1e-4,max(1e-4,p)); return math.log(p/(1-p))
def blend(pc,mid,w,b=0.0): return 1/(1+math.exp(-(w*lg(pc)+(1-w)*lg(mid)+b)))
def wsof(day,w): return int(sim.t0(w,day))
