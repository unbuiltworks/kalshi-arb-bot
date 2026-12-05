#!/usr/bin/env python3
"""BTC5m: queue position of OUR maker fills (5 Dec 2026). Research only, offline.

Inputs
  fills.pkl   our lane fills (131 windows): slug, t, side, p, q, oid, won, m_fill, m30, m60
              (m* = mid of the filled side at fill / +30 s / +60 s), t_place, cmp, ext
  steps.csv.gz the lane's step log (~7 s): touch bid/ask and DISPLAYED touch size
              bid_shares/ask_shares, the orders placed at each step (oid) and fills seen.

There is NO BTC5m trade or depth tape on the recorder (its book/trade rows are BTC15m and
sports only; l5-btc5m-public-recorder logs touch prices only). Everything here is the
STEP-LEVEL PROXY:
  our level   UP bought at p rests on the YES bid at p; DOWN bought at p rests on the YES ask
              at 1 - p (the venue's single binary book).
  placement   IMPROVE  our price is inside the spread (we are the new touch, queue ahead 0)
              TOUCH    our price equals the touch: queue ahead ~ displayed touch size at the
                       placement step (we join the back); ratio = queue ahead / our size
              BEHIND   our price is behind the touch (queue ahead not displayed)
  fill time   the first step at/after the fill (same step that reports it, <= ~7 s later):
              EMPTIED  the touch on our side is now worse than our price (level consumed)
              SURVIVED the touch on our side is still at our price
              THROUGH  the touch on our side is now better than our price (the book moved
                       our way: a fill at a level that is no longer the touch)
Values per share: markout60 = m60 - p (MARKOUT, not P&L); settled = won - p (venue outcome).
CIs: 90% bootstrap over windows (window-clustered), 4000 draws.
"""
import collections, csv, gzip, json, math, pickle, random, sys

fills_pkl, steps_gz, out_md, out_json = sys.argv[1:5]
F = pickle.load(open(fills_pkl, "rb"))
S = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(steps_gz, "rt")):
    try:
        r["t"] = float(r["t"]); r["bid"] = float(r["bid"]); r["ask"] = float(r["ask"])
        r["bs"] = float(r["bid_shares"] or "nan"); r["as"] = float(r["ask_shares"] or "nan")
    except ValueError:
        continue
    S[r["slug"]].append(r)
placed = {}
for s, L in S.items():
    L.sort(key=lambda r: r["t"])
    for k, r in enumerate(L):
        try:
            P = json.loads(r["placed"] or "[]")
        except ValueError:
            P = []
        for side, px, q, oid in P:
            placed[oid] = (s, k, side, float(px), float(q))
filled_oids = {f["oid"] for f in F}
E = 1e-9


def level(side, p, r):
    """(touch price on our side in OUR side's terms, displayed touch size)"""
    if side == "UP":
        return r["bid"], r["bs"]
    return round(1 - r["ask"], 6), r["as"]


def place_class(side, p, q, r):
    tp, sz = level(side, p, r)
    if p > tp + E:
        return "IMPROVE", 0.0
    if abs(p - tp) < E:
        return "TOUCH", (sz / q if q > 0 and sz == sz else float("nan"))
    return "BEHIND", float("nan")


def fill_class(side, p, r):
    tp, _ = level(side, p, r)
    if tp < p - E:
        return "EMPTIED"
    if abs(tp - p) < E:
        return "SURVIVED"
    return "THROUGH"


def qbucket(cls, ratio):
    if cls != "TOUCH":
        return cls
    if ratio != ratio:
        return "TOUCH ?"
    return "TOUCH ahead<=50x" if ratio <= 50 else "TOUCH ahead 50-500x" if ratio <= 500 else "TOUCH ahead>500x"


rows = []
for f in F:
    s = f["slug"]
    L = S.get(s)
    if not L or f["oid"] not in placed:
        continue
    _, k, side, px, q = placed[f["oid"]]
    pc, ratio = place_class(side, px, q, L[k])
    j = next((i for i, r in enumerate(L) if r["t"] >= f["t"] - 1e-6), None)
    if j is None:
        continue
    fc = fill_class(f["side"], f["p"], L[j])
    rows.append(dict(slug=s, day=s[18:28], side=f["side"], p=f["p"], q=f["q"], pc=pc, qb=qbucket(pc, ratio),
                     ratio=ratio, fc=fc, mo60=(f["m60"] - f["p"]) if f.get("m60") is not None else None,
                     mo30=(f["m30"] - f["p"]) if f.get("m30") is not None else None,
                     settled=(1.0 if f["won"] else 0.0) - f["p"], cmp=f["cmp"], ext=f["ext"],
                     gap=L[j]["t"] - f["t"]))
# placements -> P(fill)
prow = []
for oid, (s, k, side, px, q) in placed.items():
    pc, ratio = place_class(side, px, q, S[s][k])
    prow.append(dict(slug=s, day=s[18:28], qb=qbucket(pc, ratio), pc=pc, filled=oid in filled_oids, ratio=ratio))

rng = random.Random(5)


def wstat(R, key):
    R = [r for r in R if r[key] is not None]
    if not R:
        return None
    W = collections.defaultdict(lambda: [0.0, 0.0])
    for r in R:
        W[r["slug"]][0] += r["q"] * r[key]; W[r["slug"]][1] += r["q"]
    ws = list(W.values())
    est = sum(a for a, _ in ws) / sum(b for _, b in ws)
    bs = []
    for _ in range(4000):
        smp = [ws[rng.randrange(len(ws))] for _ in ws]
        den = sum(b for _, b in smp)
        if den > 0:
            bs.append(sum(a for a, _ in smp) / den)
    bs.sort()
    return est, bs[int(.05 * len(bs))], bs[int(.95 * len(bs))], len(R), len(ws)


