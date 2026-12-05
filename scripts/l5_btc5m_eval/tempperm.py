"""Temporary vs permanent adverse selection on actual first fills; jump share of residual losses.
Inputs: opening-study windows.csv + steps.csv.gz. No fills are invented."""
import csv,gzip,json,os,collections,statistics as st,math
D=os.environ.get('L5_OPENING_STUDY_DIR','reports/evidence/btc5m_opening_study/')
W=[r for r in csv.DictReader(open(D+'windows.csv'))]
S=collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D+'steps.csv.gz','rt')):
    if r['why']!='SYNTHETIC_VENUE_FINAL': S[r['slug']].append(r)
f=lambda x: float(x) if x not in ('',None,'None') else None
rows=[]
for w in W:
    if w['post_has_fill']!='True': continue
    side=w['post_ff_side'];px=f(w['post_ff_price']);t0=f(w['post_ff_t_est'])
    V=1.0 if (w['out_up_won']=='True')==(side=='UP') else 0.0
    st_=sorted(S[w['id_slug']],key=lambda r:f(r['t']))
    def at(h):
        for r in st_:
            if f(r['t'])>=t0+h: return r
        return None
    def pside(r):
        p=f(r['p_up']) if r else None
        return None if p is None else (p if side=='UP' else 1-p)
    def mside(r):
        m=f(r['up_mid']) if r else None
        return None if m is None else (m if side=='UP' else 1-m)
    r0=at(0);r30=at(30);r120=at(120)
    # intra-window jump proxy: max abs change of p_up between consecutive STEPs (BTC-driven fair value)
    ps=[(f(r['t']),f(r['p_up'])) for r in st_ if f(r['p_up']) is not None]
    dj=max([abs(b[1]-a[1]) for a,b in zip(ps,ps[1:]) if b[0]-a[0]<12] or [None]) if len(ps)>2 else None
    dm=[(f(r['t']),f(r['up_mid'])) for r in st_ if f(r['up_mid']) is not None]
    mj=max([abs(b[1]-a[1]) for a,b in zip(dm,dm[1:]) if b[0]-a[0]<12] or [None]) if len(dm)>2 else None
    rows.append(dict(slug=w['id_slug'],camp=w['id_campaign'],side=side,px=px,V=V,
        m5=f(w['post_ff_markout_5s']),m30=f(w['post_ff_markout_30s']),m120=f(w['post_ff_markout_120s']),
        p0=pside(r0),p30=pside(r30),p120=pside(r120),mid0=mside(r0),
        opp96=w['post_opp_taker_first_le_096_t']!='',opp_fill=w['post_acc_first_opp_fill_t_est']!='',
        resid=f(w['post_acc_residual_pnl']),matched=f(w['post_acc_matched_pair_pnl']),pnl=f(w['out_settled_pnl']),
        absmove=abs(f(w['out_btc_move']) or 0),vol6=f(w['pre_prev6_move_std']),jump_p=dj,jump_mid=mj,
        ww_final=w['post_ww_final_win_win']=='True'))
def m(x): x=[v for v in x if v is not None]; return (st.mean(x),len(x)) if x else (float('nan'),0)
def se(x): x=[v for v in x if v is not None]; return st.stdev(x)/math.sqrt(len(x)) if len(x)>1 else float('nan')
print('first fills',len(rows))
adv=[r for r in rows if r['m30'] is not None and r['m30']<=-0.05]
oth=[r for r in rows if r['m30'] is not None and r['m30']>-0.05]
for name,g in (('ADVERSE m30<=-0.05',adv),('other',oth),('all',[r for r in rows if r['m30'] is not None])):
    print('\n'+name,'n=',len(g))
    for k,fn in (('markout 5s',lambda r:r['m5']),('markout 30s',lambda r:r['m30']),('markout 120s',lambda r:r['m120']),
                 ('settlement V-px (permanent, realized)',lambda r:r['V']-r['px']),
                 ('BTC fair value dp 0->30s (filled side)',lambda r:None if r['p0'] is None or r['p30'] is None else r['p30']-r['p0']),
                 ('BTC fair value dp 0->120s',lambda r:None if r['p0'] is None or r['p120'] is None else r['p120']-r['p0'])):
        mu,n=m([fn(r) for r in g]); print('  %-42s %+.4f  se %.4f  n=%d'%(k,mu,se([fn(r) for r in g]),n))
    print('  filled side won %.2f | mid recovered to >=px by 120s %.2f | opp<=0.96 executable %.2f | opp filled %.2f | final ww %.2f'%(
        st.mean([r['V'] for r in g]),st.mean([1.0 if (r['m120'] or -1)>=0 else 0.0 for r in g]),
        st.mean([r['opp96'] for r in g]),st.mean([r['opp_fill'] for r in g]),st.mean([r['ww_final'] for r in g])))
    mu,n=m([r['resid'] for r in g]);print('  residual pnl mean %+.4f sum %+.4f | matched pnl sum %+.4f | net sum %+.4f'%(mu,sum(r['resid'] or 0 for r in g),sum(r['matched'] or 0 for r in g),sum(r['pnl'] or 0 for r in g)))
