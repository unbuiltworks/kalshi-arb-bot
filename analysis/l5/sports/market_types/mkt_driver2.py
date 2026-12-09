"""Supervised driver for mkt_sampler (read-only, public GETs). Each 30-minute slice:
  slate   one listing read (games starting from 3.5 h ago to 1 h ahead; no slate file needed)
  verify  US event detail + international event per game -> STRICT resolution (src/pmus_market_types.py)
  choose  FULL-GAME spreads and totals only, two-sided US book, verified independent fair; per game the lines nearest
          50/50 (the deepest), one spread and one total; games ordered NFL, NBA, NHL, CBB, CFB, in play first
  reward  programme presence per chosen symbol (GET /v1/incentives, repeated symbols=); recorded in the pairs file.
          A published programme is not a payment; payout eligibility is NOT verified.
Request rate: sampler = pairs / CADENCE per second on EACH venue (36 pairs / 4 s = 9 rps US gateway, 9 rps international
CLOB at the cap); slice set-up <= 2 reads per game + 1 listing + pairs/10 incentive reads, once per 30 min.
usage: mkt_driver2.py <outdir> <until_epoch>   (MKT_SRC_ROOT = directory holding src/; default <this dir>/snap)"""
import json, os, subprocess, sys, time, urllib.request
from datetime import datetime, timezone
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.getenv("MKT_SRC_ROOT") or os.path.join(HERE, "snap"))
from src import pmus_market_types as MT
MAXP = int(os.getenv("MKT_MAXP", "36")); RANK = {"nfl": 0, "nba": 1, "nhl": 2, "cbb": 3, "cfb": 4}
def get(u):
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research-client"}), timeout=30) as r:
                return json.load(r)
        except Exception as e: err = e; time.sleep(2)
    raise err
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
outdir, until = sys.argv[1], float(sys.argv[2])
while time.time() < until:
    now = time.time(); stats = {}; pairs = []
    try:
        d = get("https://gateway.polymarket.us/v1/events?active=true&closed=false&categories=sports&limit=500&startDateMin=%s&startDateMax=%s" % (iso(now - 3.5 * 3600), iso(now + float(os.getenv("MKT_LEAD_S", "3600")))))
        evs = d.get("events") if isinstance(d, dict) else d
    except Exception as e:
        evs = []; stats["slate"] = type(e).__name__
    games = []
    for e in evs or []:
        s = e.get("slug") or ""; st = e.get("startTime")
        if s.split("-")[0] in RANK and st:
            t = datetime.fromisoformat(st.replace("Z", "+00:00")).timestamp()
            games.append((0 if t <= now else 1, RANK[s.split("-")[0]], t, s))
    games.sort(key=lambda g: (g[1], g[0], g[2]))
    for _live, rk, t, s in games[:30]:
        if len(pairs) >= MAXP: break
        try:
            ue = get("https://gateway.polymarket.us/v1/events/slug/" + s)["event"]; ie = get("https://gamma-api.polymarket.com/events?slug=" + s)
        except Exception as e:
            stats[s] = "fetch:" + type(e).__name__; continue
        got = []
        for m in ue.get("markets") or []:
            if m.get("closed") or not m.get("active") or MT.kind_of(m) not in ("spread", "total"): continue
            try:
                spec = MT.classify(m); res = MT.resolve(spec, m, ie, periods=("fg",))
            except MT.Refusal as r:
                stats[r.why] = stats.get(r.why, 0) + 1; continue
            um = MT.us_long_mid(m)
            got.append((abs(float(um) - 0.5), spec["kind"], {"us": m["slug"], "tok": res["token"], "intl": res["intl_slug"], "idx": res["index"],
                        "kind": spec["kind"], "period": "fg", "start": t, "event": s, "line": res["line"], "gap": res["price_gap"]}))
        got.sort(key=lambda x: x[0]); used = {}; q = 1
        for dd, k, p in got:
            if used.get(k, 0) < q and dd <= 0.3 and len(pairs) < MAXP:
                used[k] = used.get(k, 0) + 1; pairs.append(p)
        stats[s] = "%d verified, %s" % (len(got), used)
    for i in range(0, len(pairs), 10):          # reward programme presence, information only
        try:
            r = get("https://gateway.polymarket.us/v1/incentives?" + "&".join("symbols=" + p["us"] for p in pairs[i:i + 10]))
            have = {x.get("marketSlug"): [(tp.get("programId"), tp.get("rewardPool"), tp.get("period"), tp.get("status")) for tp in x.get("timePeriods") or []] for x in r.get("programs") or []}
            for p in pairs[i:i + 10]: p["programmes"] = have.get(p["us"], [])
        except Exception as e:
            stats["incentives"] = type(e).__name__
    end = min(until, now + 1800); tag = time.strftime("%Y%m%d_%H%M", time.gmtime(now))
    print(time.strftime("%H:%M:%S", time.gmtime()), "slice", len(pairs), "games", len(games), "with programme", sum(1 for p in pairs if p.get("programmes")), json.dumps(stats)[:900], flush=True)
    if not pairs:
        time.sleep(min(300, max(1, end - time.time()))); continue
    pf = "%s/pairs_%s.json" % (outdir, tag); json.dump(pairs, open(pf, "w"))
    subprocess.run([sys.executable, "-I", os.path.join(HERE, "mkt_sampler.py"), "%s/mkts_%s.jsonl" % (outdir, tag), str(end), pf])
