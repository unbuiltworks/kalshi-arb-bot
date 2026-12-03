import pickle,collections as C,sys
res=pickle.load(open(sys.argv[1],"rb"))
tr={w:r for w,r in res.items() if r["traded"]}
print("windows",len(res),"traded",len(tr))
def ww(p):return p[0]>0 and p[1]>0
reach=lost=0;cls=C.Counter();place_off=C.Counter();cwhy=C.Counter();why=C.Counter();sz=C.Counter();ages=[];fillreason=C.Counter()
nplace=C.Counter(); imb_why=C.Counter()
per={}
for w,r in tr.items():
  L=r["log"];seen=False;lostw=False
  for e in L:
    if e["ev"].startswith("FILL"):
      fillreason[(e["ev"],e.get("reason"))]+=1
      if "age" in e: ages.append(e["age"])
      if ww(e["after"]): seen=True
      elif seen: lostw=True
    if e["ev"]=="DECIDE":
      own={"UP":e["bid"],"DOWN":round(1-e["ask"],4)}
      why[e["why"]]+=1
      s=e.get("sizing")
      if isinstance(s,dict):
        for k,v in s.items(): sz[str((v or {}).get("why") if isinstance(v,dict) else v)]+=1
      for o in e["orders"]:
        if o.get("op","PLACE")=="PLACE" and "price" in o:
          place_off[round((float(o["price"])-own[o["side"]])*100)]+=1; nplace[o.get("reason")]+=1
        elif o.get("op")=="CANCEL": cwhy[o.get("reason")]+=1
      p=e["pos"]
      if (p["UP"]>0)!=(p["DOWN"]>0) or (p["UP"]>0 and not ww(e["pay"])): imb_why[e["why"]]+=1
  reach+=seen;lost+=lostw
  # feasibility: any sample where a single purchase of the light side makes ww
  fe_b=fe_a=False
  inv=None;fi=0
  fills=[e for e in L if e["ev"].startswith("FILL")]
  pos={"UP":0,"DOWN":0};cst=0
  for (t,b,a) in r["smp"]:
    while fi<len(fills) and fills[fi]["t"]<=t:
      f=fills[fi];pos=f["pos"];cst=pos["UP"]-f["after"][0];fi+=1
    if cst<=0 or t>=300:continue
    for light,heavy,bp,ap in (("UP","DOWN",b,a),("DOWN","UP",round(1-a,4),round(1-b,4))):
      for px,flag in ((bp,"b"),(ap,"a")):
        if not 0<px<1:continue
        if pos[heavy]-cst<=0:continue
        q=max(0,(cst-pos[light])/(1-px))+0.01
        if q*px<pos[heavy]-cst:
          if flag=="b":fe_b=True
          else:fe_a=True
  k=("WW" if seen else "noWW")+("/maker-feasible" if fe_b else "")+("/taker-feasible" if fe_a else "")+("/neither" if not(fe_a or fe_b) else "")
  cls[(k, "win" if r["net"]>0 else "loss")]+=1
  per[w]=dict(net=r["net"],seen=seen,lost=lostw,fe_b=fe_b,fe_a=fe_a)
print("reached_ww",reach,"reached_then_lost",lost)
for k,v in sorted(cls.items()):print(" ",k,v)
print("place offset (cents vs own best bid):",sorted(place_off.items()))
print("place reasons",nplace.most_common(8))
print("cancel reasons",cwhy.most_common(8))
print("fill",fillreason.most_common(8))
import statistics as st;print("rest age at fill median",st.median(ages),"n",len(ages))
print("decide why",why.most_common(12))
print("decide why while one-sided/not-ww",imb_why.most_common(12))
print("sizing",sz.most_common(12))
pickle.dump(per,open(sys.argv[1]+".per","wb"))
