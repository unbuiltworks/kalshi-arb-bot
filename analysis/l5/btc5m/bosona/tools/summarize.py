"""Derived tables from reconstruct.py output (aggregates only)."""
import json
import statistics as st
import sys
from collections import Counter

R = json.load(open(sys.argv[1]))
T = [w for w in R if w["n_buys"]]


def wq(vals):  # weighted quantiles [(v, w)]
    vals = sorted(vals); tot = sum(w for _, w in vals); out = {}
    for qn in (0.1, 0.25, 0.5, 0.75, 0.9):
        c = 0
        for v, w in vals:
            c += w
            if c >= qn * tot:
                out[qn] = v; break
    return out, (sum(v * w for v, w in vals) / tot if tot else None), tot


print("## Window ledger (all consecutive windows in the block; OBSERVED; net = merge cash + settlement payout - buy cost; fees n/a)")
print("| window start (UTC) | buys | first | two-sided | UP qty @ avg | DOWN qty @ avg | simple sum | FIFO matched qty | FIFO matched cost (q-wtd) | merged qty | winner | net $ | matched $ (FIFO) | residual $ (FIFO) |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
import datetime as dt
for w in R:
    f = lambda x, n=3: "-" if x is None else f"{x:.{n}f}"
    pc = (sum(p["q"] * p["cost"] for p in w["pairs"]) / sum(p["q"] for p in w["pairs"])) if w["pairs"] else None
    ss = (w["avg_up"] + w["avg_down"]) if w["avg_up"] is not None and w["avg_down"] is not None else None
    print(f"| {dt.datetime.fromtimestamp(w['start'], dt.timezone.utc):%m-%d %H:%M} | {w['n_buys']} | {w['first_side'] or '-'} | {'Y' if w['two_sided'] else 'N'} | "
          f"{f(w['q_up'],1)} @ {f(w['avg_up'])} | {f(w['q_down'],1)} @ {f(w['avg_down'])} | {f(ss)} | {f(w['matched_q'],1)} | {f(pc)} | {f(w['merge_q'],1)} | "
          f"{w['winner']} | {f(w['net'],2)} | {f(w['matched_pnl_fifo'],2)} | {f(w['resid_pnl_fifo'],2)} |")
blk = [w for w in T if w["start"] < 1797010200]
for name, S in (("block 14:00-17:30Z (42 windows, 41 traded)", blk), ("incl. 18:35Z claim window", T)):
    print(f"\n### Totals, {name}")
    tw = [w for w in S if w["two_sided"]]
    print(f"- traded {len(S)}; buys {sum(w['n_buys'] for w in S)}; two-sided {len(tw)}; one-sided {len(S)-len(tw)}; "
          f"first buy DOWN {sum(1 for w in S if w['first_side']=='DOWN')}; merged {sum(1 for w in S if w['merge_q']>0)}")
    print(f"- net {sum(w['net'] for w in S):+.2f} (per traded window {sum(w['net'] for w in S)/len(S):+.2f}); "
          f"matched FIFO {sum(w['matched_pnl_fifo'] for w in S):+.2f}; residual FIFO {sum(w['resid_pnl_fifo'] for w in S):+.2f}; cost {sum(w['cost'] for w in S):.0f}; "
          f"winning windows {sum(1 for w in S if w['net']>0)} / losing {sum(1 for w in S if w['net']<0)}")
    ss = [w["avg_up"] + w["avg_down"] for w in tw]
    print(f"- two-sided simple price sum: mean {st.mean(ss):.3f}, median {st.median(ss):.3f}, < 0.90: {sum(1 for x in ss if x<0.9)}/{len(ss)}")
    pairs = [p for w in S for p in w["pairs"]]
    qs, m, tot = wq([(p["cost"], p["q"]) for p in pairs])
    print(f"- FIFO matched pair cost, qty-weighted: mean {m:.3f}; p10 {qs[0.1]:.3f} p25 {qs[0.25]:.3f} p50 {qs[0.5]:.3f} p75 {qs[0.75]:.3f} p90 {qs[0.9]:.3f}; matched shares {tot:.0f}")
    print(f"- share of matched shares with pair cost <= 0.96: {sum(p['q'] for p in pairs if p['cost']<=0.96)/tot:.1%}; > 1.00: {sum(p['q'] for p in pairs if p['cost']>1)/tot:.1%}")
    lq, lm, _ = wq([(p["lag_s"], p["q"]) for p in pairs])
    print(f"- completion lag (first lot -> completing lot), qty-weighted: p25 {lq[0.25]}s p50 {lq[0.5]}s p75 {lq[0.75]}s p90 {lq[0.9]}s")
    lots = [L for w in S for L in w["lots"]]
    sub = [L for w in S for L in w["lots"][1:]]
    uw = [L for L in sub if L["heavy_before"] != "FLAT"]
    print(f"- subsequent buys to underweight side: {sum(L['to_underweight'] for L in uw)}/{len(uw)} = {sum(L['to_underweight'] for L in uw)/len(uw):.1%} (by count); "
          f"by $: {sum(L['usd'] for L in uw if L['to_underweight'])/sum(L['usd'] for L in uw):.1%}")
    tl = [w["tape_light_share"] for w in S if w.get("tape_light_share") is not None]
    print(f"- opportunity baseline: tape buy-$ share on the side the wallet was light on (all other traders, same windows, after first lot): mean {st.mean(tl):.1%}")
    rc = Counter(L["role"] for L in lots)
    print("- lots by role:", dict(rc))
    # decomposition of (1 - pair cost) for pairs: excursion vs completion edge
    print("\n#### What makes pair cost low (pairs with tape consensus at both lots)")
    ex = ed = qq = 0.0; n = 0
    lotidx = {}
    for w in S:
        for L in w["lots"]:
            lotidx[(w["slug"], L["t"], L["side"], L["px"])] = L
    for w in S:
        open_ = {"UP": [], "DOWN": []}
        for L in w["lots"]:
            other = "DOWN" if L["side"] == "UP" else "UP"
            rem = L["q"]
            while rem > 1e-9 and open_[other]:
                o = open_[other][0]; mm = min(rem, o[1])
                F = o[0]
                if L.get("cons") is not None:
                    # first side's consensus at completion time = 1 - completing side's consensus
                    first_cons_now = 1 - L["cons"]
                    ex += mm * (first_cons_now - F["px"]); ed += mm * (L["cons"] - L["px"]); qq += mm; n += 1
                o[1] -= mm; rem -= mm
                if o[1] <= 1e-9:
                    open_[other].pop(0)
            if rem > 1e-9:
                open_[L["side"]].append([L, rem])
    print(f"- per matched share: 1 - pair cost = excursion (first side's consensus at completion - first lot price) {ex/qq:+.3f} "
          f"+ completion price vs consensus {ed/qq:+.3f} + residual of consensus sum (~0); shares {qq:.0f}, pair-slices {n}")
    for role in ("OPEN", "EXTEND", "COMPLETE"):
        Ls = [L for L in lots if L["role"] == role and L.get("mk5") is not None]
        if Ls:
            qw = sum(L["q"] for L in Ls)
            print(f"- {role}: lots {len(Ls)}; q-wtd px-vs-consensus {sum(L['q']*(L['cons']-L['px']) for L in Ls)/qw:+.4f}; "
                  f"markout 5s {sum(L['q']*L['mk5'] for L in Ls)/qw:+.4f}; 30s {sum(L['q']*L['mk30'] for L in Ls if L.get('mk30') is not None)/qw:+.4f}; "
                  f"move60 before {sum(L['q']*L['move60'] for L in Ls if L.get('move60') is not None)/qw:+.4f}")
    g = [L for L in lots if L["gap_same_s"] is not None]
    gb = Counter(("<5s" if L["gap_same_s"] < 5 else "5-20s" if L["gap_same_s"] < 20 else "20-60s" if L["gap_same_s"] < 60 else ">60s") for L in g)
    print("- same-side re-buy gap after previous same-side lot:", dict(gb))
    for b in ("<5s", "5-20s", "20-60s", ">60s"):
        Ls = [L for L in g if ("<5s" if L["gap_same_s"] < 5 else "5-20s" if L["gap_same_s"] < 20 else "20-60s" if L["gap_same_s"] < 60 else ">60s") == b and L.get("mk30") is not None]
        if Ls:
            qw = sum(L["q"] for L in Ls)
            win = {w["slug"]: w["winner"] for w in S}
            print(f"  - {b}: lots {len(Ls)}, $ {sum(L['usd'] for L in Ls):.0f}, q-wtd markout30 {sum(L['q']*L['mk30'] for L in Ls)/qw:+.4f}, px-vs-cons {sum(L['q']*(L['cons']-L['px']) for L in Ls)/qw:+.4f}")
