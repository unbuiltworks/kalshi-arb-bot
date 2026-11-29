"""Read-only paired sampler for NON-moneyline markets: one US market and its strictly resolved international token
(already the US long side), a few seconds apart. Public keyless GETs only. Same row fields as cross_venue_sampler
(ib/ia = international book of the US-LONG-equivalent token) plus kind/period.
usage: mkt_sampler.py <out.jsonl> <until_epoch> <pairs.json>"""
import json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
def get(u):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research-client"}), timeout=10) as r:
        return json.load(r)
def sample(g):
    row = {"slug": g["us"], "kind": g["kind"], "period": g["period"]}
    try:
        t = time.time(); b = get("https://clob.polymarket.com/book?token_id=" + g["tok"])
        bids = sorted(((float(x["price"]), float(x["size"])) for x in b.get("bids", [])), reverse=True)
        asks = sorted((float(x["price"]), float(x["size"])) for x in b.get("asks", []))
        row.update(ti=round(t, 2), ib=bids[0][0] if bids else None, ia=asks[0][0] if asks else None,
                   ibq=bids[0][1] if bids else 0, iaq=asks[0][1] if asks else 0, ib3=bids[:3], ia3=asks[:3])
    except Exception as e: row["ie"] = type(e).__name__
    try:
        t = time.time(); d = get("https://gateway.polymarket.us/v1/markets/%s/book" % g["us"])["marketData"]
        ub = sorted(((float(x["px"]["value"]), float(x["qty"])) for x in d.get("bids") or []), reverse=True)
        ua = sorted((float(x["px"]["value"]), float(x["qty"])) for x in d.get("offers") or [])
        row.update(tu=round(t, 2), ub=ub[0][0] if ub else None, ua=ua[0][0] if ua else None, us=d.get("state"),
                   ubq=ub[0][1] if ub else 0, uaq=ua[0][1] if ua else 0, ub3=ub[:3], ua3=ua[:3],
                   ush=(d.get("stats") or {}).get("sharesTraded"))
    except Exception as e: row["ue"] = type(e).__name__
    return row
if __name__ == "__main__":
    out, until = sys.argv[1], float(sys.argv[2]); games = json.load(open(sys.argv[3]))
    print("pairs", len(games), flush=True)
    pool = ThreadPoolExecutor(min(16, len(games) or 1))
    with open(out, "a") as fh:
        fh.write(json.dumps({"games": games}) + "\n")
        while time.time() < until:
            t = time.time()
            for r in pool.map(sample, games): fh.write(json.dumps(r) + "\n")
            fh.flush(); time.sleep(max(0.0, 4.0 - (time.time() - t)))
