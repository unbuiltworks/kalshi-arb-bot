#!/usr/bin/env python3
"""Print the key tables of one or more <trader>_result.json files as text.

usage: summarize.py <result.json> [...]
"""
import json
import sys


def f(x, nd=2):
    if x is None:
        return "n/a"
    if isinstance(x, bool):
        return str(x)
    if isinstance(x, (int,)):
        return f"{x:,}"
    return f"{x:,.{nd}f}"


for p in sys.argv[1:]:
    r = json.load(open(p))
    d = r["decomposition"]
    print("=" * 100)
    print(r["trader"], "markets", d["markets"], "split", r["split_ts"])
    print("meta", json.dumps(r["meta"]))
    print("reconciliation", json.dumps(r["reconciliation"]))
    print("-- decomposition (all kept markets)")
    for k in ("cost_usd", "net_usd", "matched_pair_pnl", "residual_pnl", "fees", "sells_before_settlement",
              "merge_cash", "redeem_cash", "matched_shares", "residual_shares", "avg_pair_cost_matched",
              "residual_won_share_two_sided"):
        print(f"   {k:32s} {f(d.get(k), 4)}")
    print("   net CI", d["net_ci95"], "matched CI", d["matched_pnl_ci95"], "residual CI", d["residual_pnl_ci95"])
    print("   reconciled subset", json.dumps(d["reconciled_subset"]))
    print("   H1", json.dumps(d["H1"]))
    print("   H2", json.dumps(d["H2"]))
    print("   incentives in activity", d["incentives_in_activity"])
    print("   platform span", json.dumps(r.get("platform_span")))
    print("-- timing", json.dumps(r["timing"], indent=None))
    print("-- mix (top)")
    for m in r["mix"][:12]:
        print(f"   {m['stratum']:28s} n={m['markets']:6d} cost={m['cost']:13,.0f} net={m['net']:11,.0f} ret={m['ret']*100:+.2f}%")
    print("-- actions (settled value per share, after fee)")
    print(f"   {'action':10s} {'role':6s} {'mkts':>6s} {'fills':>7s} {'usd':>12s} {'value':>11s} {'c/sh':>7s} {'CI':>17s} {'won':>6s} {'impl':>6s} {'H1':>7s} {'H2':>7s}")
    for a in r["actions"]:
        print(f"   {a['action']:10s} {a['role']:6s} {a['markets']:6d} {a['fills']:7d} {a['usd']:12,.0f} {a['value_usd']:11,.0f} "
              f"{f(a['c_per_share'])+'':>7s} [{f(a['ci_lo'])},{f(a['ci_hi'])}]".ljust(17) +
              f" {a['won_share']:.3f} {a['implied']:.3f} {f(a.get('H1_c')):>7s} {f(a.get('H2_c')):>7s}")
    print("-- bands")
    for b in r["bands"]:
        if b["shares"] < 1000:
            continue
        print(f"   {b['group']:8s} {b['role']:6s} {b['band']} mk={b['markets']:5d} sh={b['shares']:11,.0f} "
              f"val={b['value_usd']:10,.0f} c={f(b['c_per_share'])} [{f(b['ci_lo'])},{f(b['ci_hi'])}] H1={f(b['H1_c'])} H2={f(b['H2_c'])}")
    print("-- phases (imbalance group x role x phase of market life)")
    for b in r.get("phases", []):
        print(f"   {b['group']:8s} {b['role']:6s} {b['phase']:16s} mk={b['markets']:6d} sh={b['shares']:12,.0f} "
              f"val={b['value_usd']:11,.0f} c={f(b['c_per_share'])} [{f(b['ci_lo'])},{f(b['ci_hi'])}] H1={f(b['H1_c'])} H2={f(b['H2_c'])}")
    print("-- winners", json.dumps(r["winners"]))
    print("-- feature tests: return difference flag - noflag ($-weighted), within-stratum permutation")
    for t in r["feature_tests"]:
        a = t["all"]
        print(f"   {t['feature']:32s} {t['kind']} prev={t['prevalence']:.2f} win={f(t['share_in_winners'])} lose={f(t['share_in_losers'])} "
              f"D={a['diff']*100:+.2f}% p={a['p_perm']:.3f} null[{a['null_lo']*100:+.2f},{a['null_hi']*100:+.2f}] "
              f"H1={t['H1']['diff']*100:+.2f}%(p{t['H1']['p_perm']:.2f}) H2={t['H2']['diff']*100:+.2f}%(p{t['H2']['p_perm']:.2f}) "
              f"agree={t['halves_agree']} flag_ret={f(t['flag_ret'] and t['flag_ret']*100)}% $share={a['usd_flag_share']:.2f}")
