#!/usr/bin/env python3
"""PAPER replay of PMUS_EDGE_TAKER at the EXACT live probe size on the keyless
forward samples (et_prospective_sampler.py output). Read-only, no network.

Re-decides every sample with the executor's frozen rule at MAX_USD = N:
  fair  = intl mid; band half = intl half-spread + 0.005 + 0.001 x age;
          usable iff intl spread <= 0.06, age <= 10 s, band <= 0.05;
  per side: ax = ask (YES) / 1 - bid (NO); q0 = floor_0.01(min(2, N / ax));
  DECISION fee = UNROUNDED theta p (1 - p) per contract (the RC's
          PMUS_EDGE_TAKER_EXACT_DECISION_FEE=1), theta 0.0695;
  edge  = f - ax - fee >= 3c (US) / 2c (tennis);
  rt    = min(.99, bx + .6 (f - mid) - .005) - ax - fee - exit fee >= .005;
  engine gates: side's own bid shows >= 10 contracts (MIN_TOUCH_QTY);
          q = floor_0.01(min(q0, displayed ask, displayed bid)) >= 0.01;
          one position per market.
Exit: remaining edge <= 0; held >= 30 s and remaining < 1c (or no usable
fair); held >= 300 s. SELL at the side's bid, up to its displayed size.

Two execution views:
  same   - fills at the decision sample's displayed price (optimistic);
  next   - the IOC limit is the decision sample's price but it fills only if
           the NEXT sample of that market (~4 s later) still shows it
           (pessimistic latency stress; an unfilled IOC entry is dropped, an
           unfilled exit is retried on the next qualifying sample).
Fees per fill, venue style: banker's-rounded to the cent of theta C p(1-p),
theta 0.0695 (API schedule) and 0.11 (conservative); plus the UNROUNDED
fee, to show what the $0.00 rounding contributes.

Usage: et_prospective_live_size.py PROSPECTIVE_DIR N OUT_JSON
       N = dollars (MAX_USD), or "q:0.01" for a FIXED contract quantity (the
       venue's minimumTradeQty), to show what per-fill rounding to $0.00
       adds at the smallest order.
"""
from __future__ import annotations

import collections
import glob
import json
import os
import random
import sys
from decimal import Decimal as D, ROUND_DOWN, ROUND_HALF_EVEN

US = ("nba", "nfl", "nhl", "mlb", "cfb", "cbb", "wnba")
TENNIS = ("atp", "wta", "itfme", "itfwo")
TH = D("0.0695")
MIN_TOUCH = D("10")
C01 = D("0.01")


def fee(theta, px, q, rounded=True):
    x = theta * q * px * (1 - px)
    return x.quantize(C01, rounding=ROUND_HALF_EVEN) if rounded else x


def fl(x):
    return x.quantize(C01, rounding=ROUND_DOWN)


def view(r, side):
    b, a = D(r["pm"]["bid"]), D(r["pm"]["ask"])
    bq, aq = D(r["pm"]["bid_qty"]), D(r["pm"]["ask_qty"])
    if side == "YES":
        return a, b, aq, bq
    return 1 - b, 1 - a, bq, aq


def fair(r):
    it = r["intl"]
    ib, ia = D(it["bid"]), D(it["ask"])
    sp = ia - ib
    age = float(r.get("age_s") or 0)
    if sp > D("0.06") or age > 10 or sp < 0:
        return None
    half = sp / 2 + D("0.005") + D("0.001") * D(str(round(age, 1)))
    if 2 * half > D("0.05"):
        return None
    return (ia + ib) / 2


def decide(r, n):
    lg = r["lg"]
    thr = D("0.03") if lg in US else D("0.02") if lg in TENNIS else None
    p = fair(r)
    if thr is None or p is None:
        return None
    best = None
    for side in ("YES", "NO"):
        ax, bx, aq, bq = view(r, side)
        if not (0 < bx < ax < 1):
            continue
        f = p if side == "YES" else 1 - p
        q0 = n["q"] if n.get("q") is not None else fl(min(D(2), n["usd"] / ax))
        if q0 <= 0:
            continue
        fe = TH * ax * (1 - ax)
        e = f - ax - fe
        mid = (ax + bx) / 2
        xb = min(D("0.99"), bx + D("0.6") * (f - mid) - D("0.005"))
        xf = TH * xb * (1 - xb) if xb > 0 else D(0)
        rt = xb - ax - fe - xf
        if best is None or rt > best["rt"]:
            best = {"side": side, "e": e, "rt": rt, "ax": ax, "q0": q0,
                    "aq": aq, "bq": bq}
    if best is None or best["e"] < thr or best["rt"] < D("0.005"):
        return None
    if best["bq"] < MIN_TOUCH:
        return "thin"
    q = fl(min(best["q0"], best["aq"], best["bq"]))
    if q < C01:
        return "nosize"
    best["q"] = q
    return best


