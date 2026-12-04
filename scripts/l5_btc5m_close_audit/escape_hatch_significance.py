#!/usr/bin/env python3
"""Significance, maker form and pair-cap blocking behind
reports/l5_btc5m_escape_hatch_20261204.md.

For each real-time trigger, the dynamic whole-position-improving taker
trade (D == E) is taken once as an add-on. The observed settled delta is
compared with outcomes simulated at the trigger-time mid (20,000 draws).
Then: how often the `0.96 - held avg` pair cap blocks that trade, and
the maker form (rest at the hedge side's own bid, fills if its offer
trades to it within 30 s). Counterfactual only; nothing is realized.

Usage: escape_hatch_significance.py CAMP1505.jsonl C1800.jsonl BASE1505.json FULL1800.json
"""
import sys, json, random, statistics
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
from decimal import Decimal as D
import l5_btc5m_opportunity_audit as A, l5_btc5m_sizing_audit as S, l5_btc5m_winners_losers as W, l5_btc5m_escape_hatch as E
ONE = D(1)
over = {}
for p in sys.argv[3:5]:
    for w in json.load(open(p))["windows"]:
        if w.get("settled_net_usd") is not None: over[w["window"]] = D(str(w["settled_net_usd"]))
steps, reps, settle = A.load(sys.argv[1:3])
wins = []
for lo, hi in (("1505", "1700"), ("1800", "1955")):
    for w in S.campaign(steps, reps, settle, "2026-12-04", (lo, hi), over):
        mk = next(m for m in steps if m.endswith(w["window"]) and "2026-12-04" in m)
        w["market"], w["campaign"] = mk, lo
        if w["yes"] is None or not w["fills"] or abs(S.replay(w["fills"], w["yes"], {}, coupled=False)["settled"] - w["pnl"]) > D("0.0001"): continue
        wins.append(w)
def trig_events(cond):
    ev = []
    for w in wins:
        f0 = w["fills"][0]
        for b in steps[w["market"]]:
            t = float(b.get("t_in_window_s") or 0)
            if t < f0["t"] or t >= 270: continue
            bk = W.book(b)
            if None in bk.values(): continue
            inv = E.inv_at(w["fills"], t)
            if inv["UP"][0] + inv["DOWN"][0] == 0: continue
            mu = (bk["bid"] + bk["ask"]) / 2
            pu, pd = E.payoffs(inv); mark = mu * pu + (1 - mu) * pd
            single = min(inv["UP"][0], inv["DOWN"][0]) == 0
            own = (mu if f0["side"] == "UP" else 1 - mu) - f0["px"]
            if not cond(mark, single, own): continue
            r, _, _ = E.evaluate(inv, bk, f0["side"], "DYNAMIC")
            d = r["D_IMPROVE"]
            if "na" in d: break
            fin = E.inv_at(w["fills"], 1e9); fa = E.add_on(w["fills"], t, d["inv"], inv, w["yes"])
            a_u, a_d = E.payoffs(fin); b_u, b_d = E.payoffs(fa)
            ev.append(dict(win=w["window"], c=w["campaign"], mu=float(mu), du=float(b_u - a_u), dd=float(b_d - a_d), yes=int(w["yes"]), qty=d["qty"], side=d["side"], px=d["px"]))
            break
    return ev
conds = {"mark<=-0.005": lambda m, s, o: m <= D("-0.005"), "mark<=-0.01": lambda m, s, o: m <= D("-0.01"),
         "mark<=-0.02": lambda m, s, o: m <= D("-0.02"), "single&mo<=-0.03": lambda m, s, o: s and o <= D("-0.03"),
         "single&mo<=-0.05": lambda m, s, o: s and o <= D("-0.05"), "single&mo<=-0.08": lambda m, s, o: s and o <= D("-0.08")}
rnd = random.Random(3)
for name, c in conds.items():
    ev = trig_events(c)
    obs = sum(e["du"] if e["yes"] == 1 else e["dd"] for e in ev)
    exp = sum(e["mu"] * e["du"] + (1 - e["mu"]) * e["dd"] for e in ev)
    sims = []
    for _ in range(20000):
        sims.append(sum(e["du"] if rnd.random() < e["mu"] else e["dd"] for e in ev))
    p = sum(1 for s in sims if s >= obs - 1e-12) / len(sims)
    # shrunk: calibrated prob from the OTHER campaign's miscalibration of the hedge-side
    print("%-18s n=%2d  observed Δ %+.4f  expected at mid %+.4f  sim 5-95%% [%+.4f, %+.4f]  P(sim>=obs)=%.3f  | per campaign obs %s" % (
        name, len(ev), obs, exp, sorted(sims)[1000], sorted(sims)[19000], p,
        {c_: round(sum(e["du"] if e["yes"] == 1 else e["dd"] for e in ev if e["c"] == c_), 4) for c_ in ("1505", "1800")}))

