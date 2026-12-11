import json,collections
from decimal import Decimal as D
OS='/tmp/claude-0/s/528723647497/scratchpad/os/'
fills=json.load(open(OS+'fills.json'))
meta=json.load(open('/home/user/wt-sports-rw/analysis/l5/sports/reward_select/mkt_meta.json'))
extra=[('aec-nba-ind-cle-2026-12-01','NO',p,'1') for p in ('0.55','0.44','0.43')]
extra+=[('aec-nba-min-por-2026-12-01',s,p,q) for s,p,q in [('NO','.61','.2'),('YES','.36','.2'),('NO','.64','.2'),('NO','.65','.2'),('NO','.60','.2'),('NO','.59','.2'),('NO','.56','.2'),('NO','.55','.2'),('NO','.54','.2'),('YES','.37','1'),('NO','.56','.2'),('NO','.57','.2'),('NO','.58','.2'),('NO','.55','.2'),('NO','.54','.2'),('YES','.39','1'),('NO','.57','.2'),('NO','.69','.2'),('NO','.68','.2'),('NO','.70','.2')]]
extra+=[('aec-nba-min-lac-2026-12-02',s,p,q) for s,p,q in [('NO','.78','.2'),('NO','.61','.2'),('YES','.27','.4')]]
px={'aec-nba-ind-cle-2026-12-01':'1','aec-nba-min-por-2026-12-01':'1','aec-nba-min-lac-2026-12-02':'1'}
pos=collections.defaultdict(lambda:{'YES':D(0),'NO':D(0),'cY':D(0),'cN':D(0)})
for f in fills: extra.append((f['slug'],f['side'],f['px'],f['qty']))
for s,side,p,q in extra:
    m=pos[s]; m[side]+=D(q); m['c'+side[0]]+=D(q)*D(p)
book={}
for s,m in pos.items():
    y=px.get(s) or (meta.get(s) or {}).get('yes_px')
    if y is None: continue
    y=D(y); book[s]=m['YES']*y+m['NO']*(1-y)-m['cY']-m['cN']
venue={l.split()[0]:D(l.split()[1]) for l in open('venue_nz.txt')}
unsettled={'aec-nba-det-mia-2026-11-14','aec-testcr-afg-zim-2026-11-13','atc-ligaf-mad-cde-2026-11-15-cde'}
print('book mkts',len(book),'sum',sum(book.values()))
rows=[]
for s in sorted(set(book)|set(venue)):
    v=venue.get(s); b=book.get(s)
    st='settled' if (s in venue and s not in unsettled) else ('trade_only' if s in venue else 'no_venue_row')
    rows.append((s,st,v,b,pos[s]['YES'],pos[s]['NO']))
grp=collections.defaultdict(lambda:[0,D(0),D(0)])
for s,st,v,b,y,n in rows:
    g=grp[st]; g[0]+=1; g[1]+=v or 0; g[2]+=b or 0
for k,g in grp.items(): print(k,g[0],'venue',g[1],'book',g[2])
print('--- settled diffs |d|>0.005')
for s,st,v,b,y,n in rows:
    if st=='settled' and b is not None and abs(v-b)>D('0.005'): print(s,v,round(b,4),round(v-b,4),'pos',y,n)
print('--- settled venue w/o book', [s for s,st,v,b,y,n in rows if st=='settled' and b is None])
print('--- trade_only', [(s,v,b,y,n) for s,st,v,b,y,n in rows if st=='trade_only'])
nv=[(s,b,y,n) for s,st,v,b,y,n in rows if st=='no_venue_row' and b and abs(b)>D('0.001')]
print('--- no venue row, book nonzero:',len(nv), sum(x[1] for x in nv))
for x in sorted(nv,key=lambda x:x[1])[:200]: print(x[0],round(x[1],4),'pos',x[2],x[3])
json.dump({s:[st,str(v),str(b),str(y),str(n)] for s,st,v,b,y,n in rows},open('rec_rows.json','w'),indent=0)
