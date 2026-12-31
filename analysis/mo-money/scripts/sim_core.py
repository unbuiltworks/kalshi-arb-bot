"""Event-driven replay simulator for Polymarket UpDown windows using pmdata L2 (yes book) + on-chain prints.
A strategy quotes resting BUY orders on yes and/or no (expressed in yes-book terms: bid at p buys yes at p; ask at p buys no at 1-p).
Fill model: a resting order at price p on side S is filled by taker prints that hit S at price p (or through it),
  subject to queue: we track queue_ahead = visible size at p when we joined (minus prints consumed), optional share factor.
Settlement: pairs -> $1 (merge), residual -> $1 if winner else 0. Rebates ignored unless provided.
"""
import pandas as pd, numpy as np, duckdb, os, glob
OP='0xe3333700ca9d93003f00f0f71f8515005f6c00aa'
con=duckdb.connect()
def load_window(day, slug, wsec):
    l2=con.execute(f"""select timestamp, event_type, best_bid, best_ask, winning_outcome, bid_prices, bid_sizes, ask_prices, ask_sizes, pc_price, pc_size, pc_side
                      from read_parquet('{day}/l2/{slug}.parquet')""").df()
    l2['timestamp']=pd.to_datetime(l2.timestamp,utc=True)
    pr=con.execute(f"""select timestamp, outcome, maker_side, taker_side, price, usd_amount, token_amount, maker, taker
                      from read_parquet('{day}/fills/{slug}.parquet') where maker<>'{OP}' and taker<>'{OP}'""").df()
    pr['timestamp']=pd.to_datetime(pr.timestamp,utc=True)
    tb=pr.taker_side; to=pr.outcome
    pr['hit']=np.where(((tb=='BUY')&(to=='yes'))|((tb=='SELL')&(to=='no')),'ask','bid')   # which yes-book side the taker consumed
    pr['yes_px']=np.where(to=='yes',pr.price,1-pr.price)
    wstart=int(slug.rsplit('-',1)[1])
    r=l2[l2.event_type=='market_resolved']; winner=r.winning_outcome.iloc[0] if len(r) else None
    return l2, pr, wstart, winner

class Book:
    """Maintains full yes-book levels from book snapshots + price_change events."""
    def __init__(s): s.bids={}; s.asks={}
    def apply(s,row):
        if row.event_type=='book':
            bp=row.bid_prices if row.bid_prices is not None else []; bs=row.bid_sizes if row.bid_sizes is not None else []
            ap=row.ask_prices if row.ask_prices is not None else []; az=row.ask_sizes if row.ask_sizes is not None else []
            s.bids={float(p):float(q) for p,q in zip(bp,bs)}
            s.asks={float(p):float(q) for p,q in zip(ap,az)}
        elif row.event_type=='price_change' and row.pc_price==row.pc_price:
            d=s.bids if row.pc_side=='BUY' else s.asks
            if row.pc_size and row.pc_size>0: d[float(row.pc_price)]=float(row.pc_size)
            else: d.pop(float(row.pc_price),None)
    def bb(s): return max(s.bids) if s.bids else np.nan
    def ba(s): return min(s.asks) if s.asks else np.nan
    def size_at(s,side,p): return (s.bids if side=='bid' else s.asks).get(p,0.0)

class Order:
    def __init__(s,side,px,qty,t,queue_ahead): s.side=side; s.px=px; s.qty=qty; s.filled=0.0; s.t=t; s.queue=queue_ahead

def run_window(day, slug, wsec, strategy, queue_mode='visible', fill_share=1.0, lag=pd.Timedelta('0.7s')):
    """strategy: object with on_event(t_rel, book, state) -> list of actions [('quote',side,px,qty)|('cancel',side)|('merge',)|...]
    We step through merged timeline of L2 events and prints (prints shifted by -lag to approximate WS time)."""
    l2, pr, wstart, winner = load_window(day, slug, wsec)
    t0=pd.Timestamp(wstart,unit='s',tz='UTC'); tend=t0+pd.Timedelta(seconds=wsec)
    pr=pr.assign(timestamp=pr.timestamp-lag, kind='print')
    ev=pd.concat([l2.assign(kind='l2'), pr]).sort_values('timestamp', kind='stable')
    book=Book(); orders={'bid':None,'ask':None}; st=dict(yes=0.0,no=0.0,cost=0.0,fills=[],merged=0.0)
    for row in ev.itertuples(index=False):
        t_rel=(row.timestamp-t0).total_seconds()
        if row.kind=='l2':
            book.apply(row)
        else:
            o=orders.get(row.hit)
            if o is not None and not np.isnan(row.yes_px):
                marketable = (row.yes_px<=o.px) if row.hit=='bid' else (row.yes_px>=o.px)
                if marketable:
                    q=float(row.token_amount)
                    if row.yes_px==o.px and queue_mode=='visible':
                        take=min(q,o.queue); o.queue-=take; q-=take
                    q*=fill_share
                    f=min(q,o.qty-o.filled)
                    if f>0:
                        o.filled+=f
                        if o.side=='bid': st['yes']+=f; st['cost']+=f*o.px; st['fills'].append((t_rel,'yes',o.px,f))
                        else: st['no']+=f; st['cost']+=f*(1-o.px); st['fills'].append((t_rel,'no',1-o.px,f))
                        if o.filled>=o.qty-1e-9: orders[o.side]=None
        if t_rel>wsec: break
        for act in strategy.on_event(t_rel, book, st, orders):
            if act[0]=='quote':
                _,side,px,qty=act
                cur=orders[side]
                if cur is not None and cur.px==px: continue
                orders[side]=Order(side,px,qty,t_rel,book.size_at(side,px) if queue_mode=='visible' else 0.0)
            elif act[0]=='cancel': orders[act[1]]=None
    pairs=min(st['yes'],st['no']); resid=st['yes']-st['no']
    w=1 if winner=='yes' else (0 if winner=='no' else np.nan)
    payout=pairs + (max(resid,0)*w + max(-resid,0)*(1-w))
    return dict(slug=slug, winner=winner, yes=st['yes'], no=st['no'], cost=st['cost'], pairs=pairs, resid=resid, payout=payout, pnl=payout-st['cost'], n_fills=len(st['fills']), fills=st['fills'])
