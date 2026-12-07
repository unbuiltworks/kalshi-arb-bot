"""OFFLINE all-market-types catalog from a public PMUS slate snapshot
(rows.json: one row per contract) and incentive programmes (inc.jsonl).
    python3 -I market_type_catalog.py rows.json inc.jsonl > catalog_result.json
FV support = an independent fair source exists in the engine today:
 2 = Kalshi series + intl mapping (pmus_sports_kalshi SERIES / live fair),
 1 = intl/sportsbook only, 0 = none. Static table below, from src code."""
import json, sys, statistics as st
from collections import defaultdict

FV = {"nba": 2, "nhl": 2, "nfl": 2, "cfb": 2, "cbb": 2, "atp": 2, "wta": 1,
      "mlb": 2, "wcbb": 1, "epl": 1, "ucl": 1, "mls": 1, "lal": 1, "sea": 1,
      "bun": 1, "fl1": 1, "itf": 1, "cs2": 0, "lol": 0, "val": 0, "dota2": 0,
      "cric": 0, "ipl": 0}
SETTLE = {"moneyline": "binary, game result (venue resolution)",
          "drawable": "3-way: home/draw/away, each binary; draw risk",
          "futures": "season/tournament outcome, long horizon",
          "spreads": "binary vs line incl. push rules", "totals": "binary vs line",
          "props": "player/stat resolution, data-source dependent"}

def sport(slug):
    p = slug.split("-")
    return p[1] if len(p) > 1 else "?"

def px(x):
    try: return float(x["value"])
    except Exception: return None

def main():
    rows = json.load(open(sys.argv[1]))
    inc = {}
    for line in open(sys.argv[2]):
        j = json.loads(line)
        tp = [t for t in j.get("timePeriods", []) if t.get("status") == "active"]
        if tp: inc[j["marketSlug"]] = tp
    seen = {r["slug"] for r in rows}
    G = defaultdict(lambda: dict(n=0, ev=set(), live=0, quoted=0, sp=[],
                                 rew=0, pool=0.0, maxsp=[], sports=defaultdict(int)))
    for r in rows:
        t = {"SPORTS_MARKET_TYPE_MONEYLINE": "moneyline", "SPORTS_MARKET_TYPE_DRAWABLE_OUTCOME": "drawable",
             "SPORTS_MARKET_TYPE_FUTURE": "futures", "SPORTS_MARKET_TYPE_TOTAL": "totals",
             "SPORTS_MARKET_TYPE_SPREAD": "spreads", "SPORTS_MARKET_TYPE_PROP": "props"}.get(r.get("v2"), r["t"])
        g_sub = r["t"]
        g = G[t]; g["n"] += 1; g["ev"].add(r["ev"]); g["live"] += bool(r.get("live"))
        b, a = px(r.get("bid") or {}), px(r.get("ask") or {})
        if b and a and 0 < b < a < 1:
            g["quoted"] += 1; g["sp"].append(a - b)
        s = r["slug"]; g["sports"][sport(s)] += 1; g.setdefault("sub", defaultdict(int))[g_sub] += 1
        for tp in inc.get(s, []):
            g["rew"] += 1; g["pool"] += float(tp.get("rewardPool") or 0)
            g["maxsp"].append(float(tp.get("maxSpread") or 0))
    out = {}
    for t, g in G.items():
        sp = g["sports"]; fvw = sum(FV.get(k, 0) * v for k, v in sp.items()) / max(1, g["n"])
        fvw = fvw if t in ("moneyline", "drawable") else 0.0  # engine fair adapters are game-result only
        reward_cov = g["rew"] and min(1.0, g["rew"] / g["n"])
        depth = g["quoted"] / g["n"] if g["n"] else 0
        med = st.median(g["sp"]) if g["sp"] else None
        out[t] = dict(contracts=g["n"], events=len(g["ev"]), live=g["live"],
                      quoted=g["quoted"], median_spread=med and round(med, 4),
                      reward_windows=g["rew"], reward_pool_usd=round(g["pool"], 1),
                      median_max_spread=g["maxsp"] and st.median(g["maxsp"]),
                      fv_support=round(fvw, 2), settlement=SETTLE.get(t, "?"),
                      top_sports=sorted(sp.items(), key=lambda x: -x[1])[:8], subtypes=dict(g.get("sub", {})),
                      score=round(fvw * reward_cov * depth, 3))
    prog = defaultdict(lambda: [0, 0.0, set()])
    for sl, tps in inc.items():
        for tp in tps:
            k = tp["programId"].rsplit("_", 1)[0]
            prog[k][0] += 1; prog[k][2].add(sl)
    out["_reward_programmes_all_slate"] = {k: dict(windows=v[0], markets=len(v[2]), in_snapshot=sum(1 for x in v[2] if x in seen))
                                           for k, v in sorted(prog.items(), key=lambda x: -x[1][0])}
    print(json.dumps(dict(sorted(out.items(), key=lambda x: -x[1].get("score", -1))), indent=1))

main()