# temporary vs persistent: among adverse, did price move with BTC fair value (information) or without (dislocation)?
print('\nADVERSE split by whether BTC fair value also moved against us by >=0.05 within 30s')
for name,g in (('fair value moved (informed/persistent)',[r for r in adv if r['p0'] is not None and r['p30'] is not None and r['p30']-r['p0']<=-0.05]),
               ('fair value did NOT move (dislocation?)',[r for r in adv if r['p0'] is not None and r['p30'] is not None and r['p30']-r['p0']>-0.05]),
               ('fair value unavailable',[r for r in adv if r['p0'] is None or r['p30'] is None])):
    if not g: print(' ',name,'n=0');continue
    print('  %-40s n=%2d  m30 %+.3f m120 %+.3f  V-px %+.3f  won %.2f  resid sum %+.4f net sum %+.4f'%(name,len(g),m([r['m30'] for r in g])[0],m([r['m120'] for r in g])[0],m([r['V']-r['px'] for r in g])[0],st.mean([r['V'] for r in g]),sum(r['resid'] or 0 for r in g),sum(r['pnl'] or 0 for r in g)))
# calibration of the contract mid 30s after the fill vs settlement (martingale check)
g=[r for r in rows if r['m30'] is not None]
print('\nmartingale check: mean(V - mid30) = %+.4f se %.4f (0 => price moves are persistent on average)'%(st.mean([r['V']-(r['px']+r['m30']) for r in g]),se([r['V']-(r['px']+r['m30']) for r in g])))
# jump share of residual losses
J=[r for r in rows if r['jump_p'] is not None]
J.sort(key=lambda r:r['jump_p'])
q=len(J)//4
top=J[-q:];rest=J[:-q]
tl=sum(min(r['pnl'],0) for r in J)
print('\nJUMP: windows with intra-window max |dp_up| per ~5s step; top quartile (>= %.3f) n=%d'%(top[0]['jump_p'],len(top)))
print('  share of all losses in top-quartile-jump windows: %.2f (25%% = proportional)'%(sum(min(r['pnl'],0) for r in top)/tl))
print('  net pnl top %+.4f vs rest %+.4f ; residual sum top %+.4f rest %+.4f; matched sum top %+.4f rest %+.4f'%(sum(r['pnl'] for r in top),sum(r['pnl'] for r in rest),sum(r['resid'] or 0 for r in top),sum(r['resid'] or 0 for r in rest),sum(r['matched'] or 0 for r in top),sum(r['matched'] or 0 for r in rest)))
JV=[r for r in rows if r['vol6'] and r['vol6']>0]
for r in JV: r['zmove']=r['absmove']/r['vol6']
JV.sort(key=lambda r:r['zmove']);q=len(JV)//4;top=JV[-q:]
tl=sum(min(r['pnl'],0) for r in JV)
print('  final |BTC move|/prev6 std top quartile (>= %.2f) n=%d: loss share %.2f, net %+.4f'%(top[0]['zmove'],len(top),sum(min(r['pnl'],0) for r in top)/tl,sum(r['pnl'] for r in top)))
print('  PRE-only jump indicator: prev1 |move|/prev6 std (known at open) -> see corr below')
json.dump(rows,open(os.environ.get('L5_EVAL_OUT','/dev/null'),'w'))
