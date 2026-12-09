"""Read-only book/programme sampler (public gateway, keyless, <=1 req/s)."""
import json, sys, time, urllib.request, urllib.parse, datetime as dt
G = "https://gateway.polymarket.us"
OUT = sys.argv[1]; DUR = float(sys.argv[2]); CAND = sys.argv[3]
FIXED = ["cpceth-eth-above-day-2026-12-02-1520", "cpceth-eth-above-day-2026-12-02-1560",
         "cpceth-eth-above-day-2026-12-02-1660", "cpceth-eth-above-day-2026-12-02-1680",
         "cpceth-eth-above-day-2026-12-02-1700",
         "kpic-avgo-q4airev-2026-12-09-above-22b", "kpic-amd-q4dcrev-2027-02-02-above-13pt0b",
         "astatc-nba-bkn-okc-2026-12-02-3pm-bensti-gte1", "astatc-nba-bkn-okc-2026-12-02-3pm-bensti-gte3",
         "astatc-nba-bkn-okc-2026-12-02-3pm-shaale-gte3"]
last = [0.0]
def get(path):
    w = 1.05 - (time.monotonic() - last[0])
    if w > 0: time.sleep(w)
    last[0] = time.monotonic()
    try:
        with urllib.request.urlopen(urllib.request.Request(G + path, headers={"User-Agent": "research-client"}), timeout=20) as r:
            return json.load(r)
    except Exception as e:
        return {"_err": "%s:%s" % (type(e).__name__, str(e)[:80])}
def ts(s):
    s = (s or "").replace(" ", "T")
    if s.endswith("+00"): s += ":00"
    try: return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception: return None
cands = json.load(open(CAND))
out = open(OUT, "a")
def w(rec): out.write(json.dumps(rec, separators=(",", ":")) + "\n"); out.flush()
t0 = time.time(); specs = {}; live = []; last_prog = 0
while time.time() - t0 < DUR:
    now = dt.datetime.now(dt.timezone.utc)
    if time.time() - last_prog > 600:
        # re-pick live sports (started 0-75 min ago), max 3
        pool = sorted((c for c in cands if ts(c["est"]) and 0 <= (now - ts(c["est"])).total_seconds() <= 4500),
                      key=lambda c: c["est"], reverse=True)
        keep = [s for s in live]
        slugs = FIXED + keep + [c["slug"] for c in pool[:6]]
        d = get("/v1/incentives?" + "&".join("symbols=" + urllib.parse.quote(s, safe="") for s in slugs))
        progs = {p["marketSlug"]: p for p in (d.get("programs") or [])}
        w({"t": time.time(), "kind": "programs", "progs": progs, "err": d.get("_err")})
        newlive = []
        for s in keep + [c["slug"] for c in pool[:6]]:
            p = progs.get(s)
            if p and p.get("instrumentState") == "INSTRUMENT_STATE_OPEN" and s not in newlive:
                newlive.append(s)
        live = newlive[:3]
        last_prog = time.time()
    for s in FIXED + live:
        if s not in specs or time.time() - specs[s][0] > 3600:
            m = (get("/v1/market/slug/" + s) or {}).get("market") or {}
            specs[s] = (time.time(), {k: m.get(k) for k in ("orderPriceMinTickSize", "minimumTradeQty", "closed", "active", "endDate", "gameStartTime", "status")})
            w({"t": time.time(), "kind": "spec", "slug": s, "spec": specs[s][1]})
        b = get("/v1/markets/%s/book" % s)
        md = b.get("marketData") or {}
        lv = lambda rows: [[float((r.get("px") or {}).get("value")), float(r.get("qty"))] for r in rows or [] if r.get("px")]
        st = md.get("stats") or {}
        w({"t": time.time(), "kind": "book", "slug": s, "bids": lv(md.get("bids")), "asks": lv(md.get("offers")),
           "state": md.get("state"), "last": (st.get("lastTradePx") or {}).get("value"),
           "traded": st.get("sharesTraded"), "err": b.get("_err")})
    nxt = 45 - ((time.time() - t0) % 45)
    time.sleep(max(1.0, nxt))