# ---- pair-cap blocking and maker form
import collections
# 1) sunk-cost pair cap blocking the D trade at every decision point
blk = collections.Counter(); tot = collections.Counter()
for w in wins:
    f0 = w["fills"][0]
    for b in steps[w["market"]]:
        t = float(b.get("t_in_window_s") or 0)
        if t < f0["t"] or t >= 270: continue
        bk = W.book(b)
        if None in bk.values(): continue
        inv = E.inv_at(w["fills"], t)
        if inv["UP"][0] + inv["DOWN"][0] == 0: continue
        r, _, _ = E.evaluate(inv, bk, f0["side"], "DYNAMIC")
        d = r["D_IMPROVE"]
        if "na" in d: continue
        o = S._other(d["side"])
        if inv[o][0] <= 0: continue
        heavy_avg = inv[o][1] / inv[o][0]
        px = D(str(d["px"])); allin = px + E.fee(px)
        g = "win" if w["pnl"] > 0 else "lose"
        tot[g] += 1
        if heavy_avg + allin > D("0.96"): blk[g] += 1
print("D (whole-position improving buy) available:", dict(tot), " blocked by 0.96 - held-avg pair cap:", dict(blk))
# 2) maker variant at the light side's own bid, trade-through fill within 30 s
def maker(cond):
    out = []
    for w in wins:
        f0 = w["fills"][0]; st = steps[w["market"]]
        for i, b in enumerate(st):
            t = float(b.get("t_in_window_s") or 0)
            if t < f0["t"] or t >= 270: continue
            bk = W.book(b)
            if None in bk.values(): continue
            inv = E.inv_at(w["fills"], t)
            if inv["UP"][0] + inv["DOWN"][0] == 0: continue
            mu = (bk["bid"] + bk["ask"]) / 2
            pu, pd = E.payoffs(inv); mark = mu * pu + (1 - mu) * pd
            single = min(inv["UP"][0], inv["DOWN"][0]) == 0
            own = (mu if f0["side"] == "UP" else 1 - mu) - f0["px"]
            if not cond(mark, single, own): continue
            r, _, _ = E.evaluate(inv, bk, f0["side"], "DYNAMIC")
            d = r["D_IMPROVE"]
            if "na" in d: break
            s = d["side"]; q = D(str(d["qty"]))
            px = bk["bid"] if s == "UP" else ONE - bk["ask"]     # own bid of the hedge side
            filled = False
            for b2 in st[i + 1:]:
                t2 = float(b2.get("t_in_window_s") or 0)
                if t2 > t + 30: break
                bk2 = W.book(b2)
                if None in bk2.values(): continue
                ask2 = bk2["ask"] if s == "UP" else ONE - bk2["bid"]
                if ask2 <= px: filled = True; break
            fin = E.inv_at(w["fills"], 1e9); a_u, a_d = E.payoffs(fin)
            if filled:
                fa = {k: [v[0], v[1]] for k, v in fin.items()}; fa[s][0] += q; fa[s][1] += q * px
                b_u, b_d = E.payoffs(fa)
            else:
                b_u, b_d = a_u, a_d
            out.append(dict(c=w["campaign"], mu=float(mu), du=float(b_u - a_u), dd=float(b_d - a_d), yes=int(w["yes"]), filled=filled, win=w["pnl"] > 0))
            break
    return out
rnd = random.Random(9)
for name, c in (("mark<=-0.01", lambda m, s, o: m <= D("-0.01")), ("single&mo<=-0.05", lambda m, s, o: s and o <= D("-0.05"))):
    ev = maker(c)
    obs = sum(e["du"] if e["yes"] == 1 else e["dd"] for e in ev)
    exp = sum(e["mu"] * e["du"] + (1 - e["mu"]) * e["dd"] for e in ev)
    sims = [sum(e["du"] if rnd.random() < e["mu"] else e["dd"] for e in ev) for _ in range(20000)]
    print("MAKER %-16s n=%d filled %d (winners filled %d/%d)  observed Δ %+.4f expected-at-mid %+.4f P(sim>=obs)=%.3f per campaign %s" % (
        name, len(ev), sum(e["filled"] for e in ev), sum(e["filled"] for e in ev if e["win"]), sum(e["win"] for e in ev), obs, exp,
        sum(1 for s_ in sims if s_ >= obs - 1e-12) / len(sims),
        {c_: round(sum(e["du"] if e["yes"] == 1 else e["dd"] for e in ev if e["c"] == c_), 4) for c_ in ("1505", "1800")}))
