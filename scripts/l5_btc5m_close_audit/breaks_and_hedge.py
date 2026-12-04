#!/usr/bin/env python3
"""Lock-break and stop-hedge tests behind reports/l5_btc5m_winners_losers_20261204.md.

1. Every fill that takes a LOCKED position (worst-case >= 0) below zero:
   features at the break, re-lock rate, which features separate breaks
   that re-locked from those that did not.
2. STOP-HEDGE: at first fill + H s, if no opposite fill yet and the own
   side's mid is >= thr below the fill price, taker-buy the gap at the
   recorded ask (+0.11 p(1-p) fee) and stop.
3. Lock-break GATE: refuse a lock-breaking fill when the heavy side's mid
   trend over the last L s, measured at ORDER PLACEMENT, is < thr (and,
   for reference only, measured at fill time -- not implementable).
Read-only counterfactuals on recorded fills/books; nothing is realized.

Usage: breaks_and_hedge.py CAMP1505.jsonl C1800.jsonl BASE1505.json FULL1800.json
"""
import sys, json, statistics, collections
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
from decimal import Decimal as D
import l5_btc5m_opportunity_audit as A, l5_btc5m_sizing_audit as S, l5_btc5m_winners_losers as W
ONE, ZERO = D(1), D(0)
logs = sys.argv[1:3]
over = {}
for p in sys.argv[3:5]:
    for w in json.load(open(p))["windows"]:
        if w.get("settled_net_usd") is not None: over[w["window"]] = D(str(w["settled_net_usd"]))
steps, reps, settle = A.load(logs)
good = []
for lo, hi in (("1505", "1700"), ("1800", "1955")):
    for w in S.campaign(steps, reps, settle, "2026-12-04", (lo, hi), over):
        mk = next(m for m in steps if m.endswith(w["window"]) and "2026-12-04" in m)
        w["market"], w["campaign"] = mk, lo
        if w["yes"] is None or not w["fills"] or abs(S.replay(w["fills"], w["yes"], {}, coupled=False)["settled"] - w["pnl"]) > D("0.0001"):
            continue
        good.append(w)
print(len(good))
# ---- break-level features
rows = []
for w in good:
    st = steps[w["market"]]
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    cur = None
    for f in w["fills"]:
        both = inv["UP"][0] and inv["DOWN"][0]
        before = min(A.payoffs(inv)) if both else None
        roles = S.split_roles(inv, f)
        heavy_avg = inv[f["side"]][1] / inv[f["side"]][0] if inv[f["side"]][0] else None
        o = S._other(f["side"])
        light_avg = inv[o][1] / inv[o][0] if inv[o][0] else None
        inv[f["side"]][0] += f["qty"]; inv[f["side"]][1] += f["qty"] * f["px"]
        after = min(A.payoffs(inv))
        if before is not None and before >= 0 and after < 0:
            b = W.at_or_before(st, f["t"])
            bp = W.at_or_before(st, f["t"] - 15)
            m = W.side_mid(b, f["side"]) if b else None
            mp = W.side_mid(bp, f["side"]) if bp else None
            bk = W.book(b) if b else {}
            # price the light side needs to re-lock: buy gap at x such that worst>=0
            gap = inv[f["side"]][0] - inv[o][0]
            pu, pd = A.payoffs(inv)
            # buying g of light side at price x: heavy payoff -g*x, light payoff + g(1-x)
            ws, wo = (pu, pd) if o == "UP" else (pd, pu)  # ws = light-side payoff
            # need wo - g*x >= 0 and ws + g(1-x) >= 0 with g = gap
            x_need = min(wo / gap, ONE) if gap > 0 else None
            light_mid = (ONE - m) if m is not None else None
            cur = dict(win=w["window"], camp=w["campaign"], t=f["t"], role=roles[-1][0],
                       lock=float(before), after=float(after), dip=float(before - after),
                       px=float(f["px"]), trend15=float(m - mp) if m is not None and mp is not None else None,
                       spread=float(bk["ask"] - bk["bid"]) if bk.get("ask") is not None else None,
                       need_vs_light_mid=float(light_mid - x_need) if x_need is not None and light_mid is not None else None,
                       relocked=False, settled=float(w["pnl"]))
            rows.append(cur)
        elif cur is not None and after >= 0 and inv["UP"][0] and inv["DOWN"][0]:
            cur["relocked"] = True; cur = None
print("breaks", len(rows))
for k in ("role",):
    c = collections.defaultdict(list)
    for r in rows: c[r[k]].append(r["relocked"])
    print({a: (len(v), round(sum(v) / len(v), 2)) for a, v in c.items()})
for k in ("t", "lock", "dip", "px", "trend15", "spread", "need_vs_light_mid"):
    a = [r[k] for r in rows if r["relocked"] and r[k] is not None]
    b = [r[k] for r in rows if not r["relocked"] and r[k] is not None]
    print("%-18s relocked med %+.4f  not %+.4f  AUC %.2f  p %s" % (k, statistics.median(a), statistics.median(b), W.auc(a, b), W.perm_p(a, b)))
