"""OFFLINE, MODELED. altB@0.04 with a fixed 4 s post-add decision delay versus zero delay and stop, 239 at-bid
windows. One fixed value, no sweep. Not fill evidence, not realized.
  python analysis/l5/btc5m/portfolio/delay4.py <trace json>... --out <json>
"""
import json
import sys
from collections import Counter
from decimal import Decimal as D

UP, DOWN, Z = "UP", "DOWN", D(0)
ARMS = ["stop", "altB@0.04", "altB@0.04+delay4"]
POST = ("SELECTOR_ADMISSION", "POST_PAIR_NOT_AN_ADMISSION")


def med(v):
    v = sorted(v)
    return None if not v else float(v[len(v) // 2])


def split(x, winner):
    q = {k: D(x["inv"][k][0]) for k in (UP, DOWN)}
    c = {k: D(x["inv"][k][1]) for k in (UP, DOWN)}
    two = min(q.values()) > 0
    if not two or q[UP] == q[DOWN]:
        return two, Z, Z, None
    h = UP if q[UP] > q[DOWN] else DOWN
    g = q[h] - min(q.values())
    return two, g, c[h] / q[h] * g, winner == h


def main(argv):
    recs = [r for f in argv[1:argv.index("--out")] for r in json.load(open(f))]
    out = {"windows": len(recs), "errors": sum(1 for r in recs for a in ARMS if "error" in r[a]), "arms": {}}
    for a in ARMS:
        st, tot, worst = Counter(), Counter(), None
        for r in recs:
            x = r[a]
            v = D(x["settled"])
            worst = v if worst is None else min(worst, v)
            two, g, cost, won = split(x, r["winner"])
            tot["settled"] += v
            tot["fees"] += D(str(x["fees"]))
            st["both_payoffs_positive"] += D(x["pay_up"]) > 0 and D(x["pay_down"]) > 0
            st["post_pair_fills"] += sum(1 for f in x["fills"] if f[4] in POST)
            st["fills_outside_admission"] += sum(1 for f in x["fills"] if f[4] == "POST_PAIR_NOT_AN_ADMISSION")
            if g > 0:
                st["two_sided_ending_unequal"] += 1
                st["unmatched_side_won" if won else "unmatched_side_lost"] += 1
                tot["unmatched_cost"] += cost
                if not won:
                    tot["unmatched_lost_cost"] += cost
        out["arms"][a] = dict(st, **{k: str(v) for k, v in tot.items()}, worst_window=str(worst))
    d = "altB@0.04+delay4"
    for ref in ("stop", "altB@0.04"):
        ds = sorted(((D(r[d]["settled"]) - D(r[ref]["settled"]), r["key"]) for r in recs))
        neg, pos = [x for x in ds if x[0] < 0], [x for x in ds if x[0] > 0]
        out["delay4_vs_" + ref] = {
            "sum": str(sum(x[0] for x in ds)), "better": len(pos), "worse": len(neg), "same": len(ds) - len(pos) - len(neg),
            "sum_better": str(sum(x[0] for x in pos)), "sum_worse": str(sum(x[0] for x in neg)),
            "worst_delta": str(ds[0][0]), "best_delta": str(ds[-1][0]),
            "top5_gain_share_of_gains": None if not pos else str((sum(x[0] for x in pos[-5:]) / sum(x[0] for x in pos)).quantize(D("0.001"))),
            "top5_loss_share_of_losses": None if not neg else str((sum(x[0] for x in neg[:5]) / sum(x[0] for x in neg)).quantize(D("0.001")))}
    # waits actually served, and completions
    el, never, withheld = [], 0, 0
    miss = gain = 0
    for r in recs:
        log = r[d]["trace"]["log"]
        seen = {}
        for x in log:
            dl = x.get("delay") or {}
            withheld += dl.get("withheld") or 0
            s = dl.get("since")
            if s is not None and s not in seen:
                seen[s] = None
            if s is not None and dl.get("eligible") and seen[s] is None:
                seen[s] = x["t"]
        for s, e in seen.items():
            if e is None:
                never += 1
            else:
                el.append(e - s)
        eq = lambda a_: D(r[a_]["inv"][UP][0]) == D(r[a_]["inv"][DOWN][0])
        two = lambda a_: min(D(r[a_]["inv"][UP][0]), D(r[a_]["inv"][DOWN][0])) > 0
        if two("altB@0.04") and eq("altB@0.04") and not eq(d):
            miss += 1
        if two(d) and eq(d) and not eq("altB@0.04"):
            gain += 1
    out["waits"] = {"served": len(el), "never_eligible_before_window_end": never, "elapsed_s_median": med(el),
                    "elapsed_s_min": None if not el else min(el), "elapsed_s_max": None if not el else max(el),
                    "fresh_quotes_withheld": withheld}
    out["completion"] = {"windows_equal_in_B_but_unequal_with_delay": miss, "windows_equal_with_delay_but_unequal_in_B": gain}
    json.dump(out, open(argv[argv.index("--out") + 1], "w"), indent=1)
    print(json.dumps(out, indent=0))


if __name__ == "__main__":
    main(sys.argv)
