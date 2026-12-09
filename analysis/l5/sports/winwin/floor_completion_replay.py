"""OFFLINE replay of the Friday BTC5m rules on real sports fills (SIMULATED
except the AS-RUN row). Usage:
    python3 -I floor_completion_replay.py <sports_evidence dir> [out.json]

Evidence: the sanitized PMUS sports dataset (campaigns/*/fills.csv,
markets.csv settle_px_yes, events.jsonl.gz touch samples, books.jsonl.gz),
built 1 Dec 2026 from read-only production logs. Not committed here.

Rules (from btc5m-campaign-20261204-1505z, release 99e4a7bc3):
  FG   floor guard: a fill that lowers min(payout) is kept only up to the
       quantity that keeps the market's unpaired cost <= CAP_USD ($1.00,
       one clip; size-down-to-fit). Fills that raise the floor (pairing)
       are always kept. Later fills are kept as they happened.
  C96  selective taker completion: after the last kept fill, at the first
       OBSERVED touch where heavy avg + opposite ask + taker fee <= 0.96,
       buy the unpaired quantity at that ask (depth assumed). Taker fee
       0.0695 * p * (1 - p) per contract (venue page, 21 Nov; the 70% API
       rebate is NOT counted).
  C90  as C96 at 0.90 (Friday's code cap).
No forced pairing: a market without an observed qualifying touch is held
to settlement. Rewards: PAID only (dataset rewards.csv); modelled reward
is never added.
"""
import bisect, csv, glob, gzip, json, os, sys
from collections import defaultdict
from datetime import datetime

CAP_USD = 1.00
FEE = 0.0695


def ts(x):
    return datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp()


def load(E):
    fills, settle, camp_of, paid = [], {}, {}, defaultdict(float)
    touch = defaultdict(list)
    for d in sorted(glob.glob(os.path.join(E, "campaigns", "*"))):
        c = os.path.basename(d)[:3]
        for r in csv.DictReader(open(os.path.join(d, "markets.csv"))):
            if r["settle_px_yes"] not in ("", None):
                settle[r["slug"]] = float(r["settle_px_yes"])
        for r in csv.DictReader(open(os.path.join(d, "fills.csv"))):
            f = dict(c=c, t=ts(r["t"]), slug=r["slug"], side=r["side"],
                     px=float(r["px"]), q=float(r["qty"]),
                     maker=r["maker_taker"], mk300=r["markout_300s"])
            fills.append(f)
            camp_of.setdefault(r["slug"], c)
            if r["book_bid_before"] and r["book_ask_before"]:
                touch[r["slug"]].append((f["t"], float(r["book_bid_before"]),
                                         float(r["book_ask_before"])))
        rp = os.path.join(d, "rewards.csv")
        if os.path.exists(rp):
            for r in csv.DictReader(open(rp)):
                if r.get("status") == "PAID":
                    try:
                        paid[c] += float(r.get("reward_usd") or 0)
                    except ValueError:
                        pass
        for name in ("events.jsonl.gz", "books.jsonl.gz"):
            p = os.path.join(d, name)
            if not os.path.exists(p):
                continue
            for l in gzip.open(p, "rt"):
                j = json.loads(l)
                s, t = j.get("slug"), j.get("t")
                b = j.get("bid", j.get("us_bid"))
                a = j.get("ask", j.get("us_ask"))
                if s and t and b not in (None, "") and a not in (None, ""):
                    try:
                        touch[s].append((ts(t), float(b), float(a)))
                    except ValueError:
                        pass
    for s in touch:
        touch[s].sort()
    return fills, settle, camp_of, touch, paid


