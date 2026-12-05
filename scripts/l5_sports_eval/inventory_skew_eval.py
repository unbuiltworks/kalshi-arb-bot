#!/usr/bin/env python3
"""Tables for inventory_skew.py (5 Dec 2026). Research only, offline."""
import collections, json, os, pickle, statistics as stt, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import floor_policy_sim as F  # noqa: E402

D = pickle.load(open(sys.argv[1], "rb"))
by, pby, plans, meta = D["by"], D["pby"], D["plans"], D["meta"]
slugs = sorted(meta)
out = []
P = lambda *a: out.append(" ".join(str(x) for x in a))


def action(f):
    y, n, side, q = f["py_b"], f["pn_b"], f["side"], f["q"]
    ps = y if side == "YES" else n
    po = n if side == "YES" else y
    if abs(y - n) < F.QSTEP - 1e-9:
        return "OPEN" if y == 0 and n == 0 else "REOPEN"
    return "EXTEND" if ps > po else "COMPLETE"


def summ(pol, S):
    R = [by[pol][s] for s in S]
    cost = sum(r["cost"] for r in R)
    pnl = sum(r["pnl"] for r in R)
    A = collections.Counter()
    for s in S:
        st = meta[s]["settle"]
        for f in by[pol][s]["gfills"]:
            pay = st if f["side"] == "YES" else 1 - st
            A[action(f)] += f["q"] * (pay - f["px"])
            A["ct_" + action(f)] += f["q"]
    return dict(pnl=pnl, pair=sum(r["pair"] for r in R), resid=sum(r["resid"] for r in R),
                ct=sum(r["contracts"] for r in R), cost=cost, eff=pnl / cost if cost else 0.0,
                mk=sum(1 for r in R if r["contracts"] > 0), A=A)


def ctrl(pol, h, kind):
    k = (pol, h, kind)
    if k not in pby:
        return None
    vals, cts = [], []
    for sd, rs in pby[k].items():
        vals.append(sum(r["pnl"] for r in rs.values()))
        cts.append(sum(r["contracts"] for r in rs.values()))
    return vals, cts


pols = list(by)
P("# Inventory-skew replay (REPLAY, 218 settled tape markets; not P&L)")
P("")
P("## A. Policies, all markets and by half")
P("")
P("| Policy | Split | Markets traded | Contracts | Capital $ | Settled $ | Pair $ | Residual $ | Cap. eff. ($/$) | OPEN $ | REOPEN $ | EXTEND $ | COMPLETE $ |")
P("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for pol in pols:
    for h in ("ALL", "H1", "H2"):
        S = [s for s in slugs if h == "ALL" or meta[s]["half"] == h]
        x = summ(pol, S)
        A = x["A"]
        P(f"| {pol} | {h} | {x['mk']} | {x['ct']:.1f} | {x['cost']:.2f} | **{x['pnl']:+.2f}** | {x['pair']:+.2f} | {x['resid']:+.2f} | {x['eff']:+.4f} | "
          f"{A['OPEN']:+.2f} ({A['ct_OPEN']:.0f}) | {A['REOPEN']:+.2f} ({A['ct_REOPEN']:.0f}) | {A['EXTEND']:+.2f} ({A['ct_EXTEND']:.0f}) | {A['COMPLETE']:+.2f} ({A['ct_COMPLETE']:.0f}) |")
P("")
P("## B. Candidate vs parent vs matched random controls (per half; 'beats' = share of control seeds the candidate is above)")
P("")
P("| Candidate | Half | Δ settled vs parent $ | Δ contracts | EQV ctrl Δ mean (beats) | PXM ctrl Δ mean (beats) | OPM ctrl Δ mean (beats) | Cand. eff. | Parent eff. |")
P("|---|---|---|---|---|---|---|---|---|")
res = {}
for pol in pols:
    par = pol.split("+")[0]
    if pol == par:
        continue
    for h in ("H1", "H2"):
        S = [s for s in slugs if meta[s]["half"] == h]
        c, p = summ(pol, S), summ(par, S)
        d = c["pnl"] - p["pnl"]
        cells = []
        for kind in ("EQV", "PXM", "OPM"):
            cc = ctrl(pol, h, kind)
            if cc is None:
                cells.append("n/a"); continue
            vals, cts = cc
            dv = [v - p["pnl"] for v in vals]
            beats = sum(1 for v in vals if c["pnl"] > v) / len(vals)
            cells.append(f"{stt.mean(dv):+.2f} [ct {stt.mean(cts):.0f}] ({100*beats:.0f}%)")
            res[(pol, h, kind)] = beats
        P(f"| {pol} | {h} | **{d:+.2f}** | {c['ct']-p['ct']:+.1f} | " + " | ".join(cells) + f" | {c['eff']:+.4f} | {p['eff']:+.4f} |")
P("")
# by sport family for the candidates
P("## C. By sport (Δ settled vs parent, $; markets)")
P("")
sports = sorted({meta[s]["sport"] for s in slugs})
P("| Candidate | " + " | ".join(sports) + " |")
P("|---|" + "---|" * len(sports))
for pol in pols:
    par = pol.split("+")[0]
    if pol == par:
        continue
    row = []
    for sp in sports:
        S = [s for s in slugs if meta[s]["sport"] == sp]
        row.append(f"{summ(pol, S)['pnl'] - summ(par, S)['pnl']:+.2f} ({len(S)})")
    P(f"| {pol} | " + " | ".join(row) + " |")
P("")
# market-clustered paired t of candidate - parent by half
P("## D. Market-clustered paired difference (candidate − parent), t-stat")
P("")
P("| Candidate | ALL Δ (t) | H1 Δ (t) | H2 Δ (t) | markets better / worse |")
P("|---|---|---|---|---|")
for pol in pols:
    par = pol.split("+")[0]
    if pol == par:
        continue
    cells = []
    for h in ("ALL", "H1", "H2"):
        S = [s for s in slugs if h == "ALL" or meta[s]["half"] == h]
        d = [by[pol][s]["pnl"] - by[par][s]["pnl"] for s in S]
        sd = stt.pstdev(d) if len(d) > 1 else 0
        t = (stt.mean(d) / (sd / len(d) ** 0.5)) if sd > 0 else 0
        cells.append(f"{sum(d):+.2f} ({t:+.2f})")
    d = [by[pol][s]["pnl"] - by[par][s]["pnl"] for s in slugs]
    cells.append(f"{sum(1 for x in d if x > 1e-9)} / {sum(1 for x in d if x < -1e-9)}")
    P(f"| {pol} | " + " | ".join(cells) + " |")
P("")
open(sys.argv[2], "w").write("\n".join(out) + "\n")
json.dump({str(k): v for k, v in res.items()}, open(sys.argv[2].replace(".md", "_beats.json"), "w"))
print("\n".join(out))