def exit_why(r, pos):
    ax, bx, aq, bq = view(r, pos["side"])
    p = fair(r)
    rem = None if p is None else (p if pos["side"] == "YES" else 1 - p) - bx
    held = r["t"] - pos["t"]
    if rem is not None and rem <= 0:
        return "edge_gone", bx, bq
    if held >= 300:
        return "max_hold", bx, bq
    if held >= 30 and (rem is None or rem < D("0.01")):
        return "exit_timer", bx, bq
    return None, bx, bq


def walk(rs, n, mode):
    trades, gated = [], collections.Counter()
    pos = None
    pend = None               # (kind, limit, qty, why, base) awaiting fill
    for i, r in enumerate(rs):
        if pend is not None:          # next-sample view: does it still show?
            kind, lim, qq, why, base = pend
            ax, bx, aq, bq = view(r, base["side"])
            pend = None
            if kind == "entry":
                if ax <= lim:
                    q = fl(min(qq, aq))
                    if q >= C01:
                        pos = dict(base, q=q, left=q, px=lim,
                                   t=r["t"], exits=[])
                else:
                    gated["ioc_entry_missed"] += 1
                continue
            if bx >= lim:
                q = fl(min(qq, bq, pos["left"]))
                if q > 0:
                    pos["exits"].append((r["t"], lim, q, why))
                    pos["left"] -= q
                    if pos["left"] <= D("0.005"):
                        trades.append(pos)
                        pos = None
                        continue
            else:
                gated["ioc_exit_missed"] += 1
        if pos is not None:
            why, bx, bq = exit_why(r, pos)
            if why is None or bx <= 0:
                continue
            if mode == "same":
                q = fl(min(pos["left"], bq))
                if q <= 0:
                    continue
                pos["exits"].append((r["t"], bx, q, why))
                pos["left"] -= q
                if pos["left"] <= D("0.005"):
                    trades.append(pos)
                    pos = None
            else:
                pend = ("exit", bx, pos["left"], why, pos)
            continue
        d = decide(r, n)
        if d is None:
            continue
        if isinstance(d, str):
            gated[d] += 1
            continue
        base = {"slug": r["slug"], "lg": r["lg"], "side": d["side"],
                "edge": d["e"], "rt": d["rt"]}
        if mode == "same":
            pos = dict(base, q=d["q"], left=d["q"], px=d["ax"], t=r["t"],
                       exits=[])
        else:
            pend = ("entry", d["ax"], d["q"], None, base)
    if pos is not None:
        pos["open_at_end"] = True
        trades.append(pos)
    return trades, gated


def score(t):
    q, px = t["q"], t["px"]
    gross = sum(((x - px) * qq for _, x, qq, _ in t["exits"]), D(0))
    sold = sum((qq for _, _, qq, _ in t["exits"]), D(0))
    out = {"gross": gross}
    for k, th, rnd in (("api", TH, True), ("cons", D("0.11"), True),
                       ("exact", TH, False)):
        fs = fee(th, px, q, rnd) + sum((fee(th, x, qq, rnd)
                                        for _, x, qq, _ in t["exits"]), D(0))
        out[k] = gross - fs
        out["fee_" + k] = fs
    # unsold remainder when the sample ended: marked at $0 (worst case; such
    # trips are censored and excluded from the per-trip statistics)
    left = q - sold
    if left > D("0.005"):
        for k in ("api", "cons", "exact"):
            out[k] -= left * px
    return out


def boot(vals, iters=4000, seed=7):
    if not vals:
        return None
    rnd = random.Random(seed)
    n = len(vals)
    ms = sorted(sum(rnd.choice(vals) for _ in range(n)) / n
                for _ in range(iters))
    return [round(ms[int(.025 * iters)], 5), round(ms[int(.975 * iters)], 5)]


def boot_cluster(groups, iters=4000, seed=11):
    """Market-clustered bootstrap of the mean per trip."""
    keys = [k for k in groups if groups[k]]
    if not keys:
        return None
    rnd = random.Random(seed)
    ms = []
    for _ in range(iters):
        tot, cnt = 0.0, 0
        for _ in keys:
            g = groups[rnd.choice(keys)]
            tot += sum(g)
            cnt += len(g)
        ms.append(tot / cnt if cnt else 0.0)
    ms.sort()
    return [round(ms[int(.025 * iters)], 5), round(ms[int(.975 * iters)], 5)]


