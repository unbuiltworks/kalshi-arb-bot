import json,collections,statistics as st
D='/tmp/claude-0/s/528723647497/scratchpad/fs/'
R=json.load(open(D+'rows.json'))
FE=['slope10','slope30','slope60','newlow','off_low60','bid_up','imb','t_rem','fv_edge','bid','held','other_held']
def auc(g,b):
    n=0;s=0
    for x in g:
        for y in b: n+=1; s+= 1 if x>y else 0.5 if x==y else 0
    return s/n if n else None
def table(rows,name):
    print('==',name,'n_good',sum(r['good'] for r in rows),'n_bad',sum(not r['good'] for r in rows),'windows',len({r['w'] for r in rows}))
    for f in FE:
        g=[r[f] for r in rows if r['good'] and r.get(f) is not None]; b=[r[f] for r in rows if not r['good'] and r.get(f) is not None]
        if not g or not b: continue
        print('%-10s med_good %7.3f med_bad %7.3f mean_g %7.3f mean_b %7.3f AUC %.2f'%(f,st.median(g),st.median(b),st.mean(g),st.mean(b),auc(g,b)))
bl=[r for r in R if r['src']=='blocked']; fi=[r for r in R if r['src']!='blocked']
table(bl,'BLOCKED falling-guard episodes (conservative fill)')
table(fi,'ACTUAL directional/straddle fills')
table([r for r in fi if r['slope30']<0],'ACTUAL fills into falling side (slope30<0)')
print('blocked per-window good/bad',sorted(collections.Counter((r['w'],r['good']) for r in bl).items()))
