"""SLIP-ME subsequent-acquisition anatomy. Contemporaneous proxy for the
market price: the wallet's own latest print on either side (UP price =
last UP print, or 1 - last DOWN print, whichever is newer). Winner from
clob.polymarket.com used ONLY for scoring, never for classification."""
import json, sys, time, urllib.request, collections, statistics as st
rows = [json.loads(l) for l in open(sys.argv[1])]
cache_p = sys.argv[2]
try:
    cache = json.load(open(cache_p))
except Exception:
    cache = {}
NW = int(sys.argv[3])
tr = [r for r in rows if r["type"] == "TRADE" and (r["slug"] or "").startswith("btc-updown-5m-")]
lo = min(r["timestamp"] for r in rows); hi = max(r["timestamp"] for r in rows)
by = collections.defaultdict(list)
for r in tr:
    by[r["slug"]].append(r)
wins = sorted(s for s in by if int(s.split("-")[-1]) >= lo and int(s.split("-")[-1]) + 600 <= hi)[-NW:]


def winner(c):
    if c in cache:
        return cache[c]
    for a in range(4):
        try:
            req = urllib.request.Request("https://clob.polymarket.com/markets/" + c, headers={"User-Agent": "research-client"})
            d = json.loads(urllib.request.urlopen(req, timeout=30).read())
            w = None
            for t in d.get("tokens", []):
                if t.get("winner"):
                    w = t["outcome"].upper()
            cache[c] = w
            return w
        except Exception:
            time.sleep(2)
    return None


adds = []; win_rows = []
for s in wins:
    ev = sorted(by[s], key=lambda r: r["timestamp"])
    w = winner(ev[0]["condition_id"])
    if w not in ("UP", "DOWN"):
        continue
    ws = int(s.split("-")[-1])
    q = {"UP": 0.0, "DOWN": 0.0}; c = {"UP": 0.0, "DOWN": 0.0}
    last = None; lastpx = {}; first = None; cash = 0.0
    for r in ev:
        side = r["outcome"].upper()
        px = float(r["price"]); sz = float(r["size"])
        oth = "DOWN" if side == "UP" else "UP"
        if r["side"] == "BUY":
            if first is None:
                first = side
            elif last is not None:
                own_now = last if side == "UP" else 1 - last
                prev = lastpx.get(side)
                imb_b = q[side] - q[oth]
                adds.append(dict(t=r["timestamp"] - ws, side=side, px=px, sz=sz,
                                 leader=own_now > 0.5, own_now=own_now,
                                 trend=None if prev is None else px - prev,
                                 same_as_heavy=imb_b > 0, win=side == w,
                                 wkey=s, ud_heavy=own_now < 0.5 and q[side] + sz > q[oth], fee=float(r["usdc_size"]) - sz * px))
            q[side] += sz; c[side] += sz * px; cash -= float(r["usdc_size"])
            lastpx[side] = px
        else:
            q[side] -= sz; cash += float(r["usdc_size"])
        last = px if side == "UP" else 1 - px
    heavy = "UP" if q["UP"] > q["DOWN"] else "DOWN"
    win_rows.append(dict(heavy_win=heavy == w,
                         imb=abs(q["UP"] - q["DOWN"]) / max(1e-9, q["UP"] + q["DOWN"]),
                         heavy_avg=c[heavy] / max(1e-9, q[heavy]), net=cash + q[w],
                         first_heavy=first == heavy))
json.dump(cache, open(cache_p, "w"))


def agg(lst, name):
    n = len(lst); S = sum(a["sz"] for a in lst) or 1
    val = sum(a["sz"] * ((1 if a["win"] else 0) - a["px"]) for a in lst)
    return "%-48s n=%5d sh=%8.0f px=%.3f win=%.3f val/sh=%+.4f" % (
        name, n, S, sum(a["sz"] * a["px"] for a in lst) / S,
        sum(a["sz"] for a in lst if a["win"]) / S, val / S)


print("windows", len(win_rows), "adds", len(adds))
print(agg(adds, "ALL subsequent buys"))
print(agg([a for a in adds if a["leader"]], "on contemporaneous LEADER (px>0.5)"))
print(agg([a for a in adds if not a["leader"]], "on UNDERDOG (px<=0.5)"))
print(agg([a for a in adds if a["own_now"] < 0.35], "on deep underdog (<0.35)"))
print(agg([a for a in adds if a["trend"] is not None and a["trend"] > 0], "same-side px ROSE since prev (chase)"))
print(agg([a for a in adds if a["trend"] is not None and a["trend"] < 0], "same-side px FELL since prev (avg down)"))
print(agg([a for a in adds if a["same_as_heavy"]], "onto current heavy side"))
print(agg([a for a in adds if not a["same_as_heavy"]], "onto light side"))
for a_, b_ in ((0, 60), (60, 120), (120, 180), (180, 240), (240, 301)):
    print(agg([a for a in adds if a_ <= a["t"] < b_], "t in [%d,%d)" % (a_, b_)))
S = sum(a["sz"] for a in adds)
print("share of add-shares on leader: %.3f" % (sum(a["sz"] for a in adds if a["leader"]) / S))
print("median add size leader %.1f underdog %.1f" % (
    st.median([a["sz"] for a in adds if a["leader"]]), st.median([a["sz"] for a in adds if not a["leader"]])))
