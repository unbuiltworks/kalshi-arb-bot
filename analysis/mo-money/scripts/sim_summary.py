import json, re, pandas as pd
rows=[]
for f in ['sim/grid_dec4.log','sim/oos.log','sim/oos_vol.log','sim/v3.log','sim/v4.log']:
    for line in open(f):
        m=re.match(r'^(\d{8})?\s*([A-Za-z0-9_\-]*)?\s*(\{.*\})$', line.strip())
        if not m: continue
        s=json.loads(m.group(3)); p=s['params']; day=m.group(1) or '20261204'
        if 'cost_cap' in p or 'cheap2_px' in p or line.split()[1].startswith('v4'): variant='v4-'+('cap1000' if p.get('cost_cap') else 'nocap')+('-nocheap2' if p.get('cheap2_px')==0.0 else '')
        elif 'rev_mode' in p: variant='v3-rev-'+p['rev_mode']
        else: variant='v2-'+('selective-rev' if p.get('rev_max_px',1.0)<1 else ('rev' if p.get('reversal',True) else 'no-rev'))
        rows.append(dict(day=day, variant=variant, fill_share=p['fill_share'], sim_pnl=s['sim_pnl'], mo_pnl=s['mo_pnl'], sim_cost=s['sim_cost'], mo_cost=s['mo_cost'],
            sim_tok=s['sim_tok_mean'], mo_tok=s['mo_tok_mean'], sim_both=s['sim_both'], mo_both=s.get('mo_both'), sim_ntake=s.get('sim_ntake'), sim_cheap_win=s.get('sim_cheap_win'),sim_cap_win=s.get('sim_cap_win'),
            sim_WL=f"{s['sim_W']}/{s['sim_L']}", mo_WL=f"{s['mo_W']}/{s['mo_L']}", sim_dir=s['sim_dir'], take_frac=s['sim_take_frac'], corr=s['corr'], corr_cost=s['corr_cost']))
d=pd.DataFrame(rows).drop_duplicates(subset=['day','variant','fill_share'],keep='last').sort_values(['day','variant','fill_share'])
d.to_csv('sim/sim_results.csv',index=False)
pd.set_option('display.width',250); print(d[d.variant.str.startswith('v4')|d.variant.eq('v3-rev-selective')].to_string(index=False))