def fmt(x):
    if x is None:
        return "n/a | | "
    e, lo, hi, n, w = x
    return f"{100*e:+.2f} | [{100*lo:+.2f}, {100*hi:+.2f}] | {n}/{w}"


out = []
P = out.append
P("# BTC5m: queue position of our maker fills (STEP-LEVEL PROXY; markouts are not P&L)")
P("")
P(f"fills in file {len(F)}; classified {len(rows)} (placement step found by order id); placements {len(prow)}; "
  f"windows {len({r['slug'] for r in rows})}. Fill-time book: median {sorted(r['gap'] for r in rows)[len(rows)//2]:.1f} s after the fill.")
P("")
summary = {}
for title, key in (("Fill-time class (did our level empty?)", "fc"), ("Placement class (queue ahead / our size)", "qb")):
    for sub, filt in (("ALL days", lambda r: True), ("4 Dec", lambda r: r["day"] == "2026-12-04"),
                      ("5 Dec", lambda r: r["day"] == "2026-12-05")):
        R = [r for r in rows if filt(r)]
        P(f"## {title} — {sub}")
        P("")
        P("| class | fills | contracts | markout60 c/share | 90% CI | n/windows | settled c/share | 90% CI | n/windows |")
        P("|---|---|---|---|---|---|---|---|---|")
        for c in sorted({r[key] for r in R}):
            X = [r for r in R if r[key] == c]
            a, b = wstat(X, "mo60"), wstat(X, "settled")
            P(f"| {c} | {len(X)} | {sum(r['q'] for r in X):.2f} | {fmt(a)} | {fmt(b)} |")
            summary[(title, sub, c)] = dict(fills=len(X), mo60=a, settled=b)
        P("")
# P(fill) by placement class
P("## P(fill) per placed order, by placement class")
P("")
P("| class | placed | filled | P(fill) | 4 Dec | 5 Dec |")
P("|---|---|---|---|---|---|")
for c in sorted({r["qb"] for r in prow}):
    X = [r for r in prow if r["qb"] == c]
    d4 = [r for r in X if r["day"] == "2026-12-04"]; d5 = [r for r in X if r["day"] == "2026-12-05"]
    pf = lambda Y: (sum(r["filled"] for r in Y) / len(Y)) if Y else float("nan")
    P(f"| {c} | {len(X)} | {sum(r['filled'] for r in X)} | {pf(X):.3f} | {pf(d4):.3f} ({len(d4)}) | {pf(d5):.3f} ({len(d5)}) |")
    summary[("pfill", c)] = dict(placed=len(X), pfill=pf(X))
P("")
# predictive test: placement observable -> fill class / value, train 4 Dec, test 5 Dec
P("## Does a placement-time observable predict the good class? (train 4 Dec, test 5 Dec)")
P("")


def auc(pos, neg):
    if not pos or not neg:
        return float("nan")
    n = 0.0
    for a in pos:
        for b in neg:
            n += 1.0 if a > b else 0.5 if a == b else 0.0
    return n / (len(pos) * len(neg))


for day in ("2026-12-04", "2026-12-05"):
    T = [r for r in rows if r["day"] == day and r["pc"] == "TOUCH" and r["ratio"] == r["ratio"]]
    pos = [-math.log1p(r["ratio"]) for r in T if r["fc"] != "EMPTIED"]
    neg = [-math.log1p(r["ratio"]) for r in T if r["fc"] == "EMPTIED"]
    P(f"- {day}: TOUCH fills {len(T)}; AUC(smaller queue ahead -> level NOT emptied) = {auc(pos, neg):.3f}")
for day in ("2026-12-04", "2026-12-05"):
    T = [r for r in rows if r["day"] == day and r["mo60"] is not None]
    pos = [r["mo60"] for r in T if r["fc"] != "EMPTIED"]
    neg = [r["mo60"] for r in T if r["fc"] == "EMPTIED"]
    P(f"- {day}: fill-time class separates markout60: not-emptied {100*sum(pos)/max(1,len(pos)):+.2f} c (n {len(pos)}) vs emptied {100*sum(neg)/max(1,len(neg)):+.2f} c (n {len(neg)})")
# rule: placement classes ranked on 4 Dec by settled value; does ranking hold on 5 Dec?
P("")
P("| placement class | 4 Dec settled c/share (n) | 5 Dec settled c/share (n) | 4 Dec mo60 | 5 Dec mo60 |")
P("|---|---|---|---|---|")
for c in sorted({r["qb"] for r in rows}):
    cells = []
    for key in ("settled", "mo60"):
        for day in ("2026-12-04", "2026-12-05"):
            X = [r for r in rows if r["qb"] == c and r["day"] == day and r[key] is not None]
            v = sum(r["q"] * r[key] for r in X) / sum(r["q"] for r in X) if X else float("nan")
            cells.append(f"{100*v:+.2f} ({len(X)})")
    P(f"| {c} | {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} |")
P("")
open(out_md, "w").write("\n".join(out) + "\n")
json.dump({"rows": rows, "summary": {" | ".join(map(str, k)): v for k, v in summary.items()}}, open(out_json, "w"))
print("\n".join(out))
