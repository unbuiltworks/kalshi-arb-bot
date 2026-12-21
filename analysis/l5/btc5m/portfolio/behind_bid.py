"""OFFLINE, MODELED. Five arms on the 239 at-bid windows: stop, B, and B with post-pair quotes capped at
(side best bid - 3 ticks) for adds, complements, or both. Not fill evidence, not realized. No tuning.
  python analysis/l5/btc5m/portfolio/behind_bid.py <trace json>... --out <json>
"""
import json
import sys
from collections import Counter
from decimal import Decimal as D

UP, DOWN, Z = "UP", "DOWN", D(0)
ARMS = ["stop", "altB@0.04", "altB@0.04+adds", "altB@0.04+comps", "altB@0.04+both"]
POST = ("SELECTOR_ADMISSION", "POST_PAIR_NOT_AN_ADMISSION")


def main(argv):
    recs = [r for f in argv[1:argv.index("--out")] for r in json.load(open(f))]
    out = {"windows": len(recs), "errors": sum(1 for r in recs for a in ARMS if "error" in r[a]), "arms": {}}
    for a in ARMS:
        st = Counter()
        tot = {k: Z for k in ("settled", "unmatched_qty", "unmatched_cost", "unmatched_lost_cost", "vs_stop_neg",
                              "vs_stop_pos", "vs_B_neg", "vs_B_pos", "one_sided", "two_sided")}
        worst, bh = None, Counter()
        for r in recs:
            x, s, b = r[a], D(r["stop"]["settled"]), D(r["altB@0.04"]["settled"])
            v = D(x["settled"])
            q = {k: D(x["inv"][k][0]) for k in (UP, DOWN)}
            c = {k: D(x["inv"][k][1]) for k in (UP, DOWN)}
            tot["settled"] += v
            worst = v if worst is None else min(worst, v)
            two = min(q.values()) > 0
            tot["two_sided" if two else "one_sided"] += v
            st["two_sided_windows"] += two
            st["both_payoffs_positive"] += D(x["pay_up"]) > 0 and D(x["pay_down"]) > 0
            st["settled_positive"] += v > 0
            st["post_pair_fills"] += sum(1 for f in x["fills"] if f[4] in POST)
            st["fills_outside_admission"] += sum(1 for f in x["fills"] if f[4] == "POST_PAIR_NOT_AN_ADMISSION")
            st["admitted"] += x["admitted"]
            if two and q[UP] != q[DOWN]:
                h = UP if q[UP] > q[DOWN] else DOWN
                g = q[h] - min(q.values())
                cost = c[h] / q[h] * g
                st["two_sided_ending_unequal"] += 1
                tot["unmatched_qty"] += g
                tot["unmatched_cost"] += cost
                if r["winner"] != h:
                    st["unmatched_side_lost"] += 1
                    tot["unmatched_lost_cost"] += cost
                else:
                    st["unmatched_side_won"] += 1
            for name, ref in (("stop", s), ("B", b)):
                d = v - ref
                st[f"better_than_{name}"] += d > 0
                st[f"worse_than_{name}"] += d < 0
                tot[f"vs_{name}_pos" if d > 0 else f"vs_{name}_neg"] += d
            st["fewer_post_pair_fills_than_B"] += sum(1 for f in x["fills"] if f[4] in POST) < \
                sum(1 for f in r["altB@0.04"]["fills"] if f[4] in POST)
            for d_ in x["trace"]["log"]:
                for k, n in (d_.get("behind") or {}).items():
                    if k != "quotes":
                        bh[k] += n
                for qq in (d_.get("behind") or {}).get("quotes") or ():
                    if qq[2] != qq[3]:
                        bh["changed_" + qq[1]] += 1
                        bh["ticks_lowered_sum_" + qq[1]] += int((D(qq[2]) - D(qq[3])) * 100)
        ref_s = sum(D(r["stop"]["settled"]) for r in recs)
        ref_b = sum(D(r["altB@0.04"]["settled"]) for r in recs)
        out["arms"][a] = dict(st, **{k: str(v) for k, v in tot.items()}, worst_window=str(worst),
                              delta_vs_stop=str(tot["settled"] - ref_s), delta_vs_B=str(tot["settled"] - ref_b),
                              quote_changes=dict(bh))
    json.dump(out, open(argv[argv.index("--out") + 1], "w"), indent=1)
    for a in ARMS:
        x = out["arms"][a]
        print(a, {k: x[k] for k in ("settled", "delta_vs_stop", "delta_vs_B", "both_payoffs_positive", "settled_positive",
              "two_sided_ending_unequal", "unmatched_qty", "unmatched_cost", "unmatched_side_lost", "unmatched_side_won",
              "unmatched_lost_cost", "worst_window", "post_pair_fills", "fills_outside_admission", "better_than_B",
              "worse_than_B", "vs_B_pos", "vs_B_neg", "better_than_stop", "worse_than_stop", "vs_stop_pos", "vs_stop_neg",
              "fewer_post_pair_fills_than_B", "two_sided", "one_sided") if k in x}, x["quote_changes"])


if __name__ == "__main__":
    main(sys.argv)
