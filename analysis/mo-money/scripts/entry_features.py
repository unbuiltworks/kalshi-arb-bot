"""What distinguished profitable from losing windows using only information available at entry time.
Entry = his first fill in the window. Features: window-relative time, first price/side, book state, Chainlink
BTCUSD move since window open and over the prior 60 s / prior 5 min, realized vol, and side alignment.
Days: every pmd/YYYYMMDD with windows + clean_fills + chainlink. Aggregates only."""
import pandas as pd, numpy as np, glob, os, sys
rows=[]
for day in sorted(glob.glob('pmd/2026*')):
    if not all(os.path.exists(f'{day}/{f}') for f in ['windows_btc-updown-5m.parquet','clean_fills_btc-updown-5m.parquet','chainlink.parquet']): continue
    g=pd.read_parquet(f'{day}/windows_btc-updown-5m.parquet'); j=pd.read_parquet(f'{day}/clean_fills_btc-updown-5m.parquet').reset_index(drop=True)
    c=pd.read_parquet(f'{day}/chainlink.parquet',columns=['observationsTimestamp','price'])
    c['ts']=pd.to_datetime(c.observationsTimestamp).astype('datetime64[ns]').astype('int64')//10**9; c['px']=c.price.astype(float)/1e18
    c=c.sort_values('ts').drop_duplicates('ts'); cts=c.ts.values; cpx=c.px.values
    def px_at(t):
        i=np.searchsorted(cts,t,side='right')-1; return cpx[i] if i>=0 else np.nan
    g=g[g.act_cost>0]
    for slug,w in g.iterrows():
        f=j[j.slug==slug].sort_values('ws_ts')
        if len(f)==0: continue
        r=f.iloc[0]; start=int(slug.rsplit('-',1)[1]); t0=start+r.t_rel
        p_open=px_at(start); p_ent=px_at(t0); p_m60=px_at(t0-60); p_prev=px_at(start-300)
        win=np.log(np.array([px_at(t) for t in range(int(t0)-60,int(t0)+1,5)])); rv=np.nanstd(np.diff(win))*1e4
        side=1 if r.buy_outcome=='yes' else -1
        mv_open=(p_ent/p_open-1)*1e4; mv60=(p_ent/p_m60-1)*1e4; mv_prev=(p_open/p_prev-1)*1e4
        rows.append(dict(day=os.path.basename(day),slug=slug,pnl=w.pnl,win=w.pnl>0,cost=w.act_cost,
            t_first=r.t_rel,first_px=r.buy_price,first_fav=bool(r.fav),first_mid=r.mid,first_role=r.role,
            first_side_up=side==1,mv_open_bps=mv_open,mv60_bps=mv60,mv_prev_bps=mv_prev,rv60_bps=rv,
            align_open=np.sign(mv_open)==side, align60=np.sign(mv60)==side, align_prev=np.sign(mv_prev)==side,
            abs_mv_open=abs(mv_open),abs_mv60=abs(mv60),hour=(start%86400)//3600,
            winner_up=w.winner=='Up', first_correct=(side==1)==(w.winner=='Up')))
d=pd.DataFrame(rows); d.to_parquet('data/entry_features.parquet'); print('windows',len(d),'by day',d.groupby('day').size().to_dict(),'win rate',round(d.win.mean(),3))
def bucket(col,bins,labels=None):
    b=pd.cut(d[col],bins,labels=labels); t=d.groupby(b,observed=True).agg(n=('pnl','size'),win=('win','mean'),pnl_mean=('pnl','mean'),first_correct=('first_correct','mean')); return t.round(3)
pd.set_option('display.width',200)
for col,bins in [('t_first',[0,15,30,60,120,200,300]),('first_px',[0,.3,.4,.5,.6,.7,1]),('mv_open_bps',[-1e9,-10,-3,0,3,10,1e9]),('mv60_bps',[-1e9,-8,-2,0,2,8,1e9]),('mv_prev_bps',[-1e9,-10,0,10,1e9]),('rv60_bps',[0,1,2,4,1e9]),('abs_mv_open',[0,2,5,10,1e9]),('hour',[-1,3,7,11,15,19,23])]:
    print('\n==',col); print(bucket(col,bins).to_string())
