"""Aggregate comparison of two BTC5m cohorts (same window-start set) from day_pipeline outputs.
Outputs aggregates only: no addresses, tx hashes or raw rows."""
import pandas as pd, numpy as np, json, sys
def load(day, lo, hi):
    g=pd.read_parquet(f'pmd/{day}/windows_btc-updown-5m.parquet'); j=pd.read_parquet(f'pmd/{day}/clean_fills_btc-updown-5m.parquet').reset_index(drop=True)
    g=g[(g.index.str.rsplit('-',n=1).str[1].astype(int)>=lo)&(g.index.str.rsplit('-',n=1).str[1].astype(int)<=hi)]
    j=j[j.slug.isin(g.index)]
    return g,j
def incremental_pairs(j):
    """Per window: running matched quantity and paired cost at fill time (FIFO on each side)."""
    out=[]
    for slug,f in j.sort_values('ws_ts').groupby('slug'):
        up=[];dn=[];pc=0.0;pq=0.0
        for _,r in f.iterrows():
            q=r.token_amount; px=r.buy_price
            mine,other=(up,dn) if r.buy_outcome=='yes' else (dn,up)
            # match against other side FIFO
            while q>1e-9 and other:
                oq,opx=other[0]; m=min(q,oq); pc+=m*(px+opx); pq+=m; q-=m
                if oq-m<=1e-9: other.pop(0)
                else: other[0]=(oq-m,opx)
            if q>1e-9: mine.append((q,px))
        out.append(dict(slug=slug,pair_qty=pq,pair_cost=pc/pq if pq else np.nan,resid_up=sum(x[0] for x in up),resid_dn=sum(x[0] for x in dn)))
    return pd.DataFrame(out).set_index('slug')
def summarize(day,g,j):
    act=g[g.act_cost>0]; ip=incremental_pairs(j)
    first=j.sort_values('ws_ts').groupby('slug').first()
    opp=[]
    for slug,f in j.sort_values('ws_ts').groupby('slug'):
        s0=f.buy_outcome.iloc[0]; o=f[f.buy_outcome!=s0]
        opp.append(dict(slug=slug,t_first=f.t_rel.iloc[0],t_opp=o.t_rel.iloc[0] if len(o) else np.nan,first_fav=f.fav.iloc[0]))
    opp=pd.DataFrame(opp).set_index('slug')
    mer=j[j.dir=='hedge']
    tok=act.ytok+act.ntok
    return {
      'day':day,'starts':len(g),'active':len(act),'pnl':round(act.pnl.sum(),2),'gross_cost':round(act.act_cost.sum(),2),
      'W/L':f"{int((act.pnl>0).sum())}/{int((act.pnl<0).sum())}",
      'both_sides(>=50)':round(((act.ytok>=50)&(act.ntok>=50)).mean(),3),
      'tok/win_med':round(tok.median()),'fills/win_med':round(j.groupby('slug').size().median()),
      'maker_$_frac':round(j[j.role=='maker'].cost.sum()/j.cost.sum(),3),
      'at_touch_frac':round((j.rel.round(2)==0).mean(),3),
      'first_fill_t_med':round(opp.t_first.median(),1),'first_fill_fav_frac':round(opp.first_fav.mean(),3),
      'first_px_med':round(first.buy_price.median(),3),
      'opp_side_t_med':round(opp.t_opp.median(),1),'windows_with_opp_side':int(opp.t_opp.notna().sum()),
      'pair_qty_total':round(ip.pair_qty.sum()),'pair_cost_wavg':round((ip.pair_qty*ip.pair_cost).sum()/ip.pair_qty.sum(),4),
      'pair_cost_lt_1_frac':round((ip.pair_cost<1).mean(),3),
      'resid_abs_med':round((ip.resid_up-ip.resid_dn).abs().median()),
      # winner is 'Up'/'Down' in windows_*.parquet (from L2 market_resolved); map explicitly.
      'dir_correct':round((np.sign(act.ytok-act.ntok)==act.winner.map({'Up':1,'Down':-1})).mean(),3),
      'first_leg_correct':round(act.first_correct.mean(),3),
      'merge_inside_frac':round(g.merge_inside.mean(),3) if 'merge_inside' in g else None,
      'merge_t_med':round(g.merge_t.median(),1) if 'merge_t' in g else None,
      'fav_touch_share':round(j[(j.role=='maker')&(j.fav)&(j.rel.round(2)==0)].token_amount.sum()/max(g.fav_touch_flow.sum(),1),4) if 'fav_touch_flow' in g else None,
      'onchain_vs_activity_cost_ratio':round(j.cost.sum()/act.act_cost.sum(),3),
    }
lo,hi=1798675200-86400,1798728300-86400
g30,j30=load('20261230',lo,hi); g31,j31=load('20261231',1798675200,1798728300)
rows=[summarize('2026-12-30',g30,j30),summarize('2026-12-31',g31,j31)]
df=pd.DataFrame(rows).set_index('day').T
pd.set_option('display.width',200); print(df.to_string())
df.to_csv('pmd/20261231/cohort_compare_dec30_dec31_0000_1445Z.csv')
print('\nwindows columns:', list(g31.columns))
