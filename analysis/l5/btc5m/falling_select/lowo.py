import json,itertools
D='/tmp/claude-0/s/528723647497/scratchpad/fs/'
R=[r for r in json.load(open(D+'rows.json')) if r['src']=='blocked']
def val(r): return r['q']*(1-r['pc']) if r['good'] else -r['q']*r['px']   # worst case: unpaired add expires worthless
TS=[0,60,90,120,150,180,210]; IS=[-1.01,-0.5,-0.25,0,0.25]
def rule(t,i): return lambda r: r['t_rem']>=t and r['imb']>=i
def score(rows,f): s=[r for r in rows if f(r)]; return sum(val(r) for r in s),s
for fam,grid in [('t_rem only',[(t,-1.01) for t in TS]),('imb only',[(0,i) for i in IS]),('t_rem+imb',list(itertools.product(TS,IS)))]:
    adm=[];chosen=[]
    for w in sorted({r['w'] for r in R}):
        tr=[r for r in R if r['w']!=w]; te=[r for r in R if r['w']==w]
        best=max(grid,key=lambda g:(round(score(tr,rule(*g))[0],6),g[0],g[1]))
        chosen.append(best); adm+= [r for r in te if rule(*best)(r)]
    g=sum(r['good'] for r in adm)
    print('%-10s LOWO admitted %d good %d bad %d precision %.2f worst-case value %+.4f cost %.4f | chosen %s'%(fam,len(adm),g,len(adm)-g,g/max(1,len(adm)),sum(val(r) for r in adm),sum(r['q']*r['px'] for r in adm),sorted(set(chosen))))
base=sum(val(r) for r in R); print('admit-all  n %d good %d worst-case %+.4f cost %.4f'%(len(R),sum(r['good'] for r in R),base,sum(r['q']*r['px'] for r in R)))
for t in TS:
    v,s=score(R,rule(t,-1.01)); print(' in-sample t_rem>=%d n %d good %d wc %+.4f'%(t,len(s),sum(r['good'] for r in s),v))
# fixed a-priori rule t_rem>=120, per-window
s=[r for r in R if r['t_rem']>=120]
import collections;c=collections.defaultdict(float)
for r in s:c[r['w']]+=val(r)
print('t_rem>=120 per window',{k:round(v,4) for k,v in sorted(c.items())})
