"""FROZEN evaluation for the 24-window lock-and-grow A/B (written and committed BEFORE the campaign).

Input: the dataset built from the lane's own logs by scripts/l5_btc5m_opening_dataset.py (L5_OPENING_STUDY_DIR) and
the lane STEP logs (for order placement attribution, via mech.py). Arm = 5-minute window index parity of the slug
(odd = B lock-and-grow, even = A control), the same pure function the controller uses; the logged `lock_grow.arm`
is cross-checked when present.

Per window:
  first/peak/end guarantee (min settlement payoff while >= 0 with inventory)
  give-back after the guarantee first reached M (peak_after_M - max(end, 0))
  VIOLATIONS (B only): fills that lowered a floor that was >= M, from an order placed while the floor was >= M
  LEAKAGE: same, but the order was cancelled before the fill, placed before the floor reached M, or a late venue fill
  settled P&L (lane), recovery legs' settled P&L (RECOVERY_MAKER, reported separately), capital, matched/residual
Pre-registered acceptance (mechanical): VIOLATIONS == 0 in arm B. Everything else is exploratory (n = 12 + 12)."""
import io,contextlib,os,sys,json,re,collections,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
M=float(os.environ.get('L5_AB_LOCK_MIN_USD','0.01'))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
    import mech as MC
CAMPAIGN=os.environ.get('L5_AB_CAMPAIGN')          # id_campaign value to evaluate (required)
def arm(slug):
    m=re.search(r'-(\d{2})(\d{2})z$',slug);idx=(int(m.group(1))*60+int(m.group(2)))//5
    return 'B' if idx%2 else 'A'
def window(slug):
    w=L.W[slug];up=w['out_up_won']=='True';P,C=MC.placements(slug)
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};first=peak=peakM=None;viol=[];leak=[];rec=0.0
    for t,s,q,p,oid in L.fills_of(slug):
        b=L.mp(inv);held=inv['UP'][0]+inv['DOWN'][0]>0
        inv[s][0]+=q;inv[s][1]+=q*p;a=L.mp(inv)
        why='LATE' if oid=='LATE' else MC.SZ.get(oid,('NOLOG',None))[0]
        if 'RECOVERY_MAKER' in (why,(P.get(oid) or (None,None))[1]): rec+=q*((1 if (s=='UP')==up else 0)-p)
        if held and b>=M-1e-12 and a<b-1e-12:
            pl=P.get(oid);row=dict(t=t,side=s,q=q,p=p,why=why,before=round(b,5),after=round(a,5))
            if oid=='LATE' or pl is None or (oid in C and C[oid]<=t) or not(pl[5] is not None and pl[5]>=M-1e-12):
                leak.append(row)
            else: viol.append(row)
        if (inv['UP'][0]+inv['DOWN'][0])>0 and a>=-1e-12:
            first=a if first is None else first;peak=a if peak is None else max(peak,a)
            if a>=M-1e-12: peakM=a if peakM is None else max(peakM,a)
    end=L.mp(inv);qu,cu=inv['UP'];qd,cd=inv['DOWN'];m=min(qu,qd)
    matched=m*(1-(cu/qu if qu else 0)-(cd/qd if qd else 0)) if m>0 else 0.0
    return dict(slug=slug,arm=arm(slug),settled=L.f(w['out_settled_pnl']),first=first,peak=peak,end=end,
                giveback_after_M=(peakM-max(end,0)) if peakM is not None else 0.0,reached_M=peakM is not None,
                violations=viol,leakage=leak,recovery_pnl=rec,capital=cu+cd,matched=matched,
                residual=L.f(w['out_settled_pnl'])+(L.f(w['out_venue_fees_usd']) or 0)-matched)
if __name__=='__main__':
    if not CAMPAIGN: sys.exit('set L5_AB_CAMPAIGN to the campaign id')
    rows=[window(s) for s,w in sorted(L.W.items()) if w['id_campaign']==CAMPAIGN]
    json.dump(rows,open(os.environ.get('L5_EVAL_OUT','/dev/null'),'w'),indent=1)
    for r in rows:
        print('%s %s settled %+.4f first %s peak %s end %+.4f giveback>M %.4f viol %d leak %d rec %+.4f cap %.3f'%(
            r['slug'][-5:],r['arm'],r['settled'],'%+.4f'%r['first'] if r['first'] is not None else '   -   ',
            '%+.4f'%r['peak'] if r['peak'] is not None else '   -   ',r['end'],r['giveback_after_M'],len(r['violations']),len(r['leakage']),r['recovery_pnl'],r['capital']))
    for a in ('A','B'):
        g=[r for r in rows if r['arm']==a]
        if not g: continue
        print('ARM %s n=%d settled %+.4f (mean %+.4f) losing %d | locked %d reached M %d | end guarantee %.4f | give-back after M %.4f | violations %d leakage %d | recovery %+.4f | matched %+.4f residual %+.4f | capital %.3f'%(
            a,len(g),sum(r['settled'] for r in g),st.mean(r['settled'] for r in g),sum(r['settled']<-1e-9 for r in g),
            sum(r['first'] is not None for r in g),sum(r['reached_M'] for r in g),sum(max(r['end'],0) for r in g if r['first'] is not None),
            sum(r['giveback_after_M'] for r in g),sum(len(r['violations']) for r in g),sum(len(r['leakage']) for r in g),
            sum(r['recovery_pnl'] for r in g),sum(r['matched'] for r in g),sum(r['residual'] for r in g),sum(r['capital'] for r in g)))
    vb=sum(len(r['violations']) for r in rows if r['arm']=='B')
    print('PRE-REGISTERED ACCEPTANCE (arm B violations == 0):','PASS' if vb==0 else 'FAIL (%d)'%vb)
