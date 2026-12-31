"""Fast parametrized replay simulator for mo-money-style strategy on Polymarket UpDown windows.
Event stream per window: L2 events (book snapshots + price_change) and on-chain prints (shifted by -lag).
Yes-book terms: 'bid' order buys yes at px; 'ask' order buys no at 1-px.
Fill model for resting orders: prints hitting that side at/through px fill after visible queue at join, scaled by fill_share.
Taker ('take') fills immediately at far touch, limited by visible size there.
"""
import duckdb, numpy as np, pandas as pd, sys, json, os, glob
from multiprocessing import Pool
OP='0xe3333700ca9d93003f00f0f71f8515005f6c00aa'
LAG_NS=700_000_000

def load(day, slug):
    con=duckdb.connect()
    l2=con.execute(f"""select epoch_ns(timestamp) ts, event_type, best_bid, best_ask, bid_prices, bid_sizes, ask_prices, ask_sizes, pc_price, pc_size, pc_side, winning_outcome
                      from read_parquet('{day}/l2/{slug}.parquet')""").fetchall()
    pr=con.execute(f"""select epoch_ns(timestamp) ts, outcome, taker_side, price, token_amount from read_parquet('{day}/fills/{slug}.parquet')
                      where maker<>'{OP}' and taker<>'{OP}'""").fetchall()
    con.close()
    winner=None
    ev=[]
    for r in l2:
        if r[1]=='market_resolved': winner=r[11]; continue
        ev.append((r[0],0,r))
    for r in pr:
        ts,outc,tside,price,qty=r
        hit='ask' if ((tside=='BUY' and outc=='yes') or (tside=='SELL' and outc=='no')) else 'bid'
        ypx=price if outc=='yes' else round(1-price,4)
        ev.append((ts-LAG_NS,1,(hit,ypx,qty)))
    ev.sort(key=lambda x:(x[0],x[1]))
    return ev, winner

class Strat:
    def __init__(s,**p):
        d=dict(clip=500,max_inv=2000,t_start=0,t_stop=270,cheap_px=0.02,t_cheap=100,cheap_mult=1.0,cheap_min=5,reversal=True,rev_mode='selective',rev_min_inv=100,rev_max_px=1.0,rev_px=0.60,rev_move=0.10,rev_cover=1.0,fill_share=0.1,fav_edge=0.0,cheap2_px=0.0,t_cheap2=240,cheap2_mult=1.0,t_end=298,cost_cap=1e9)
        d.update(p); s.p=d
    def act(s,t,bb,ba,st,orders,hist):
        p=s.p; acts=[]
        if bb!=bb or ba!=ba: return acts
        mid=(bb+ba)/2
        # mid 15s ago from history (list of (t,mid))
        m15=hist[0][1] if hist else mid
        def rev_ok(new_side_px, new_side_px15):
            if p['rev_mode']=='off': return False
            if p['rev_mode']=='eager': return True
            return new_side_px>=p['rev_px'] and (new_side_px-new_side_px15)>=p['rev_move']
        if t>=p['t_end']: return [('cancel','bid'),('cancel','ask')]
        if t<p['t_start']: return acts
        late=t>=p['t_stop']
        capped=st['cost']>=p['cost_cap']
        def cheap_ok(touch_px):
            # touch_px = underdog price we'd pay
            if t>p['t_cheap2'] and touch_px<=p['cheap2_px']: return p['cheap2_mult']
            if t>p['t_cheap'] and touch_px<=p['cheap_px']: return p['cheap_mult']
            return None
        inv=st['yes']-st['no']
        if mid>0.5+p['fav_edge']:
            fav,dog='bid','ask'
            if inv<p['max_inv'] and not late and not capped: acts.append(('quote','bid',bb,p['clip']))
            else: acts.append(('cancel','bid'))
            # reversal: we hold no (inv<0) while yes is favorite
            if p['reversal'] and -inv>=p['rev_min_inv'] and not st.get('rev_done') and ba<=p['rev_max_px'] and not late and rev_ok(mid,m15):
                acts.append(('take','bid',-inv*p['rev_cover'])); st['rev_done']=True
            unp=max(inv,0); m=cheap_ok(1-ba)
            if m is not None and unp>0: acts.append(('quote','ask',ba,max(p['cheap_min'],unp*m)))
            else: acts.append(('cancel','ask'))
        elif mid<0.5-p['fav_edge']:
            if -inv<p['max_inv'] and not late and not capped: acts.append(('quote','ask',ba,p['clip']))
            else: acts.append(('cancel','ask'))
            if p['reversal'] and inv>=p['rev_min_inv'] and not st.get('rev_done') and (1-bb)<=p['rev_max_px'] and not late and rev_ok(1-mid,1-m15):
                acts.append(('take','ask',inv*p['rev_cover'])); st['rev_done']=True
            unp=max(-inv,0); m=cheap_ok(bb)
            if m is not None and unp>0: acts.append(('quote','bid',bb,max(p['cheap_min'],unp*m)))
            else: acts.append(('cancel','bid'))
        if (mid>0.5)!=st.get('last_fav',mid>0.5): st['rev_done']=False
        st['last_fav']=mid>0.5
        return acts

