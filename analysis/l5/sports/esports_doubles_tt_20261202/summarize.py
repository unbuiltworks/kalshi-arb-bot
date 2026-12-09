"""Summarise sample_fair.py output per league and phase (pre / in play).

  python3 summarize.py <samples.jsonl> [...]  -> JSON on stdout
"""
import json
import statistics as st
import sys
from collections import defaultdict


def q(xs, p):
    xs = sorted(xs)
    return None if not xs else xs[min(len(xs) - 1, int(p * len(xs)))]


def main():
    g = defaultdict(list)
    for p in sys.argv[1:]:
        for ln in open(p):
            r = json.loads(ln)
            # a finished match: intl collapses to 0.99/0.01 or one side
            fin = r["ibid"] is not None and r["ibid"] >= 0.97 or \
                r["iask"] is not None and r["iask"] <= 0.03
            g[(r["lg"], "finished" if fin and r["phase"] == "live"
               else r["phase"])].append(r)
    out = {}
    for k, rs in sorted(g.items()):
        two = [r for r in rs if r["ibid"] is not None and
               r["iask"] is not None]
        sp = [r["iask"] - r["ibid"] for r in two]
        age = [r["ichg_age"] for r in two]
        # dollars resting at the touch, the thinner of the two sides
        dep = [min(r["ibq"] * r["ibid"], r["iaq"] * r["iask"])
               for r in two if r["ibq"] and r["iaq"]]
        kb = [r for r in rs if r["kbid"] is not None]
        agree = [abs((r["ibid"] + r["iask"]) / 2 - (r["kbid"] + r["kask"]) / 2)
                 for r in two if r["kbid"] is not None and r["kask"]
                 and r["kask"] > r["kbid"] and r["iask"] - r["ibid"] <= 0.06]
        why = defaultdict(int)
        for r in rs:
            why["ok" if r["ok"] else r["why"]] += 1
        out["%s|%s" % k] = {
            "markets": len({r["slug"] for r in rs}),
            "samples": len(rs),
            "fair_ok_pct": round(100 * sum(r["ok"] for r in rs) / len(rs), 1),
            "why": dict(why),
            "intl_two_sided_pct": round(100 * len(two) / len(rs), 1),
            "intl_spread_med": q(sp, .5) and round(q(sp, .5), 3),
            "intl_spread_p90": q(sp, .9) and round(q(sp, .9), 3),
            "intl_unchanged_med_s": q(age, .5),
            "intl_unchanged_p90_s": q(age, .9),
            "sources": dict(sorted({s_: sum(1 for r in rs if r.get(
                "source") == s_) for s_ in {r.get("source") for r in rs
                                            if r.get("source")}}.items())),
            "intl_top_min_side_usd_med": q(dep, .5) and round(q(dep, .5), 1),
            "kalshi_quoted_pct": round(100 * len(kb) / len(rs), 1),
            "kalshi_chg_age_med_s": q([r["kchg"] for r in kb
                                       if r["kchg"] is not None], .5),
            "agree_n": len(agree),
            "agree_med": agree and round(st.median(agree), 4),
            "agree_p90": agree and round(q(agree, .9), 4),
            "agree_le_004_pct": agree and round(
                100 * sum(a <= 0.04 for a in agree) / len(agree), 1)}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
