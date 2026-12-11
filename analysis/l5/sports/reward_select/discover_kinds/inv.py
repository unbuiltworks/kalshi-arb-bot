"""Reward-eligible sports inventory by market kind (public GETs). MODELLED reward per contract-hour."""
import json,collections,subprocess,time,random,sys,statistics as stt
sys.path.insert(0,'/home/user/wt-sports-rw')
from src import pmus_sports_rewards as R
G="https://gateway.polymarket.us"
d=json.load(open('lines.json'));mk=d['markets'];P=d['programs']
def kind(t):
    t=t or ''
    if t=='futures': return 'futures'
    if '_player_' in t: return 'prop'
    if 'spread' in t: return 'spread'
    if 'total' in t or 'race_to' in t: return 'total'
    if t in('moneyline',) or t.endswith('full_game_winner') or t.endswith('full_time_winner') or t.endswith('match_winner'): return 'moneyline'
    return 'other_derivative'
inv=collections.defaultdict(lambda:{'markets':0,'eligible':0,'periods':collections.Counter(),'pool':collections.defaultdict(list),'target':collections.defaultdict(list),'maxsp':collections.defaultdict(list),'df':collections.defaultdict(list),'programs':collections.Counter(),'types':collections.Counter()})
for s,m in mk.items():
    k=kind(m['type']); x=inv[k]; x['markets']+=1
    p=P.get(s)
    if not p: continue
    x['eligible']+=1; x['types'][m['type']]+=1
    for tp in p['timePeriods']:
        per=tp['period']; x['periods'][per]+=1; x['pool'][per].append(tp['rewardPool']); x['target'][per].append(tp.get('targetSize')); x['maxsp'][per].append(tp.get('maxSpread')); x['df'][per].append(tp.get('discountFactor')); x['programs'][tp['programId']]+=1
def med(v):
    v=[a for a in v if a is not None]; return round(stt.median(v),3) if v else None
out={}
for k,x in inv.items():
    out[k]={'markets':x['markets'],'eligible':x['eligible'],'eligible_types':x['types'].most_common(12),
      'by_period':{per:{'n':n,'pool_med':med(x['pool'][per]),'pool_sum':round(sum(x['pool'][per]),1),'target_med':med(x['target'][per]),
        'maxSpread_med':med(x['maxsp'][per]),'maxSpread_none':sum(1 for a in x['maxsp'][per] if a is None),'df_med':med(x['df'][per])} for per,n in x['periods'].items()},
      'top_programs':x['programs'].most_common(8)}
# books: sample eligible markets per kind
random.seed(7)
H={'live':3.0,'day_of':6.0}
book={}
for k in out:
    el=[s for s in mk if kind(mk[s]['type'])==k and s in P]
    samp=random.sample(el,min(14,len(el)))
    rows=[]
    for s in samp:
        o=subprocess.run(['curl','-s','-m','20',f"{G}/v1/markets/{s}/book"],capture_output=True,text=True).stdout
        time.sleep(0.5)
        try: md=json.loads(o)['marketData']
        except Exception: continue
        bids,asks=R.book_sides(md)
        if not bids or not asks: rows.append({'slug':s,'type':mk[s]['type'],'empty':True}); continue
        spread=round(asks[0][0]-bids[0][0],4)
        for tp in P[s]['timePeriods']:
            per=tp['period']
            if per not in H: continue
            tgt=float(tp.get('targetSize') or 0); df=float(tp.get('discountFactor') or 0.5); ms=tp.get('maxSpread')
            qs=R.quote_shares(bids,asks,0.01,df,tgt,1.0,float(ms) if ms else None)
            sh=0.5*(qs['bid']['share']+qs['ask']['share'])   # 1 contract at each touch
            rate_h=tp['rewardPool']/H[per]
            rows.append({'slug':s,'type':mk[s]['type'],'period':per,'pool':tp['rewardPool'],'target':tgt,'maxSpread':ms,
              'spread':spread,'best_bid_qty':round(bids[0][1],1),'best_ask_qty':round(asks[0][1],1),
              'depth_in_range_bid':round(qs['bid']['in_range_size'],1),'qual_bid':qs['bid']['qualifies'],'qual_ask':qs['ask']['qualifies'],
              'max_spread_ok':qs['max_spread_ok'],
              'MODELLED_usd_per_contract_hour':round(rate_h*sh/2,6)})
    book[k]=rows
json.dump({'inventory':out,'books_sample':book,'note':'public GETs; usd_per_contract_hour MODELLED: pool/period_hours (live 3h, day_of 6h) x mean side share of 1 contract at each touch / 2 contracts; book snapshot only, pre-game for most markets'},open('inventory.json','w'),indent=1)
for k,v in out.items(): print(k,v['markets'],v['eligible'],{p:(q['n'],q['pool_med'],q['target_med'],q['maxSpread_med']) for p,q in v['by_period'].items()})
for k,rows in book.items():
    for per in('live','day_of'):
        r=[x for x in rows if x.get('period')==per]
        if r: print(k,per,'n',len(r),'spread_med',med([x['spread'] for x in r]),'qual_both',sum(1 for x in r if x['qual_bid'] and x['qual_ask']),'usd/ct-h med',med([x['MODELLED_usd_per_contract_hour'] for x in r]),'max',max(x['MODELLED_usd_per_contract_hour'] for x in r))
    print(k,'empty books',sum(1 for x in rows if x.get('empty')))
