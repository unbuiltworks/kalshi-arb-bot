import pandas as pd, numpy as np, re
a=pd.read_parquet('data/activity_full.parquet')
a['ts']=pd.to_datetime(a.timestamp,unit='s',utc=True)
dur={'5m':300,'15m':900,'1h':3600,'4h':14400,'1d':86400}
m=a.slug.str.extract(r'^([a-z]+)-updown-(5m|15m|1h|4h|1d)-(\d+)$')
a['asset']=m[0]; a['tf']=m[1]; a['wstart']=pd.to_numeric(m[2])
a['series']=np.where(a.asset.notna(), a.asset+'-'+a.tf, 'other')
a['t_rel']=a.timestamp-a.wstart
t=a[a.type=='TRADE'].copy(); t['buy']=t.side=='BUY'
print('TRADE rows',len(t),'sells',(~t.buy).sum(),'sell usd',t[~t.buy].usdc_size.sum().round(2))
up=t[t.outcome_index==0]; dn=t[t.outcome_index==1]
def agg(x,name):
    return pd.DataFrame({f'{name}_tok':x.groupby('slug')['size'].sum(), f'{name}_cost':x.groupby('slug').usdc_size.sum(), f'{name}_n':x.groupby('slug').size()})
g=t.groupby('slug').agg(series=('series','first'),asset=('asset','first'),tf=('tf','first'),wstart=('wstart','first'),fills=('size','size'),cost=('usdc_size','sum'),first_t=('t_rel','min'),last_t=('t_rel','max'))
g=g.join(agg(up,'up')).join(agg(dn,'dn')).fillna({'up_tok':0,'up_cost':0,'up_n':0,'dn_tok':0,'dn_cost':0,'dn_n':0})
ts=t.sort_values('timestamp').groupby('slug').first(); g['first_side']=ts.outcome; g['first_px']=ts.price; g['first_size']=ts['size']
g['merge']=a[a.type=='MERGE'].groupby('slug').usdc_size.sum(); g['redeem']=a[a.type=='REDEEM'].groupby('slug').usdc_size.sum(); g=g.fillna({'merge':0,'redeem':0})
g['pnl']=g['merge']+g.redeem-g.cost
rw=a[(a.type=='REDEEM')&(a.usdc_size>0)].groupby('slug').outcome.first(); g['winner']=rw
# infer winner when no positive redeem: if he held only one side and got nothing, that side lost
g['winner']=g.winner.where(g.winner.notna(), np.where((g.up_tok>0)&(g.dn_tok==0),'Down',np.where((g.dn_tok>0)&(g.up_tok==0),'Up',None)))
g['pairs']=np.minimum(g.up_tok,g.dn_tok); g['resid']=g.up_tok-g.dn_tok
g['net_dir']=np.where(g.resid>1,'Up',np.where(g.resid<-1,'Down','flat'))
g['both']=(g.up_tok>0)&(g.dn_tok>0)
g['day']=pd.to_datetime(g.wstart,unit='s',utc=True).dt.date
g['wend']=g.wstart+g.tf.map(dur)
# settled? window ended before last data timestamp - 1h
last_ts=a.timestamp.max(); g['settled']=g.wend<last_ts-3600
g.to_parquet('data/ledger_all.parquet')
s=g[g.settled]
print('windows',len(g),'settled',len(s))
print('LIFETIME settled: cost',s.cost.sum().round(0),'merge',s['merge'].sum().round(0),'redeem',s.redeem.sum().round(0),'PNL',s.pnl.sum().round(2),'W',(s.pnl>0).sum(),'L',(s.pnl<0).sum())
reb=a[a.type.isin(['MAKER_REBATE','TAKER_REBATE','REWARD'])]
print('rebates/rewards total', reb.groupby('type').usdc_size.sum().round(2).to_dict(), 'first rebate', reb.ts.min())
print('\nBY SERIES'); print(s.groupby('series').agg(windows=('pnl','size'),cost=('cost','sum'),pnl=('pnl','sum'),win=('pnl',lambda x:(x>0).mean()),med=('pnl','median'),both=('both','mean'),fills=('fills','mean')).sort_values('cost',ascending=False).round(2).to_string())
s['month']=pd.to_datetime(s.wstart,unit='s',utc=True).dt.strftime('%Y-%m')
print('\nBY MONTH (all series)'); print(s.groupby('month').agg(windows=('pnl','size'),cost=('cost','sum'),pnl=('pnl','sum'),win=('pnl',lambda x:(x>0).mean()),both=('both','mean'),first_px_med=('first_px','median'),cost_per_win=('cost','median')).round(2).to_string())
b5=s[s.series=='btc-5m']
print('\nBTC-5M BY MONTH'); print(b5.groupby('month').agg(windows=('pnl','size'),cost=('cost','sum'),pnl=('pnl','sum'),win=('pnl',lambda x:(x>0).mean()),both=('both','mean'),first_px_med=('first_px','median'),first_t_med=('first_t','median'),cost_med=('cost','median'),merge_frac=('merge',lambda x:(x>0).mean())).round(2).to_string())
d=s.groupby('day').pnl.sum(); rb=reb.assign(day=reb.ts.dt.date).groupby('day').usdc_size.sum()
D=pd.DataFrame({'trade_pnl':d,'rebate':rb}).fillna(0); D['total']=D.trade_pnl+D.rebate; D['cum']=D.total.cumsum()
D.to_csv('data/daily_pnl.csv')
print('\nDAILY: days',len(D),'mean trade pnl',D.trade_pnl.mean().round(1),'mean rebate',D.rebate.mean().round(1),'total',D.total.sum().round(0),'best day',D.total.max().round(0),'worst day',D.total.min().round(0))
print(D.resample('W',on=None).sum() if False else D.groupby(pd.to_datetime(D.index).to_period('W')).sum()[['trade_pnl','rebate','total']].round(0).to_string())
