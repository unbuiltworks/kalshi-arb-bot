import json,glob
exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'arms.py')).read().split("ARMS={")[0])
SP=__import__('os').environ['L5_ACCUM_DATA']+'/'
rows=[]
for f in glob.glob(SP+'campaign_1630/w1*.json')+glob.glob(SP+'campaign_1845/w1*.json'):
  for x in json.load(open(f))['deploy']:
    m=x['message']
    if not m.startswith('L5_BTC5M_STEP'): continue
    s=json.loads(m[14:]); w=s['market'][-5:]
    if w not in T or s.get('p_up') is None or not s.get('bid'): continue
    y=sim.settle(T[w],sim.t0(w)); mid=(float(s['bid'])+float(s['ask']))/2
    rows.append((s['t_in_window_s'],float(s['p_up']),mid,y,w))
rows=list({(r[4],round(r[0])):r for r in rows}.values())
def brier(i): return sum((r[i]-r[3])**2 for r in rows)/len(rows)
print('steps',len(rows),'windows',len({r[4] for r in rows}),'Brier FV %.4f  book mid %.4f'%(brier(1),brier(2)))
for a,b in ((0,60),(60,150),(150,300)):
  R=[r for r in rows if a<=r[0]<b]; print(a,b,len(R),'FV %.4f mid %.4f'%(sum((r[1]-r[3])**2 for r in R)/len(R),sum((r[2]-r[3])**2 for r in R)/len(R)), 'mean|FV-mid| %.3f'%(sum(abs(r[1]-r[2]) for r in R)/len(R)))
