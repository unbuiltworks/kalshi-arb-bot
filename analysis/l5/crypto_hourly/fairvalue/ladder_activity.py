"""Per-family book activity in a ladder capture: markets, snapshots, venue
sharesTraded growth, signals vs model at E, median spread. BOOK STATE ONLY.
Usage: ladder_activity.py CAPDIR OUT.json"""
import gzip, json, sys, re
def rows(p):
    try:
        for x in gzip.open(p, "rt"):
            if x.strip(): yield json.loads(x)
    except (EOFError, json.JSONDecodeError): return
fam = lambda s: ("updown-1h" if "updown-1h" in s else "updown-1d" if "updown-1d" in s else
                 re.sub(r"^cpc\w*-\w+-(above|range)-(hr|day)-.*", r"\1-\2", s))
F = {}; last = {}
for r in rows(f"{sys.argv[1]}/books.jsonl.gz"):
    if "err" in r: continue
    s = r["slug"]; f = F.setdefault(fam(s), {"markets": set(), "snaps": 0, "traded": 0.0, "spreads": [], "touch_changes": 0})
    f["markets"].add(s); f["snaps"] += 1
    st = float((r.get("stats") or {}).get("sharesTraded") or 0)
    b = max((float(x["px"]["value"]) for x in r["bids"]), default=None)
    o = min((float(x["px"]["value"]) for x in r["offers"]), default=None)
    if b is not None and o is not None: f["spreads"].append(round(o - b, 2))
    if s in last:
        f["traded"] += max(0.0, st - last[s][0])
        f["touch_changes"] += (b, o) != last[s][1]
    last[s] = (st, (b, o))
out = {}
for k, f in sorted(F.items()):
    sp = sorted(f["spreads"]); out[k] = {"markets": len(f["markets"]), "snapshots": f["snaps"],
        "shares_traded_during_capture": round(f["traded"], 1),
        "shares_per_market_hour": None, "median_spread": sp[len(sp) // 2] if sp else None,
        "touch_change_rate": round(f["touch_changes"] / max(f["snaps"], 1), 3)}
print(json.dumps(out, indent=1)); json.dump(out, open(sys.argv[2], "w"), indent=1)
