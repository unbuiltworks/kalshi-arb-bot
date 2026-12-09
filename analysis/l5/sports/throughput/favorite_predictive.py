"""Does pre-entry favourite strength or two-way flow predict settled
per-contract economics? (1 Dec 2026). Strictly causal features; outcomes
from venue settlement. Two datasets:

A. ACTUAL (our real fills 22-27 Nov, venue settlement): per-contract
   settled P&L = settlement value of the side - fill price, by whether the
   side was the MARKET favourite at the fill (price > 0.5). No independent
   fair or flow was recorded with these fills, so only price is tested.
B. TAPE (SIMULATED purchase, 21 Nov in-sample / 28 Nov out-of-sample): at
   decision points every 5 min per market with a fresh international fair,
   each side's hypothetical maker purchase at its touch, outcome = settle -
   touch. NOT fill-conditioned (adverse selection on real maker fills is
   not in it). Features use only data at or before the point:
     fav   = independent fair prob of the side - 0.5
     edge  = independent fair of the side - touch
     imb   = (bid size - ask size)/(sum), in the side's direction
     flow2 = two-way flow in the prior 10 min: min(up, down)/(up + down)
             of traded shares, direction from the US mid move (tick rule);
             only where the recorder kept traded shares
   Effects: in-sample slope of outcome on feature; out-of-sample mean
   outcome of the top minus bottom third (cut points from 21 Nov); 90% CI
   by bootstrap over MARKETS (points of one market are not independent).

    python3 analysis/l5/sports/throughput/favorite_predictive.py OUT.json
"""
import collections
import json
import random
import sys

sys.path.insert(0, '.')
from src import pmus_directional_backtest as B  # noqa: E402

A = "analysis/l5/sports/"
W = "analysis/l5/sports_wallets/"
TAPES = {
    "IS_21nov": ([W + "cross_venue_20261121_2027_2217.jsonl.gz",
                  W + "cross_venue_20261121_2218_0015_sizes.jsonl.gz"],
                 A + "directional/market_meta_20261121.json"),
    "OOS_28nov": ([W + "cross_venue_20261128_1328_2255_depth.jsonl.gz"],
                  A + "directional/market_meta_20261128.json"),
}
SPORTS = ("nba", "nhl", "cbb", "cfb")
STEP_S, FLOW_S, FAIR_AGE = 300.0, 600.0, 20.0


def cboot(groups, stat, n=3000, seed=7):
    """90% CI of stat(list of rows) resampling markets."""
    keys = list(groups)
    if len(keys) < 3:
        return [None, None]
    rnd = random.Random(seed)
    xs = []
    for _ in range(n):
        rows = []
        for k in (rnd.choice(keys) for _ in keys):
            rows.extend(groups[k])
        v = stat(rows)
        if v is not None:
            xs.append(v)
    xs.sort()
    return [round(xs[int(.05 * len(xs))], 4),
            round(xs[int(.95 * len(xs)) - 1], 4)]


def mean(v):
    return sum(v) / len(v) if v else None


def slope(rows, f):
    xs = [r[f] for r in rows if r.get(f) is not None]
    ys = [r["y"] for r in rows if r.get(f) is not None]
    if len(xs) < 5:
        return None
    mx, my = mean(xs), mean(ys)
    vx = sum((x - mx) ** 2 for x in xs)
    return None if vx == 0 else sum((x - mx) * (y - my)
                                    for x, y in zip(xs, ys)) / vx


def actual():
    d = json.load(open(A + "reward_economics_20261127/"
                       "orders_fills_22_27nov.json"))
    stl = json.load(open(A + "throughput/inventory_selection_settle.json"))
    g = collections.defaultdict(list)
    for f in d["fills"]:
        v = stl.get(f["slug"])
        v = v.get("px") if isinstance(v, dict) else v
        if v is None or float(v) not in (0.0, 1.0):
            continue
        px, q = float(f["px"]), float(f["qty"])
        val = float(v) if f["side"] == "YES" else 1 - float(v)
        g[f["slug"]].append({"y": val - px, "q": q, "fav": px > 0.5,
                             "px": px})

    def wmean(rows, fav):
        r = [x for x in rows if x["fav"] == fav]
        q = sum(x["q"] for x in r)
        return None if not q else sum(x["y"] * x["q"] for x in r) / q

    rows = [x for v in g.values() for x in v]
    out = {}
    for fav, name in ((True, "market_favourite_px_gt_0.5"),
                      (False, "market_underdog_px_le_0.5")):
        r = [x for x in rows if x["fav"] == fav]
        out[name] = dict(
            contracts=sum(x["q"] for x in r),
            markets=len({k for k, v in g.items() if any(
                x["fav"] == fav for x in v)}),
            settled_per_contract=None if not r else round(
                wmean(rows, fav), 4),
            ci90=cboot(g, lambda rr, fav=fav: wmean(rr, fav)))
    out["difference_fav_minus_dog"] = dict(
        value=None if None in (wmean(rows, True), wmean(rows, False))
        else round(wmean(rows, True) - wmean(rows, False), 4),
        ci90=cboot(g, lambda rr: None if None in (wmean(rr, True),
                                                  wmean(rr, False))
                   else wmean(rr, True) - wmean(rr, False)))
    out["note"] = ("all real fills 22-27 Nov whose market settled 0/1; "
                   "per-contract, quantity-weighted; this includes "
                   "completions and extensions, not only first legs")
    return out


