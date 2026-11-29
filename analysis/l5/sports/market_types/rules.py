"""Entry-rule study for spread / total markets: which maker-only rule with
an INDEPENDENT fair gets filled, and what do its fills cost? THEORETICAL.

A light, explicit evaluator (not the full engine: no ladder, no pair
completion, no slots) so that rules the engine does not have can be
compared on equal terms. Per market and side, each frame:
  * the rule gives a would-bid price p (or none);
  * a bid placed at t becomes live LAT s later, is pulled (LAT s later)
    when the rule no longer supports p, and never survives a recording gap
    (> GAP s) or a non-open venue state;
  * it FILLS when the side's ask is at or below p while live (touch model;
    one contract; COOL s before the side may bid again);
  * each fill is marked against the US side mid and the international side
    mid +30 s / +120 s / +300 s later, and against the venue SETTLEMENT.
Fairs (always international, never the US book):
  mid      (intl bid + ask) / 2, book <= W wide, mid range over the last
           STABLE s <= 1c
  edge     the conservative side of the international book itself: YES
           fair = intl best bid, NO fair = 1 - intl best ask; no width
           limit -- a wide book lowers the fair instead of being refused
Rules:
  prod       mid fair, W = 3c, p = min(touch - 1 tick, floor(fair - 2c))
  touch      mid fair, W = 3c, p = min(touch, floor(fair - 2c))
  edge-Xc    edge fair, p = min(touch, floor(fair - X)),  X = 2, 1, 0
  edge-2c-w8 edge-2c with the book at most 8c wide
  lag-2c     edge-2c, only when the international mid moved >= 1c our way
             in the last 30 s and the US mid moved < 0.5c
X below 2c is NOT the owner's fixed entry edge: shown as evidence only.
usage (repo root): rules.py <rec_dir> [--from <epoch>] [--until <epoch>] [--ml]"""
import bisect, math, sys
from collections import defaultdict
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, 'analysis/l5/sports/market_types')
import replay as R                                    # noqa: E402
from src import pmus_directional_backtest as B        # noqa: E402

LAT, GAP, COOL, STABLE, TICK = 3.0, 30.0, 60.0, 10.0, 0.01
HS = (30.0, 120.0, 300.0)
RULES = ("prod", "touch", "edge-2c", "edge-2c-w8", "edge-1c", "edge-0c",
         "lag-2c")


def fl(x):
    return math.floor(x / TICK + 1e-9) * TICK


def prep(frames):
    out = []
    for f in frames:
        ib = None if f["ib"] is None else float(f["ib"])
        ia = None if f["ia"] is None else float(f["ia"])
        if ib is None or ia is None or ia <= ib:
            ib = ia = None
        out.append((f["t"], float(f["yes_bid"]), float(f["yes_ask"]), ib, ia,
                    str(f.get("state") or "")))
    return out


def price(rule, side, i, fs):
    t, ub, ua, ib, ia, st = fs[i]
    if ib is None or ia is None or (st and "OPEN" not in st.upper()):
        return None
    touch = ub if side == "YES" else 1 - ua
    ask = ua if side == "YES" else 1 - ub
    w = ia - ib
    mid = (ib + ia) / 2
    # stability of the international mid over STABLE s (and no hole)
    j, lo, hi = i, mid, mid
    while j > 0 and t - fs[j - 1][0] <= STABLE:
        j -= 1
        if fs[j][3] is None or fs[j + 1][0] - fs[j][0] > GAP:
            return None
        m = (fs[j][3] + fs[j][4]) / 2
        lo, hi = min(lo, m), max(hi, m)
    if j == i or hi - lo > 0.01 + 1e-9:
        return None
    if rule in ("prod", "touch"):
        if w > 0.03 + 1e-9:
            return None
        fair = lo if side == "YES" else 1 - hi
        p = fl(fair - 0.02)
        p = min(p, touch - TICK) if rule == "prod" else min(p, touch)
    else:
        fair = ib if side == "YES" else 1 - ia
        x = {"edge-2c": 0.02, "edge-2c-w8": 0.02, "edge-1c": 0.01,
             "edge-0c": 0.0, "lag-2c": 0.02}[rule]
        if rule == "edge-2c-w8" and w > 0.08 + 1e-9:
            return None
        if rule == "lag-2c":
            k = i
            while k > 0 and t - fs[k - 1][0] <= 30:
                k -= 1
            if fs[k][3] is None:
                return None
            di = mid - (fs[k][3] + fs[k][4]) / 2
            du = (ub + ua) / 2 - (fs[k][1] + fs[k][2]) / 2
            sg = 1 if side == "YES" else -1
            if sg * di < 0.01 - 1e-9 or abs(du) >= 0.005:
                return None
        p = min(fl(fair - x), touch)
    p = min(p, ask - TICK)
    return p if 0.05 <= p <= 0.95 else None


