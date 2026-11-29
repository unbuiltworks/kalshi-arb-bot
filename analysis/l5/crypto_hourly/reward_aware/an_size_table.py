"""Minimum-viable-size table from an_size.py output: reward per day under each allocation basis, modelled trading
result, capital, worst case, break-even. MODELLED; allocation INFERRED; nothing PAID."""
import sys, json, math, collections
PF=0.858
POOL={("btc","1h"):(25,1),("btc","1d"):(400,1),("alt","1h"):(8,3),("alt","1d"):(150,3)}
def key(slug):
    a={"cpc-btc":"btc","cpceth-eth":"eth","cpcsol-sol":"sol","cpcxrp-xrp":"xrp"}[slug.split("-updown-")[0]]
    return a, slug.split("-updown-")[1][:2]
rows=collections.defaultdict(list)
for f in sys.argv[2:]:
    d=json.load(open(f))
    for slug,r in d["res"].items():
        for k,R in r.items():
            q,u=map(int,k.split("_"))
            if R["obs_s"]>=900: rows[(key(slug),q,u)].append(R)
out={}
for ((a,ser),q,u),rs in sorted(rows.items()):
    pool,n=POOL[("btc" if a=="btc" else "alt",ser)]; win=3600 if ser=="1h" else 86400
    obs=sum(R["obs_s"] for R in rs); share=sum(R["share_s"] for R in rs)/obs
    hours_day=24*(win-150)/win
    base={"shared_program_et_day":pool/n/24,"per_contract_et_day":pool/24,"per_contract_window":pool/(win/3600)}
    reward={h:round(v*share*PF*hours_day,3) for h,v in base.items()}
    ph=[R["pnl"]/(R["obs_s"]/3600) for R in rs if R["pnl"] is not None]
    mean=sum(ph)/len(ph); se=(math.sqrt(sum((x-mean)**2 for x in ph)/(len(ph)-1))/math.sqrt(len(ph))) if len(ph)>1 else None
    out["%s_%s_q%d_u%d"%(a,ser,q,u)]={"asset":a,"series":ser,"q":q,"unpaired_cap":u,"windows":len(rs),"obs_hours":round(obs/3600,2),
        "settled_windows":sum(1 for R in rs if R["settled"]),"share":round(share,5),"quote_frac":round(sum(R["quote_s"] for R in rs)/obs,3),
        "qualifying_frac":round(sum(R["qual_s"] for R in rs)/obs,3),
        "reward_usd_day":reward,"contracts_per_hour":round(sum(R["contracts"] for R in rs)/(obs/3600),2),
        "trading_usd_hour":round(mean,3),"trading_se":None if se is None else round(se,3),"trading_usd_day":round(mean*hours_day,2),
        "capital_resting_usd":round(q*0.97,2),"capital_max_seen_usd":round(max(R["max_cap"] for R in rs),2),
        "worst_case_window_usd":round(u*0.95,2),"max_unpaired_seen_usd":round(max(R["max_unpaired_usd"] for R in rs),2),
        "net_usd_day":{h:round(v+mean*hours_day,2) for h,v in reward.items()}}
json.dump(out,open(sys.argv[1],"w"),indent=1)
for k,v in out.items():
    if v["unpaired_cap"]!=v["q"]: continue
    r=v["reward_usd_day"]; print(k.ljust(16),"w",v["windows"],"h",v["obs_hours"],"share",v["share"],"qual",v["qualifying_frac"],"rew/d",r["shared_program_et_day"],r["per_contract_et_day"],r["per_contract_window"],
          "c/h",v["contracts_per_hour"],"trade$/h",v["trading_usd_hour"],"se",v["trading_se"],"cap",v["capital_max_seen_usd"],"worst",v["worst_case_window_usd"])
