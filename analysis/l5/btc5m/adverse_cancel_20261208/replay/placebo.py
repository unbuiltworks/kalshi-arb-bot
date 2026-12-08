from summ import *
import random
def fills_part(cs):
    F=[]
    for camp,slug in windows():
        if camp not in cs:continue
        y=outcome(slug);pay=lambda side:y if side=='UP' else 1-y
        for o in orders(slug):
            if o['role']=='OPENING' and o['filled']>0 and not o['rej']:
                c=o['filled']*(pay(o['side'])-o['px'])+sum(m*(pay(c['side'])-c['px']) for c,m in o['pairs'])
                mo=mid_after(slug,o['tl']+5,o['side'])
                F.append(dict(oid=o['oid'],contrib=c,paired=bool(o['pairs']),mo5=None if mo is None else mo-o['px']))
    return F
PART={'train':('C1630','C1845'),'test':('C2105',),'all':('C1630','C1845','C2105')}
FP={k:fills_part(v) for k,v in PART.items()}
NW={'train':24,'test':12,'all':36}
def evaluate(var,lat,act='CANCEL'):
    res=sim(var,lat,act);out={}
    for part,cs in PART.items():
        R=[r for r in res if r['camp'] in cs];F=FP[part]
        d=sum(r['new']-r['base'] for r in R)/NW[part]
        w={}
        for r in R:
            for e in r['ev']:
                if e['filled']: w[e['oid']]=w.get(e['oid'],0)+e['w']
        k=round(sum(w.values()))
        rng=random.Random(11);ge=0;N=2000
        for _ in range(N):
            S=rng.sample(F,k) if k<=len(F) else F
            dp=-sum(x['contrib'] for x in S)/NW[part]
            if dp>=d-1e-12: ge+=1
        av=[x for x in F if w.get(x['oid'],0)>0.5]; kp=[x for x in F if w.get(x['oid'],0)<=0.5]
        mean=lambda L:None if not L else round(sum(L)/len(L),4)
        out[part]=dict(d=round(d,4),k=k,nfills=len(F),p_placebo=round(ge/N,3),
            mo5_avoided=mean([x['mo5'] for x in av if x['mo5'] is not None]),
            mo5_kept=mean([x['mo5'] for x in kp if x['mo5'] is not None]),
            mo5_all=mean([x['mo5'] for x in F if x['mo5'] is not None]))
    return out
if __name__=='__main__':
    for v in VARIANTS:
        if v.startswith('T3'):continue
        for lat in ('base',0.5,'step'):
            o=evaluate(v,lat)
            print(v,lat,' '.join(f"{p}: d={o[p]['d']*1e4:+.0f}e-4 k={o[p]['k']}/{o[p]['nfills']} p={o[p]['p_placebo']} mo5 av={o[p]['mo5_avoided']} kept={o[p]['mo5_kept']} all={o[p]['mo5_all']}" for p in ('train','test','all')))