# ---- class-A style stop hedge: at t_f+H, no opposite fill yet, own markout <= -thr -> taker buy gap of opposite at its ask+fee, then freeze
print("\nSTOP-HEDGE rule (taker hedge of the open leg, then stop):")
for H in (5, 10, 15):
    for thr in (D("0.03"), D("0.05"), D("0.08")):
        out = collections.defaultdict(lambda: [0.0, 0.0, 0, 0, 0])
        for w in good:
            st = steps[w["market"]]; f0 = w["fills"][0]; s0 = f0["side"]; o = S._other(s0)
            tH = f0["t"] + H
            if any(f["side"] == o and f["t"] <= tH for f in w["fills"]):
                continue
            b = W.at_or_after(st, tH)
            if b is None: continue
            m = W.side_mid(b, s0)
            if m is None or m - f0["px"] > -thr: continue
            inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
            for f in w["fills"]:
                if f["t"] <= float(b.get("t_in_window_s")):
                    inv[f["side"]][0] += f["qty"]; inv[f["side"]][1] += f["qty"] * f["px"]
            bk = W.book(b)
            ask_o = bk["ask"] if o == "UP" else ONE - bk["bid"]
            g = inv[s0][0] - inv[o][0]
            if g <= 0 or ask_o is None: continue
            kpx = ask_o + D("0.11") * ask_o * (ONE - ask_o)
            inv[o][0] += g; inv[o][1] += g * kpx
            pu, pd = A.payoffs(inv)
            cf = pu if w["yes"] == 1 else pd
            for grp in (w["campaign"], "win" if w["pnl"] > 0 else "lose"):
                x = out[grp]
                x[0] += float(cf - w["pnl"]); x[1] += float(min(pu, pd) - S.replay(w["fills"], w["yes"], {}, coupled=False)["worst"])
                x[2] += 1; x[3] += cf > w["pnl"]; x[4] += cf < w["pnl"]
        print("  H=%2ds thr=%.2f  " % (H, thr) + "  ".join("%s n=%d Δset %+.4f Δw %+.4f (%d+/%d-)" % (k, v[2], v[0], v[1], v[3], v[4]) for k, v in sorted(out.items())))

# ---- lock-break gate
def trend(st, side, t, L):
    b, bp = W.at_or_before(st, t), W.at_or_before(st, t - L)
    if b is None or bp is None or b is bp: return None
    m, mp = W.side_mid(b, side), W.side_mid(bp, side)
    return None if m is None or mp is None else m - mp
def gated(w, pred):
    st = steps[w["market"]]
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}; ev = ZERO; sk = 0
    for f in w["fills"]:
        cur = min(A.payoffs(inv)) if inv["UP"][0] and inv["DOWN"][0] else None
        i2 = {a: [b[0], b[1]] for a, b in inv.items()}
        i2[f["side"]][0] += f["qty"]; i2[f["side"]][1] += f["qty"] * f["px"]
        if cur is not None and cur >= 0 and min(A.payoffs(i2)) < 0:
            tp = (f["pl"] or {}).get("t", f["t"])
            if pred(st, f, tp, min(A.payoffs(i2))):
                sk += 1; continue
        inv = i2
        if f["mid_up"] is not None:
            m = f["mid_up"] if f["side"] == "UP" else ONE - f["mid_up"]
            ev += f["qty"] * (m - f["px"])
    pu, pd = A.payoffs(inv)
    return (pu if w["yes"] == 1 else pd), min(pu, pd), ev, sk
def evalr(pred, label):
    out = {}
    for g in ("1505", "1800", "win", "lose"):
        ws = [w for w in good if w["campaign"] == g or (g == "win" and w["pnl"] > 0) or (g == "lose" and w["pnl"] < 0)]
        ds = dw = de = 0.0; p = n = sk = 0
        for w in ws:
            b = S.replay(w["fills"], w["yes"], {}, coupled=False)
            s_, wo, e, k = gated(w, pred)
            d = float(s_ - b["settled"]); ds += d; dw += float(wo - b["worst"]); de += float(e - b["ev_mid"])
            p += d > 1e-9; n += d < -1e-9; sk += k
        out[g] = (ds, dw, de, p, n, sk)
    print("%-34s " % label + "  ".join("%s Δset %+.4f Δw %+.4f Δev %+.4f (%d+/%d-) skip%d" % ((g,) + v) for g, v in out.items()))
    return out
for L in (10, 15, 20, 30):
    for thr in (D("0"), D("-0.02"), D("-0.05")):
        evalr(lambda st, f, tp, a, L=L, thr=thr: (lambda x: x is not None and x < thr)(trend(st, f["side"], tp, L)),
              "heavy trend%ds(placement) < %s" % (L, thr))
print("-- same, at fill time (not implementable, reference)")
for thr in (D("0"), D("-0.02"), D("-0.05")):
    evalr(lambda st, f, tp, a, thr=thr: (lambda x: x is not None and x < thr)(trend(st, f["side"], f["t"], 15)), "heavy trend15 (fill) < %s" % thr)
print("-- combined with time")
for T in (120, 180):
    evalr(lambda st, f, tp, a, T=T: tp >= T or (lambda x: x is not None and x < 0)(trend(st, f["side"], tp, 15)), "trend15<0 OR t>=%d" % T)
# ---- how many breaks have placement trend, placement-vs-fill lag
lags = [float(f["t"] - f["pl"]["t"]) for w in good for f in w["fills"] if f["pl"]]
print("placement->fill lag median %.1fs p75 %.1fs" % (statistics.median(lags), sorted(lags)[int(.75*len(lags))]))
