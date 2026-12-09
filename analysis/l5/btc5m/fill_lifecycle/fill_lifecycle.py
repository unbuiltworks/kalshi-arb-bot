#!/usr/bin/env python3
"""Quote-to-fill lifecycle of LIVE BTC5m maker fills. OFFLINE, read-only.

Input: the Friday reference ledger (dev/l5-btc5m-friday-reference,
analysis/l5/btc5m/friday_reference/data/{fills,steps,settlement}.csv):
venue-confirmed maker fills with venue fill time, order insert time, and
the lane's ~7 s STEP records (book + p_up). Pass that data dir.

Per fill (side-relative, per share, USD):
  v_h     = side mid at t_fill + h  (as-of the last STEP <= that time) - price
            for h in 0, 5, 15, 30, 60 s
  v_settle= 1{winner == side} - price
ADVERSE = v_30 < 0 (conditional value at execution, 30 s horizon).

Each adverse fill gets ONE class, tested in this order:
  PRICE_MOVE   model p_side fell >= 3c between the insert STEP and the
               first STEP after the fill (BRTI/index jump; p_up is driven
               by the index)
  STALE_QUOTE  else: the side's book mid at the last STEP before the fill
               was already >= 1 tick below its mid at insert, i.e. the book
               moved away and our unchanged price was left behind
  MODEL_ERROR  else: p_side at insert exceeded the side's book mid by
               >= 3c (we bought on a model edge the market did not share)
  QUEUE_SELECT else: book and model were still where we quoted; we were
               filled at the touch and the mid then moved against us
               (informed flow selected our queue position)
Settlement-only losses (v_30 >= 0, v_settle < 0) are reported separately
as OUTCOME (not adverse at execution).
Order ids are never printed. Labels: venue-confirmed fills; marks are
public book mids (not realizable exits).
"""
import csv, random, sys
from bisect import bisect_right
from collections import defaultdict

H = (0, 5, 15, 30, 60)


