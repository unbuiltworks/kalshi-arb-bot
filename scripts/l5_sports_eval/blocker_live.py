#!/usr/bin/env python3
"""Sports economic-blocker attribution on LIVE fills (5 Dec 2026). Research only.

Inputs: the 1,234 bot FILL rows of pmus-spring-l5-probe, 14-30 Nov
(origin/analysis/sports-one-sided-20261201: fills.json, events.jsonl.gz) and the
public venue settlementPx of all 244 markets (keyless GET .../bbo, fetched
5 Dec; live_public_settlement_px.json). No market is excluded.

Exact additive identity: settled P&L (before fees/rewards) = sum over fills of
qty * (payout_side - px), payout_side = settle (YES) or 1 - settle (NO).
Fees on these fills were $0 (maker; MORNING_REPORT_20261202 s.4).

Action of a fill (inventory BEFORE the fill):
  OPEN     market flat at zero -> first fill
  REOPEN   balanced non-zero inventory -> starts a new imbalance
  EXTEND   fill on the heavier side
  COMPLETE fill on the lighter side, up to the deficit (the excess is FLIP)
"""
import collections, gzip, json, math, os, sys, datetime as dt
from statistics import mean

OS, SETTLE, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
fills = json.load(open(os.path.join(OS, "fills.json")))
st = {k: float(v["settlementPx"]) for k, v in json.load(open(SETTLE))["markets"].items()}
ev = {}
for ln in gzip.open(os.path.join(OS, "events.jsonl.gz"), "rt"):
    d = json.loads(ln)
    q = []
    for e in d["events"]:
        try:
            b, a = float(e["bid"]), float(e["ask"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 < b < a < 1:
            q.append((ts(e["t"]) if False else dt.datetime.fromisoformat(e["t"]).timestamp(), b, a))
    q.sort()
    ev[d["slug"]] = q

def T(s): return dt.datetime.fromisoformat(s).timestamp()

FAM = {}
for k in ("atp", "atpdb", "wta", "wtadb", "itfme", "itfwo", "utr", "atpcq"): FAM[k] = "tennis"
for k in ("setkameua", "setkamecz", "setkamemd", "setkawoua", "wtt"): FAM[k] = "table-tennis"
for k in ("cs2", "dota2", "lol", "valorant"): FAM[k] = "esports"
for k in ("lal", "sea", "engnl", "ligaf", "epl", "ucl"): FAM[k] = "soccer"
for k in ("cfb",): FAM[k] = "CFB"
for k in ("nba", "nhl", "nfl", "cbb", "acb"): FAM[k] = "US-major/bball"
def fam(slug): return FAM.get(slug.split("-")[1], "other")
def era(t): return "A" if t < "2026-11-17T23:30" else "B" if t < "2026-11-22T01:00" else "C"

def quote_at(slug, t, after=0.0):
    q = ev.get(slug)
    if not q: return None
    tt = t + after
    lo, hi = 0, len(q)
    while lo < hi:
        m = (lo + hi) // 2
        if q[m][0] <= tt: lo = m + 1
        else: hi = m
    if lo == 0: return None
    r = q[lo - 1]
    if after == 0 and t - r[0] > 120: return None
    if after > 0 and q[-1][0] < tt: return None   # censored
    return r

M = collections.defaultdict(list)
for f in sorted(fills, key=lambda j: j["t"]): M[f["slug"]].append(f)
rows = []   # per fill-part
mk = {}
for s, L in M.items():
    S = st[s]
    y = n = 0.0; cy = cn = 0.0
    cyc = 0
    first_side_seen = set()
    for f in L:
        side, px, q = f["side"], float(f["px"]), float(f["qty"])
        pay = S if side == "YES" else 1 - S
        ps = y if side == "YES" else n
        po = n if side == "YES" else y
        parts = []
        if y == 0 and n == 0:
            parts.append(("OPEN", q)); cyc += 1
        elif abs(y - n) < 1e-9:
            parts.append(("REOPEN", q)); cyc += 1
        elif ps > po:
            parts.append(("EXTEND", q))
        else:
            d = po - ps
            parts.append(("COMPLETE", min(q, d)))
            if q > d + 1e-9: parts.append(("FLIP", q - d))
        qa = quote_at(s, T(f["t"]))
        mo = {}
        for h in (30, 300, 1800):
            r = quote_at(s, T(f["t"]), h)
            if r is not None:
                mid = (r[1] + r[2]) / 2
                mo[h] = (mid if side == "YES" else 1 - mid) - px
        for a, qq in parts:
            rows.append(dict(slug=s, fam=fam(s), sport=s.split("-")[1], era=era(f["t"]),
                             phase=f.get("phase") or "untagged", act=a, side=side, px=px, q=qq,
                             val=qq * (pay - px), cost=qq * px, first_side=side not in first_side_seen,
                             spread=(qa[2] - qa[1]) if qa else None, mo=mo, t=f["t"], cyc=cyc,
                             settle=S))
        first_side_seen.add(side)
        if side == "YES": y += q; cy += q * px
        else: n += q; cn += q * px
    m_ = min(y, n)
    pair = m_ * (1 - (cy / y if y else 0) - (cn / n if n else 0)) if m_ > 0 else 0.0
    tot = y * S + n * (1 - S) - cy - cn
    mk[s] = dict(fam=fam(s), sport=s.split("-")[1], era=era(L[0]["t"]), y=y, n=n, cost=cy + cn,
                 pair=pair, resid=tot - pair, pnl=tot, one_sided=(m_ == 0), cycles=cyc,
                 nfills=len(L), settle=S, contracts=y + n,
                 open_side=L[0]["side"], open_px=float(L[0]["px"]),
                 open_won=(S == 1) == (L[0]["side"] == "YES"))

out = []
P = lambda *a: out.append(" ".join(str(x) for x in a))
tot = sum(r["val"] for r in rows)
P("# Live sports fills: economic-blocker attribution (all 244 markets, public settlement)")
P("")
P(f"fills {len(fills)}  markets {len(mk)}  contracts {sum(m['contracts'] for m in mk.values()):.2f}  "
  f"capital (buy cost) ${sum(m['cost'] for m in mk.values()):.2f}")
P(f"settled P&L (sum of fill values) ${tot:.2f}  = pair ${sum(m['pair'] for m in mk.values()):.2f} + residual ${sum(m['resid'] for m in mk.values()):.2f}")
P(f"capital efficiency ${tot/sum(m['cost'] for m in mk.values()):+.4f} per $ deployed")
P("")

def tab(key, R, title, extra=True):
    P(f"## {title}")
    P("")
    P("| group | fill-parts | contracts | cost $ | value $ | c/ct | win% | implied% | mo30 c | mo300 c | n(mo300) |")
    P("|---|---|---|---|---|---|---|---|---|---|---|")
    G = collections.defaultdict(list)
    for r in R: G[key(r)].append(r)
    for g in sorted(G, key=lambda g: sum(r["val"] for r in G[g])):
        X = G[g]; c = sum(r["q"] for r in X); v = sum(r["val"] for r in X); co = sum(r["cost"] for r in X)
        win = sum(r["q"] for r in X if (r["settle"] == 1) == (r["side"] == "YES")) / c
        imp = co / c
        m3 = [r["mo"][30] for r in X if 30 in r["mo"]]; m30 = [r["mo"][300] for r in X if 300 in r["mo"]]
        P(f"| {g} | {len(X)} | {c:.1f} | {co:.2f} | **{v:+.2f}** | {100*v/c:+.1f} | {100*win:.0f} | {100*imp:.0f} | "
          f"{(100*mean(m3)) if m3 else float('nan'):+.2f} | {(100*mean(m30)) if m30 else float('nan'):+.2f} | {len(m30)} |")
    P("")

tab(lambda r: r["act"], rows, "By action (exact; sums to the settled total)")
tab(lambda r: (r["act"], r["era"]), rows, "Action x era")
tab(lambda r: "first fill on side" if r["first_side"] else "later", rows, "First fill on a side vs later (guard-report category)")
tab(lambda r: (r["act"] if r["act"] in ("OPEN", "REOPEN") else "other", r["fam"]), rows, "Opening legs by family")
tab(lambda r: r["fam"], rows, "All fills by family")
tab(lambda r: (r["act"] if r["act"] in ("OPEN", "REOPEN") else "other", r["phase"]), [r for r in rows if r["era"] == "C"], "Era C by phase")
def pb(p): return "<0.20" if p < .2 else "0.20-0.35" if p < .35 else "0.35-0.50" if p < .5 else "0.50-0.65" if p < .65 else "0.65-0.80" if p < .8 else ">=0.80"
tab(lambda r: (r["act"] if r["act"] in ("OPEN", "REOPEN") else "other", pb(r["px"])), rows, "Opening legs by entry price")
def sb(r):
    if r["spread"] is None: return "spread n/a"
    return "spread <=0.01" if r["spread"] <= 0.0101 else "spread 0.02" if r["spread"] <= 0.0201 else "spread 0.03-0.05" if r["spread"] <= 0.0501 else "spread >0.05"
tab(lambda r: (r["act"] if r["act"] in ("OPEN", "REOPEN") else "other", sb(r)), rows, "Opening legs by spread at fill (event series)")
def qb(q): return "q<=1" if q <= 1 else "1<q<=3" if q <= 3 else "q>3"
tab(lambda r: (r["act"], qb(r["q"])), rows, "Action x fill size")

# market-level
P("## Market level")
P("")
P("| group | markets | contracts | cost $ | pair $ | residual $ | settled $ | $/mkt | cap. eff. |")
P("|---|---|---|---|---|---|---|---|---|")
def mt(key, title):
    G = collections.defaultdict(list)
    for s, m in mk.items(): G[key(m)].append(m)
    for g in sorted(G, key=lambda g: sum(m["pnl"] for m in G[g])):
        X = G[g]
        P(f"| {title}: {g} | {len(X)} | {sum(m['contracts'] for m in X):.0f} | {sum(m['cost'] for m in X):.2f} | "
          f"{sum(m['pair'] for m in X):+.2f} | {sum(m['resid'] for m in X):+.2f} | **{sum(m['pnl'] for m in X):+.2f}** | "
          f"{sum(m['pnl'] for m in X)/len(X):+.3f} | {sum(m['pnl'] for m in X)/sum(m['cost'] for m in X):+.3f} |")
mt(lambda m: "one-sided" if m["one_sided"] else ("ended flat" if abs(m["y"] - m["n"]) < 1e-9 else "two-way, residual"), "shape")
mt(lambda m: m["era"], "era")
mt(lambda m: m["fam"], "family")
mt(lambda m: "opening leg WON" if m["open_won"] else "opening leg LOST", "open outcome")
P("")
# implied vs realized win rate of the opening leg
o = [m for m in mk.values()]
w = sum(1 for m in o if m["open_won"]); imp = sum(m["open_px"] for m in o)
P(f"Opening leg won {w}/{len(o)} markets; implied by its own price {imp:.1f} (z = {(w-imp)/math.sqrt(sum(m['open_px']*(1-m['open_px']) for m in o)):+.2f}).")
for e in "ABC":
    oe = [m for m in o if m["era"] == e]
    if oe:
        w = sum(1 for m in oe if m["open_won"]); imp = sum(m["open_px"] for m in oe)
        P(f"  era {e}: won {w}/{len(oe)}, implied {imp:.1f}, z {(w-imp)/math.sqrt(sum(m['open_px']*(1-m['open_px']) for m in oe)):+.2f}")
P("")
# open legs: residual-conditional
json.dump(dict(rows=rows, mk=mk), open(os.path.join(os.path.dirname(OUT), "live_attribution.json"), "w"))
open(OUT, "w").write("\n".join(out) + "\n")
print("\n".join(out))
