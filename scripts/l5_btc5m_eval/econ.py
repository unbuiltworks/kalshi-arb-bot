"""Per-window economic attribution: matched-pair P&L, residual settlement P&L, fees, confirmed rewards/rebates
(BTC5m: none exist on PMUS -> 0, verified), execution failures (lane BLOCKED events), missed executable
opportunities (top-of-book opposite taker pair <= 0.96 seen while residual existed; NOT a fill)."""
import csv,os,collections
D=os.environ.get('L5_OPENING_STUDY_DIR','reports/evidence/btc5m_opening_study/')
f=lambda x: float(x) if x not in ('',None,'None') else 0.0
R=list(csv.DictReader(open(D+'windows.csv')))
C=collections.defaultdict(collections.Counter)
out=[]
for w in R:
    m=f(w['post_acc_matched_pair_pnl']);r=f(w['post_acc_residual_pnl']);fee=f(w['out_venue_fees_usd']);net=f(w['out_settled_pnl'])
    blk=int(w['id_n_blocked_events'] or 0)>0
    missed=(w['post_opp_taker_first_le_096_t']!='' and f(w['post_acc_residual_qty'])>0)
    c=C[w['id_campaign']];c['n']+=1;c['matched']+=m;c['resid']+=r;c['fees']+=fee;c['net']+=net
    c['exec_fail_windows']+=blk;c['exec_fail_net']+=net if blk else 0
    c['missed_windows']+=missed;c['missed_resid']+=r if missed else 0
    c['check']+=m+r-fee-net
    out.append(dict(slug=w['id_slug'],matched=m,residual=r,fees=fee,rewards=0.0,net=net,exec_fail=blk,missed_opp=missed))
T=collections.Counter()
print('%-17s %3s %8s %8s %6s %7s %8s | execfail n/net | missed n/resid | check'%('campaign','n','matched','resid','fees','rewards','net'))
for k in sorted(C):
    T.update(C[k])
for k,c in sorted(C.items())+[('TOTAL',T)]:
    print('%-17s %3d %+8.4f %+8.4f %6.4f %7.4f %+8.4f | %2d %+.4f | %2d %+.4f | %+.4f'%(k,c['n'],c['matched'],c['resid'],c['fees'],0,c['net'],c['exec_fail_windows'],c['exec_fail_net'],c['missed_windows'],c['missed_resid'],c['check']))
import json;json.dump(out,open(os.environ.get('L5_EVAL_OUT','/dev/null'),'w'))