hw = sum(w["heavy_win"] for w in win_rows)
print("heavy side at close won %d/%d; mean imbalance %.3f; mean heavy avg px %.3f; first==heavy %d; sum net %.1f; losing %d" % (
    hw, len(win_rows), st.mean(w["imb"] for w in win_rows), st.mean(w["heavy_avg"] for w in win_rows),
    sum(w["first_heavy"] for w in win_rows), sum(w["net"] for w in win_rows), sum(w["net"] < 0 for w in win_rows)))
import random


def boot(lst):
    byw = collections.defaultdict(list)
    for a in lst:
        byw[a["wkey"]].append(a)
    keys = list(byw); out = []; rnd = random.Random(7)
    for _ in range(1000):
        s = [a for k in (rnd.choice(keys) for _ in keys) for a in byw[k]]
        S = sum(a["sz"] for a in s) or 1
        out.append(sum(a["sz"] * ((1 if a["win"] else 0) - a["px"]) - a["fee"] for a in s) / S)
    out.sort()
    return out[25], out[975]


print("--- by contemporaneous own price (last print) bucket: AFTER-FEE value/sh, window-bootstrap 95% CI")
for a_, b_ in ((0, .2), (.2, .35), (.35, .5), (.5, .65), (.65, .8), (.8, 1.01)):
    L = [a for a in adds if a_ <= a["own_now"] < b_]
    S = sum(a["sz"] for a in L) or 1
    v = sum(a["sz"] * ((1 if a["win"] else 0) - a["px"]) - a["fee"] for a in L) / S
    lo_, hi_ = boot(L)
    print("  own px [%.2f,%.2f): n=%5d sh=%7.0f val/sh=%+.4f CI[%+.4f,%+.4f]" % (a_, b_, len(L), S, v, lo_, hi_))
for nm, L in (("own px <0.35", [a for a in adds if a["own_now"] < .35]),
              ("own px >=0.35", [a for a in adds if a["own_now"] >= .35])):
    S = sum(a["sz"] for a in L)
    v = sum(a["sz"] * ((1 if a["win"] else 0) - a["px"]) - a["fee"] for a in L) / S
    print("  %s: n=%d val/sh after fee=%+.4f CI%s" % (nm, len(L), v, tuple(round(x, 4) for x in boot(L))))
for nm, L in (("add leaves UNDERDOG side heavy (blocked by rule)", [a for a in adds if a["ud_heavy"]]),
              ("add <0.35 OR underdog-heavy (blocked by rule)", [a for a in adds if a["ud_heavy"] or a["own_now"] < .35]),
              ("admitted by rule", [a for a in adds if not (a["ud_heavy"] or a["own_now"] < .35)])):
    S = sum(a["sz"] for a in L)
    v = sum(a["sz"] * ((1 if a["win"] else 0) - a["px"]) - a["fee"] for a in L) / S
    print("  %s: n=%d sh=%.0f val/sh after fee=%+.4f total=%+.1f CI%s" % (nm, len(L), S, v, v * S, tuple(round(x, 4) for x in boot(L))))
print("pull window range:", wins[0], wins[-1])
# --- policy comparison on the wallet's own fills, per window (after fee)
POL = collections.defaultdict(lambda: collections.defaultdict(float))
for s in wins:
    ev = sorted(by[s], key=lambda r: r["timestamp"])
    w = winner(ev[0]["condition_id"])
    if w not in ("UP", "DOWN"):
        continue
    half = "older" if wins.index(s) < len(wins) // 2 else "newer"
    q = {"UP": 0.0, "DOWN": 0.0}; last = None; first = True
    for r in ev:
        if r["side"] != "BUY":
            last = float(r["price"]) if r["outcome"].upper() == "UP" else 1 - float(r["price"])
            continue
        side = r["outcome"].upper(); oth = "DOWN" if side == "UP" else "UP"
        px = float(r["price"]); sz = float(r["size"]); usd = float(r["usdc_size"])
        val = sz * (1.0 if side == w else 0.0) - usd
        own = None if last is None else (last if side == "UP" else 1 - last)
        pol = ["all_adds"]
        if first:
            pol += ["first_fill_only", "stop_at_pair", "rule"]
        else:
            if q[oth] <= 0:
                pol.append("stop_at_pair")
            if own is not None and not (own < 0.35 or (own < 0.5 and q[side] + sz > q[oth])):
                pol.append("rule")
        for p_ in pol:
            POL[(half, p_)]["val"] += val
            POL[(half, p_)]["usd"] += usd
            POL[(half, p_)]["n"] += 1
        q[side] += sz; first = False
        last = px if side == "UP" else 1 - px
print("--- policies on SLIP-ME's own fills (after embedded fee; hold to settlement; no rewards)")
for half in ("older", "newer"):
    for p_ in ("first_fill_only", "stop_at_pair", "all_adds", "rule"):
        d = POL[(half, p_)]
        print("  %-6s %-16s fills=%6d gross=$%9.1f net=$%+8.1f net/$=%+.4f" % (
            half, p_, d["n"], d["usd"], d["val"], d["val"] / max(1e-9, d["usd"])))
hl = [w for w in win_rows if w["heavy_avg"] > 0.5]; hu = [w for w in win_rows if w["heavy_avg"] <= 0.5]
print("heavy bought as favourite (avg>0.5): %d win %d net %.1f | as underdog: %d win %d net %.1f" % (
    len(hl), sum(w["heavy_win"] for w in hl), sum(w["net"] for w in hl),
    len(hu), sum(w["heavy_win"] for w in hu), sum(w["net"] for w in hu)))