def main():
    root, arg, out = sys.argv[1], sys.argv[2], sys.argv[3]
    n = {"q": D(arg[2:]), "usd": None} if arg.startswith("q:") else \
        {"q": None, "usd": D(arg)}
    rows = []
    for fp in sorted(glob.glob(os.path.join(root, "seg*", "samples.jsonl"))):
        if not os.path.exists(fp.replace("samples.jsonl", "summary.json")):
            continue                  # only completed segments
        rows += [json.loads(x) for x in open(fp) if x.strip()]
    by = collections.defaultdict(list)
    for r in rows:
        by[r["slug"]].append(r)
    mh = 0.0
    for rs in by.values():
        rs.sort(key=lambda r: r["t"])
        mh += (rs[-1]["t"] - rs[0]["t"]) / 3600
    res = {"N": arg, "samples": len(rows), "markets": len(by),
           "market_hours": round(mh, 3),
           "leagues": dict(collections.Counter(r["lg"] for r in rows)),
           "t0": min(r["t"] for r in rows), "t1": max(r["t"] for r in rows),
           "label": "PAPER on displayed public books; NOT realized"}
    for mode in ("same", "next"):
        trades, gated = [], collections.Counter()
        for rs in by.values():
            t_, g_ = walk(rs, n, mode)
            trades += t_
            gated.update(g_)
        sc = [(t, score(t)) for t in trades]
        closed = [(t, s) for t, s in sc if not t.get("open_at_end")]
        m = {"trips": len(sc), "closed": len(closed),
             "open_at_end": len(sc) - len(closed),
             "gated": dict(gated),
             "mean_q": str((sum((t["q"] for t, _ in sc), D(0)) / len(sc))
                           .quantize(D("0.001"))) if sc else None,
             "mean_entry_px": str((sum((t["px"] for t, _ in sc), D(0)) /
                                   len(sc)).quantize(D("0.001")))
             if sc else None,
             "entries_per_market_hour": round(len(sc) / mh, 3) if mh else None}
        # statistics on CLOSED trips (a position still open when the sample
        # ended is censored, not a loss); its worst case is reported apart
        m["open_at_end_worst_usd"] = round(sum(
            float(s["api"]) for t, s in sc if t.get("open_at_end")), 4)
        qsum = sum((t["q"] for t, _ in closed), D(0))
        for k in ("gross", "api", "cons", "exact"):
            v = [float(s[k]) for _, s in closed]
            tot = sum(v)
            grp = collections.defaultdict(list)
            for (t, s) in closed:
                grp[t["slug"]].append(float(s[k]))
            m[k] = {"total_usd": round(tot, 4),
                    "per_trip_usd": round(tot / len(v), 5) if v else None,
                    "per_contract_c": round(100 * tot / float(qsum), 3)
                    if qsum else None,
                    "per_market_hour_usd": round(tot / mh, 4) if mh else None,
                    "win_share": round(sum(1 for x in v if x > 0) / len(v), 3)
                    if v else None,
                    "zero_share": round(sum(1 for x in v if x == 0) / len(v),
                                        3) if v else None,
                    "ci95_per_trip_trip_bootstrap": boot(v),
                    "ci95_per_trip_market_cluster": boot_cluster(grp)}
        m["fees_api_charged_usd"] = round(sum(float(s["fee_api"])
                                              for _, s in closed), 4)
        m["fees_cons_charged_usd"] = round(sum(float(s["fee_cons"])
                                               for _, s in closed), 4)
        m["fees_exact_usd"] = round(sum(float(s["fee_exact"])
                                        for _, s in closed), 4)
        m["fills_charged_nonzero_api"] = sum(
            1 for t, _ in sc for px, q in
            [(t["px"], t["q"])] + [(x, qq) for _, x, qq, _ in t["exits"]]
            if fee(TH, px, q) > 0)
        m["fills_total"] = sum(1 + len(t["exits"]) for t, _ in sc)
        m["exit_why"] = dict(collections.Counter(
            t["exits"][-1][3] if t["exits"] else "none" for t, _ in sc))
        m["trips_detail"] = [{
            "slug": t["slug"], "side": t["side"], "q": str(t["q"]),
            "entry_px": str(t["px"]), "edge": str(t["edge"])[:7],
            "exits": [[round(a - t["t"], 1), str(x), str(qq), w]
                      for a, x, qq, w in t["exits"]],
            "open_at_end": bool(t.get("open_at_end")),
            **{k: str(s[k].quantize(D("0.0001"))) for k in
               ("gross", "api", "cons", "exact")}} for t, s in sc]
        res[mode] = m
    json.dump(res, open(out, "w"), indent=1, default=str)
    print(json.dumps({k: ({kk: vv for kk, vv in v.items()
                           if kk != "trips_detail"} if isinstance(v, dict)
                          else v) for k, v in res.items()}, indent=1,
                     default=str))


if __name__ == "__main__":
    main()
