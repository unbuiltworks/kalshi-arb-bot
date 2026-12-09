# Campaign counterfactual of the dynamic sizing score vs actual fills (aggregates only).
# Paths below are the operator's local log dumps; run from that directory.
import json,sys,math,io,contextlib,builtins
sys.argv=['x','--analyze40','analyze40.py','--lane','logs/sess.json','logs/s1.json','logs/s2.json','--recorder','logs/r1.json','logs/rA.json','logs/rB.json','logs/rC.json','logs/rD.json']
src=open('/home/user/kalshi-arb-bot/.claude/worktrees/accumpost/analysis/l5/btc5m/accum_campaign_20261209/reconcile.py').read()
src=src.replace('    out = {"labels"','    import builtins; builtins.FILLS=fills_all\n    out = {"labels"')
g={'__name__':'m','__file__':'x'}; exec(compile(src,'r','exec'),g)
with contextlib.redirect_stdout(io.StringIO()): g['main']()
def dr(q,px):
  s=q-px-0.02-0.1*math.sqrt(q*(1-q)); return max(0,min(2,s/0.05))
out={}
for arm in ('BASELINE','ACCUMULATION'):
  A=dict(fills=0,win_kept=0,win_enl=0,win_cut=0,lose_avoid=0,lose_kept=0,lose_enl=0,net_fix=0,net_dyn=0,dep_fix=0,dep_dyn=0,dyn_fills=0)
  for x in builtins.FILLS:
    if x['arm']!=arm: continue
    q=x['p_up'] if x['side']=='UP' else 1-x['p_up']
    r=1.0 if x['role']=='COMPLETION' else dr(q,x['px'])
    dq=math.floor(x['q']*r*100)/100; per=x['net']/x['q']
    A['fills']+=1; A['dyn_fills']+= dq>0
    A['net_fix']+=x['net']; A['net_dyn']+=per*dq; A['dep_fix']+=x['q']*x['px']; A['dep_dyn']+=dq*x['px']
    if per>0: A['win_kept' if dq>=x['q'] and dq<=x['q'] else ('win_enl' if dq>x['q'] else 'win_cut')]+=1
    else: A['lose_avoid' if dq==0 else ('lose_enl' if dq>x['q'] else 'lose_kept')]+=1
  A={k:(round(v,4) if isinstance(v,float) else v) for k,v in A.items()}
  A['dep_fix_per_win']=round(A['dep_fix']/6,4); A['dep_dyn_per_win']=round(A['dep_dyn']/6,4)
  out[arm]=A
print(json.dumps(out,indent=0))
