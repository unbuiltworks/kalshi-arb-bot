import sys; sys.path.insert(0,'scripts')
import pandas as pd, numpy as np
from sim_core import run_window
class FavTouch:
    """Rest a CLIP bid at the touch on the favored side; re-quote on touch moves; cap inventory; cheap underdog bid <= cheap_px after t_cheap; stop at t_stop."""
    def __init__(s,clip=500,t_stop=270,cheap_px=0.04,t_cheap=120,max_inv=2000): s.clip=clip; s.t_stop=t_stop; s.cheap_px=cheap_px; s.t_cheap=t_cheap; s.max_inv=max_inv
    def on_event(s,t,book,st,orders):
        bb,ba=book.bb(),book.ba()
        if np.isnan(bb) or np.isnan(ba): return []
        if t>=s.t_stop: return [('cancel','bid'),('cancel','ask')]
        mid=(bb+ba)/2; inv=st['yes']-st['no']; acts=[]
        if mid>0.5:   # favorite = yes: bid yes at bb ; cheap underdog = no at <=cheap_px  == yes ask at >= 1-cheap_px
            if inv<s.max_inv: acts.append(('quote','bid',bb,s.clip))
            else: acts.append(('cancel','bid'))
            if t>s.t_cheap and ba>=1-s.cheap_px: acts.append(('quote','ask',ba,s.clip))
            else: acts.append(('cancel','ask'))
        elif mid<0.5: # favorite = no: ask yes at ba ; cheap underdog = yes bid at <= cheap_px
            if -inv<s.max_inv: acts.append(('quote','ask',ba,s.clip))
            else: acts.append(('cancel','ask'))
            if t>s.t_cheap and bb<=s.cheap_px: acts.append(('quote','bid',bb,s.clip))
            else: acts.append(('cancel','bid'))
        return acts
if __name__=='__main__':
    day=sys.argv[1]; n=int(sys.argv[2]); share=float(sys.argv[3])
    g=pd.read_parquet(f'{day}/windows_btc-updown-5m.parquet')
    res=[run_window(day,slug,300,FavTouch(),queue_mode='visible',fill_share=share) for slug in g.index[:n]]
    x=pd.DataFrame(res).set_index('slug'); cmp=x.join(g[['pnl','act_cost','ytok','ntok','max_abs_inv']],rsuffix='_mo')
    print(f'== {day} share={share} n={n}: sim pnl',x.pnl.sum().round(1),'cost',x.cost.sum().round(0),'tok/window',((x.yes+x.no).mean()).round(0),' | mo pnl',cmp.pnl_mo.sum().round(1),'cost',cmp.act_cost.sum().round(0),'tok/window',((cmp.ytok+cmp.ntok).mean()).round(0))
    print('sim W/L',(x.pnl>0).sum(),(x.pnl<0).sum(),' mo W/L',(cmp.pnl_mo>0).sum(),(cmp.pnl_mo<0).sum(), ' corr(sim,mo) pnl', cmp[['pnl','pnl_mo']].corr().iloc[0,1].round(2))
    print('sim direction correct', (np.sign(x.resid)==np.where(x.winner=='yes',1,-1)).mean().round(3))
