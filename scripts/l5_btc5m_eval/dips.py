"""Post-lock dip episodes: a fill that takes a locked (mp>=0) position below 0. Did it repair? Features at dip time."""
import csv,gzip,json,collections,sys
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__)))
from lockreplay import fills_of,mp,pnl,W,f
eps=[]
for slug,w in sorted(W.items()):
    up=w['out_up_won']=='True'
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};fl=fills_of(slug);open_ep=None
    for i,(t,s,q,p,oid) in enumerate(fl):
        before=mp(inv);inv[s][0]+=q;inv[s][1]+=q*p;after=mp(inv)
        if open_ep is None and before>=0 and after<0 and (inv['UP'][0]+inv['DOWN'][0])>0:
            open_ep=dict(slug=slug,camp=w['id_campaign'],t=t,side=s,px=p,lock=before,dip=after,heavy=p>=0.5)
        elif open_ep is not None and after>=open_ep['lock']-1e-12:
            open_ep['repaired_t']=t;eps.append(open_ep);open_ep=None
    if open_ep is not None: open_ep['repaired_t']=None;eps.append(open_ep)
    # outcome per episode: did dip side win?
for e in eps:
    w=W[e['slug']];up=w['out_up_won']=='True';e['dip_side_won']=(e['side']=='UP')==up
    e['rep']=e['repaired_t'] is not None
json.dump(eps,open(__import__('os').environ.get('L5_EVAL_OUT','/dev/null'),'w'))
print('episodes',len(eps),'repaired',sum(e['rep'] for e in eps))
def tab(key,bins):
    for lo,hi in bins:
        g=[e for e in eps if lo<=key(e)<hi]
        if g: print('  [%5s,%5s) n=%3d repaired %.2f dipside_won %.2f'%(lo,hi,len(g),sum(e['rep'] for e in g)/len(g),sum(e['dip_side_won'] for e in g)/len(g)))
print('by t of dip');tab(lambda e:e['t'],[(0,60),(60,120),(120,180),(180,240),(240,400)])
print('by dip-fill price');tab(lambda e:e['px'],[(0,.2),(.2,.4),(.4,.6),(.6,.8),(.8,1.01)])
print('unrepaired, dip side won (residual saved us) vs lost:',sum(1 for e in eps if not e['rep'] and e['dip_side_won']),sum(1 for e in eps if not e['rep'] and not e['dip_side_won']))
