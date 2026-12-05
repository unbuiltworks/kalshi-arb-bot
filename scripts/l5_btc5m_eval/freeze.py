import csv,gzip,json,collections,sys
D=__import__('os').environ.get('L5_OPENING_STUDY_DIR','reports/evidence/btc5m_opening_study/')
W={r['id_slug']:r for r in csv.DictReader(open(D+'windows.csv'))}
S=collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D+'steps.csv.gz','rt')): S[r['slug']].append(r)
f=lambda x: float(x) if x not in ('',None,'None') else None
def pay(r,up): 
    q=f(r['q_up']) if up else f(r['q_down']); return q-f(r['cost_up'])-f(r['cost_down'])
rows=[]
for slug,w in sorted(W.items()):
    st=sorted(S[slug],key=lambda r:(r['why']=='SYNTHETIC_VENUE_FINAL',f(r['step']) or 0))
    up=w['out_up_won']=='True'; act=f(w['out_settled_pnl']); fee=f(w['out_venue_fees_usd']) or 0
    first=None; best=None
    for i,r in enumerate(st):
        if r['win_win']=='True' and f(r['min_payoff'])>0:
            if first is None: first=i
            if best is None or f(r['min_payoff'])>f(st[best]['min_payoff']): best=i
    def fz(i,leak):
        j=min(i+leak,len(st)-1); return pay(st[j],up)
    rows.append(dict(slug=slug,camp=w['id_campaign'],act=act,fee=fee,
      ww=first is not None,
      first_mp=f(st[first]['min_payoff']) if first is not None else None,
      first_t=f(st[first]['t']) if first is not None else None,
      fz_first=fz(first,0) if first is not None else None,
      fz_first_leak=fz(first,1) if first is not None else None,
      best_mp=f(st[best]['min_payoff']) if best is not None else None,
      fz_best=fz(best,0) if best is not None else None,
      final_mp=f(st[-1]['min_payoff'])))
json.dump(rows,open(sys.argv[1] if len(sys.argv)>1 else '/dev/null','w'))
by=collections.defaultdict(lambda: collections.Counter())
for r in rows:
    c=by[r['camp']]; c['n']+=1; c['act']+=r['act']
    if r['ww']:
        c['ww']+=1; c['act_ww']+=r['act']; c['fzF']+=r['fz_first']-r['fee']; c['fzFL']+=r['fz_first_leak']-r['fee']; c['fzB']+=r['fz_best']-r['fee']
        c['ww_loss_final']+= r['act']<0
    else: c['act_noww']+=r['act']
tot=collections.Counter()
print('%-24s %3s %3s %8s | ww: %8s %8s %8s %8s(hind) | noww %8s'%('campaign','n','ww','actual','act','frzFirst','frzF+1','frzBest','act'))
for k,c in sorted(by.items()):
    tot.update(c)
    print('%-24s %3d %3d %8.4f | %8.4f %8.4f %8.4f %8.4f | %8.4f  wwLostAtEnd %d'%(k,c['n'],c['ww'],c['act'],c['act_ww'],c['fzF'],c['fzFL'],c['fzB'],c['act_noww'],c['ww_loss_final']))
c=tot;print('%-24s %3d %3d %8.4f | %8.4f %8.4f %8.4f %8.4f | %8.4f  wwLostAtEnd %d'%('TOTAL',c['n'],c['ww'],c['act'],c['act_ww'],c['fzF'],c['fzFL'],c['fzB'],c['act_noww'],c['ww_loss_final']))
