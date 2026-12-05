"""Residual-path attribution on the 131-window fill table (load.build()).
Exclusive path, precedence: RECOVERY > COMPLETION > LATE_VENUE > STALE_EXTEND > OPEN > TRAJECTORY_ADD > SAME_SIDE_REPEAT.
  RECOVERY        order placed by a RECOVERY_MAKER step
  COMPLETION      fill reduced |UP-DOWN| (incl. STRADDLE_COMPLETING_CROSS takers)
  LATE_VENUE      fill seen only in the venue-final reconciliation (no STEP reported it)
  STALE_EXTEND    extending fill of an order whose side mid had fallen >= DELTA between placement and the last
                  STEP before the fill was reported (market deteriorated while it rested)
  OPEN            extending fill of an order placed at/before the window's first fill (opening quotes)
  TRAJECTORY_ADD  extending fill, order sized by TRAJECTORY_ADD
  SAME_SIDE_REPEAT any other extending fill (WIN_WIN, STRADDLE_RESTING requotes, SIDE_CAP, UNMATCHED_CEILING ...)
Outputs per path: leg P&L q*(won-p) (exact, matching-free, sums to settled), and residual contracts/P&L under
FIFO matching (residual = newest unmatched fills) and LIFO matching (residual = oldest unmatched fills)."""
import os,sys,pickle,collections
DELTA=float(os.environ.get('STALE_DELTA','0.05'))
def path(x):
    if x['step_why']=='RECOVERY_MAKER': return 'RECOVERY'
    if x['cmp']: return 'COMPLETION'
    if x['oid']=='LATE': return 'LATE_VENUE'
    if not x['ext']: return 'NEUTRAL'
    if x['m_place'] is not None and x['m_pre'] is not None and x['m_pre']<=x['m_place']-DELTA+1e-9: return 'STALE_EXTEND'
    if x['opening_order']: return 'OPEN'
    if x['size_why']=='TRAJECTORY_ADD': return 'TRAJECTORY_ADD'
    return 'SAME_SIDE_REPEAT'
def residual(F,mode):
    """Return {fill index: residual qty} per window under FIFO or LIFO pair matching."""
    out={};by=collections.defaultdict(list)
    for k,x in enumerate(F): by[x['slug']].append(k)
    for slug,ks in by.items():
        Q={'UP':[],'DOWN':[]}  # list of [k, qty]
        for k in ks:
            x=F[k];o='DOWN' if x['side']=='UP' else 'UP';q=x['q']
            while q>1e-9 and Q[o]:
                j=0 if mode=='FIFO' else -1
                take=min(q,Q[o][j][1]);Q[o][j][1]-=take;q-=take
                if Q[o][j][1]<=1e-9: Q[o].pop(j)
            if q>1e-9: Q[x['side']].append([k,q])
        for s in Q:
            for k,q in Q[s]: out[k]=out.get(k,0)+q
    return out
if __name__=='__main__':
    F=pickle.load(open(sys.argv[1],'rb'))
    for x in F: x['path']=path(x)
    RF=residual(F,'FIFO');RL=residual(F,'LIFO')
    tot=sum(x['q']*(x['won']-x['p']) for x in F)
    rfp=sum(q*(F[k]['won']-F[k]['p']) for k,q in RF.items());rlp=sum(q*(F[k]['won']-F[k]['p']) for k,q in RL.items())
    print('fills %d  settled(leg sum) %+.4f  residual P&L FIFO %+.4f LIFO %+.4f  matched = settled - residual: FIFO %+.4f LIFO %+.4f'%(len(F),tot,rfp,rlp,tot-rfp,tot-rlp))
    print('stale delta %.2f'%DELTA)
    print('%-17s %5s %6s %8s %7s %7s | %6s %8s %8s | %6s %8s | mark30 %s'%('path','n','q','legP&L','avg_p','win%','resQF','resPnlF','shareF','resQL','resPnlL','(side mid+30s - p)'))
    agg=collections.defaultdict(lambda:collections.Counter())
    for k,x in enumerate(F):
        a=agg[x['path']];a['n']+=1;a['q']+=x['q'];a['pnl']+=x['q']*(x['won']-x['p']);a['pq']+=x['q']*x['p'];a['wq']+=x['q']*x['won']
        a['rqF']+=RF.get(k,0);a['rpF']+=RF.get(k,0)*(x['won']-x['p']);a['rqL']+=RL.get(k,0);a['rpL']+=RL.get(k,0)*(x['won']-x['p'])
        if x['m30'] is not None: a['mo']+=x['q']*(x['m30']-x['p']);a['moq']+=x['q']
    order=['OPEN','STALE_EXTEND','TRAJECTORY_ADD','SAME_SIDE_REPEAT','RECOVERY','COMPLETION','LATE_VENUE','NEUTRAL']
    for p in order:
        a=agg.get(p)
        if not a: continue
        print('%-17s %5d %6.2f %+8.4f %7.3f %6.1f%% | %6.2f %+8.4f %7.1f%% | %6.2f %+8.4f | %+.4f'%(p,a['n'],a['q'],a['pnl'],a['pq']/a['q'],100*a['wq']/a['q'],a['rqF'],a['rpF'],100*a['rpF']/rfp,a['rqL'],a['rpL'],a['mo']))