def simulate(rule, fs, outcome):
    """fills: (t, side, p, mo_us{h}, mo_intl{h}, settle_pnl), quote_s."""
    ts = [f[0] for f in fs]
    fills, quote_s = [], 0.0
    for side in ("YES", "NO"):
        live = None          # (price, live_from)
        pull_at = None
        cool = -1e18
        for i in range(1, len(fs)):
            t, ub, ua, ib, ia, st = fs[i]
            if t - fs[i - 1][0] > GAP:
                live = pull_at = None
                continue
            ask = ua if side == "YES" else 1 - ub
            if live and pull_at is not None and t >= pull_at:
                live = pull_at = None
            if live and t >= live[1]:
                quote_s += min(t - fs[i - 1][0], 5.0)
                if ask <= live[0] + 1e-9:
                    p = live[0]
                    mu, mi = {}, {}
                    for h in HS:
                        k = bisect.bisect_left(ts, t + h)
                        if k < len(fs) and fs[k][0] - (t + h) <= GAP:
                            m = (fs[k][1] + fs[k][2]) / 2
                            mu[h] = (m if side == "YES" else 1 - m) - p
                            if fs[k][3] is not None:
                                m2 = (fs[k][3] + fs[k][4]) / 2
                                mi[h] = (m2 if side == "YES" else 1 - m2) - p
                    sp = None if outcome is None else (
                        (1.0 if (outcome == 1) == (side == "YES") else 0.0)
                        - p)
                    fills.append((t, side, p, mu, mi, sp))
                    live = pull_at = None
                    cool = t + COOL
                    continue
            want = price(rule, side, i, fs) if t >= cool else None
            if live is None:
                if want is not None:
                    live, pull_at = (want, t + LAT), None
            elif want is None or want < live[0] - 1e-9:
                if pull_at is None:
                    pull_at = t + LAT
            else:
                pull_at = None
    return fills, quote_s


def stat(xs):
    n = len(xs)
    if not n:
        return "-"
    m = sum(xs) / n
    se = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1) / n) if n > 1 \
        else float("nan")
    return "%+.2f ± %.2f" % (m * 100, se * 100)


def main():
    rec = sys.argv[1]
    arg = lambda k: float(sys.argv[sys.argv.index(k) + 1]) \
        if k in sys.argv else None                       # noqa: E731
    t0, t1 = arg("--from"), arg("--until")
    raw, kind = R.load(rec)
    raw = {s: [f for f in fs if (t0 is None or f["t"] >= t0) and
               (t1 is None or f["t"] <= t1)] for s, fs in raw.items()}
    raw = {s: f for s, f in raw.items() if len(f) >= 30}
    meta = B.fetch_meta(sorted(raw), rec + "/market_meta.json")
    typed = R.one_per_event(raw, kind, by_type=True)
    sets = {s: (prep(f), meta.get(s, {}).get("outcome_yes"),
                "%s %s" % R.fam(s, kind)) for s, f in typed.items()}
    if "--ml" in sys.argv:
        import common as C
        ml = C.load("OOS_28nov")
        for s, f in ml[0].items():
            m = ml[1].get(s, {})
            if C.sport(s) != "cfb" or m.get("flip") is None:
                continue
            if m["flip"]:
                f = [dict(x, ib=None if x["ia"] is None else 1 - x["ia"],
                          ia=None if x["ib"] is None else 1 - x["ib"])
                     for x in f]
            sets[s] = (prep(f), m.get("outcome_yes"),
                       "cfb MONEYLINE (28 Nov)")
    agg = defaultdict(lambda: {"fills": [], "qs": 0.0, "mh": 0.0, "mk": set()})
    for slug, (fs, outcome, g) in sets.items():
        mh = sum(min(fs[i][0] - fs[i - 1][0], 5.0)
                 for i in range(1, len(fs))) / 3600
        for rule in RULES:
            fills, qs = simulate(rule, fs, outcome)
            for key in {(g, rule)} | ({("ALL " + g.split(" ", 1)[1], rule)}
                                      if "MONEYLINE" not in g else set()):
                a = agg[key]
                a["fills"] += [(slug,) + x for x in fills]
                a["qs"] += qs
                a["mh"] += mh
                if fills:
                    a["mk"].add(slug)
    print("| book | rule | market-h | quote-h | fills | markets filled | fills per market-h | US markout +30s c | +120s c | +300s c | intl markout +120s c | settled P&L per contract c (n) | avg fill px |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for key in sorted(agg):
        a = agg[key]
        f = a["fills"]
        st = [x[6] for x in f if x[6] is not None]
        print("| %s | %s | %.1f | %.2f | %d | %d | %.2f | %s | %s | %s | %s | %s (%d) | %s |" % (
            key[0], key[1], a["mh"], a["qs"] / 3600, len(f), len(a["mk"]),
            len(f) / max(a["mh"], 1e-9),
            stat([x[4][30.0] for x in f if 30.0 in x[4]]),
            stat([x[4][120.0] for x in f if 120.0 in x[4]]),
            stat([x[4][300.0] for x in f if 300.0 in x[4]]),
            stat([x[5][120.0] for x in f if 120.0 in x[5]]),
            stat(st), len(st),
            "%.2f" % (sum(x[3] for x in f) / len(f)) if f else "-"))


if __name__ == "__main__":
    main()