def fl(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def main(d):
    steps = defaultdict(list)
    for r in csv.DictReader(open(f"{d}/steps.csv")):
        b, a, t = fl(r["yes_bid"]), fl(r["yes_ask"]), fl(r["t_s"])
        if b is None or a is None or t is None:
            continue
        steps[r["window"]].append((t, (b + a) / 2, fl(r["p_up"])))
    for w in steps:
        steps[w].sort()
    win = {r["window"]: r["winner"] for r in csv.DictReader(open(f"{d}/settlement.csv"))}
    rows = []
    fills = sorted(csv.DictReader(open(f"{d}/fills.csv")),
                   key=lambda r: (r["window"], fl(r["t_fill_s"])))
    first = {}
    for r in fills:
        w, s = r["window"], r["side"]
        st = steps.get(w)
        if not st or w not in win:
            continue
        ts = [x[0] for x in st]
        px, q, tf, ti = fl(r["own_price"]), fl(r["qty"]), fl(r["t_fill_s"]), fl(r["t_insert_s"])
        sgn = (lambda m: m) if s == "UP" else (lambda m: 1 - m)

        def asof(t):
            i = bisect_right(ts, t) - 1
            return st[i] if i >= 0 else None
        rec = {"w": w, "side": s, "px": px, "q": q,
               "settle": (1.0 if win[w] == s else 0.0) - px,
               "role": "OPEN" if w not in first else ("EXTEND" if s == first[w] else "OTHER")}
        first.setdefault(w, s)
        for h in H:
            x = asof(tf + h)
            rec[f"v{h}"] = None if x is None else sgn(x[1]) - px
        xi, xb = asof(ti), asof(tf - 1e-6)
        j = bisect_right(ts, tf)
        xa = st[j] if j < len(st) else None
        pi = None if xi is None or xi[2] is None else sgn(xi[2])
        pa = None if xa is None or xa[2] is None else sgn(xa[2])
        rec["dp"] = None if None in (pi, pa) else pa - pi
        rec["dmid"] = None if xi is None or xb is None else sgn(xb[1]) - sgn(xi[1])
        rec["model_gap"] = None if pi is None or xi is None else pi - sgn(xi[1])
        rec["age"] = tf - ti
        rows.append(rec)
    return rows, win


def classify(r):
    if r["v30"] is None:
        return "NO_MARK"
    if r["v30"] >= 0:
        return "OUTCOME_LOSS" if r["settle"] < 0 else "NOT_ADVERSE"
    if r["dp"] is not None and r["dp"] <= -0.03:
        return "PRICE_MOVE"
    if r["dmid"] is not None and r["dmid"] <= -0.01:
        return "STALE_QUOTE"
    if r["model_gap"] is not None and r["model_gap"] >= 0.03:
        return "MODEL_ERROR"
    return "QUEUE_SELECT"


def boot(vals, n=2000, seed=7):
    rnd = random.Random(seed)
    if not vals:
        return (None, None)
    m = []
    for _ in range(n):
        s = [vals[rnd.randrange(len(vals))] for _ in vals]
        m.append(sum(s))
    m.sort()
    return m[int(.025 * n)], m[int(.975 * n)]


def report(rows):
    out = []
    P = out.append
    P(f"fills {len(rows)}  windows {len({r['w'] for r in rows})}  "
      f"qty {sum(r['q'] for r in rows):.2f}")
    P("\nA. CONDITIONAL VALUE AT EXECUTION (qty-weighted, $/share; side mid - price)")
    P("role    n    qty   " + "  ".join(f"v{h:<4}" for h in H) + "  settle")
    for role in ("OPEN", "EXTEND", "OTHER", "ALL"):
        rs = [r for r in rows if role == "ALL" or r["role"] == role]
        if not rs:
            continue
        line = f"{role:6} {len(rs):3} {sum(r['q'] for r in rs):6.2f} "
        for k in [f"v{h}" for h in H] + ["settle"]:
            v = [(r[k], r["q"]) for r in rs if r[k] is not None]
            Q = sum(q for _, q in v)
            line += f" {sum(a*q for a, q in v)/Q:+.4f}" if Q else "   n/a "
        P(line)
    P("\nB. ADVERSE-FILL CLASSES (adverse = v30 < 0)")
    P("class          fills   qty    $v30      $settle   share_of_adverse_$v30  95% CI $settle")
    by = defaultdict(list)
    for r in rows:
        by[classify(r)].append(r)
    adv_tot = sum(r["v30"] * r["q"] for c in ("PRICE_MOVE", "STALE_QUOTE", "MODEL_ERROR", "QUEUE_SELECT") for r in by[c])
    for c in ("PRICE_MOVE", "STALE_QUOTE", "MODEL_ERROR", "QUEUE_SELECT", "OUTCOME_LOSS", "NOT_ADVERSE", "NO_MARK"):
        rs = by[c]
        if not rs:
            continue
        v30 = sum((r["v30"] or 0) * r["q"] for r in rs)
        se = [r["settle"] * r["q"] for r in rs]
        lo, hi = boot(se)
        sh = f"{v30/adv_tot:6.1%}" if c in ("PRICE_MOVE", "STALE_QUOTE", "MODEL_ERROR", "QUEUE_SELECT") and adv_tot else "   -  "
        P(f"{c:13} {len(rs):5} {sum(r['q'] for r in rs):6.2f} {v30:+9.4f} {sum(se):+9.4f}   {sh:>22}  [{lo:+.4f},{hi:+.4f}]")
    P("\nC. ADVERSE CLASSES BY ROLE (fills)")
    for role in ("OPEN", "EXTEND", "OTHER"):
        c = defaultdict(int)
        for r in rows:
            if r["role"] == role:
                c[classify(r)] += 1
        P(f"{role:6} " + "  ".join(f"{k}={v}" for k, v in sorted(c.items())))
    ages = sorted(r["age"] for r in rows)
    P(f"\nD. quote age at fill: median {ages[len(ages)//2]:.1f}s; "
      f"filled within 2s of insert {sum(a <= 2 for a in ages)}/{len(ages)}")
    return "\n".join(out)


if __name__ == "__main__":
    rows, _ = main(sys.argv[1])
    print(report(rows))
