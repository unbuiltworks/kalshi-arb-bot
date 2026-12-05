#!/usr/bin/env python3
"""Gap G1 first read on OUR venue: a resting maker bid on the late BTC5m favourite.

HYPOTHETICAL orders against the public recorder's 2-second quotes (Polymarket US,
2026-11-17..20; file from branch claude/l5-btc5m-own-ledger-pending-1796420260,
analysis/l5/btc5m/evidence/recorder_2s_quotes_rest_20261117_20261120.jsonl.gz).
NOT fills, NOT realized P&L.

Rule M(X, T): at the first quote with <= T seconds left where the favourite side's best
bid is >= X, rest ONE buy of the favourite at that bid. The quote carries UP's bid/ask; the
DOWN side is the complement (DOWN bid = 1 - UP ask).
Fill model TRADE-THROUGH (adverse): filled only if a later quote in the window shows that
side's best bid BELOW our price, i.e. the level was consumed. This is the fill set a back-of-
queue maker gets; it is deliberately the pessimistic one.
Fill model TOUCH (optimistic bound): filled if a later quote shows that side's ask <= our price.
Maker fee 0 on this venue at our tier; no rebate counted.
Contrast: TAKER at the trigger quote's ask with the API coefficient 0.0695 x p x (1-p).
Outcome: the recorder study's two readings (final quote >= 0.90 / <= 0.10, and next window's
price-to-beat); windows where they disagree or neither exists are dropped.

usage: btc5m_fav_maker_tape.py <quotes.jsonl.gz> <out.txt>
"""
import gzip
import json
import math
import sys
from collections import defaultdict


def wilson_upper(k, n, z=1.96):
    if n == 0:
        return 1.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c + r) / d


def main():
    src, out = sys.argv[1], sys.argv[2]
    by = defaultdict(list)
    seen = set()
    for l in gzip.open(src, "rt"):
        d = json.loads(l)
        k = (d["slug"], d["utc"])
        if k in seen:
            continue
        seen.add(k)
        by[d["slug"]].append({"t": d["t"], "bid": float(d["bid"]) if d["bid"] else None,
                              "ask": float(d["ask"]) if d["ask"] else None,
                              "tb": float(d["to_beat"]) if d.get("to_beat") else None})
    for s in by:
        by[s].sort(key=lambda r: r["t"])
    slugs = sorted(by)

    def nxt(s):
        # cpc-btc-updown-5m-2026-11-17-0000z -> +5 minutes
        import datetime as dt
        stamp = s[-16:-1]
        t = dt.datetime.strptime(stamp, "%Y-%m-%d-%H%M") + dt.timedelta(minutes=5)
        return s[:-16] + t.strftime("%Y-%m-%d-%H%M") + "z"

    res = {}
    for s in slugs:
        rows = by[s]
        last = rows[-1]
        a = "UP" if (last["bid"] is not None and last["bid"] >= 0.90) else (
            "DOWN" if (last["ask"] is not None and last["ask"] <= 0.10) else None)
        b = None
        nx = by.get(nxt(s))
        if nx and last["tb"] is not None and nx[0]["tb"] is not None and nx[0]["tb"] != last["tb"]:
            b = "UP" if nx[0]["tb"] > last["tb"] else "DOWN"
        res[s] = None if (a and b and a != b) else (a or b)

    lines = [__doc__.split("usage:")[0].strip(), ""]
    lines.append(f"windows {len(slugs)}, outcome known {sum(1 for v in res.values() if v)}")
    lines.append("")
    hdr = (f"{'rule':22s} {'half':5s} {'sig':>4s} | {'TT fills':>8s} {'lost':>4s} {'net/sh':>7s} {'loss UB':>7s} {'net@UB':>7s} | "
           f"{'TOUCH':>5s} {'lost':>4s} {'net/sh':>7s} | {'TAKER':>5s} {'lost':>4s} {'net/sh':>7s}")
    lines.append(hdr)
    for X in (0.90, 0.95):
        for T in (60, 120, 180):
            for half, pick in (("H1", lambda s: s[-16:-6] <= "2026-11-18"), ("H2", lambda s: s[-16:-6] > "2026-11-18"),
                               ("ALL", lambda s: True)):
                sig = 0
                tt, tch, tk = [], [], []
                for s in slugs:
                    if not pick(s) or not res.get(s):
                        continue
                    rows = by[s]
                    for i, r in enumerate(rows):
                        if 300 - r["t"] > T or r["bid"] is None or r["ask"] is None:
                            continue
                        up_bid, up_ask = r["bid"], r["ask"]
                        dn_bid = 1 - up_ask
                        if up_bid >= X:
                            side, px = "UP", up_bid
                        elif dn_bid >= X:
                            side, px = "DOWN", dn_bid
                        else:
                            continue
                        sig += 1
                        won = res[s] == side
                        later = [q for q in rows[i + 1:] if q["bid"] is not None and q["ask"] is not None]
                        sb = (lambda q: q["bid"]) if side == "UP" else (lambda q: 1 - q["ask"])
                        sa = (lambda q: q["ask"]) if side == "UP" else (lambda q: 1 - q["bid"])
                        if any(sb(q) < px - 1e-9 for q in later):
                            tt.append((px, won))
                        if any(sa(q) <= px + 1e-9 for q in later):
                            tch.append((px, won))
                        ask = sa(r)
                        if ask < 1.0:
                            tk.append((ask + 0.0695 * ask * (1 - ask), won))
                        break

                def stat(xs):
                    n = len(xs)
                    if not n:
                        return n, 0, float("nan"), float("nan"), float("nan")
                    lost = sum(1 for _, w in xs if not w)
                    net = sum((1.0 if w else 0.0) - p for p, w in xs) / n
                    ub = wilson_upper(lost, n)
                    pbar = sum(p for p, _ in xs) / n
                    return n, lost, net, ub, (1 - ub) - pbar
                a1 = stat(tt)
                a2 = stat(tch)
                a3 = stat(tk)
                lines.append(f"M(X={X:.2f},T<={T:3d}s)      {half:5s} {sig:4d} | {a1[0]:8d} {a1[1]:4d} {a1[2]:+7.4f} {a1[3]:7.3f} {a1[4]:+7.4f} | "
                             f"{a2[0]:5d} {a2[1]:4d} {a2[2]:+7.4f} | {a3[0]:5d} {a3[1]:4d} {a3[2]:+7.4f}")
            lines.append("")
    open(out, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
