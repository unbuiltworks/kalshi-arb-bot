import sys,collections
sys.argv=['x','--boot','10']
sys.path.insert(0,''+__import__('os').path.dirname(__import__('os').path.abspath(__file__))+'')
import decomp as Dm
Dm.A.boot=2000
OTHER=Dm.OTHER
def lots(slug,lifo):
    Q={'UP':[],'DOWN':[]};L=[]
    for x in Dm.FW[slug]:
        s,o,q,p=x['side'],OTHER[x['side']],x['q'],x['p']
        while q>1e-9 and Q[o]:
            lot=Q[o][-1] if lifo else Q[o][0]
            n=min(q,lot['rem']);lot['matched'].append((n,lot['p']+p));lot['rem']-=n;q-=n
            if lot['rem']<=1e-9: Q[o].remove(lot)
        if q>1e-9:
            cls='REC' if x.get('step_why') in Dm.REC else ('OPEN' if x.get('opening_order') else ('EXT_TRAJ' if x.get('size_why')=='TRAJECTORY_ADD' else 'EXT_OTHER'))
            lot=dict(cls=cls,p=p,q=q,rem=q,won=1.0 if x['won'] else 0.0,matched=[]);Q[s].append(lot);L.append(lot)
    return L
for lifo in (False,True):
    pw={}
    for s in Dm.WIN:
        for l in lots(s,lifo):
            v=pw.setdefault(l['cls'],{}).setdefault(s,[0.0,0.0])
            v[0]+=sum(n*(1-pc) for n,pc in l['matched'])+l['rem']*(l['won']-l['p'])
            v[1]+=l['q']*l['p']+sum(n*(pc-l['p']) for n,pc in l['matched'])
    print('LIFO' if lifo else 'FIFO')
    for k,d in sorted(pw.items()):
        r,lo,hi=Dm.ratio_ci({s:tuple(v) for s,v in d.items()})
        print('  %-10s pnl %+.4f cap %.3f per$ %+.2fc [%+.2f,%+.2f] n_w %d'%(k,sum(v[0] for v in d.values()),sum(v[1] for v in d.values()),100*r,100*lo,100*hi,len(d)))
