from run_live import *
import random
def summarize(res,label):
    out={}
    for part,cs in (('train',('C1630','C1845')),('test',('C2105',))):
        R=[r for r in res if r['camp'] in cs]; n=len(R)
        b=sum(r['base'] for r in R)/n; nw=sum(r['new'] for r in R)/n
        ev=[e for r in R for e in r['ev']]
        av=[e for e in ev if e['filled']]
        out[part]=dict(n=n,base=round(b,4),new=round(nw,4),d=round(nw-b,4),
          fills_avoided=round(sum(e['w'] for e in av),2),
          pairs_lost=round(sum(e['w'] for e in av if e['paired']),2),
          paired_profit_lost=round(sum(e['w']*e['avoided'] for e in av if e['paired']),4),
          stranded_avoided=round(-sum(e['w']*e['avoided'] for e in av if not e['paired']),4),
          refills=round(sum(e['w'] for e in ev if 'refill' in e),2))
    return out
if __name__=='__main__':
    import sys
    for act in ('CANCEL','STEP_BACK'):
        for v in VARIANTS:
            for lat in ('base',0.05,0.2,0.5,1.0,'step'):
                s=summarize(sim(v,lat,act),'')
                print(act,v,lat,'TRAIN',s['train'],'| TEST',s['test'])
