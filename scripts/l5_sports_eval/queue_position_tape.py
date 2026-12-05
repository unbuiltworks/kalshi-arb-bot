#!/usr/bin/env python3
"""Queue-position fill model on the read-only recorder's Railway-log tape (5 Dec 2026).
Research only, offline. MARKOUTS ARE NOT P&L; settled values use the public final price.

Inputs (extracted from pmus-ws-evidence-recorder deploy logs, 18:00Z on):
  status.jsonl   touch price + DISPLAYED touch size for the ~8-12 markets the recorder
                 prints in PMUS_WS_STATUS every 5 s (top/eligible/spring_watch rows)
  trades dumps   PMUS_TRADE_ROWS: px, qty, taker dir, bid/ask at trade (every print)
  public_bbo     keyless /bbo per market: settlementPx when resolved

Hypothetical order: 1 share bought at the touch on each side (YES bid at the bid; NO bid =
YES offer at the ask), placed at a status snapshot (one per market per side per 30 s).
  BACK   joins behind the displayed touch size Q (no credit for cancels ahead: a
         PESSIMISTIC queue; a real order also advances on cancels)
  FRONT  Q = 0 (first in queue: an UPPER bound, e.g. a level we created or held early)
Filled when taker volume AT our price since placement exceeds Q (+ our 1 share), or a taker
trade goes THROUGH our price (sweep). Order abandoned when the touch moves >= 2 ticks away
from it (the lane would reprice), or after 300 s. If the level disappears with no trade at
or through it (cancels), Q resets to 0 (we are now the level).
Fill-time class: EMPTIED = filled by a sweep, or the next print within 15 s shows our level
gone; else SURVIVED. Edge per share at fill: +60 s mid - price (our side). Settled: outcome -
price. CIs: 90% bootstrap over markets.
"""
import bisect, collections, datetime as dt, json, math, random, sys

status_fn, bbo_fn, out_md, out_json = sys.argv[1:5]
trade_fns = sys.argv[5:]
E = 1e-9


def ts(s):
    s = s.rstrip("Z").replace("+00:00", "")
    if "." in s:
        a, b = s.split("."); s = a + "." + b[:6]
    return dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp()


def fam(s):
    if s.startswith("cpc-btc"):
        return "BTC15m"
    if s.startswith("tsc-") or s.startswith("astatc-"):
        return "TT props"
    lg = s.split("-")[1]
    return "table tennis" if lg.startswith("setka") or lg == "wtt" else "tennis"


ST = collections.defaultdict(list)
for ln in open(status_fn):
    d = json.loads(ln)
    try:
        b, a, bq, aq = float(d["bid"]), float(d["ask"]), float(d["bq"]), float(d["aq"])
    except (TypeError, ValueError):
        continue
    if 0 < b < a < 1:
        ST[d["slug"]].append((ts(d["t"]), b, a, bq, aq))
TR = {}
for fn in trade_fns:
    for x in json.load(open(fn))["deploy"]:
        m = x["message"]
        if not m.startswith("PMUS_TRADE_ROWS"):
            continue
        try:
            j = json.loads(m.split(" ", 1)[1])
        except Exception:
            continue
        for s, rr in j["markets"].items():
            for r in rr:
                TR[(s, r["trade_time"], r["px"], r["qty"], r["dir"])] = r
T = collections.defaultdict(list)
for (s, tt, px, q, d), r in TR.items():
    try:
        b, a = float(r["bid_at_trade"]), float(r["ask_at_trade"])
    except (TypeError, ValueError, KeyError):
        b = a = float("nan")
    T[s].append((ts(tt), float(px), float(q), d, b, a))
for s in T:
    T[s].sort()
for s in ST:
    ST[s].sort()
bbo = json.load(open(bbo_fn))["markets"] if bbo_fn != "-" else {}
SET = {}
for s, v in bbo.items():
    try:
        if v.get("state") == "MARKET_STATE_EXPIRED" and v.get("settlementPx") is not None:
            SET[s] = float(v["settlementPx"])
    except (TypeError, ValueError):
        pass

# quote path for markouts: status snapshots + trade-time quotes
QP = {}
for s in set(ST) | set(T):
    q = [(t, b, a) for t, b, a, _, _ in ST.get(s, [])] + \
        [(t, b, a) for t, _, _, _, b, a in T.get(s, []) if 0 < b < a < 1]
    q.sort()
    QP[s] = ([x[0] for x in q], q)


def mid_at(s, t):
    tt, q = QP[s]
    k = bisect.bisect_right(tt, t) - 1
    if k < 0 or tt[-1] < t:
        return None
    return (q[k][1] + q[k][2]) / 2


