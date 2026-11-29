"""Tables from inv_queue_result.json (see inv_queue_eval.py).
    python3 analysis/l5/sports/throughput/inv_queue_report.py > \
        analysis/l5/sports/throughput/INV_QUEUE_20261129.txt"""
import json
R = json.load(open("analysis/l5/sports/throughput/inv_queue_result.json"))
print("OFFLINE / THEORETICAL / PRE-REWARD. Nothing here is realized.")
for g in sorted(R):
    for n in sorted(R[g]):
        labs = list(R[g][n])
        labs.sort(key=lambda x: (x[:2] != "B0", x))
        fills = sorted({f for lab in labs for f in R[g][n][lab]})
        for f in fills:
            b = R[g][n][labs[0]].get(f)
            if not b:
                continue
            print("\n== group %s  %s  fill=%s  (%.2f recorded h)" % (
                g, n, f, b["hours"]))
            print("%-52s %5s %5s %7s %16s %6s %6s %6s %6s %7s %7s %6s %6s "
                  "%5s %7s %5s" % (
                      "variant", "fills", "ctr", "pnl", "paired+/-SE(n)",
                      "worst", "unpPk", "orders", "cancel", "ord/fil",
                      "req/fil", "samePx", "kept", "pairs", "pair_s",
                      "defC"))
            for lab in labs:
                s = R[g][n][lab].get(f)
                if not s:
                    continue
                p = s.get("paired") or [0, 0, 0]
                fl = s["fills"]
                print("%-52s %5d %5.0f %+7.2f %+6.2f+/-%4.2f(%2d) %+6.2f "
                      "%6.2f %6d %6d %7s %7s %6d %6d %5d %7s %5d" % (
                          lab[:52], fl, s["contracts"], s["pnl"], p[0],
                          p[1], p[2], s["worst"], s["unp_peak"],
                          s["orders"], s["cancels"],
                          "%.0f" % (s["orders"] / fl) if fl else "-",
                          "%.0f" % (s["requests"] / fl) if fl else "-",
                          s["same_px"], s["kept_tol"], s["pairs"],
                          s["pair_s_median"], s["deferred_complete"]))
