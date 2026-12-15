"""FALL-AND-RECOVER CENSUS of the 91 recorded BTC5m windows (DESCRIPTIVE / SIMULATED; one night; no live parity).

Book and public tape only; no controller, no controller rule. Prices in cents. The recording is the UP book each
second and the UP trade tape; DOWN is its mirror (DOWN bid = 100 - UP ask, DOWN ask = 100 - UP bid, a DOWN trade at
100 - p for every UP trade at p).

Definitions (fixed before the results were looked at):
  reference   (a) OPEN: the side's best bid at the first two-sided second in 20..40 s (the opening maker price);
              (b) FIFTY: 50c, from the first two-sided second of the window.
  fall event  (window, side, D): the first second tau after the reference time at which the side's bid <= ref - D,
              D in 5, 10, 15, 20, 30; the fall purchase price is P = ref - D (>= 1c). T = 300 - tau.
  recovery    after tau, the OTHER side is maker-reachable at pair <= X when a bid resting on it at X - P would fill:
              a trade strictly through it, or its ask <= X - P (THROUGH). Taker-reachable: its ask + taker fee
              0.11 p (1 - p) + P <= X at some later second.
  EV          a maker bid on the side at P, resting from the reference time; filled when the tape trades strictly
              through P or the side's ask <= P (THROUGH); OPTIMISTIC: also when a trade prints AT P (no queue
              ahead; an upper bound that stands in for the replay's QUEUE model, whose queue size is not defined for
              a census). Completion rule X: after the fill a bid rests on the other side at X - P; if it fills the
              share earns 100 - X, else it settles (100 if the side wins, 0 if not) - P. HOLD: no completion.
  se          standard deviation / sqrt(n) over events; events of one window are not independent.
"""
from __future__ import annotations

import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "open_admission_v2"))
RESULTS = os.path.join(HERE, "reversals_results.json")
CONCLUSION = os.path.join(HERE, "reversals_conclusion.md")
DEPTHS = (5, 10, 15, 20, 30)
XS = (100, 98, 96, 90, 80)
EVX = (96, 98, 100, 90, 80)
BUCKETS = ((">240", 240, 301), ("180-240", 180, 240), ("120-180", 120, 180), ("60-120", 60, 120), ("<60", 0, 60))
UP, DN = "UP", "DOWN"


def c(x):
    return int(round(float(x) * 100))


def bucket(T):
    for name, lo, hi in BUCKETS:
        if lo < T <= hi or (lo == 0 and T <= hi):
            return name
    return BUCKETS[0][0]


def series(w):
    """Per second: {side: (bid, ask)} in cents or None; trades as (t, UP price cents)."""
    out = []
    for bk in w["book"]:
        if bk is None or not 0 < bk[0] < bk[1] < 1:
            out.append(None)
        else:
            b, a = c(bk[0]), c(bk[1])
            out.append({UP: (b, a), DN: (100 - a, 100 - b)})
    return out, [(t, c(p)) for t, p, _q in w["trades"]]


def sp(side, up_px):
    return up_px if side == UP else 100 - up_px


def first_fill(q, trades, side, px, t_from, at=False):
    """First time > t_from a buy on `side` at `px` fills: trade through (or AT when `at`), or the ask <= px."""
    best = None
    for t, p in trades:
        if t > t_from and (sp(side, p) < px or (at and sp(side, p) == px)):
            best = t
            break
    for s in range(int(t_from) + 1, len(q)):
        if best is not None and s >= best:
            break
        if q[s] is not None and q[s][side][1] <= px:
            best = float(s)
            break
    return best


def taker_reach(q, side, P, X, t_from):
    for s in range(int(t_from) + 1, len(q)):
        if q[s] is None:
            continue
        a = q[s][side][1]
        if P + a + 11 * a * (100 - a) / 10000.0 <= X:
            return float(s)
    return None


def refs(q):
    out = {}
    for s in range(20, 41):
        if q[s] is not None:
            out["OPEN"] = (s, {UP: q[s][UP][0], DN: q[s][DN][0]})
            break
    for s in range(len(q)):
        if q[s] is not None:
            out["FIFTY"] = (s, {UP: 50, DN: 50})
            break
    return out


