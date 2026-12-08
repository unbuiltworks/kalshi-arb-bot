from live import *
import itertools
def step_times(slug): return sorted(A.ts(s['utc']) for s in STEPS.get(slug,[]))
def stepback_fill(slug,side,px,t0,t1,queue=False):
    npx=round(px-TICK,4)
    b=book_at(slug,t0,side); ahead=lvl(b[2],npx) if b else 0.0
    cum=0
    for t,p,q,s in own_prints(slug,t0,t1,side):
        if not s: continue
        if p<npx-1e-9: return t,npx
        if abs(p-npx)<1e-9:
            cum+=q
            if not queue or cum>ahead: return t,npx
    return None
def sim(var,lat='base',action='CANCEL',queue=False):
    """returns per-window dict: base_net, new_net, details; expectation over latency draws"""
    res=[]
    for camp,slug in windows():
        y=outcome(slug); os_=orders(slug); st=step_times(slug)
        pay=lambda side:y if side=='UP' else 1-y
        base=sum(o['filled']*(pay(o['side'])-o['px']) for o in os_ if o['filled']>0)
        delta=0.0; ev=[]
        lats=[0.06+x for x in LC] if lat=='base' else ([None] if lat=='step' else [lat])
        for o in os_:
            if o['role']!='OPENING' or o['rej'] or not o['tc']:continue
            trig=first_trigger(slug,o['side'],o['px'],o['tc'],o['tl'],var)
            if trig is None: continue
            for L in lats:
                w=1/len(lats)
                if L is None:
                    nx=[t for t in st if t>trig]; 
                    if not nx: continue
                    land=nx[0]+0.06+statistics.median(LC)
                else: land=trig+L
                if land>=o['tl']: continue   # order already ended (fill or own cancel) before cancel lands
                d=0.0;info=dict(oid=o['oid'],filled=o['filled']>0)
                if o['filled']>0:
                    contrib=o['filled']*(pay(o['side'])-o['px'])+sum(m*(pay(c['side'])-c['px']) for c,m in o['pairs'])
                    d-=contrib; info.update(avoided=contrib,paired=bool(o['pairs']),
                        mo5=(lambda m:None if m is None else m-o['px'])(mid_after(slug,o['tl']+5,o['side'])))
                if action=='STEP_BACK':
                    sb=stepback_fill(slug,o['side'],o['px'],land,max(o['tl'],land+5),queue)
                    if sb:
                        t,npx=sb; q=o['q']
                        newc=q*(pay(o['side'])-npx)
                        if o['filled']>0: newc+=sum(m*(pay(c['side'])-c['px']) for c,m in o['pairs'] if c['tl']>t)
                        d+=newc; info['refill']=newc
                delta+=w*d; info['w']=w; ev.append(info)
        res.append(dict(camp=camp,slug=slug,base=base,new=base+delta,ev=ev))
    return res