for col in ['first_fav','align_open','align60','align_prev','first_side_up','first_role']:
    print('\n==',col); print(d.groupby(col).agg(n=('pnl','size'),win=('win','mean'),pnl_mean=('pnl','mean'),first_correct=('first_correct','mean')).round(3).to_string())
# interaction: first side aligned with chainlink move since open AND move magnitude
d['align_mag']=np.where(d.abs_mv_open<3,'|mv|<3bps',np.where(d.align_open,'aligned >=3bps','against >=3bps'))
print('\n== alignment x magnitude'); print(d.groupby('align_mag').agg(n=('pnl','size'),win=('win','mean'),pnl_mean=('pnl','mean'),pnl_sum=('pnl','sum'),first_correct=('first_correct','mean')).round(3).to_string())
print('\n== per day alignment x magnitude win rate'); print(d.pivot_table(index='day',columns='align_mag',values='win',aggfunc='mean').round(3).to_string())
# leave-one-day-out logistic regression on standardized features
from numpy.linalg import lstsq
feats=['t_first','first_px','first_fav','align_open','abs_mv_open','mv60_bps','rv60_bps','align_prev']
X=d[feats].astype(float).fillna(d[feats].astype(float).median()); y=d.win.astype(float).values
def fit_logit(X,y,l2=1.0,it=500):
    Xb=np.c_[np.ones(len(X)),X]; w=np.zeros(Xb.shape[1])
    for _ in range(it):
        p=1/(1+np.exp(-Xb@w)); grad=Xb.T@(p-y)+l2*np.r_[0,w[1:]]; H=(Xb*(p*(1-p))[:,None]).T@Xb+l2*np.eye(len(w)); w-=np.linalg.solve(H,grad)
    return w
mu,sd=X.mean(),X.std().replace(0,1); Z=(X-mu)/sd
res=[]
for day in d.day.unique():
    tr=d.day!=day; w=fit_logit(Z[tr].values,y[tr]); p=1/(1+np.exp(-(np.c_[np.ones(tr.eq(False).sum()),Z[~tr].values]@w)))
    yt=y[~tr]; pn=d.pnl[~tr].values; top=p>=np.quantile(p,0.7)
    pos=p[yt==1]; neg=p[yt==0]; auc=(pos[:,None]>neg[None,:]).mean() if len(pos) and len(neg) else np.nan
    res.append(dict(day=day,n=int((~tr).sum()),base_win=round(yt.mean(),3),top30_win=round(yt[top].mean(),3),top30_pnl=round(pn[top].mean(),2),rest_pnl=round(pn[~top].mean(),2),auc=round(auc,3)))
print('\n== leave-one-day-out logistic (entry-time features), top-30% predicted windows'); print(pd.DataFrame(res).to_string(index=False))
w=fit_logit(Z.values,y); print('\nstandardized coefficients (all days):', dict(zip(['bias']+feats,np.round(w,3))))

# Rule check, leave-one-day-out free (no fitted parameters): enter only when |Chainlink move since open| < 3 bps
q=d[d.abs_mv_open<3]; ch=d[(d.abs_mv_open>=3)&d.align_open]; ag=d[(d.abs_mv_open>=3)&~d.align_open]
print('\n== fixed rule by day: quiet (<3bps) vs chasing aligned (>=3bps) vs against (>=3bps), sum P&L and n')
print(d.assign(cls=d.align_mag).pivot_table(index='day',columns='cls',values='pnl',aggfunc=['sum','count']).round(0).to_string())
print('\nquiet entries only: windows',len(q),'P&L',round(q.pnl.sum()),'win',round(q.win.mean(),3),'| all windows P&L',round(d.pnl.sum()),'| excluding aligned chases P&L',round(d.pnl.sum()-ch.pnl.sum()))
