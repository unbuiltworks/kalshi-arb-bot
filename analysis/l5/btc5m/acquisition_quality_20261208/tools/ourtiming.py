import json,glob,re,statistics as st
res={}
for f in glob.glob('campaign_*/w*.json')+glob.glob('opening*/*.json'):
    try: d=json.load(open(f))
    except Exception: continue
    logs=d.get('deploy') if isinstance(d,dict) else None
    if not isinstance(logs,list): continue
    for L in logs:
        m=L.get('message','')
        i=m.find('{')
        if 'STEP' not in m[:i] or i<0: continue
        try: s=json.loads(m[i:])
        except Exception: continue
        mk=s.get('market');t=s.get('t_in_window_s')
        if not mk or t is None: continue
        r=res.setdefault(mk,{'place':None,'fill':None,'pfirst':None})
        t=float(t)
        if s.get('placed') and (r['place'] is None or t<r['place']): r['place']=t
        if s.get('fills') and (r['fill'] is None or t<r['fill']): r['fill']=t
        if s.get('p_up') is not None and (r['pfirst'] is None or t<r['pfirst']): r['pfirst']=t
pl=[v['place'] for v in res.values() if v['place'] is not None];fl=[v['fill'] for v in res.values() if v['fill'] is not None];pp=[v['pfirst'] for v in res.values() if v['pfirst'] is not None]
print('windows',len(res),'with placement',len(pl),'fill',len(fl))
for n,x in (('first placement',pl),('first fill seen',fl),('first p_up available',pp)):
    x=sorted(x); print(n,'n',len(x),'median %.1f p10 %.1f p90 %.1f'%(st.median(x),x[len(x)//10],x[9*len(x)//10]))
