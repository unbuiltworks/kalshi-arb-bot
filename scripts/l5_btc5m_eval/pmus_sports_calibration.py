"""PMUS sports favourite/longshot calibration. PRE-SPECIFIED before outcomes were read:
 price      = PMUS YES (long side) mid (ub+ua)/2, row must be MARKET_STATE_OPEN, both sides present, 0<ub<ua<1
 snapshots  S1 = first such row of each market in the recorded tapes
            S2 = last such row at or before scheduled start, only if within 60 min before start
 buckets    [0,10) [10,25) [25,40) [40,60) [60,75) [75,90) [90,100] cents
 tables     YES-side (one obs per market); FOLDED favourite side (price=max(mid,1-mid), win=fav won) buckets 50-60,60-75,75-90,90-100
 split      markets sorted by scheduled start (fallback: first obs time); first half vs second half
 stats      n, mean price, win rate, diff = win - price, binomial SE = sqrt(p(1-p)/n) using mean price
Outcome: analysis/l5/sports/directional/market_meta_2026112{1,8}.json outcome_yes (long side settlement).
"""
import gzip, json, glob, math, sys
R = sys.argv[1]
tapes = sorted(glob.glob(R + "/analysis/l5/sports_wallets/cross_venue_*.jsonl.gz"))
starts, rows = {}, {}
for p in tapes:
    for line in gzip.open(p, "rt"):
        try: r = json.loads(line)
        except ValueError: continue
        if "games" in r or "starts" in r:
            for g in r.get("games") or []:
                try:
                    import datetime as dt
                    starts["aec-" + g["slug"]] = dt.datetime.fromisoformat(g["start"].replace("+00", "+00:00")).timestamp()
                except Exception: pass
            for s, t in (r.get("starts") or {}).items():
                starts["aec-" + s] = float(t)
            continue
        if "slug" not in r: continue
        ub, ua, t = r.get("ub"), r.get("ua"), r.get("tu") or r.get("ti")
        if ub is None or ua is None or t is None or r.get("us") != "MARKET_STATE_OPEN": continue
        ub, ua = float(ub), float(ua)
        if not (0 < ub < ua < 1): continue
        rows.setdefault("aec-" + r["slug"], []).append((float(t), (ub + ua) / 2))
meta = {}
for f in glob.glob(R + "/analysis/l5/sports/directional/market_meta_2026112*.json"):
    meta.update(json.load(open(f)))
for s in rows: rows[s].sort()
def snap(kind):
    out = {}
    for s, obs in rows.items():
        if kind == "S1": out[s] = obs[0]
        else:
            st = starts.get(s)
            if st is None: continue
            pre = [o for o in obs if o[0] <= st and o[0] >= st - 3600]
            if pre: out[s] = pre[-1]
    return out
B = [(0,.10),(.10,.25),(.25,.40),(.40,.60),(.60,.75),(.75,.90),(.90,1.0001)]
FB = [(.50,.60),(.60,.75),(.75,.90),(.90,1.0001)]
def table(items, buckets, label):
    print("  " + label)
    print("    %-9s %4s %7s %7s %7s %6s %6s" % ("bucket","n","mean_px","win","diff","se","z"))
    tot = []
    for lo, hi in buckets:
        xs = [(p, y) for p, y in items if lo <= p < hi]
        if not xs: print("    %3d-%-5d %4d" % (lo*100, min(hi,1)*100, 0)); continue
        n = len(xs); mp = sum(p for p, _ in xs)/n; w = sum(y for _, y in xs)/n
        se = math.sqrt(max(mp*(1-mp), 1e-9)/n)
        print("    %3d-%-5d %4d %7.3f %7.3f %+7.3f %6.3f %+6.2f" % (lo*100, min(hi,1)*100, n, mp, w, w-mp, se, (w-mp)/se))
    n = len(items)
    if n:
        print("    ALL       %4d  Brier(mid)=%.4f  mean(win-px)=%+.3f" % (n, sum((y-p)**2 for p,y in items)/n, sum(y-p for p,y in items)/n))
for kind in ("S1", "S2"):
    sn = snap(kind)
    mk = [s for s in sn if s in meta and meta[s].get("outcome_yes") in (0, 1)]
    nores = [s for s in sn if s not in mk]
    mk.sort(key=lambda s: (starts.get(s, sn[s][0]), s))
    h = len(mk)//2
    print("=== snapshot %s: markets with snapshot %d, with settled outcome %d (no outcome %d)" % (kind, len(sn), len(mk), len(nores)))
    for name, part in (("ALL", mk), ("FIRST HALF (earlier starts)", mk[:h]), ("SECOND HALF (later starts)", mk[h:])):
        dates = sorted({s[-10:] for s in part})
        yes = [(sn[s][1], meta[s]["outcome_yes"]) for s in part]
        fold = [(max(p, 1-p), (y if p >= .5 else 1-y)) for p, y in yes]
        print(" -- %s n=%d dates=%s" % (name, len(part), dates))
        table(yes, B, "YES side")
        table(fold, FB, "FOLDED favourite side")
