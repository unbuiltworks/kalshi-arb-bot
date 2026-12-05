"""131-window fill table for residual-path attribution (BTC5m, read-only, offline).
Every venue-confirmed fill gets: the path that placed its order, extend/complete, the side mid at
placement, at the last STEP strictly before the STEP that reported the fill, at the fill STEP, and
+30/+60 s later, and the settled outcome. Inputs: L5_OPENING_STUDY_DIR (windows.csv, steps.csv.gz built by
scripts/l5_btc5m_opening_dataset.py) and L5_SIZING_LOGS (globs of lane logs, for per-order sizing why)."""
import os,sys,csv,gzip,json,glob,bisect,collections
D=os.environ['L5_OPENING_STUDY_DIR']
f=lambda x: float(x) if x not in ('',None,'None') else None
W={r['id_slug']:r for r in csv.DictReader(open(D+'/windows.csv'))}
S=collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D+'/steps.csv.gz','rt')): S[r['slug']].append(r)
for k in S: S[k].sort(key=lambda r:(r['why']=='SYNTHETIC_VENUE_FINAL',f(r['step']) or 0))
# per-order sizing why from STEP logs (sizing.payoff_sizing[side].why), as scripts/l5_btc5m_eval/mech.py
SZ={}
def _msgs(fn):
    t=(gzip.open(fn,'rt') if fn.endswith('.gz') else open(fn)).read()
    if t.lstrip().startswith('{"scope"'):
        for d in json.loads(t)['deploy']: yield d['message']
    else:
        for l in t.splitlines():
            try: yield json.loads(l)['message']
            except Exception: pass
for g in os.environ.get('L5_SIZING_LOGS','').split(':'):
    for fn in glob.glob(g):
        try:
            for m in _msgs(fn):
                if not m.startswith('L5_BTC5M_STEP '): continue
                d=json.loads(m[14:]);ps=(d.get('sizing') or {}).get('payoff_sizing') or {}
                for pl in d.get('placed') or []:
                    SZ[pl[3]]=((ps.get(pl[0]) or {}).get('why') or d.get('why'))
        except Exception as e: print('skip',fn,type(e).__name__,file=sys.stderr)
def side_mid(up_mid,s): return None if up_mid is None else (up_mid if s=='UP' else 1-up_mid)
def build():
    F=[]
    for slug,w in sorted(W.items()):
        up=w['out_up_won']=='True';rows=[r for r in S[slug] if r['why']!='SYNTHETIC_VENUE_FINAL']
        T=[f(r['t']) for r in rows];M=[f(r['up_mid']) for r in rows]
        P={}
        for r in rows:
            for x in json.loads(r['placed'] or '[]'):
                if len(x)>=4: P[x[3]]=dict(t=f(r['t']),step_why=r['why'],up_mid=f(r['up_mid']),price=float(x[1]))
        def mid_before(t):     # last observed up_mid strictly before t
            i=bisect.bisect_left(T,t)-1
            while i>=0 and M[i] is None: i-=1
            return M[i] if i>=0 else None
        def mid_at(t):
            i=bisect.bisect_right(T,t)-1
            while i>=0 and M[i] is None: i-=1
            return M[i] if i>=0 else None
        inv={'UP':0.0,'DOWN':0.0};first_fill_t=None;n=0
        for r in S[slug]:
            if r['why']=='SYNTHETIC_VENUE_FINAL':
                # venue-final reconciliation fills (no STEP reported them)
                fl=[]
                for s,qk,ck in (('UP','q_up','cost_up'),('DOWN','q_down','cost_down')):
                    dq=round(f(r[qk])-inv[s],6)
                    if dq>1e-9:
                        prev=sum(x['q']*x['p'] for x in F if x['slug']==slug and x['side']==s)
                        fl.append((s,dq,(f(r[ck])-prev)/dq,'LATE'))
                t=f(r['t']) or 300
            else:
                fl=[(s,float(q),float(p),oid) for s,q,p,oid in json.loads(r['fills'] or '[]')];t=f(r['t'])
            for s,q,p,oid in fl:
                b=inv['UP']-inv['DOWN'];inv[s]+=q;a=inv['UP']-inv['DOWN']
                pl=P.get(oid) or {}
                if first_fill_t is None: first_fill_t=t
                F.append(dict(slug=slug,camp=w['id_campaign'],i=n,t=t,side=s,q=q,p=p,oid=oid,won=(s=='UP')==up,
                    ext=abs(a)>abs(b)+1e-9,cmp=abs(a)<abs(b)-1e-9,imb_before=b,
                    t_place=pl.get('t'),step_why=pl.get('step_why'),size_why=SZ.get(oid),
                    m_place=side_mid(pl.get('up_mid'),s),m_pre=side_mid(mid_before(t),s),m_fill=side_mid(mid_at(t),s),
                    m30=side_mid(mid_at(t+30),s),m60=side_mid(mid_at(t+60),s),first_fill_t=first_fill_t))
                n+=1
    # opening = order placed at/before the window's first fill
    ff={};[ff.setdefault(x['slug'],x['t']) for x in F]
    for x in F: x['opening_order']=x['t_place'] is not None and x['t_place']<=ff[x['slug']]+1e-9
    return F
