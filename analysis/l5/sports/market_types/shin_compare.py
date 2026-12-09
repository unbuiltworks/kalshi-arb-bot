"""OFFLINE comparison of the two de-vig rules on REAL sportsbook quotes from
production observation logs. Needs PMUS_SHARP_LOG_RAW_ODDS=1 on the release
(SHARP_SHADOW rows then carry `raw_odds`; SHARP_SOCCER_ROW for three-way).
No network, no orders. usage: shin_compare.py <log file> [<log file> ...]
(lines of the form `PMUS_TWO_SIDED {json}`; other lines are ignored)

Per sport: quotes; band width (Shin vs multiplicative, per outcome) by
price bucket; how often the conservative band would change a would-quote at
the required edge (2c): a YES bid allowed against the point fair but not
against the band's lower end, and the same for NO; and, for MODELLED shadow
fills, markout (fair now - fill price) of fills the band also admits vs
fills only the point fair admits.

WHAT WOULD JUSTIFY PMUS_SHARP_DEVIG_BAND=1 (stated before seeing data):
on >= 200 modelled fills, the fills only the point fair admits have a mean
markout at least 1c worse than the fills the band also admits, with the
difference more than 2 standard errors from zero. Otherwise leave it off:
the band then costs quotes without removing bad ones."""
import json, math, sys
from collections import defaultdict
from decimal import Decimal as D
sys.path.insert(0, '.')
from src import pmus_devig as DV                      # noqa: E402

EDGE = D("0.02")


def rows(paths):
    for p in paths:
        for line in open(p, errors="replace"):
            i = line.find("PMUS_TWO_SIDED ")
            if i < 0:
                continue
            try:
                yield json.loads(line[i + 15:])
            except ValueError:
                continue


def both(prices, name):
    names = list(prices)
    odds = [prices[n] for n in names]
    m, s = DV.multiplicative(odds), DV.shin(odds)
    if m is None or s is None or name not in names:
        return None
    k = names.index(name)
    return m[k], s[k]


def stat(xs):
    n = len(xs)
    if not n:
        return (0, float("nan"), float("nan"))
    mu = sum(xs) / n
    se = math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1) / n) \
        if n > 1 else float("nan")
    return n, mu, se


def analyse(paths):
    agg = defaultdict(lambda: defaultdict(list))
    last = {}
    out = {}
    for r in rows(paths):
        k = r.get("kind")
        if k == "SHARP_SHADOW" and r.get("raw_odds"):
            ro = r["raw_odds"]
            bk = ro["books"][0]
            got = both(bk["prices"], ro["yes"])
            if got is None:
                continue
            m, s = got
            lo, hi = min(m, s), max(m, s)
            sp = str(r.get("sport") or "?")
            a = agg[sp]
            a["width"].append(float(hi - lo))
            a["bucket"].append((float(m), float(hi - lo)))
            try:
                bid, ask = D(str(r["bid"])), D(str(r["ask"]))
            except Exception:                            # noqa: BLE001
                continue
            # would a bid AT THE TOUCH pass the edge under each fair?
            for side, touch, pt, cons in (
                    ("YES", bid, m, lo), ("NO", 1 - ask, 1 - m, 1 - hi)):
                p_ok, c_ok = pt - touch >= EDGE, cons - touch >= EDGE
                a["pass_point"].append(1.0 if p_ok else 0.0)
                a["pass_band"].append(1.0 if c_ok else 0.0)
            last[r.get("slug")] = (sp, m, lo, hi)
        elif k == "SHARP_SOCCER_ROW" and r.get("raw_odds"):
            bk = r["raw_odds"][0]
            name = "draw" if r.get("outcome") == "draw" else None
            names = list(bk["prices"])
            odds = [bk["prices"][n] for n in names]
            m, s = DV.multiplicative(odds), DV.shin(odds)
            if m is None or s is None:
                continue
            a = agg["soccer3"]
            for x, y in zip(m, s):
                a["width"].append(abs(float(x - y)))
                a["bucket"].append((float(x), abs(float(x - y))))
        elif k == "SHARP_SHADOW_FILL" and r.get("slug") in last:
            sp, m, lo, hi = last[r["slug"]]
            try:
                px = D(str(r["px"]))
                now = D(str(r["fair_yes_now"]))
            except Exception:                            # noqa: BLE001
                continue
            yes = r.get("side") == "YES"
            cons = lo if yes else 1 - hi
            mo = float((now if yes else 1 - now) - px)
            agg[sp]["mo_band" if cons - px >= EDGE else "mo_point_only"
                    ].append(mo)
    for sp in sorted(agg):
        a = agg[sp]
        n, w, _ = stat(a["width"])
        bk = defaultdict(list)
        for p, wd in a["bucket"]:
            bk["<0.2" if p < .2 else "0.2-0.4" if p < .4 else "0.4-0.6"
               if p < .6 else "0.6-0.8" if p < .8 else ">=0.8"].append(wd)
        nb, mb, sb = stat(a["mo_band"])
        npo, mpo, spo = stat(a["mo_point_only"])
        diff = mb - mpo if nb and npo else float("nan")
        sed = math.sqrt(sb ** 2 + spo ** 2) if nb > 1 and npo > 1 \
            else float("nan")
        ok = nb + npo >= 200 and diff >= 0.01 and diff > 2 * sed
        out[sp] = {
            "quotes": n, "mean_band_width": w,
            "width_by_price": {k: sum(v) / len(v) for k, v in bk.items()},
            "sides_passing_point": sum(a["pass_point"]),
            "sides_passing_band": sum(a["pass_band"]),
            "fills_band": nb, "markout_band": mb, "fills_point_only": npo,
            "markout_point_only": mpo, "markout_diff": diff,
            "markout_diff_se": sed,
            "verdict": "TURN ON justified" if ok else
            "leave off (%s)" % ("fewer than 200 fills" if nb + npo < 200
                                else "no significant markout difference")}
    return out


if __name__ == "__main__":
    res = analyse(sys.argv[1:])
    if not res:
        print("no SHARP_SHADOW rows with raw_odds found "
              "(is PMUS_SHARP_LOG_RAW_ODDS=1 on the release?)")
    for sp, r in res.items():
        print(sp, json.dumps(r, default=str))
