#!/usr/bin/env python3
"""Render results.json into markdown tables (results.md)."""
import json, sys
R = json.load(open(sys.argv[1]))
C = ["n", "pair_rate", "t_complete_med_s", "pair_cost_mean", "unpaired_n", "unpaired_win", "unpaired_implied",
     "unpaired_loss_usd", "matched_usd", "resid_usd", "net_per_share", "net_per_share_ci", "roc_pooled", "mo5", "mo15", "mo60", "mo_cov", "taker_like"]
def tab(t, cols=C):
    o = ["| bucket | " + " | ".join(cols) + " |", "|" + "---|" * (len(cols) + 1)]
    for b, v in t.items():
        o.append(f"| {b} | " + " | ".join(str(v.get(c, "")) for c in cols) + " |")
    return "\n".join(o)
out = []
for tr, r in R.items():
    out += [f"\n## {tr}\n", "### All episodes", tab(r["all"]), "\n41-60 split", tab(r["split_41_60"]),
            "\nBucket vs rest, net/share permutation p (raw, Holm):", str(r["tests_all"])]
    if "trem_x_bucket" in r:
        out.append("\n### Time remaining at opening x bucket (n / pair_rate / net_per_share)")
        ks = list(r["all"].keys()); out.append("| trem | " + " | ".join(ks) + " |"); out.append("|" + "---|" * (len(ks) + 1))
        for lbl, row in r["trem_x_bucket"].items():
            out.append(f"| {lbl} | " + " | ".join(f"{row[k]['n']}/{row[k]['pair_rate']}/{row[k]['net_per_share']}" for k in ks) + " |")
    out += ["\n### Favourite vs underdog", tab(r["fav_vs_dog"])]
    if "vol" in r:
        out += [f"\n### Volatility (pre-open 60 s pseudo-tape range, median {r['vol']['median_range60']})", "low", tab(r["vol"]["low"], C[:12]), "high", tab(r["vol"]["high"], C[:12])]
    out += ["\n### Taker-like inference", "likely taker", tab(r["taker_like"]["likely_taker"], C[:12]), "other", tab(r["taker_like"]["other"], C[:12])]
    if "holdout" in r:
        h = r["holdout"]
        out += [f"\n### Chronological holdout (train {h['train_n']} / test {h['test_n']}), Spearman rank corr of bucket net/share train->test: {h['rank_corr_spearman']}",
                "train", tab(h["train"], C[:12]), "test", tab(h["test"], C[:12]), "test bucket-vs-rest p (raw, Holm): " + str(h["tests_test"]),
                "\nUnderdog-strand hypothesis: " + json.dumps(h["underdog_hypothesis"])]
open(sys.argv[2], "w").write("\n".join(out))
