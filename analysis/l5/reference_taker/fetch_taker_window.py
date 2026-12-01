"""READ-ONLY. Variant of analysis/l5/sports_wallets/fetch_taker_trades.py: pages data-api /v2/trades (takerOnly=true by
default -> only fills where the wallet was TAKER), newest first, and keeps only rows inside [start, end] into a gzip file.
usage: fetch_taker_window.py <wallet> <out.jsonl.gz> <start_utc_iso> <end_utc_iso>"""
import datetime as dt, gzip, json, sys, time, urllib.parse, urllib.request
W, out = sys.argv[1], sys.argv[2]
ts = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
start, end = ts(sys.argv[3]), ts(sys.argv[4])
KEEP = ("timestamp", "side", "size", "price", "condition_id", "token_id", "outcome_index", "slug", "transaction_hash")
cursor, n, pages = None, 0, 0
with gzip.open(out, "wt") as fh:
    while True:
        q = {"user": W, "limit": 1000, "takerOnly": "true"}
        if cursor: q["cursor"] = cursor
        url = "https://data-api.polymarket.com/v2/trades?" + urllib.parse.urlencode(q)
        for attempt in range(6):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "research-client"}), timeout=40) as r:
                    doc = json.loads(r.read().decode()); break
            except Exception as exc:
                print("retry", attempt, type(exc).__name__, flush=True); time.sleep(3 * (attempt + 1))
        else:
            print("GAVE_UP pages", pages, flush=True); sys.exit(1)
        rows = doc.get("data") or []; pages += 1; done = False
        for r in rows:
            if r["timestamp"] < start: done = True; break
            if r["timestamp"] <= end:
                fh.write(json.dumps({k: r.get(k) for k in KEEP}, separators=(",", ":")) + "\n"); n += 1
        pg = doc.get("pagination") or {}; cursor = pg.get("next_cursor")
        if pages % 20 == 0: print("pages", pages, "kept", n, "oldest", rows[-1]["timestamp"] if rows else None, flush=True)
        if done or not rows or not pg.get("has_more") or not cursor: break
        time.sleep(0.5)
print("DONE pages", pages, "kept", n, "oldest", rows[-1]["timestamp"] if rows else None, "complete_to_start", done, flush=True)