rows = []
for s, L in ST.items():
    tick = 0.01
    TT = [x[0] for x in T.get(s, [])]
    SS = [x[0] for x in L]
    last_place = {"YES": -1e18, "NO": -1e18}
    for (t0, b, a, bq, aq) in L:
        for side in ("YES", "NO"):
            if t0 - last_place[side] < 30:
                continue
            last_place[side] = t0
            px_book = b if side == "YES" else a          # our level, in YES-book terms
            Qdisp = bq if side == "YES" else aq
            # recent taker volume at the touch in the last 60 s (placement observable)
            k0 = bisect.bisect_left(TT, t0 - 60); k1 = bisect.bisect_right(TT, t0)
            vol60 = sum(x[2] for x in T[s][k0:k1] if abs(x[1] - px_book) < E and
                        ((x[3] == "sell") if side == "YES" else (x[3] == "buy"))) if s in T else 0.0
            for qc, Q0 in (("BACK", Qdisp), ("FRONT", 0.0)):
                Q = Q0
                fill_t = None; sweep = False
                ks = bisect.bisect_right(TT, t0)
                ss = bisect.bisect_right(SS, t0)
                tend = t0 + 300
                # walk trades and snapshots in time order
                trades = T.get(s, [])[ks:]
                snaps = L[ss:]
                i = j = 0
                abandoned = False
                while True:
                    tn_t = trades[i][0] if i < len(trades) else 1e18
                    tn_s = snaps[j][0] if j < len(snaps) else 1e18
                    if min(tn_t, tn_s) > tend:
                        break
                    if tn_t <= tn_s:
                        tt_, px, qq, d, _, _ = trades[i]; i += 1
                        if side == "YES" and d == "sell":
                            if px < px_book - E:
                                fill_t, sweep = tt_, True; break
                            if abs(px - px_book) < E:
                                Q -= qq
                                if Q < -1 + E:
                                    fill_t = tt_; break
                        if side == "NO" and d == "buy":
                            if px > px_book + E:
                                fill_t, sweep = tt_, True; break
                            if abs(px - px_book) < E:
                                Q -= qq
                                if Q < -1 + E:
                                    fill_t = tt_; break
                    else:
                        _, b2, a2, bq2, aq2 = snaps[j]; j += 1
                        lvl = b2 if side == "YES" else a2
                        away = (lvl - px_book) if side == "YES" else (px_book - lvl)
                        if away >= 2 * tick - E:
                            abandoned = True; break
                        if away < -E:
                            Q = 0.0          # our level is no longer displayed: we are the level
                if fill_t is None:
                    rows.append(dict(slug=s, fam=fam(s), t0=t0, side=side, qc=qc, Q=Q0, vol60=vol60,
                                     filled=False, abandoned=abandoned))
                    continue
                # fill-time class
                emptied = sweep
                if not emptied:
                    k = bisect.bisect_right(TT, fill_t + 1e-6)
                    if k < len(TT) and TT[k] - fill_t <= 15:
                        nb, na = T[s][k][4], T[s][k][5]
                        if side == "YES" and nb == nb and nb < px_book - E:
                            emptied = True
                        if side == "NO" and na == na and na > px_book + E:
                            emptied = True
                    k2 = bisect.bisect_right(SS, fill_t)
                    if not emptied and k2 < len(L) and L[k2][0] - fill_t <= 15:
                        nb, na = L[k2][1], L[k2][2]
                        if (side == "YES" and nb < px_book - E) or (side == "NO" and na > px_book + E):
                            emptied = True
                our_px = px_book if side == "YES" else 1 - px_book
                m60 = mid_at(s, fill_t + 60)
                edge = None if m60 is None else ((m60 if side == "YES" else 1 - m60) - our_px)
                st = SET.get(s)
                settled = None if st is None else ((st if side == "YES" else 1 - st) - our_px)
                rows.append(dict(slug=s, fam=fam(s), t0=t0, side=side, qc=qc, Q=Q0, vol60=vol60, filled=True,
                                 wait=fill_t - t0, fc="EMPTIED" if emptied else "SURVIVED",
                                 edge=edge, settled=settled, px=our_px))

rng = random.Random(3)


def boot(R, key):
    R = [r for r in R if r.get(key) is not None]
    if len(R) < 3:
        return None
    G = collections.defaultdict(list)
    for r in R:
        G[r["slug"]].append(r[key])
    gs = list(G.values())
    est = sum(sum(g) for g in gs) / sum(len(g) for g in gs)
    bs = []
    for _ in range(3000):
        smp = [gs[rng.randrange(len(gs))] for _ in gs]
        bs.append(sum(sum(g) for g in smp) / sum(len(g) for g in smp))
    bs.sort()
    return est, bs[150], bs[2850], len(R), len(gs)


def f(x):
    return "n/a" if x is None else f"{100*x[0]:+.2f} [{100*x[1]:+.2f}, {100*x[2]:+.2f}] (n {x[3]}, mk {x[4]})"


