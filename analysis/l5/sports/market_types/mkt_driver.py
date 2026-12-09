"""Drives mkt_sampler in 30-minute slices. Each slice: games of the slate starting within [now-3.5h, now+1h] ->
US event detail + international event -> STRICT resolution (snapshot of src/pmus_market_types.py) -> up to
PER_GAME matched markets per game nearest 50/50 (two-sided US book), <= MAXP pairs. Read-only.
usage: mkt_driver.py <us_events.json> <outdir> <until_epoch>"""
import json, subprocess, sys, time, os, urllib.request
from datetime import datetime
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.getenv("MKT_SRC_ROOT") or os.getcwd())  # repo root (holds src/)
from src import pmus_market_types as MT
PER = ("fg", "1h"); MAXP = 44
QUOTA = {"spread": 2, "total": 2, "team_total": 1, "prop": 2}
def get(u):
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research-client"}), timeout=30) as r:
                return json.load(r)
        except Exception as e: err = e; time.sleep(2)
    raise err
slate, outdir, until = sys.argv[1], sys.argv[2], float(sys.argv[3])
games = []
for e in json.load(open(slate)):
    s = e["slug"]; st = e.get("startTime")
    if s.split("-")[0] in ("cbb", "cfb", "nhl", "nba", "nfl") and st and (e.get("marketCounts") or {}).get("numMarkets", 0) > 1:
        games.append((s, datetime.fromisoformat(st.replace("Z", "+00:00")).timestamp()))
while time.time() < until:
    now = time.time()
    live = sorted([(t, s) for s, t in games if now - 3.5 * 3600 <= t <= now + 3600])
    # in-play first, majors first
    rank = {"nfl": 0, "nba": 1, "nhl": 2, "cfb": 3, "cbb": 4}
    live.sort(key=lambda x: (rank[x[1].split("-")[0]], x[0]))
    pairs = []; stats = {}
    for t, s in live[:14]:
        if len(pairs) >= MAXP: break
        try:
            ue = get("https://gateway.polymarket.us/v1/events/slug/" + s)["event"]
            ie = get("https://gamma-api.polymarket.com/events?slug=" + s)
        except Exception as e:
            stats[s] = "fetch:" + type(e).__name__; continue
        got = []
        for m in ue.get("markets") or []:
            if m.get("closed") or not m.get("active") or MT.kind_of(m) in ("moneyline", "other"): continue
            try:
                spec = MT.classify(m); res = MT.resolve(spec, m, ie, periods=PER, prop_yes_only=True)
            except MT.Refusal as r:
                stats[r.why] = stats.get(r.why, 0) + 1; continue
            um = MT.us_long_mid(m)
            got.append((abs(float(um) - 0.5), spec["kind"] if spec["period"] == "fg" else "skip1h" if spec["kind"] != "spread" else "spread1h",
                        {"us": m["slug"], "tok": res["token"], "intl": res["intl_slug"], "idx": res["index"], "kind": spec["kind"],
                         "period": spec["period"], "start": t, "event": s, "line": res["line"], "gap": res["price_gap"]}))
        got.sort(key=lambda x: x[0]); used = {}
        for d, k, p in got:
            q = QUOTA.get(k, 1 if k == "spread1h" else 0)
            if used.get(k, 0) < q and d <= 0.3 and len(pairs) < MAXP:
                used[k] = used.get(k, 0) + 1; pairs.append(p)
        stats[s] = "%d matched, %s" % (len(got), used)
    end = min(until, now + 1800)
    tag = time.strftime("%Y%m%d_%H%M", time.gmtime(now))
    print(time.strftime("%H:%M:%S"), "slice", len(pairs), json.dumps(stats)[:1500], flush=True)
    if not pairs:
        time.sleep(min(600, max(1, end - time.time()))); continue
    pf = "%s/pairs_%s.json" % (outdir, tag); json.dump(pairs, open(pf, "w"))
    subprocess.run([sys.executable, "-I", os.path.join(HERE, "mkt_sampler.py"), "%s/mkts_%s.jsonl" % (outdir, tag), str(end), pf])
