"""Waterfall attribution of each losing window's loss; each dollar assigned once."""
import csv,json,collections
SP=__import__('os').environ.get('L5_EVAL_SCRATCH','reports/evidence/')
W={r['id_slug']:r for r in csv.DictReader(open(SP+'opening_study/windows.csv'))}
LR={r['slug']:r for r in json.load(open(SP+'eval/lockreplay.json'))}
f=lambda x: float(x) if x not in ('',None,'None') else None
cat=collections.Counter();cnt=collections.Counter();rows=[]
for slug,w in sorted(W.items()):
    L=f(w['out_settled_pnl'])
    if L>=-1e-9: continue
    rem=-L; a={}
    # 1 destruction of existing win-win: loss avoided by lock-preserving subset replay
    if rem>0 and w['post_ww_any']=='True':
        d=max(0.0,LR[slug]['lockkeep']-L); x=min(rem,d)
        if x>0: a['win_win_destroyed']=x; rem-=x
    # 2 execution/reconciliation interruption: lane BLOCKED events (account-risk/reconciliation) in window
    blk=int(w['id_n_blocked_events'] or 0)
    if rem>0 and blk>0:
        a['execution_interruption']=rem; rem=0
    # 3 adverse selection after first fill: first fill marked out against us by >=0.05 at 30s
    mo=f(w['post_ff_markout_30s'])
    opp96=w['post_opp_taker_first_le_096_t']!=''
    if rem>0 and w['post_ww_any']!='True' and opp96:
        a['missed_opposite_accumulation']=rem; rem=0   # executable <=0.96 pair existed (top-of-book, not a fill)
    if rem>0 and mo is not None and mo<=-0.05:
        k='bad_opening_adverse_first_fill' if w['post_ff_is_opening_order']=='True' else 'adverse_selection_after_first_fill'
        a[k]=rem; rem=0
    if rem>0 and w['post_ww_any']=='True':
        a['incorrect_subsequent_sizing']=rem; rem=0     # was locked; residual loss not explained by lock replay
    if rem>0:
        a['no_viable_path']=rem; rem=0
    for k,v in a.items(): cat[k]+=v; cnt[k]+=1
    rows.append({'slug':slug,'camp':w['id_campaign'],'loss':L,**a})
json.dump(rows,open(SP+'eval/attrib.json','w'),indent=0)
tot=sum(cat.values())
print('losing windows',len(rows),'total loss %.4f'%-tot)
for k,v in cat.most_common(): print('%-36s %2d windows  $%.4f  %4.1f%%'%(k,cnt[k],v,100*v/tot))
