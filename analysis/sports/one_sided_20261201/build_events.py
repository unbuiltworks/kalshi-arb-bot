"""Raw Railway log pages -> per-market compact event series (events.jsonl)."""
import json,glob,sys,collections,os
raw=sys.argv[1];out=sys.argv[2]
KEEP={"jump_pause","RN1_QUOTE","BEST_BID_QUOTE","SELECTED","exit_skipped_size","RN1_JOIN_TOUCH","maker_complete_join_bid","FILL","ORDER","market_closed","SETTLEMENT_RECORDED","VOL_PAUSE","order_closed_by_venue","reactive_pull","LIVE_FAIR","tighten_complete","RECOVERY_DECISION","EXIT_LONE_LEG","open_ev_reject","intl_guard_pull","place_refused_submission_lock"}
seen=set();ev=collections.defaultdict(list);kinds=collections.Counter()
for f in glob.glob(raw+"/*.json"):
    for e in json.load(open(f)).get("deploy",[]):
        m=e["message"]
        if not m.startswith("PMUS_TWO_SIDED {"):continue
        try:j=json.loads(m.split(" ",1)[1])
        except Exception:continue
        s=j.get("slug");k=j.get("kind")
        if not s or k not in KEEP:continue
        key=(s,k,j.get("t"),j.get("order_id"),j.get("side"))
        if key in seen:continue
        seen.add(key);kinds[k]+=1
        r={"t":j["t"],"k":k}
        if k=="jump_pause":
            r.update(pb=j["prev"]["bid"],pa=j["prev"]["ask"],bid=j["new"]["bid"],ask=j["new"]["ask"],ticks=j.get("ticks"))
        else:
            for a in ("bid","ask","side","px","qty","phase","range","take_px","take_side","est_fee_usd","stage","pos","why","block","p","from_px","to_px","filled","order_id"):
                if a in j:r[a]=j[a]
        ev[s].append(r)
with open(out,"w") as o:
    for s in sorted(ev):
        ev[s].sort(key=lambda r:r["t"]);o.write(json.dumps({"slug":s,"events":ev[s]})+"\n")
print(len(ev),"markets",sum(len(v) for v in ev.values()),"events",kinds.most_common())
