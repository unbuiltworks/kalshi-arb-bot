"""Per-day microstructure pipeline for mo-money on one UpDown series bundle (memory-lean, per-slug).
usage: day_pipeline.py pmd/YYYYMMDD <series_prefix e.g. btc-updown-5m> <window_secs>
"""
import pandas as pd, numpy as np, glob, os, sys, json, duckdb
W="0x32ed2e546b187ca15e2841edc82b22c713cf8ec3"; OP='0xe3333700ca9d93003f00f0f71f8515005f6c00aa'
day, prefix, WSEC = sys.argv[1], sys.argv[2], int(sys.argv[3])
con=duckdb.connect()
slugs=sorted(os.path.basename(p)[:-8] for p in glob.glob(f"{day}/fills/{prefix}-*.parquet"))
# ws trade timestamps by tx hash (may be empty if trade_id null)
txmap=con.execute(f"select trade_id, min(timestamp) ts from read_parquet('{day}/trades/{prefix}-*.parquet') where trade_id is not null group by trade_id").df()
txmap=dict(zip(txmap.trade_id, pd.to_datetime(txmap.ts,utc=True))) if len(txmap) else {}
LAG=pd.Timedelta('1.2s')
act=pd.read_parquet('data/activity_full.parquet', columns=['slug','type','usdc_size','size','timestamp','outcome'])
act=act[act.slug.str.startswith(prefix+'-')]
rows=[]; mine_all=[]; pres=[]
for slug in slugs:
    f=con.execute(f"""select timestamp, maker, taker, outcome, maker_side, taker_side, price, usd_amount, token_amount, transactionHash
                     from read_parquet('{day}/fills/{slug}.parquet') where maker<>'{OP}' and taker<>'{OP}'""").df()
    f['ts']=pd.to_datetime(f.timestamp,utc=True)
    tb=f.taker_side; to=f.outcome
    f['hit']=np.where(((tb=='BUY')&(to=='yes'))|((tb=='SELL')&(to=='no')),'ask','bid')
    f['yes_px']=np.where(to=='yes',f.price,1-f.price)
    f['me_mk']=f.maker==W
    f['mk_px']=np.where(f.hit=='bid',f.yes_px,1-f.yes_px); fav=f.mk_px>0.5
    pres.append(dict(slug=slug, all_usd=f.usd_amount.sum(), bid_usd=f[f.hit=='bid'].usd_amount.sum(), ask_usd=f[f.hit=='ask'].usd_amount.sum(),
        bid_me_usd=f[(f.hit=='bid')&f.me_mk].usd_amount.sum(), ask_me_usd=f[(f.hit=='ask')&f.me_mk].usd_amount.sum(),
        fav_usd=f[fav].usd_amount.sum(), fav_me_usd=f[fav&f.me_mk].usd_amount.sum(), dog_usd=f[~fav].usd_amount.sum(), dog_me_usd=f[(~fav)&f.me_mk].usd_amount.sum(), n_prints=len(f)))
    m=f[(f.maker==W)|(f.taker==W)].copy()
    if len(m)==0: continue
    m['role']=np.where(m.maker==W,'maker','taker')
    m['side']=np.where(m.role=='maker',m.maker_side,m.taker_side)
    m['buy_outcome']=np.where(m.side=='SELL', np.where(m.outcome=='yes','no','yes'), m.outcome)
    m['buy_price']=np.where(m.side=='SELL',1-m.price,m.price)
    m['cost']=m.token_amount*m.buy_price
    ws=m.transactionHash.map(txmap) if txmap else pd.Series(pd.NaT,index=m.index)
    m['ws_ts']=pd.to_datetime(ws,utc=True).fillna(m.ts-LAG)
    m['wstart']=int(slug.rsplit('-',1)[1]); m['t_rel']=(m.ts.astype('int64')//10**6)-m.wstart
    m['yes_eq_price']=np.where(m.buy_outcome=='yes', m.buy_price, 1-m.buy_price)
    m['yes_eq_side']=np.where(m.buy_outcome=='yes','bid','ask')
    l2=con.execute(f"""select timestamp, event_type, best_bid, best_ask, winning_outcome,
          case when event_type='book' and len(bid_prices)>0 then bid_prices[1] end bb0,
          case when event_type='book' and len(ask_prices)>0 then ask_prices[1] end ba0
          from read_parquet('{day}/l2/{slug}.parquet')""").df()
    l2['timestamp']=pd.to_datetime(l2.timestamp,utc=True)
    r=l2[l2.event_type=='market_resolved']; winner=r.winning_outcome.iloc[0] if len(r) else None
    isb=l2.event_type=='book'
    L=pd.DataFrame({'timestamp':l2.timestamp,'bb':np.where(isb,l2.bb0,l2.best_bid),'ba':np.where(isb,l2.ba0,l2.best_ask)}).ffill()
    if winner is None and len(L):   # fallback: last mid before close
        tend=pd.Timestamp(m.wstart.iloc[0]+WSEC,unit='s',tz='UTC'); last=L[L.timestamp<tend]
        if len(last): winner='yes' if (last.bb.iloc[-1]+last.ba.iloc[-1])/2>0.5 else 'no'
    L['timestamp']=L.timestamp.astype('datetime64[ns, UTC]'); m['ws_ts']=m.ws_ts.astype('datetime64[ns, UTC]')
    L=L.sort_values('timestamp'); m=m.sort_values('ws_ts')
    j=pd.merge_asof(m, L, left_on='ws_ts', right_on='timestamp', direction='backward', allow_exact_matches=False, tolerance=pd.Timedelta('120s'))
    j['slug']=slug; j['mid']=(j.bb+j.ba)/2
    j['rel']=np.where(j.role=='maker', np.where(j.yes_eq_side=='bid', j.yes_eq_price-j.bb, j.ba-j.yes_eq_price), np.where(j.yes_eq_side=='bid', j.yes_eq_price-j.ba, j.bb-j.yes_eq_price))
    j['fav']=np.where(j.buy_outcome=='yes', j.mid>0.5, j.mid<0.5)
    q=np.where(j.buy_outcome=='yes',j.token_amount,-j.token_amount); inv=np.concatenate([[0],np.cumsum(q)[:-1]]); j['inv_before']=inv
    j['dir']=np.where(j.inv_before==0,'flat',np.where((j.inv_before>0)==(j.buy_outcome=='yes'),'add','hedge'))
    a=act[act.slug==slug]; t=a[a.type=='TRADE']
    yes=j[j.buy_outcome=='yes']; no=j[j.buy_outcome=='no']
    o0=j.buy_outcome.iloc[0]; opp=j[j.buy_outcome!=o0]
    rows.append(dict(slug=slug, winner={'yes':'Up','no':'Down'}.get(winner), act_cost=t.usdc_size.sum(), act_fills=len(t), merge=a[a.type=='MERGE'].usdc_size.sum(), redeem=a[a.type=='REDEEM'].usdc_size.sum(),
        fills=len(j), cost=j.cost.sum(), maker_cost=j[j.role=='maker'].cost.sum(), ytok=yes.token_amount.sum(), ntok=no.token_amount.sum(), ycost=yes.cost.sum(), ncost=no.cost.sum(),
        first_t=j.t_rel.min(), last_t=j.t_rel.max(), first_buy_outcome=o0, first_buy_price=j.buy_price.iloc[0], first_role=j.role.iloc[0], first_mid=j.mid.iloc[0], first_fav=bool(j.fav.iloc[0]),
        first_opp_t=opp.t_rel.min() if len(opp) else np.nan, max_abs_inv=np.abs(np.cumsum(q)).max()))
    mine_all.append(j.drop(columns=['maker','taker','timestamp_y'] if 'timestamp_y' in j else ['maker','taker']))
    del f,l2,L
g=pd.DataFrame(rows).set_index('slug').join(pd.DataFrame(pres).set_index('slug'))
g['pnl']=g['merge']+g.redeem-g.act_cost
g['pairs']=np.minimum(g.ytok,g.ntok); g['resid']=g.ytok-g.ntok
g['net_dir']=np.where(g.resid>0,'Up',np.where(g.resid<0,'Down','flat')); g['net_correct']=g.net_dir==g.winner
g['first_correct']=g.first_buy_outcome.map({'yes':'Up','no':'Down'})==g.winner
j=pd.concat(mine_all)
g.to_parquet(f"{day}/windows_{prefix}.parquet"); j.to_parquet(f"{day}/clean_fills_{prefix}.parquet")
mk=j[j.role=='maker']; tk=j[j.role=='taker']
S=dict(day=day,prefix=prefix,windows=len(slugs),active=len(g),act_cost=round(g.act_cost.sum(),2),onchain_cost=round(g.cost.sum(),2),merge=round(g['merge'].sum(),2),redeem=round(g.redeem.sum(),2),
  pnl=round(g.pnl.sum(),2),wins=int((g.pnl>0).sum()),losses=int((g.pnl<0).sum()),median_pnl=round(g.pnl.median(),2),worst=round(g.pnl.min(),2),best=round(g.pnl.max(),2),
  maker_cost_frac=round(mk.cost.sum()/j.cost.sum(),3), maker_at_touch=round((mk.rel.round(2)==0).mean(),3), maker_inside=round((mk.rel.round(2)<0).mean(),3), taker_through_le2c=round((tk.rel.round(2)>=-0.02).mean(),3),
  first_fill_median_s=float(g.first_t.median()), first_is_fav=round(g.first_fav.mean(),3), first_px_median=float(g.first_buy_price.median()), first_correct=round(g.first_correct.mean(),3), net_correct=round(g.net_correct[g.net_dir!='flat'].mean(),3),
  both_sides_frac=round(((g.ytok>0)&(g.ntok>0)).mean(),3), merge_windows=int((g['merge']>0).sum()), first_opp_median_s=float(g.first_opp_t.median()), max_abs_inv_median=float(g.max_abs_inv.median()), max_abs_inv_p95=float(g.max_abs_inv.quantile(.95)),
  add_cost=round(j[j.dir=='add'].cost.sum(),0), hedge_cost=round(j[j.dir=='hedge'].cost.sum(),0), flat_cost=round(j[j.dir=='flat'].cost.sum(),0),
  share_of_all_volume=round(j.cost.sum()/g.all_usd.sum(),3), maker_share_fav_prints=round(g.fav_me_usd.sum()/g.fav_usd.sum(),3), maker_share_dog_prints=round(g.dog_me_usd.sum()/g.dog_usd.sum(),3),
  cost_by_price_bucket={str(k):round(v,0) for k,v in j.groupby(pd.cut(j.buy_price,[0,.1,.2,.3,.4,.5,.6,.7,.8,.9,1]),observed=False).cost.sum().items()},
  cost_by_time_bucket={str(k):round(v,0) for k,v in j.groupby(pd.cut(j.t_rel,[-1,30,60,120,180,240,270,290,WSEC+30]),observed=False).cost.sum().items()})
json.dump(S,open(f"{day}/summary_{prefix}.json","w"),indent=1,default=str); print(json.dumps(S,indent=1,default=str))
