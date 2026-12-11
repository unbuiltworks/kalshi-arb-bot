"""Opportunity-based sizing, offline study (read-only inputs).

Question: should a maker add that CREATES/EXTENDS imbalance be sized larger
when pre-decision state looks like an "opportunity" (cheap price, late, etc.)?

For each venue-settled fill we classify, from inventory BEFORE the fill only,
whether it extends imbalance (residual-creating) or reduces it (completion).
Scaling a residual-creating fill by k changes settled P&L by
    (k-1) * q * (1{side wins} - px - fee)               [residual term]
plus, optimistically, extra completion profit if later opposite fills were
capped by our qty (pair term, upper bound: scales the matched-pair profit the
add later earned).  Both bounds are reported; neither is realized P&L.
Usage: python3 opp_sizing.py SCRATCHPAD_DIR
"""
import csv, json, sys, random
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal as D
S = sys.argv[1]
def ts(s):
    s = s.replace("Z", "+00:00")
    if "." in s:
        a, b = s.split(".", 1); fr = ''.join(c for c in b if c.isdigit()); tz = b[len(fr):]
        s = a + "." + fr[:6] + tz
    return datetime.fromisoformat(s).timestamp()
def wstart(m):
    y, mo, d, hm = m.split("-5m-")[1].split("-")
    return datetime(int(y), int(mo), int(d), int(hm[:2]), int(hm[2:4]), tzinfo=timezone.utc).timestamp()
LIVE_NET = {"2325z":"0.0096","2330z":"0.0116","2335z":"-0.0448","2340z":"-0.0094","2345z":"0.0058","2350z":"0.0035","2355z":"0.0030","0000z":"0.0033","0005z":"-0.0079","0010z":"-0.0140","0015z":"0.0010","0020z":"-0.0018","0025z":"0.0083","0030z":"0.0436","0035z":"-0.0086","0040z":"0.0028"}
W = {}
for r in json.load(open(S + "/invm2/reports_parsed.json")):
    w = r["market"][-5:]
    if w not in LIVE_NET: continue
    t0 = wstart(r["market"]); win = (r.get("settle_recon") or {}).get("outcome_own")
    fl = []
    for o in r["orders"]:
        q = D(o["filled_qty"] or "0")
        if q <= 0: continue
        ap = D(o["venue"]["avgPx"]); px = ap if o["side"] == "UP" else 1 - ap
        fl.append((ts(o["venue"]["lastTransactTime"]) - t0, o["side"], q, px, D(str(o["venue"].get("fee") or 0)) if isinstance(o.get("venue"), dict) else D(0)))
    W["L" + w] = {"corpus": "live", "win": win, "net": D(LIVE_NET[w]), "fills": sorted(fl)}
win = {r["window"]: (r["winner"], D(r["settled_net_usd"])) for r in csv.DictReader(open(S + "/fri_settlement.csv"))}
ff = defaultdict(list)
for r in csv.DictReader(open(S + "/fri_fills.csv")):
    ff[r["window"]].append((float(r["t_fill_s"]), r["side"], D(r["qty"]), D(r["own_price"]), D(r["venue_fee"] or "0")))
for w, (wn, net) in win.items():
    W["F" + w] = {"corpus": "fri", "win": wn, "net": net, "fills": sorted(ff[w])}

rows = []
for w, x in W.items():
    held = {"UP": D(0), "DOWN": D(0)}
    for t, side, q, px, fee in x["fills"]:
        oth = "DOWN" if side == "UP" else "UP"
        ext = held[side] >= held[oth]          # pre-fill state only
        rows.append({"w": w, "corpus": x["corpus"], "t": t, "side": side, "q": q, "px": px,
                     "fee": fee, "extends": ext, "won": side == x["win"],
                     "resid_val": q * ((1 if side == x["win"] else 0) - px) - fee})
        held[side] += q
    x["n"] = len(x["fills"])

