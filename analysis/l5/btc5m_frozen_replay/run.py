import json,sys,os,collections,statistics as st
# usage: FROZEN_CODE=<git archive 7c53618e src tree> FROZEN_INPUTS=<dir: exp40raw/, parity/repull.jsonl, fv/data/, frozen/> python3 run.py LOGGED:TAPE
os.environ.setdefault('FROZEN_CODE', os.environ.get('FROZEN_INPUTS', '.') + '/frozen/code7c53')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import frozen_replay as F
S=os.environ.get('FROZEN_INPUTS', '.').rstrip('/')+'/'
F.setup_env()
tape=F.Tape(S+'exp40raw',S+'parity/repull.jsonl')
fv=F.Fv(S+'frozen/brti/brti_1s_20261208.json',S+'fv/data/meta_2026-12-08.json')
lane=json.load(open(S+'frozen/lane_steps.json'))['steps']
rows=[json.loads(l) for l in open(S+'exp40raw/rows.jsonl')]
live=[r for r in rows if 'order_ref' in r]
wins=sorted({r['market'] for r in live})
print(len(wins),'windows', len(live),'orders')
# schedules
logged={m:[(s['t_in_window_s'], s['why']!='BOOK_UNUSABLE', s.get('binding_exposure_usd'), s) for s in lane[m]] for m in wins if m in lane}
L=[[x[0] for x in v] for v in logged.values()]
n=max(len(v) for v in L)
tmpl=[st.median([v[i] for v in L if len(v)>i]) for i in range(n)]
tmpl=[t for t in tmpl if t<270]
cmed=str(st.median(float(x[2]) for v in logged.values() for x in v if x[2]))
def schedule(m, mode):
    if mode=='LOGGED' and m in logged: return logged[m]
    return [(t,True,cmed,None) for t in tmpl]
def live_open(m):
    o=sorted((r for r in live if r['market']==m), key=lambda r:r['t_in_window_at_create_s'])
    return o[0]
def live_pnl(m):
    return sum(r['filled_qty']*r['value_at_settlement_per_share']-(r.get('fee') or 0) for r in live if r['market']==m and r['filled_qty']>0)
def evaluate(tag, mode, input_mode, lat=0.45, quiet=False, book_shift=0.398):
    res=[]
    for m in wins:
        ln=F.run_window(m,tape,fv,schedule(m,mode),input_mode=input_mode,lat=lat,book_shift=book_shift)
        lo=live_open(m)
        ro=next(((o,) for o in ln.orders),None)
        r={'w':m[-5:],'live':(lo['side'],lo['price'],round(lo['t_in_window_at_create_s'],2),lo['state'][12:]),
           'rep':None if ro is None else (ro[0]['side'],float(ro[0]['price']),round(ro[0]['t_dec']-ln.ws,2),ro[0]['state']),
           'pnl_live':round(live_pnl(m),4),'pnl_rep':round(ln.pnl(fv.up_won(m)),4),
           'n_live':sum(1 for r_ in live if r_['market']==m),'n_rep':len(ln.orders),
           'fills_live':sum(1 for r_ in live if r_['market']==m and r_['filled_qty']>0),'fills_rep':sum(1 for o in ln.orders if o['state']=='FILLED')}
        if r['rep']:
            r['side_ok']=r['rep'][0]==r['live'][0]; r['px_ok']=abs(r['rep'][1]-r['live'][1])<1e-9; r['t_ok']=abs(r['rep'][2]-r['live'][2])<=5.6
        else: r['side_ok']=r['px_ok']=r['t_ok']=False
        r['open_ok']=r['side_ok'] and r['px_ok'] and r['t_ok']
        res.append(r)
    ok=sum(r['open_ok'] for r in res); dP=sum(r['pnl_rep'] for r in res)-sum(r['pnl_live'] for r in res)
    win_ok=sum(abs(r['pnl_rep']-r['pnl_live'])<=0.002+1e-9 for r in res)
    summ={'tag':tag,'openings_matched':ok,'side_ok':sum(r['side_ok'] for r in res),'side_px_ok':sum(r['side_ok'] and r['px_ok'] for r in res),
          'pnl_live':round(sum(r['pnl_live'] for r in res),4),'pnl_rep':round(sum(r['pnl_rep'] for r in res),4),'diff':round(dP,4),'windows_within_0.002':win_ok,
          'orders_live':sum(r['n_live'] for r in res),'orders_rep':sum(r['n_rep'] for r in res),'fills_live':sum(r['fills_live'] for r in res),'fills_rep':sum(r['fills_rep'] for r in res)}
    print(json.dumps(summ))
    if not quiet:
        for r in res: print(' ',r['w'],'OK' if r['open_ok'] else '--',r['live'],r['rep'],r['pnl_live'],r['pnl_rep'],r['n_live'],r['n_rep'])
    return summ,res
if __name__=='__main__':
    for a in sys.argv[1:]:
        mode,im=a.split(':'); evaluate(a,mode,im)