out = []
P = out.append
span = (min(r["t0"] for r in rows), max(r["t0"] for r in rows))
cut = (span[0] + span[1]) / 2
P("# Queue-position fill model on the recorder tape (hypothetical 1-share maker orders; MARKOUTS ARE NOT P&L)")
P("")
P(f"placements {len(rows)//2} x 2 queue classes; markets {len({r['slug'] for r in rows})}; "
  f"{dt.datetime.fromtimestamp(span[0], dt.timezone.utc):%H:%M}–{dt.datetime.fromtimestamp(span[1], dt.timezone.utc):%H:%M}Z; "
  f"time split at {dt.datetime.fromtimestamp(cut, dt.timezone.utc):%H:%M}Z; settled markets {len(SET)}")
P("")
P("## Deliverable: (family, queue class) -> P(fill within 300 s), fill-time edge per share (+60 s markout), settled value per share")
P("")
P("| family | queue class | placements | P(fill) | median wait s | share EMPTIED | edge60 c/share [90% CI] | settled c/share [90% CI] |")
P("|---|---|---|---|---|---|---|---|")
table = {}
for fm in sorted({r["fam"] for r in rows}):
    for qc in ("FRONT", "BACK"):
        X = [r for r in rows if r["fam"] == fm and r["qc"] == qc]
        Fl = [r for r in X if r["filled"]]
        if not X:
            continue
        pf = len(Fl) / len(X)
        w = sorted(r["wait"] for r in Fl)
        e, sv = boot(Fl, "edge"), boot(Fl, "settled")
        emp = sum(r["fc"] == "EMPTIED" for r in Fl) / len(Fl) if Fl else float("nan")
        P(f"| {fm} | {qc} | {len(X)} | {pf:.3f} | {w[len(w)//2] if w else float('nan'):.0f} | {emp:.2f} | {f(e)} | {f(sv)} |")
        table[f"{fm}|{qc}"] = dict(placements=len(X), pfill=pf, emptied_share=emp, edge60=e, settled=sv)
P("")
P("## Split by fill-time class (EMPTIED = our level was consumed)")
P("")
P("| family | queue class | fill class | fills | edge60 c/share [90% CI] | settled c/share [90% CI] |")
P("|---|---|---|---|---|---|")
for fm in sorted({r["fam"] for r in rows}):
    for qc in ("FRONT", "BACK"):
        for fc in ("EMPTIED", "SURVIVED"):
            X = [r for r in rows if r["fam"] == fm and r["qc"] == qc and r["filled"] and r["fc"] == fc]
            if X:
                P(f"| {fm} | {qc} | {fc} | {len(X)} | {f(boot(X, 'edge'))} | {f(boot(X, 'settled'))} |")
                table[f"{fm}|{qc}|{fc}"] = dict(fills=len(X), edge60=boot(X, "edge"), settled=boot(X, "settled"))
P("")


def auc(pos, neg):
    if not pos or not neg:
        return float("nan")
    s = 0.0
    for x in pos:
        for y in neg:
            s += 1 if x > y else 0.5 if x == y else 0
    return s / len(pos) / len(neg)


P("## Does a placement-time observable predict the good (SURVIVED / positive-edge) fills? Time split")
P("")
P("Observable: displayed queue ahead relative to taker volume at that price in the previous 60 s "
  "(z = Q / (vol60 + 1)); smaller z = the queue is being worked. BACK orders, sports only.")
P("")
P("| half | fills | AUC(-z -> SURVIVED) | edge60 z<=median(H1) | edge60 z>median(H1) |")
P("|---|---|---|---|---|")
SP = [r for r in rows if r["qc"] == "BACK" and r["filled"] and r["fam"] != "BTC15m" and r["edge"] is not None]
for r in SP:
    r["z"] = r["Q"] / (r["vol60"] + 1)
h1 = [r for r in SP if r["t0"] < cut]; h2 = [r for r in SP if r["t0"] >= cut]
zmed = sorted(r["z"] for r in h1)[len(h1) // 2] if h1 else float("nan")
for name, H in (("H1 (fit)", h1), ("H2 (test)", h2)):
    pos = [-r["z"] for r in H if r["fc"] == "SURVIVED"]; neg = [-r["z"] for r in H if r["fc"] == "EMPTIED"]
    lo = [r for r in H if r["z"] <= zmed]; hi = [r for r in H if r["z"] > zmed]
    P(f"| {name} | {len(H)} | {auc(pos, neg):.3f} | {f(boot(lo, 'edge'))} | {f(boot(hi, 'edge'))} |")
P("")
open(out_md, "w").write("\n".join(out) + "\n")
json.dump(dict(table=table, cut=cut, n=len(rows)), open(out_json, "w"), indent=1)
print("\n".join(out))
