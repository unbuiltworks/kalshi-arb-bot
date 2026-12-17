"""Offline COUNTERFACTUAL study: selling held BTC5m inventory vs holding / completing.

Input: recorded 2 s top-of-book tape (recorder_2s_quotes_rest_*.jsonl.gz: slug, t, bid, ask; UP-token terms;
NO DEPTH). Every number produced is a modeled counterfactual, never realized P&L, and replay has not been
shown to have parity with live execution for this lane.

Model, per window and per opening side S in {UP, DOWN}, 1 contract:
  open    maker buy of S at S's own bid of the first quote with t >= 3 s; counted only if a later quote
          trades THROUGH it (S's ask <= entry - 0.01) before t = 60 s (conservative maker-fill rule).
  fill_t  time of that trade-through quote.
  HOLD    settle: 1{S wins} - entry.
  COMPLETE (patient, maker) opposite side bought at its own bid if a later quote trades through with
          pair cost <= 0.96 before t = 270 s; else stranded and held.
  SELL_STRANDED  at the first quote >= fill_t + 15 s, decide; execute against the NEXT recorded quote
          (>= ~2 s latency) at S's own bid minus one tick, taker fee ceil-cent(coef*p*(1-p)).
  COMPLETE_ELSE_SELL  complete as above; if not completed by t = 120 s, sell (as SELL_STRANDED, at 120 s).
  SELL_UP_d  sell S when S's own bid >= entry + d (next quote, bid - tick, fee) before 240 s; then re-buy S
          as taker at its own ask + fee if the ask later falls to <= sell proceeds - d/2 before 270 s, held
          to settlement; else flat.
Settlement: last quote with t >= 285 s, UP wins if mid > 0.5; windows with 0.2 < mid < 0.8 are dropped.
"""
import gzip, json, sys
from collections import defaultdict
from decimal import Decimal as D, ROUND_CEILING

TICK, ONE = D("0.01"), D(1)

def fee(p, coef):
    return (coef * p * (ONE - p)).quantize(TICK, rounding=ROUND_CEILING) if 0 < p < 1 else D(0)

def own(q, side):  # (bid, ask) in the side's own terms
    b, a = q["bid"], q["ask"]
    return (b, a) if side == "UP" else (ONE - a, ONE - b)

def first(qs, pred, start=0):
    for i in range(start, len(qs)):
        if pred(qs[i]):
            return i
    return None

def sell_at(qs, i, side, coef):
    j = i + 1 if i + 1 < len(qs) else None           # next recorded book: latency
    if j is None:
        return None
    b, _ = own(qs[j], side)
    px = b - TICK
    if px <= 0:
        return None
    return px - fee(px, coef), j

def run(path, coef):
    by = defaultdict(list)
    with gzip.open(path, "rt") as f:
        for ln in f:
            r = json.loads(ln)
            if r.get("bid") is None or r.get("ask") is None:
                continue
            by[r["slug"]].append({"t": float(r["t"]), "bid": D(r["bid"]), "ask": D(r["ask"])})
    res = defaultdict(list)
    for slug, qs in by.items():
        qs.sort(key=lambda q: q["t"])
        tail = [q for q in qs if q["t"] >= 285]
        if not tail or tail[-1]["bid"] <= 0 or tail[-1]["ask"] >= ONE + TICK:
            continue
        mid = (tail[-1]["bid"] + tail[-1]["ask"]) / 2
        if D("0.2") < mid < D("0.8"):
            continue
        up_wins = mid > D("0.5")
        for S in ("UP", "DOWN"):
            O = "DOWN" if S == "UP" else "UP"
            win = ONE if (S == "UP") == up_wins else D(0)
            i0 = first(qs, lambda q: q["t"] >= 3)
            if i0 is None:
                continue
            entry = own(qs[i0], S)[0]
            if not (D("0.05") <= entry <= D("0.95")):
                continue
            fi = first(qs, lambda q: q["t"] < 60 and own(q, S)[1] <= entry - TICK, i0 + 1)
            if fi is None:
                continue
            hold = win - entry
            res["HOLD"].append(hold)
            # patient maker completion
            ci, cpx = None, None
            for k in range(fi + 1, len(qs)):
                if qs[k]["t"] > 270:
                    break
                ob = own(qs[k - 1], O)[0]
                if ob + entry <= D("0.96") and own(qs[k], O)[1] <= ob - TICK:
                    ci, cpx = k, ob
                    break
            comp = (ONE - entry - cpx) if ci is not None else hold
            res["COMPLETE"].append(comp)
            res["COMPLETE_stranded" if ci is None else "COMPLETE_paired"].append(comp)
            # sell stranded at fill+15 s
            di = first(qs, lambda q: q["t"] >= qs[fi]["t"] + 15, fi)
            s = sell_at(qs, di, S, coef) if di is not None else None
            res["SELL_STRANDED"].append(s[0] - entry if s else hold)
            # complete, else sell at 120 s
            if ci is not None and qs[ci]["t"] <= 120:
                res["COMPLETE_ELSE_SELL"].append(comp)
            else:
                di = first(qs, lambda q: q["t"] >= 120, fi)
                s = sell_at(qs, di, S, coef) if di is not None else None
                res["COMPLETE_ELSE_SELL"].append(s[0] - entry if s else hold)
            # sell appreciated, re-buy on decline
            for d in (D("0.05"), D("0.10"), D("0.20")):
                key = "SELL_UP_%s" % d
                ui = first(qs, lambda q: q["t"] < 240 and own(q, S)[0] >= entry + d, fi + 1)
                s = sell_at(qs, ui, S, coef) if ui is not None else None
                if not s:
                    res[key].append(hold); continue
                proceeds, j = s
                pnl = proceeds - entry
                ri = first(qs, lambda q: q["t"] < 270 and own(q, S)[1] <= proceeds - d / 2, j + 1)
                if ri is not None:
                    a = own(qs[ri], S)[1]
                    pnl += win - a - fee(a, coef)
                    res[key + "_rebought"].append(1)
                res[key].append(pnl)
    return res

if __name__ == "__main__":
    path = sys.argv[1]
    for coef in (D("0.095"), D("0.11")):
        r = run(path, coef)
        print("taker fee coef %s (1 contract, cent-ceiling)" % coef)
        n_hold = len(r["HOLD"])
        for k in sorted(r):
            v = r[k]
            if k.endswith("_rebought"):
                print("  %-26s count %d of %d" % (k, len(v), n_hold)); continue
            m = sum(v) / len(v)
            print("  %-26s n=%4d mean %+.4f  total %+.2f  worst %+.2f" % (k, len(v), m, sum(v), min(v)))
