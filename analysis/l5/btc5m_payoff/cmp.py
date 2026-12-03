import pickle,sys,collections as C
def ww(p):return p[0]>0 and p[1]>0
for f in sys.argv[1:]:
  res=pickle.load(open(f,"rb"));g=C.Counter();gn=C.Counter();nets=[];util=[];cnt=C.Counter();contr=[];dup=0;ww_end=0
  for w,r in res.items():
    L=r["log"];seen=lost=False;mx=0
    for e in L:
      if e["ev"].startswith("FILL"):
        if ww(e["after"]):seen=True
        elif seen and ww(e["before"]):lost=True
        c=e["pos"]["UP"]+e["pos"]["DOWN"]
      if e["ev"]=="DECIDE":
        sides=C.Counter(o["side"] for o in e["orders"] if o.get("op","PLACE")=="PLACE" and "price" in o)
        dup+=any(v>1 for v in sides.values())
        exp=sum(float(x[1])*float(x[2]) for x in e["rest"])
        mx=max(mx,exp)
    fills=[e for e in L if e["ev"].startswith("FILL")]
    spent=0
    if fills:
      a=fills[-1]; spent=a["pos"]["UP"]-a["after"][0]
      ww_end+=ww(a["after"])
    util.append(max(mx,spent)/0.60)
    # feasibility (single light-side buy at bid or ask) as before
    fe=False;fi=0;pos={"UP":0,"DOWN":0};cst=0
    for (t,b,a_) in r["smp"]:
      while fi<len(fills) and fills[fi]["t"]<=t:
        x=fills[fi];pos=x["pos"];cst=pos["UP"]-x["after"][0];fi+=1
      if cst<=0 or t>=300:continue
      for light,heavy,bp,ap in (("UP","DOWN",b,a_),("DOWN","UP",round(1-a_,4),round(1-b,4))):
        for px in (bp,ap):
          if 0<px<1 and pos[heavy]-cst>0:
            q=max(0,(cst-pos[light])/(1-px))+0.01
            if q*px<pos[heavy]-cst:fe=True
    k="WW_kept" if seen and not lost else "WW_lost" if seen else ("noWW_missed" if fe else "noWW_impossible")
    g[k]+=1;gn[k]+=r["net"];nets.append(r["net"]);cnt.update(r["cnt"]);contr.append(r["contracts"])
  wins=[x for x in nets if x>1e-9];loss=[x for x in nets if x<-1e-9]
  print("\n==",f.split("/")[-1],"net",round(sum(nets),4),"PF",round(sum(wins)/-sum(loss),3) if loss else None,"win%",round(100*len(wins)/len(nets),1),
        "avgW",round(sum(wins)/max(1,len(wins)),4),"avgL",round(sum(loss)/max(1,len(loss)),4))
  for k in ("WW_kept","WW_lost","noWW_missed","noWW_impossible"):print("  ",k,g[k],round(gn[k],3))
  print("   ww_at_end",ww_end,"dup-side decides",dup,"util mean %.1f%%"%(100*sum(util)/len(util)),"contracts/window %.3f"%(sum(contr)/len(contr)))
  print("  ",{k:v for k,v in cnt.items() if not k.startswith("why")})