def census(ws):
    falls, adds = [], []
    for w in ws:
        q, tr = series(w)
        for ref, (t0, px) in refs(q).items():
            for side in (UP, DN):
                o = DN if side == UP else UP
                win = w["outcome"] == side
                for d in DEPTHS:
                    P = px[side] - d
                    if P < 1:
                        continue
                    tau = next((s for s in range(t0 + 1, len(q)) if q[s] is not None and q[s][side][0] <= P), None)
                    if tau is not None:
                        mk = {X: first_fill(q, tr, o, X - P, tau) if X - P >= 1 else None for X in XS}
                        tk = {X: taker_reach(q, o, P, X, tau) for X in (100, 96)}
                        falls.append({"slug": w["slug"], "ref": ref, "side": side, "d": d, "P": P, "T": 300 - tau,
                                      "maker": {str(X): (None if v is None else v - tau) for X, v in mk.items()},
                                      "taker": {str(X): v is not None for X, v in tk.items()}, "win": win})
                    for model, at in (("THROUGH", False), ("OPTIMISTIC", True)):
                        tf = first_fill(q, tr, side, P, t0, at)
                        if tf is None or tf >= 300:
                            continue
                        e = {"slug": w["slug"], "ref": ref, "side": side, "d": d, "P": P, "T": 300 - tf,
                             "model": model, "win": win, "hold": (100 if win else 0) - P, "done": {}, "ev": {}}
                        for X in EVX:
                            done = X - P >= 1 and first_fill(q, tr, o, X - P, tf) is not None
                            e["done"][str(X)] = done
                            e["ev"][str(X)] = (100 - X) if done else e["hold"]
                        adds.append(e)
    return falls, adds


def swings(mids, thr):
    """Alternating swings of >= thr cents (zigzag from the first mid)."""
    if not mids:
        return 0
    n, ext, d = 0, mids[0], 0
    for m in mids[1:]:
        if d == 0:
            if abs(m - ext) >= thr:
                d, ext, n = (1 if m > ext else -1), m, 1
        elif (m - ext) * d > 0:
            ext = m
        elif (ext - m) * d >= thr:
            d, ext, n = -d, m, n + 1
    return n


def oscillation(ws):
    rows = []
    for w in ws:
        q, _tr = series(w)
        mids = [(x[UP][0] + x[UP][1]) / 2.0 for x in q if x is not None]
        loser = DN if w["outcome"] == UP else UP
        last40 = max([s for s in range(len(q)) if q[s] is not None and q[s][loser][0] >= 40] or [0])
        rows.append({"slug": w["slug"], "s10": swings(mids, 10), "s20": swings(mids, 20), "decided_t": last40})
    return rows


def wilson(k, n):
    if n == 0:
        return (0.0, 1.0)
    z, p = 1.96, k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, mid - h), min(1.0, mid + h))


def mean_se(xs):
    n = len(xs)
    if n == 0:
        return (0.0, 0.0, 0.0)
    mu = sum(xs) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
    return (mu, sd / math.sqrt(n) if n > 1 else 0.0, sd)


def quart(xs):
    xs = sorted(xs)
    if not xs:
        return None
    return [xs[int(p * (len(xs) - 1))] for p in (0.25, 0.5, 0.75)]


def summarise(ws):
    falls, adds = census(ws)
    osc = oscillation(ws)
    out = {"windows": len(ws), "outcomes": {o: sum(1 for w in ws if w["outcome"] == o) for o in (UP, DN)},
           "falls": {}, "adds": {}}
    for ref in ("OPEN", "FIFTY"):
        for d in DEPTHS:
            for b in ("ALL",) + tuple(x[0] for x in BUCKETS):
                ev = [f for f in falls if f["ref"] == ref and f["d"] == d and (b == "ALL" or bucket(f["T"]) == b)]
                n = len(ev)
                rec = [f["maker"]["96"] for f in ev if f["maker"]["96"] is not None]
                out["falls"]["%s|%d|%s" % (ref, d, b)] = {
                    "n": n, "mean_P": sum(f["P"] for f in ev) / n if n else None,
                    "maker": {str(X): sum(1 for f in ev if f["maker"][str(X)] is not None) for X in XS},
                    "taker": {str(X): sum(1 for f in ev if f["taker"][str(X)]) for X in (100, 96)},
                    "win": sum(1 for f in ev if f["win"]),
                    "neither": sum(1 for f in ev if f["maker"]["100"] is None and not f["win"]),
                    "recover_s_quartiles_96": quart(rec)}
                for model in ("THROUGH", "OPTIMISTIC"):
                    a = [e for e in adds if e["ref"] == ref and e["d"] == d and e["model"] == model
                         and (b == "ALL" or bucket(e["T"]) == b)]
                    m = len(a)
                    cell = {"n": m, "mean_P": sum(e["P"] for e in a) / m if m else None,
                            "win": sum(1 for e in a if e["win"]), "hold": mean_se([e["hold"] for e in a])}
                    for X in EVX:
                        cell["ev%d" % X] = mean_se([e["ev"][str(X)] for e in a])
                        cell["done%d" % X] = sum(1 for e in a if e["done"][str(X)])
                        cell["win_undone%d" % X] = sum(1 for e in a if not e["done"][str(X)] and e["win"])
                    out["adds"]["%s|%d|%s|%s" % (ref, d, b, model)] = cell
    n = len(osc)
    dec = [r["decided_t"] for r in osc]
    out["oscillation"] = {
        "s10": {k: sum(1 for r in osc if (r["s10"] if r["s10"] < 4 else 4) == k) for k in range(5)},
        "s20": {k: sum(1 for r in osc if (r["s20"] if r["s20"] < 4 else 4) == k) for k in range(5)},
        "mean_s10": sum(r["s10"] for r in osc) / n, "mean_s20": sum(r["s20"] for r in osc) / n,
        "decided_quartiles": quart(dec),
        "decided_by": {str(t): sum(1 for x in dec if x <= t) for t in (60, 120, 150, 180, 240, 270)}}
    return out


