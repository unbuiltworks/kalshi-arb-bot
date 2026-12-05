"""Bootstrap (windows resampled) of rule delta minus its own equal-volume random-control mean, per window."""
import os,sys,random,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import evaluate as E
for nm in sys.argv[2:]:
    lock=0.01 if nm.endswith('+lock') else None;nm0=nm[:-5] if lock else nm
    _,rows=E.evaluate(nm,E.RULES[nm0],lock)
    for lab,sel in (('ALL',lambda r:True),('CURRENT_BUILD(OOS+FRESH+AB)',lambda r:r['split']!='EARLY'),('AB',lambda r:r['split']=='AB')):
        r=[x for x in rows if sel(x)];d=[(x['v']-x['base'])-(st.mean(x['pl'])-x['base']) for x in r];raw=[x['v']-x['base'] for x in r]
        rng=random.Random(7);bs=sorted(sum(rng.choice(d) for _ in d) for _ in range(5000))
        rb=sorted(sum(rng.choice(raw) for _ in raw) for _ in range(5000))
        top=max(raw);print('%-24s %-28s n%3d  rule-minus-control %+.4f  90%%CI [%+.4f,%+.4f] P(<=0) %.3f | raw delta %+.4f 90%%CI [%+.4f,%+.4f] P(<=0) %.3f | largest window share %.0f%%'%(
            nm,lab,len(r),sum(d),bs[250],bs[4750],sum(z<=0 for z in bs)/5000,sum(raw),rb[250],rb[4750],sum(z<=0 for z in rb)/5000,100*top/sum(raw) if sum(raw)>0 else float('nan')))
