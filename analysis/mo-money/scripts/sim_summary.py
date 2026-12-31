import json, re, sys, pandas as pd
rows=[]
for f,tagdefault in [('sim/grid_dec4.log','grid'),('sim/oos.log','oos'),('sim/oos_vol.log','vol')]:
    for line in open(f):
        m=re.match(r'^(\d{8})?\s*([A-Z\-]*)?\s*(\{.*\})$', line.strip())
        if not m: continue
        s=json.loads(m.group(3)); p=s['params']
        day=m.group(1) or '20261204'
        tag=('selective-rev' if p.get('rev_max_px',1.0)<1 else ('rev' if p.get('reversal',True) else 'no-rev'))
        rows.append(dict(day=day, variant=tag, fill_share=p['fill_share'], sim_pnl=s['sim_pnl'], mo_pnl=s['mo_pnl'], sim_cost=s['sim_cost'], mo_cost=s['mo_cost'],
            sim_tok=s['sim_tok_mean'], mo_tok=s['mo_tok_mean'], sim_WL=f"{s['sim_W']}/{s['sim_L']}", mo_WL=f"{s['mo_W']}/{s['mo_L']}", sim_dir=s['sim_dir'], corr=s['corr'], corr_cost=s['corr_cost']))
d=pd.DataFrame(rows).drop_duplicates(subset=['day','variant','fill_share']).sort_values(['day','fill_share','variant'])
d.to_csv('sim/sim_results.csv',index=False)
print(d.to_string(index=False))
