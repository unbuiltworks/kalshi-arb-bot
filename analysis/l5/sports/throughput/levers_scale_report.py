"""Print levers_scale_result.json as tables (THEORETICAL, pre-reward)."""
import json
import sys
R = json.load(open("analysis/l5/sports/throughput/levers_scale_result.json"))
F = ("touch", "through", "queue")
for g in [a for a in sys.argv[1:]] or [k for k in R if k != "hours"]:
    for n in R[g]:
        h = R["hours"][n]
        print("\n=== %s | %s (%.2f h) ===" % (g, n, h))
        print("variant | per fill model [touch / through / queue]: settled "
              "P&L $, fills, paired vs first row $ +/- SE (n) | worst "
              "market $ | peak unpaired $ | orders (queue) | resting $ tw "
              "(queue)")
        for lab, v in R[g][n].items():
            def col(k, fmt="%s"):
                return " / ".join(fmt % v[f][k] for f in F)
            print("%s | %s | %s | %s | %s | %s | %d | %.2f" % (
                lab, col("pnl", "%+.2f"), col("fills", "%d"),
                " / ".join("%+.2f+/-%.2f (%d)" % tuple(v[f]["paired"])
                           for f in F),
                col("worst", "%+.2f"), col("unp_peak", "%.2f"),
                v["queue"]["orders"], v["queue"]["rest_tw"]))
        print("markouts (mean cents; fair of our side after the fill - "
              "price paid), queue model:")
        for lab, v in R[g][n].items():
            mo = v["queue"].get("markouts") or {}
            if mo:
                print("  %s: %s" % (lab, "; ".join(
                    "%s %+.2fc (n %d)" % (k, x["mean_c"], x["n"])
                    for k, x in mo.items())))
