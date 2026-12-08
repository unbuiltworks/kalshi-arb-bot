import pickle,math,numpy as np,collections
CAL,FL,RP,SPLIT=pickle.load(open('t2.pkl','rb'))
def ll(p,y): q=min(1-1e-4,max(1e-4,p)); return -math.log(q if y else 1-q)
def mse(v,cl):
    v=np.array(v,float)
    if len(v)<2: return (float(v.mean()) if len(v) else float('nan'),float('nan'),len(v))
    m=v.mean(); g=collections.defaultdict(float)
    for x,c in zip(v-m,cl): g[c]+=x
    return m,math.sqrt(sum(x*x for x in g.values()))/len(v),len(v)
f=lambda t:'%+.4f ± %.4f (n %d)'%t
H=lambda ws:ws>=SPLIT
print('## Calibration (every 5 s step with a book and a model p)')
print('| set | steps/windows | Brier MODEL | Brier MID | LL MODEL | LL MID | paired window diff Brier(MODEL−MID) ± SE |\n|---|---|---|---|---|---|---|')
for lab,h in (('train <17:00Z',False),('holdout ≥17:00Z',True)):
    S=[r for r in CAL if H(r['ws'])==h]
    d=collections.defaultdict(list)
    for r in S: d[r['ws']].append((r['pm']-r['y'])**2-(r['mid']-r['y'])**2)
    wd=[np.mean(v) for v in d.values()]
    print(f'| {lab} | {len(S)}/{len(d)} | {np.mean([(r["pm"]-r["y"])**2 for r in S]):.4f} | {np.mean([(r["mid"]-r["y"])**2 for r in S]):.4f} | {np.mean([ll(r["pm"],r["y"]) for r in S]):.4f} | {np.mean([ll(r["mid"],r["y"]) for r in S]):.4f} | {np.mean(wd):+.4f} ± {np.std(wd)/math.sqrt(len(wd)):.4f} |')
print('\nReliability, holdout (predicted bucket: mean pred / observed)')
for k in ('pm','mid'):
    S=[r for r in CAL if H(r['ws'])]; out=[]
    for lo in (0,.2,.4,.6,.8):
        X=[r for r in S if lo<=r[k]<lo+.2+1e-9*(lo==.8)]
        if X: out.append(f'[{lo:.1f},{lo+.2:.1f}) n{len(X)} {np.mean([r[k] for r in X]):.3f}/{np.mean([r["y"] for r in X]):.3f}')
    print(k,' ; '.join(out))
print('\n## Per-fill admission over every calibrated at-bid fill (open role, flat inventory)')
print('| set | gate | arm | admitted fills | admitted settle | admitted m5 | admitted m60 | blocked settle |\n|---|---|---|---|---|---|---|---|')
for lab,h in (('train',False),('holdout',True)):
    F=[r for r in FL if H(r['ws'])==h and r['set'] is not None]
    print(f'| {lab} | none | ALL | {len(F)} | {f(mse([r["set"] for r in F],[r["ws"] for r in F]))} | {f(mse([r["m5"] for r in F if r["m5"] is not None],[r["ws"] for r in F if r["m5"] is not None]))} | | |')
    for arm in ('MODEL','MID'):
        a=[r for r in F if r[arm+'_lone']]; b=[r for r in F if not r[arm+'_lone']]
        print(f'| {lab} | one-sided lone edge (AS 0.06, min 0.01) | {arm} | {len(a)} | {f(mse([r["set"] for r in a],[r["ws"] for r in a])) if a else "-"} | {f(mse([r["m5"] for r in a if r["m5"] is not None],[r["ws"] for r in a if r["m5"] is not None])) if a else "-"} | | {f(mse([r["set"] for r in b],[r["ws"] for r in b])) if b else "-"} |')
    # Win-Win: admitted candidates may be repriced lower; their own fills
    Fall=[r for r in FL if H(r['ws'])==h]
    for arm in ('MODEL','MID'):
        k=arm+'_ww'; adm=[r for r in Fall if r[k] is not None]; fl=[r[k+'_fill'] for r in adm if r.get(k+'_fill')]
        rp=np.mean([r[k]<r['px']-1e-9 for r in adm]) if adm else 0
        bl=[r for r in F if r[k] is None]
        ws_=[r['ws'] for r in adm if r.get(k+'_fill')]
        print(f'| {lab} | Win-Win fair band ±0.02 | {arm} | {len(fl)} fills of {len(adm)} admitted (repriced {rp:.0%}) | {f(mse([x["set"] for x in fl],ws_)) if fl else "-"} | {f(mse([x["m5"] for x in fl if x["m5"] is not None],[w for w,x in zip(ws_,fl) if x["m5"] is not None])) if fl else "-"} | {f(mse([x["m60"] for x in fl if x["m60"] is not None],[w for w,x in zip(ws_,fl) if x["m60"] is not None])) if fl else "-"} | {f(mse([r["set"] for r in bl],[r["ws"] for r in bl])) if bl else "-"} |')
    both=[r for r in F if (r['MODEL_ww'] is not None)!=(r['MID_ww'] is not None)]
    om=[r for r in F if r['MODEL_ww'] is not None and r['MID_ww'] is None]; oi=[r for r in F if r['MID_ww'] is not None and r['MODEL_ww'] is None]
    print(f'|  {lab} | disagreement | MODEL-only admits | {len(om)} | {f(mse([r["set"] for r in om],[r["ws"] for r in om])) if len(om)>1 else "-"} | | | |')
    print(f'|  {lab} | disagreement | MID-only admits | {len(oi)} | {f(mse([r["set"] for r in oi],[r["ws"] for r in oi])) if len(oi)>1 else "-"} | | | |')
print('\n## Window replay: Win-Win step + caps (q 0.08, side $0.30, unmatched $0.10, worst-case window loss $0.20), calibrated fills')
print('| set | arm | windows | net per available window ± SE | trades/window | fill settle | fill m5 | worst window | 5th pct | share windows < −$0.05 |\n|---|---|---|---|---|---|---|---|---|---|')
for lab,h in (('train',False),('holdout',True)):
    for arm in ('MODEL','MID','NOFV'):
        R=[r for r in RP[arm] if H(r['ws'])==h]; nets=np.array([r['net'] for r in R])
        fl=[x for r in R for x in r['fills']]
        print(f'| {lab} | {arm} | {len(R)} | {nets.mean():+.4f} ± {nets.std()/math.sqrt(len(nets)):.4f} | {np.mean([r["n"] for r in R]):.2f} | {np.mean([x["set"] for x in fl]) if fl else float("nan"):+.4f} | {np.mean([x["m5"] for x in fl if x["m5"] is not None]) if fl else float("nan"):+.4f} | {nets.min():+.3f} | {np.percentile(nets,5):+.3f} | {np.mean(nets<-0.05):.2f} |')
    d=np.array([a['net']-b['net'] for a,b in zip(RP['MID'],RP['MODEL']) if H(a['ws'])==h])
    print(f'| {lab} | MID − MODEL paired | {len(d)} | {d.mean():+.4f} ± {d.std()/math.sqrt(len(d)):.4f} | | | | | | |')
