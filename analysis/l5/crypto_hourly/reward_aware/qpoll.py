"""Read-only: /v1/incentives?query=updown-1h|1d listing every 15 s (documented substring filter). Research only."""
import json, sys, time
sys.path.insert(0, sys.argv[1]); import lib
STOP=float(sys.argv[2]); out=open(sys.argv[1]+"/qinc.jsonl","a")
while time.time()<STOP:
    t0=time.time()
    for q in ("updown-1h","updown-1d"):
        try:
            d=lib.get(f"/v1/incentives?query={q}&page_size=200")
            out.write(json.dumps({"t":time.time(),"q":q,"rows":[[p["marketSlug"],p["instrumentState"],p.get("eventStartTime"),p["timePeriods"]] for p in d.get("programs") or []]})+"\n")
        except Exception as e:
            out.write(json.dumps({"t":time.time(),"q":q,"err":str(e)[:200]})+"\n")
    out.flush()
    time.sleep(max(1,15-(time.time()-t0)))