def run(day, slug, wsec, params):
    ev,winner=load(day,slug)
    wstart=int(slug.rsplit('-',1)[1]); t0=wstart*10**9
    strat=Strat(**params); fs=strat.p['fill_share']
    bids={}; asks={}; orders={'bid':None,'ask':None}
    st=dict(yes=0.0,no=0.0,cost=0.0,nf=0,ntake=0,take_cost=0.0,cheap_tok=0.0,take_tok=0.0)
    from collections import deque; hist=deque()
    for ts,kind,r in ev:
        t=(ts-t0)/1e9
        if t>wsec: break
        changed=False
        if kind==0:
            et=r[1]
            if et=='book':
                bp,bs,ap,az=r[4] or [],r[5] or [],r[6] or [],r[7] or []
                bids={float(a):float(b) for a,b in zip(bp,bs)}; asks={float(a):float(b) for a,b in zip(ap,az)}
                changed=True
            elif et=='price_change' and r[8] is not None:
                d=bids if r[10]=='BUY' else asks; px=float(r[8]); sz=r[9] or 0.0
                if sz>0: d[px]=float(sz)
                else: d.pop(px,None)
                changed=True
        else:
            hit,ypx,qty=r
            o=orders[hit]
            if o is not None:
                marketable=(ypx<=o['px']) if hit=='bid' else (ypx>=o['px'])
                if marketable:
                    q=float(qty)
                    if abs(ypx-o['px'])<1e-9:
                        take=min(q,o['queue']); o['queue']-=take; q-=take
                    q*=fs; f=min(q,o['qty']-o['filled'])
                    if f>0:
                        o['filled']+=f; st['nf']+=1
                        if hit=='bid': st['yes']+=f; st['cost']+=f*o['px']; st['cheap_tok']+=f if o['px']<=0.08 else 0
                        else: st['no']+=f; st['cost']+=f*(1-o['px']); st['cheap_tok']+=f if (1-o['px'])<=0.08 else 0
                        if o['filled']>=o['qty']-1e-9: orders[hit]=None
                        changed=True
        if not changed: continue
        bb=max(bids) if bids else float('nan'); ba=min(asks) if asks else float('nan')
        if bb==bb and ba==ba:
            hist.append((t,(bb+ba)/2))
            while len(hist)>1 and t-hist[1][0]>=15: hist.popleft()
        for a in strat.act(t,bb,ba,st,orders,hist):
            if a[0]=='quote':
                _,side,px,qty=a; cur=orders[side]
                if cur is not None and abs(cur['px']-px)<1e-9: continue
                d=bids if side=='bid' else asks
                orders[side]={'px':px,'qty':qty,'filled':0.0,'queue':d.get(px,0.0)}
            elif a[0]=='cancel': orders[a[1]]=None
            elif a[0]=='take':
                _,side,qty=a
                if side=='bid':   # buy yes at best ask
                    if asks:
                        px=min(asks); f=min(qty,asks[px]); st['yes']+=f; st['cost']+=f*px; st['take_cost']+=f*px; st['take_tok']+=f; st['ntake']+=1
                else:             # buy no at 1-best bid
                    if bids:
                        px=max(bids); f=min(qty,bids[px]); st['no']+=f; st['cost']+=f*(1-px); st['take_cost']+=f*(1-px); st['take_tok']+=f; st['ntake']+=1
    pairs=min(st['yes'],st['no']); resid=st['yes']-st['no']
    w=1.0 if winner=='yes' else (0.0 if winner=='no' else float('nan'))
    payout=pairs+max(resid,0)*w+max(-resid,0)*(1-w)
    return dict(slug=slug,winner=winner,yes=st['yes'],no=st['no'],cost=st['cost'],take_cost=st['take_cost'],ntake=st['ntake'],pairs=pairs,resid=resid,payout=payout,pnl=payout-st['cost'],nf=st['nf'],cheap_tok=st['cheap_tok'],take_tok=st['take_tok'])

