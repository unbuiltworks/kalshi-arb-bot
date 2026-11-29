import json, urllib.request, time, sys
def get(u):
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research-client"}), timeout=20) as r:
                return json.load(r)
        except Exception as e:
            err = e; time.sleep(1.5)
    raise err
evs = []; off = 0
while True:
    d = get("https://gateway.polymarket.us/v1/events?limit=100&offset=%d&active=true&closed=false" % off)
    rows = d.get("events") if isinstance(d, dict) else d
    if not rows: break
    evs += rows; off += 100
    if off > 20000: break
json.dump(evs, open(sys.argv[1], "w"))
print(len(evs))
