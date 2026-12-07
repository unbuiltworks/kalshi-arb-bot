"""Verify commodity 15m settlement against the venue's public 1 s series.

Read-only GETs to the public gateway. For each gold/silver 15m window in
[now-HOURS, now): fetch the market (priceToBeat, settlementPrice, outcome),
fetch commodity:<asset> 1 s candles, and compare open/close under rules:
  exact    candle whose timestamp == boundary second (close field)
  nearest  candle nearest the boundary (ties -> earlier)
  atbefore last candle with timestamp <= boundary
  prev     candle at boundary-1 (bucket ending at boundary)
  first_fresh first candle at/after boundary with tickCount >= 1
Writes dataset.jsonl and summary.json next to this script.

usage: python3 analysis/l5/commodity/settlement_verify.py [HOURS]
"""
import json, os, sys, time, urllib.request, concurrent.futures as cf
from decimal import Decimal
import datetime as dt

G = "https://gateway.polymarket.us"
HERE = os.path.dirname(os.path.abspath(__file__))
SPECS = {"gold": ("cpausp-gold-updown-15m-", 2),
         "silver": ("cpagsp-silver-updown-15m-", 3)}
W = 900


def get(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "l5-verify"})
            with urllib.request.urlopen(req, timeout=30) as fh:
                return json.loads(fh.read().decode())
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(1 + i)


def slug(prefix, t):
    d = dt.datetime.fromtimestamp(t, dt.timezone.utc)
    return "%s%s-%02d%02dz" % (prefix, d.strftime("%Y-%m-%d"), d.hour, d.minute)


def market(asset, t):
    s = slug(SPECS[asset][0], t)
    ms = get("%s/v1/markets?slug=%s" % (G, s)).get("markets") or []
    if not ms:
        return None
    m = ms[0]
    a = m.get("assetPriceTerms") or {}
    sp = a.get("settlementPrice") or {}
    ptb = a.get("priceToBeat") or {}
    try:
        op = json.loads(m.get("outcomePrices") or "[]")
    except ValueError:
        op = []
    return {"asset": asset, "slug": s, "t0": t, "closed": m.get("closed"),
            "status": m.get("status"), "ep3": m.get("ep3Status"),
            "active": m.get("active"),
            "windowStart": a.get("windowStart"), "windowEnd": a.get("windowEnd"),
            "ptb": ptb.get("value"), "settle": sp.get("value"),
            "outcomePrices": op, "minQty": m.get("minimumTradeQty"),
            "tick": m.get("orderPriceMinTickSize"), "endDate": m.get("endDate")}


def candles(asset, lo, hi):
    out = {}
    t = lo
    while t < hi:
        u = min(hi, t + 3600)
        d = get("%s/v1/asset-prices/history?assets=commodity:%s&bucket="
                "ASSET_PRICE_BUCKET_1S&from=%d&to=%d" % (G, asset, t, u))
        for s in d.get("series") or []:
            for c in s.get("candles") or []:
                out[int(c["timestamp"])] = c
        t = u
    return out


def pick(cc, keys, b, rule):
    c = {k: v["close"] for k, v in cc.items()}
    if rule == "first_fresh":
        # first candle at/after b carrying a real tick (tickCount >= 1);
        # a tickCount-0 candle is a forward-filled carry, not a print
        for x in range(b, b + 61):
            v = cc.get(x)
            if v is not None and int(v.get("tickCount") or 0) >= 1:
                return v["close"]
        return None
    if rule == "exact":
        return c.get(b)
    if rule == "prev":
        return c.get(b - 1)
    if rule == "atbefore":
        k = [x for x in keys if x <= b]
        return c[k[-1]] if k and b - k[-1] <= 60 else None
    if rule == "nearest":
        best = None
        for x in range(0, 61):
            for y in (b - x, b + x):
                if y in c:
                    return c[y]
        return best


RULES = ("first_fresh", "exact", "prev", "atbefore", "nearest")


def main():
    hours = float(sys.argv[1]) if len(sys.argv) > 1 else 48
    now = int(time.time())
    hi = (now // W) * W - W
    lo = hi - int(hours * 3600)
    starts = list(range(lo, hi + 1, W))
    jobs = [(a, t) for a in SPECS for t in starts]
    with cf.ThreadPoolExecutor(8) as ex:
        rows = [r for r in ex.map(lambda j: market(*j), jobs) if r]
    series = {}
    for a in SPECS:
        series[a] = candles(a, lo - 120, hi + W + 120)
    out = []
    for r in rows:
        if not (r["closed"] and r["ptb"] and r["settle"]):
            r["settled"] = False
            out.append(r)
            continue
        r["settled"] = True
        c = series[r["asset"]]
        keys = sorted(c)
        q = Decimal(1).scaleb(-SPECS[r["asset"]][1])
        t0, t1 = r["t0"], r["t0"] + W
        r["series"] = {}
        for rule in RULES:
            o, cl = pick(c, keys, t0, rule), pick(c, keys, t1, rule)
            r["series"][rule] = [o, cl]
        op = r["outcomePrices"]
        r["outcome_up"] = (op[0] == "1") if op else None
        r["tie"] = Decimal(r["ptb"]) == Decimal(r["settle"])
        r["fresh_at_boundary"] = [
            int((c.get(b) or {}).get("tickCount") or 0) for b in (t0, t1)]
        r["rule_up"] = Decimal(r["settle"]) >= Decimal(r["ptb"])
        out.append(r)
    with open(os.path.join(HERE, "dataset.jsonl"), "w") as fh:
        for r in sorted(out, key=lambda r: (r["asset"], r["t0"])):
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summ = {"generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "range": [lo, hi + W], "assets": {}}
    for a in SPECS:
        rs = [r for r in out if r["asset"] == a and r.get("settled")]
        s = {"listed": sum(1 for r in out if r["asset"] == a),
             "settled": len(rs),
             "ties": sum(r["tie"] for r in rs),
             "outcome_vs_close_ge_open": sum(r["outcome_up"] == r["rule_up"]
                                             for r in rs),
             "rules": {}}
        for rule in RULES:
            n = mo = mc = both = 0
            maxe = Decimal(0)
            errs = []
            for r in rs:
                o, cl = r["series"][rule]
                if o is None or cl is None:
                    continue
                n += 1
                eo = abs(Decimal(o) - Decimal(r["ptb"]))
                ec = abs(Decimal(cl) - Decimal(r["settle"]))
                mo += eo == 0
                mc += ec == 0
                both += eo == 0 and ec == 0
                maxe = max(maxe, eo, ec)
                errs += [float(eo), float(ec)]
                up = Decimal(cl) >= Decimal(o)
                r.setdefault("_dir", {})[rule] = up == r["outcome_up"]
            errs.sort()
            s["rules"][rule] = {
                "n": n, "open_exact": mo, "close_exact": mc, "both_exact": both,
                "max_abs_err": str(maxe),
                "median_abs_err": errs[len(errs) // 2] if errs else None,
                "direction_match": sum(1 for r in rs
                                       if r.get("_dir", {}).get(rule))}
        summ["assets"][a] = s
    with open(os.path.join(HERE, "summary.json"), "w") as fh:
        json.dump(summ, fh, indent=1, sort_keys=True)
    print(json.dumps(summ, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