def _job(a): return run(*a)
def run_day(day, params, wsec=300, procs=4, prefix='btc-updown-5m'):
    slugs=sorted(os.path.basename(p)[:-8] for p in glob.glob(f"{day}/l2/{prefix}-*.parquet"))
    with Pool(procs) as pool: res=pool.map(_job,[(day,s,wsec,params) for s in slugs],chunksize=4)
    return pd.DataFrame(res).set_index('slug')

def compare(R, g):
    c=R.join(g[['pnl','act_cost','ytok','ntok','max_abs_inv']],rsuffix='_mo',how='left')
    act=c[c.pnl_mo.notna()]
    tok=R.yes+R.no; mtok=(act.ytok+act.ntok)
    return dict(sim_pnl=round(R.pnl.sum(),1),sim_cost=round(R.cost.sum(),0),sim_tok_mean=round(tok.mean(),0),sim_tok_med=round(tok.median(),0),sim_both=round(((R.yes>=50)&(R.no>=50)).mean(),3),sim_ntake=int(R.ntake.sum()),sim_cheap_win=int((R.cheap_tok>=10).sum()),sim_cap_win=int((R.cost>=1000).sum()),
        sim_W=int((R.pnl>0).sum()),sim_L=int((R.pnl<0).sum()),sim_dir=round((np.sign(R.resid)==np.where(R.winner=='yes',1,-1)).mean(),3),sim_take_frac=round(R.take_cost.sum()/max(R.cost.sum(),1),3),
        mo_pnl=round(act.pnl_mo.sum(),1),mo_cost=round(act.act_cost.sum(),0),mo_tok_mean=round(mtok.mean(),0),mo_tok_med=round(mtok.median(),0),mo_both=round(((act.ytok>=50)&(act.ntok>=50)).mean(),3),mo_W=int((act.pnl_mo>0).sum()),mo_L=int((act.pnl_mo<0).sum()),
        corr=round(act[['pnl','pnl_mo']].corr().iloc[0,1],3), corr_cost=round(act[['cost','act_cost']].corr().iloc[0,1],3))

if __name__=='__main__':
    day=sys.argv[1]; params=json.loads(sys.argv[2]) if len(sys.argv)>2 else {}
    out=sys.argv[3] if len(sys.argv)>3 else None
    g=pd.read_parquet(f'{day}/windows_btc-updown-5m.parquet')
    import time; t=time.time()
    R=run_day(day,params)
    S=compare(R,g); S['params']=params; S['secs']=round(time.time()-t)
    print(json.dumps(S))
    if out: R.to_parquet(out)