def summarize(sel, label):
    by = defaultdict(D)
    for r in sel: by[r["w"]] += r["resid_val"]
    n = len(sel); qs = sum((r["q"] for r in sel), D(0))
    tot = sum(by.values(), D(0)); wins = sum(1 for r in sel if r["won"])
    # window-clustered bootstrap of per-contract value
    ws = list(by); random.seed(7); bs = []
    qw = defaultdict(D)
    for r in sel: qw[r["w"]] += r["q"]
    for _ in range(4000):
        s = [random.choice(ws) for _ in ws] if ws else []
        qq = sum((qw[i] for i in s), D(0))
        bs.append(float(sum((by[i] for i in s), D(0)) / qq) if qq else 0.0)
    bs.sort(); lo, hi = (bs[100], bs[3899]) if ws else (0, 0)
    avgpx = float(sum((r["q"] * r["px"] for r in sel), D(0)) / qs) if qs else 0
    print(f"{label:46s} fills={n:3d} win={wins:2d} ct={float(qs):6.2f} avgpx={avgpx:.3f} "
          f"resid_val=${float(tot):+.4f} per_ct={float(tot/qs) if qs else 0:+.4f} CI95[{lo:+.3f},{hi:+.3f}] windows={len(ws)}")
    return tot

print("== residual-creating (extends) fills, value if held to settlement (VENUE-SETTLED winner) ==")
for corp in ("fri", "live", None):
    for lo, hi in ((D("0"), D("0.12")), (D("0.12"), D("0.30")), (D("0.30"), D("0.50")), (D("0.50"), D("1"))):
        sel = [r for r in rows if r["extends"] and (corp is None or r["corpus"] == corp) and lo <= r["px"] < hi]
        summarize(sel, f"{corp or 'both'} px[{lo},{hi})")
print()
print("== candidate pre-decision rules: residual-term change if size x2 (k=2) ==")
rules = {
 "px<=0.12": lambda r: r["px"] <= D("0.12"),
 "px<=0.12 & t>=150": lambda r: r["px"] <= D("0.12") and r["t"] >= 150,
 "px<=0.12 & t<150": lambda r: r["px"] <= D("0.12") and r["t"] < 150,
 "px<=0.06": lambda r: r["px"] <= D("0.06"),
 "px<=0.20": lambda r: r["px"] <= D("0.20"),
 "px>=0.80 (favourite)": lambda r: r["px"] >= D("0.80"),
}
for name, f in rules.items():
    for corp in ("fri", "live"):
        summarize([r for r in rows if r["extends"] and r["corpus"] == corp and f(r)], f"{name} [{corp}]")
print()
print("== per-window: cheap adds (extends & px<=0.12) ==")
for w in sorted(W):
    ch = [r for r in rows if r["w"] == w and r["extends"] and r["px"] <= D("0.12")]
    if not ch: continue
    rv = sum((r["resid_val"] for r in ch), D(0))
    print(f"{w}: settled_net {float(W[w]['net']):+.4f}  cheap_ct {float(sum(r['q'] for r in ch)):.2f} "
          f"won={any(r['won'] for r in ch)}  residual_term {float(rv):+.4f}  x2 residual delta {float(rv):+.4f}  "
          f"x2 worst-case extra loss {-float(sum(r['q']*r['px']+r['fee'] for r in ch)):+.4f}")
print()
tot_net = sum((x["net"] for x in W.values()), D(0))
print(f"all windows n={len(W)} settled_net {float(tot_net):+.4f}")

print()
print("== x2 OPTIMISTIC upper bound: cheap add (extends & px<=thr) doubled AND every later")
print("   opposite fill that matched it assumed to double too (fill certainty assumed; MODELED) ==")
def chain(thr, corp):
    out = {}
    for w, x in W.items():
        if x["corpus"] != corp: continue
        held = {"UP": D(0), "DOWN": D(0)}; d = D(0); hit = False
        fl = x["fills"]
        for i, (t, side, q, px, fee) in enumerate(fl):
            oth = "DOWN" if side == "UP" else "UP"
            if held[side] >= held[oth] and px <= thr:
                hit = True; rem = q; pair = D(0)
                for (t2, s2, q2, p2, f2) in fl[i+1:]:
                    if s2 != oth or rem <= 0: continue
                    m = min(rem, q2); pair += m * (1 - px - p2) - f2 * m / q2; rem -= m
                won = side == x["win"]
                d += pair + rem * ((1 if won else 0) - px) - fee
            held[side] += q
        if hit: out[w] = d
    return out
for thr in (D("0.06"), D("0.12"), D("0.20")):
    for corp in ("fri", "live"):
        o = chain(thr, corp)
        tot = sum(o.values(), D(0)); worst = min(o.values()) if o else D(0)
        pos = sum(1 for v in o.values() if v > 0)
        print(f"thr {thr} [{corp}] windows={len(o)} positive={pos} optimistic_delta ${float(tot):+.4f} "
              f"worst_window {float(worst):+.4f}  " + " ".join(f"{k}:{float(v):+.4f}" for k, v in sorted(o.items())))
