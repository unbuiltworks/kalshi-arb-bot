import json, sys, time, urllib.request, urllib.parse
W = "0x32ed2e546b187ca15e2841edc82b22c713cf8ec3"
kind = sys.argv[1]  # trades | activity
out = sys.argv[2]
base = f"https://data-api.polymarket.com/v2/{kind}?user={W}&limit=500"
cursor = None; n = 0
with open(out, "w") as f:
    while True:
        url = base + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        for attempt in range(6):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "research-client"}), timeout=60) as r:
                    d = json.load(r)
                break
            except Exception as e:
                print("retry", attempt, e, file=sys.stderr); time.sleep(2 * (attempt + 1))
        else:
            raise SystemExit("failed")
        for row in d["data"]:
            f.write(json.dumps(row) + "\n")
        n += len(d["data"])
        p = d.get("pagination", {})
        if n % 5000 < 500:
            print(n, d["data"][-1]["timestamp"] if d["data"] else None, file=sys.stderr, flush=True)
        if not p.get("has_more") or not d["data"]:
            break
        cursor = p.get("next_cursor")
        time.sleep(0.15)
print("done", n, file=sys.stderr)
