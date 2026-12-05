import json,collections
L=json.load(open(__import__('os').environ.get('L5_LEGS_JSON','legs.json')))
by=collections.defaultdict(list)
for x in L: by[x['slug']].append(x)
C=collections.defaultdict(lambda:[0,0.0,0.0,0.0,collections.Counter()])
for slug,v in by.items():
    v.sort(key=lambda x:x['t']);seen=collections.Counter();first=True
    for x in v:
        if x['why']!='STRADDLE_RESTING': first=False if x['why']!='STRADDLE_RESTING' else first;continue
        if first: k='1_FIRST_FILL_OF_WINDOW'
        elif x['ext'] and seen[x['side']]>0: k='2_REPEAT_SAME_SIDE_EXT'
        elif x['ext']: k='3_EXT_OTHER'
        else: k='4_COMPLETE'
        first=False;seen[x['side']]+=1
        c=C[k];c[0]+=1;c[1]+=x['q'];c[2]+=x['pnl'];c[3]+=x['mo30'] or 0;c[4][x['split']]+=x['mo30'] or 0
for k in sorted(C): n,q,p,m,s=C[k];print('%-26s n%4d q%6.2f pnl %+.4f mark30 %+.4f  mark by split E %+.4f O %+.4f F %+.4f  mark/contract %+.4f'%(k,n,q,p,m,s['EARLY'],s['OOS'],s['FRESH'],m/q))
