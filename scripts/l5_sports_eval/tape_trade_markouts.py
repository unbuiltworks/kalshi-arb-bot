#!/usr/bin/env python3
"""Recorder tape (PMUS_TRADE_ROWS printed to the read-only recorder's Railway logs since
18:00Z 5 Dec): maker-side markouts of real sports trade prints. Research only, offline.

Input: one or more JSON dumps of Railway get-logs (filter PMUS_TRADE_ROWS). Each trade row
carries px, qty, trade_time, bid_at_trade, ask_at_trade, dir (taker direction).
Maker side: dir=sell -> a resting YES bid was hit (maker BUYS YES at px);
            dir=buy  -> a resting YES offer was lifted (= maker buys NO at 1-px).
Quote path: (trade_time, bid_at_trade, ask_at_trade) of every later print in that market.
Markout at h: maker-side mid(t+h) - maker price (the last quote at or before t+h; censored
if the market has no print after t+h).
Fill kind (the replay question):
  DEPLETE  the touch level was consumed: the next quote within 15 s no longer shows our
           price at the touch on the maker's side (bid fell below px / ask rose above px)
  QUEUE    the level survived the trade (a fill at an unchanged touch; the trade-through
           replay rule never credits these)
"""
import collections, datetime as dt, json, statistics as stt, sys

rows = {}
for fn in sys.argv[2:]:
    for x in json.load(open(fn))["deploy"]:
        m = x["message"]
        if not m.startswith("PMUS_TRADE_ROWS"):
            continue
        try:
            j = json.loads(m.split(" ", 1)[1])
        except Exception:
            continue
        for s, rr in j["markets"].items():
            if s.startswith("cpc-btc"):
                continue
            for r in rr:
                rows[(s, r["trade_time"], r["px"], r["qty"], r["dir"])] = r


def ts(s):
    s = s.rstrip("Z")
    if "." in s:
        a, b = s.split(".")
        s = a + "." + b[:6]
    return dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp()


M = collections.defaultdict(list)
for (s, tt, px, q, d), r in rows.items():
    try:
        b, a = float(r["bid_at_trade"]), float(r["ask_at_trade"])
    except (TypeError, ValueError, KeyError):
        continue
    M[s].append((ts(tt), float(px), float(q), d, b, a))
for s in M:
    M[s].sort()


def fam(s):
    lg = s.split("-")[1]
    if s.startswith("tsc-"):
        return "TT set props"
    return "table tennis" if lg.startswith("setka") or lg == "wtt" else "tennis"


out = []
P = lambda *a: out.append(" ".join(str(x) for x in a))
A = collections.defaultdict(lambda: collections.defaultdict(list))
n_tr = 0
for s, L in M.items():
    T = [x[0] for x in L]
    import bisect
    for i, (t, px, q, d, b, a) in enumerate(L):
        if not (0 < b < a < 1):
            continue
        n_tr += 1
        buy_maker_yes = d == "sell"
        # depletion: next print within 15 s
        kind = "QUEUE"
        j = i + 1
        while j < len(L) and L[j][0] - t < 0.001:
            j += 1
        if j < len(L) and L[j][0] - t <= 15:
            nb, na = L[j][4], L[j][5]
            if buy_maker_yes and nb < px - 1e-9:
                kind = "DEPLETE"
            if not buy_maker_yes and na > px + 1e-9:
                kind = "DEPLETE"
        else:
            kind = "UNKNOWN"
        mos = {}
        for h in (30, 300):
            k = bisect.bisect_right(T, t + h) - 1
            if k <= i or L[-1][0] < t + h:
                continue
            mid = (L[k][4] + L[k][5]) / 2
            mos[h] = (mid - px) if buy_maker_yes else (px - mid)
        sz = "q<=5" if q <= 5 else "5<q<=50" if q <= 50 else "q>50"
        for key in (("ALL",), (fam(s),), ("kind", kind), (fam(s), kind), ("size", sz), ("spread", round(a - b, 2) if a - b <= 0.03 else ">0.03")):
            for h, v in mos.items():
                A[key][h].append((v, q))
P(f"# Recorder tape: maker-side markouts of sports trade prints (since 18:00Z, 5 Dec)")
P("")
P(f"markets {len(M)} (tennis/ITF/UTR, Setka/TT moneylines, TT set props); trade prints {n_tr}; "
  f"span {dt.datetime.utcfromtimestamp(min(x[0] for L in M.values() for x in L)):%H:%M}–"
  f"{dt.datetime.utcfromtimestamp(max(x[0] for L in M.values() for x in L)):%H:%M}Z")
P("")
P("| group | prints (30 s) | maker mo30 c (count-wt) | maker mo30 c (qty-wt) | prints (300 s) | maker mo300 c (count-wt) | maker mo300 c (qty-wt) |")
P("|---|---|---|---|---|---|---|")
for key in sorted(A, key=str):
    c = A[key]
    def f(h):
        L = c.get(h, [])
        if not L:
            return "0 | n/a | n/a"
        cw = 100 * stt.mean(v for v, _ in L)
        qw = 100 * sum(v * q for v, q in L) / sum(q for _, q in L)
        return f"{len(L)} | {cw:+.2f} | {qw:+.2f}"
    P(f"| {' / '.join(map(str, key))} | {f(30)} | {f(300)} |")
P("")
open(sys.argv[1], "w").write("\n".join(out) + "\n")
print("\n".join(out))
