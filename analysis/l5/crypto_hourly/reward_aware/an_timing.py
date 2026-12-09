"""When does a programme row for a slug appear/disappear in the public listing? From qinc.jsonl (query filter, 15 s)
and incent.jsonl (symbols filter single vs batch, 60 s)."""
import json,sys,time,collections,datetime as dt
D=sys.argv[1]
def hm(t): return time.strftime('%H:%M:%S',time.gmtime(t))
first={}; last={}; states=collections.defaultdict(list); pools=collections.defaultdict(set); polls=0; t_all=[]
for l in open(D+'/qinc.jsonl'):
    r=json.loads(l)
    if r.get('err'): continue
    polls+=1; t_all.append(r['t'])
    for slug,ist,est,tps in r['rows']:
        first.setdefault(slug,r['t']); last[slug]=r['t']
        st=(ist[17:],tps[0]['status'])
        if not states[slug] or states[slug][-1][1]!=st: states[slug].append((r['t'],st))
        pools[slug].add((tps[0]['programId'],tps[0]['rewardPool'],tps[0]['targetSize'],tps[0].get('maxSpread'),tps[0]['discountFactor'],tps[0]['period'],tps[0]['start'],tps[0].get('end'),tps[0]['createdAt'],len(tps)))
out={"query_listing":{}, "poll_span":[hm(min(t_all)),hm(max(t_all))],"polls":polls}
def wstart(slug):
    tok=slug.split('-updown-')[1]; return dt.datetime.strptime(tok[3:],"%Y-%m-%d-%H%Mz").replace(tzinfo=dt.timezone.utc).timestamp(), (3600 if tok.startswith('1h') else 86400)
for slug in sorted(first, key=lambda s:(s.split('-updown-')[1],s)):
    ws,dur=wstart(slug)
    seq=collections.Counter(s for _,s in states[slug])
    out["query_listing"][slug]={"first_seen":hm(first[slug]),"first_seen_min_after_window_start":round((first[slug]-ws)/60,1),
        "last_seen":hm(last[slug]),"last_seen_min_after_window_end":round((last[slug]-ws-dur)/60,1),
        "first_state":states[slug][0][1],"state_flips":len(states[slug])-1,"states_seen":sorted({"/".join(s) for _,s in states[slug]}),
        "row_terms":[list(x) for x in pools[slug]]}
# symbols filter: single vs batch first seen
f2=collections.defaultdict(dict)
for l in open(D+'/incent.jsonl'):
    r=json.loads(l)
    if r.get('err'): continue
    got={p['marketSlug'] for p in r['programs'] or []}
    for s in r['q']:
        if s in got: f2[s].setdefault(r['kind'],r['t'])
out["symbols_filter_first_seen"]={s:{k:hm(v) for k,v in sorted(d.items())} for s,d in sorted(f2.items())}
json.dump(out,open(D+'/timing.json','w'),indent=1)
for s,v in out["query_listing"].items(): print(s[3:].ljust(38),v["first_seen"],v["first_seen_min_after_window_start"],"last",v["last_seen"],v["last_seen_min_after_window_end"],v["first_state"],v["state_flips"],v["states_seen"],len(v["row_terms"]))
for s,v in out["symbols_filter_first_seen"].items():
    if '2000z' in s or '2100z' in s or '2200z' in s: print(s[3:].ljust(38),v)