def _r():
    with open(RESULTS) as fh:
        return json.load(fh)


def pc(k, n, ci=False):
    if not n:
        return "n/a"
    s = "%d/%d = %.0f%%" % (k, n, 100.0 * k / n)
    if ci:
        lo, hi = wilson(k, n)
        s += " [%.0f-%.0f]" % (100 * lo, 100 * hi)
    return s


def flag(n):
    return " (n<10, not reliable)" if n < 10 else ""


REFTXT = {"OPEN": "reference (a): the side's opening bid at 20-40 s", "FIFTY": "reference (b): 50c"}


def render():
    R = _r()
    L = ["# Do falls recover? A census of the 91 recorded windows (DESCRIPTIVE / SIMULATED; one night; no live "
         "parity)", "",
         "Book and public tape only; independent of every controller rule. %d windows (UP won %d, DOWN won %d). "
         "Prices in cents; EV in cents per share. Intervals are Wilson 95%%. Events from one window (two sides, five "
         "depths) are not independent, so every se and interval is too narrow; treat them as a lower bound on the "
         "uncertainty. Definitions are in the docstring of `reversals.py` and were fixed before the results were "
         "looked at. Pinned by `tests/test_l5_btc5m_ww_inventory_reversals.py`. **Nothing here is a fill or "
         "realized P&L.**" % (R["windows"], R["outcomes"][UP], R["outcomes"][DN]), "",
         "## 1. After a side falls D cents: does the other side become purchasable, does the fallen side win, or "
         "neither?", ""]
    for ref in ("OPEN", "FIFTY"):
        L += ["#### %s; all times pooled" % REFTXT[ref], "",
              "| fall D | events | mean fall price | other side maker-reachable at pair <= 1.00 | <= 0.98 | <= 0.96 "
              "[95%] | <= 0.90 | <= 0.80 | taker-reachable (fee incl.) <= 1.00 | taker <= 0.96 | fallen side wins "
              "[95%] | neither: no completion <= 1.00 and the side loses [95%] | seconds to maker recovery at 0.96: "
              "25% / median / 75% |", "|" + "---|" * 13]
        for d in DEPTHS:
            v = R["falls"]["%s|%d|ALL" % (ref, d)]
            n = v["n"]
            qt = v["recover_s_quartiles_96"]
            L.append("| %d | %d%s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                d, n, flag(n), "n/a" if not n else "%.0f" % v["mean_P"], pc(v["maker"]["100"], n),
                pc(v["maker"]["98"], n), pc(v["maker"]["96"], n, True), pc(v["maker"]["90"], n),
                pc(v["maker"]["80"], n), pc(v["taker"]["100"], n), pc(v["taker"]["96"], n), pc(v["win"], n, True),
                pc(v["neither"], n, True), "n/a" if not qt else "%.0f / %.0f / %.0f" % tuple(qt)))
        L += ["", "#### %s; by time left when the fall happened" % REFTXT[ref], "",
              "| fall D | time left | events | maker-reachable pair <= 0.96 | <= 0.90 | fallen side wins | neither |",
              "|---|---|---|---|---|---|---|"]
        for d in DEPTHS:
            for b, _lo, _hi in BUCKETS:
                v = R["falls"]["%s|%d|%s" % (ref, d, b)]
                n = v["n"]
                L.append("| %d | %s | %d%s | %s | %s | %s | %s |" % (
                    d, b, n, flag(n), pc(v["maker"]["96"], n, True), pc(v["maker"]["90"], n), pc(v["win"], n),
                    pc(v["neither"], n)))
        L.append("")
    L += ["## 2. Expected value of a maker bid resting D cents below the reference (cents per share)", "",
          "Break-even completion probability q* = P / (100 - X + P): the share of fills that must complete at pair X "
          "if every uncompleted share were lost in full. Hold to settlement breaks even when the side wins with "
          "probability P / 100. The 0.96 / 0.98 / 1.00 rules and HOLD were fixed in advance; the 0.90 and 0.80 "
          "columns were added after the first look (the owner's illustration completes far below 0.96) and are "
          "marked POST HOC.", ""]
    for ref in ("OPEN", "FIFTY"):
        for model in ("THROUGH", "OPTIMISTIC"):
            L += ["#### %s; fill model %s" % (REFTXT[ref], model), "",
                  "| D | time left at the fill | fills | mean price P | completed at pair <= 0.96 (observed q) | "
                  "break-even q* at 0.96 | side wins (observed) | break-even win rate for HOLD | EV complete at "
                  "0.96 (se) | EV complete at 0.98 (se) | EV complete at 1.00 (se) | EV HOLD to settlement (se) | "
                  "fills needed to tell the 0.96 EV from zero at 2 se | POST HOC: completed at <= 0.90 / EV (se) | "
                  "POST HOC: completed at <= 0.80 / EV (se) |", "|" + "---|" * 15]
            for d in DEPTHS:
                for b in ("ALL",) + (tuple(x[0] for x in BUCKETS) if model == "THROUGH" else ()):
                    v = R["adds"]["%s|%d|%s|%s" % (ref, d, b, model)]
                    n = v["n"]
                    if not n:
                        L.append("| %d | %s | 0 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |" % (d, b))
                        continue
                    P = v["mean_P"]
                    mu, _se, sd = v["ev96"]
                    need = "n/a" if abs(mu) < 1e-9 else "%d" % math.ceil(4 * sd * sd / (mu * mu))
                    L.append("| %d | %s | %d%s | %.0f | %s | %.0f%% | %s | %.0f%% | %+.1f (%.1f) | %+.1f (%.1f) | "
                             "%+.1f (%.1f) | %+.1f (%.1f) | %s | %s / %+.1f (%.1f) | %s / %+.1f (%.1f) |" % (
                                 d, b, n, flag(n), P, pc(v["done96"], n), 100 * P / (4 + P), pc(v["win"], n), P,
                                 v["ev96"][0], v["ev96"][1], v["ev98"][0], v["ev98"][1], v["ev100"][0],
                                 v["ev100"][1], v["hold"][0], v["hold"][1], need, pc(v["done90"], n), v["ev90"][0],
                                 v["ev90"][1], pc(v["done80"], n), v["ev80"][0], v["ev80"][1]))
            L.append("")
    o = R["oscillation"]
    n = R["windows"]
    L += ["## 3. Oscillation census (UP mid, per second)", "",
          "| alternating swings in the window | 0 (never moves that far) | 1 (one-way: moves and never retraces that "
          "far) | 2 | 3 | 4 or more | mean |", "|---|---|---|---|---|---|---|"]
    for k, name in (("s10", ">= 10c swings"), ("s20", ">= 20c swings")):
        L.append("| %s | %s | %s | %s | %s | %s | %.1f |" % (
            name, pc(o[k]["0"], n), pc(o[k]["1"], n), pc(o[k]["2"], n), pc(o[k]["3"], n), pc(o[k]["4"], n),
            o["mean_" + k]))
    L += ["", "One-way share (0 or 1 swing): >= 10c %s; >= 20c %s. Oscillating (2 or more): >= 10c %s; >= 20c %s." % (
        pc(o["s10"]["0"] + o["s10"]["1"], n), pc(o["s20"]["0"] + o["s20"]["1"], n),
        pc(n - o["s10"]["0"] - o["s10"]["1"], n), pc(n - o["s20"]["0"] - o["s20"]["1"], n)), "",
        "When the direction is decided = the last second the eventual loser's bid was >= 40c: quartiles %d / %d / %d "
        "s into the window." % tuple(o["decided_quartiles"]), "",
        "| decided by (s into the window) | 60 | 120 | 150 | 180 | 240 | 270 |", "|---|---|---|---|---|---|---|",
        "| windows | %s |" % " | ".join(pc(o["decided_by"][str(t)], n) for t in (60, 120, 150, 180, 240, 270))]
    with open(CONCLUSION) as fh:
        L += ["", fh.read().rstrip()]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    import recorded as REC
    root = os.environ.get("L5_OA2_DATA", "/tmp/claude-0/s/528723647497/scratchpad/calib_dl")
    cache = os.environ.get("L5_OA2_CACHE", "/tmp/claude-0/s/528723647497/scratchpad/oa2/rec.pkl")
    o = summarise(REC.complete(REC.load(root, cache)))
    with open(RESULTS, "w") as fh:
        json.dump(o, fh, indent=1, sort_keys=True)
    print("windows", o["windows"])