def run(variant, fills, settle, touch):
    pos = defaultdict(lambda: {"YES": 0.0, "NO": 0.0})
    cost = defaultdict(lambda: {"YES": 0.0, "NO": 0.0})
    last, fees, takers, refused = {}, 0.0, 0, 0.0
    for f in sorted(fills, key=lambda x: x["t"]):
        s, sd, px, q = f["slug"], f["side"], f["px"], f["q"]
        if s not in settle:
            continue
        o = "NO" if sd == "YES" else "YES"
        if "FG" in variant and pos[s][sd] + q > pos[s][o]:
            # adds unpaired on sd: keep only up to the $1 unpaired cost cap
            unp_now = max(0.0, pos[s][sd] - pos[s][o])
            avg = (cost[s][sd] / pos[s][sd]) if pos[s][sd] else px
            room = CAP_USD - unp_now * avg
            pair_part = max(0.0, pos[s][o] - pos[s][sd])
            extra = q - pair_part
            keep_extra = max(0.0, min(extra, room / px if px > 0 else 0.0))
            keep = pair_part + int(keep_extra * 100) / 100.0
            refused += q - keep
            q = keep
        if q <= 0:
            continue
        pos[s][sd] += q
        cost[s][sd] += px * q
        last[s] = f["t"]
    cap = 0.96 if "C96" in variant else 0.90 if "C90" in variant else None
    if cap:
        for s in list(pos):
            y, n = pos[s]["YES"], pos[s]["NO"]
            if abs(y - n) < 1e-9:
                continue
            heavy = "YES" if y > n else "NO"
            light = "NO" if heavy == "YES" else "YES"
            unp = abs(y - n)
            avg = cost[s][heavy] / pos[s][heavy]
            tl = touch.get(s, [])
            i = bisect.bisect_right([x[0] for x in tl], last[s])
            for t, b, a in tl[i:]:
                p = (1 - b) if light == "NO" else a
                if not (0 < p < 1):
                    continue
                fe = FEE * p * (1 - p)
                if avg + p + fe <= cap:
                    pos[s][light] += unp
                    cost[s][light] += (p + fe) * unp
                    fees += fe * unp
                    takers += 1
                    break
    per, tot = {}, 0.0
    for s in pos:
        yv = settle[s]
        v = pos[s]["YES"] * yv + pos[s]["NO"] * (1 - yv) - \
            cost[s]["YES"] - cost[s]["NO"]
        per[s] = round(v, 4)
        tot += v
    vals = sorted(per.values())
    onesided = sum(1 for s in pos if abs(pos[s]["YES"] - pos[s]["NO"]) > 1e-9)
    contracts = sum(pos[s]["YES"] + pos[s]["NO"] for s in pos)
    return {"settled_usd": round(tot, 4), "markets": len(per),
            "contracts": round(contracts, 2),
            "per_contract_c": round(100 * tot / contracts, 2) if contracts else None,
            "worst_market": vals[0] if vals else 0, "worst3": vals[:3],
            "one_sided_markets": onesided, "taker_legs": takers,
            "taker_fees_usd": round(fees, 4),
            "refused_contracts": round(refused, 2), "per_market": per}


def boot(per, n=2000, seed=7):
    import random
    r = random.Random(seed)
    v = list(per.values())
    if not v:
        return None
    s = sorted(sum(r.choice(v) for _ in v) for _ in range(n))
    return [round(s[int(0.05 * n)], 2), round(s[int(0.95 * n)], 2)]


def main():
    E = sys.argv[1]
    fills, settle, camp_of, touch, paid = load(E)
    pend = defaultdict(float)
    for d in sorted(glob.glob(os.path.join(E, "campaigns", "*"))):
        rp = os.path.join(d, "rewards.csv")
        if os.path.exists(rp):
            for r in csv.DictReader(open(rp)):
                if r.get("status") == "PENDING":
                    pend[os.path.basename(d)[:3]] += float(r.get("reward_usd") or 0)
    res = {"rewards_pending_usd_by_campaign_NOT_MONEY": {k: round(v, 2) for k, v in pend.items()},
           "labels": "AS_RUN = real fills held to venue settlement; all "
                     "other rows SIMULATED", "rewards_paid_usd_by_campaign":
           dict(paid)}
    early = {"c02", "c04", "c05", "c06", "c07"}
    for scope, keep in (("22-27Nov", lambda f: f["c"] in early),
                        ("22-30Nov", lambda f: True)):
        fs = [f for f in fills if keep(f)]
        mk = {f["slug"] for f in fs if f["slug"] in settle}
        obs = sum(1 for s in mk if touch.get(s))
        res[scope] = {"fills": len(fs), "settled_markets": len(mk),
                      "markets_with_touch_observations": obs,
                      "maker_fills": sum(1 for f in fs if "maker" in f["maker"]),
                      "taker_fills": sum(1 for f in fs if "taker" in f["maker"] and "maker" not in f["maker"])}
        for v in ("AS_RUN", "FG", "C96", "C90", "FG+C96", "FG+C90"):
            out = run(v, fs, settle, touch)
            out["ci90_bootstrap_markets"] = boot(out["per_market"])
            res[scope][v] = out
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
