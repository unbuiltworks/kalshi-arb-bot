import sys,json,collections
sys.argv=['x']
import os
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run.py')).read().split("if __name__")[0])
import io,contextlib
R={}
with contextlib.redirect_stdout(io.StringIO()):
    for tag,mode,im in [('TAPE','LOGGED','TAPE'),('BOOK_LANE','LOGGED','BOOK_LANE'),('P_LANE','LOGGED','P_LANE'),('INPUT','LOGGED','INPUT'),('TEMPLATE','TEMPLATE','TAPE')]:
        R[tag]={r['w']:r for r in evaluate(tag,mode,im)[1]}
        R[tag+'_sum']=evaluate(tag,mode,im,quiet=True)[0]
causes_O=collections.Counter(); causes_P=collections.Counter(); rows=[]
for w in R['TAPE']:
    t=R['TAPE'][w]; row={'window':w,'opening_ok':t['open_ok'],'pnl_live':t['pnl_live'],'pnl_replay':t['pnl_rep']}
    m=[x for x in wins if x.endswith(w)][0]
    if not t['open_ok']:
        if m not in lane: c='STEP_SCHEDULE_NO_LANE_LOG'
        elif R['BOOK_LANE'][w]['open_ok']: c='BOOK_READ_RECORDER_VS_LANE_AUTH_WS'
        elif R['P_LANE'][w]['open_ok']: c='FV_INPUT_TIMING'
        elif R['INPUT'][w]['open_ok']: c='BOOK_AND_FV_JOINTLY'
        else: c='OTHER'
        causes_O[c]+=1; row['opening_cause']=c
    if abs(t['pnl_rep']-t['pnl_live'])>0.002+1e-9:
        i=R['INPUT'][w]
        if abs(i['pnl_rep']-i['pnl_live'])>0.002+1e-9:
            lo, ro = i['live'][3], (i['rep'] or [None]*4)[3]
            c='VENUE_OPENING_REJECT_OR_FILL' if (lo in ('REJECTED',))!=(ro=='REJECTED') else 'VENUE_LATER_FILL_OR_REJECT'
        else: c='INPUT_DRIVEN(BOOK/FV/SCHEDULE)'
        causes_P[c]+=1; row['pnl_cause']=c
    rows.append(row)
# opening venue-outcome confusion in INPUT mode (decision identical)
conf=collections.Counter((R['INPUT'][w]['live'][3],(R['INPUT'][w]['rep'] or [None]*4)[3]) for w in R['INPUT'] if R['INPUT'][w]['open_ok'])
out={'summaries':{k[:-4]:v for k,v in R.items() if k.endswith('_sum')},'opening_mismatch_causes':causes_O,'pnl_mismatch_causes':causes_P,
     'opening_venue_outcome_live_vs_replay_INPUT':{f'{a}->{b}':n for (a,b),n in conf.items()},'per_window':rows}
json.dump(out,open('attrib_out.json','w'),indent=1,default=str)
print(json.dumps({k:v for k,v in out.items() if k!='per_window'},indent=1,default=str))