def tape_rows(name):
    paths, mp = TAPES[name]
    fr = B.load_cross_venue(paths)
    meta = json.load(open(mp))
    out = collections.defaultdict(list)
    for slug, f in fr.items():
        sp = slug.split("-")[1]
        mm = meta.get(slug) or {}
        if sp not in SPORTS or mm.get("outcome_yes") not in (0, 1):
            continue
        al = B.align_intl(f)
        if al is None:
            continue
        flip = not al
        f = sorted(f, key=lambda x: x["t"])
        hist = collections.deque()          # (t, mid, vol)
        nxt = None
        for x in f:
            t = x["t"]
            vm = float(x["yes_bid"] + x["yes_ask"]) / 2
            hist.append((t, vm, x.get("vol")))
            while hist and t - hist[0][0] > FLOW_S:
                hist.popleft()
            if nxt is not None and t < nxt:
                continue
            if x.get("state") not in (None, "MARKET_STATE_OPEN") or \
                    x["yes_ask"] <= x["yes_bid"] or x["ib"] is None or \
                    x["ia"] is None or x["ia"] <= x["ib"] or \
                    x.get("ti") is None or abs(t - float(x["ti"])) > FAIR_AGE:
                continue
            nxt = t + STEP_S
            im = float(x["ib"] + x["ia"]) / 2
            p = 1 - im if flip else im
            up = dn = 0.0
            h = list(hist)
            for (t0, m0, v0), (t1, m1, v1) in zip(h, h[1:]):
                if v0 is None or v1 is None or v1 <= v0:
                    continue
                if m1 > m0:
                    up += v1 - v0
                elif m1 < m0:
                    dn += v1 - v0
            flow2 = (min(up, dn) / (up + dn)) if up + dn > 0 else (
                None if h[-1][2] is None else 0.0)
            bq, aq = x.get("bid_q"), x.get("ask_q")
            imb = None
            if bq is not None and aq is not None and bq + aq > 0:
                imb = (float(bq) - float(aq)) / (float(bq) + float(aq))
            oy = int(mm["outcome_yes"])
            for s in ("YES", "NO"):
                touch = float(x["yes_bid"]) if s == "YES" else \
                    1 - float(x["yes_ask"])
                ps = p if s == "YES" else 1 - p
                if not 0.02 <= touch <= 0.98:
                    continue
                win = (oy == 1) == (s == "YES")
                out[slug].append({
                    "y": (1.0 if win else 0.0) - touch,
                    "fav": ps - 0.5, "edge": ps - touch,
                    "imb": None if imb is None else (imb if s == "YES"
                                                     else -imb),
                    "flow2": flow2, "side": s, "t": t})
    return out


def tertile_effect(train, test, f):
    xs = sorted(r[f] for v in train.values() for r in v
                if r.get(f) is not None)
    if len(xs) < 9:
        return None
    lo, hi = xs[len(xs) // 3], xs[2 * len(xs) // 3]

    def eff(rows):
        a = [r["y"] for r in rows if r.get(f) is not None and r[f] >= hi]
        b = [r["y"] for r in rows if r.get(f) is not None and r[f] <= lo]
        return None if not a or not b else mean(a) - mean(b)
    rows = [r for v in test.values() for r in v]
    e = eff(rows)
    return {"cut_low": round(lo, 4), "cut_high": round(hi, 4),
            "top_minus_bottom": None if e is None else round(e, 4),
            "ci90": cboot(test, eff),
            "n_points": sum(1 for r in rows if r.get(f) is not None),
            "markets": sum(1 for v in test.values()
                           if any(r.get(f) is not None for r in v))}


def main():
    out = {"label": "ACTUAL settled (A) and SIMULATED hypothetical touch "
                    "purchases (B); causal features only",
           "actual_fills": actual()}
    is_, oos = tape_rows("IS_21nov"), tape_rows("OOS_28nov")
    out["tape"] = {}
    for f in ("fav", "edge", "imb", "flow2"):
        rows = [r for v in is_.values() for r in v]
        out["tape"][f] = {
            "in_sample_slope": None if slope(rows, f) is None else
            round(slope(rows, f), 4),
            "in_sample_slope_ci90": cboot(is_, lambda rr: slope(rr, f)),
            "out_of_sample_tertile": tertile_effect(is_, oos, f)}
    # favourite side vs underdog side, by independent fair, each date
    for name, g in (("IS_21nov", is_), ("OOS_28nov", oos)):
        def d(rows):
            a = [r["y"] for r in rows if r["fav"] > 0]
            b = [r["y"] for r in rows if r["fav"] < 0]
            return None if not a or not b else mean(a) - mean(b)
        rows = [r for v in g.values() for r in v]
        out["tape"]["fav_minus_dog_" + name] = {
            "value": None if d(rows) is None else round(d(rows), 4),
            "ci90": cboot(g, d), "markets": len(g), "points": len(rows),
            "fav_mean": round(mean([r["y"] for r in rows
                                    if r["fav"] > 0]) or 0, 4),
            "dog_mean": round(mean([r["y"] for r in rows
                                    if r["fav"] < 0]) or 0, 4)}
    print(json.dumps(out, indent=1))
    if len(sys.argv) > 1:
        json.dump(out, open(sys.argv[1], "w"), indent=1)


if __name__ == "__main__":
    main()
