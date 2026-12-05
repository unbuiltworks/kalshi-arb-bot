#!/usr/bin/env python3
"""Transfer check on OUR venue's recorder tape (HYPOTHETICAL orders, markouts are NOT P&L).

RN1's maker adds after the bought side FELL >= 2c in the prior 300 s mark out better than adds after it
ROSE >= 2c (rn1_markouts.py section I). Does the same placement-time split separate value on the PMUS
sports tape? This runs scripts/l5_sports_eval/queue_position_tape.py UNCHANGED (via runpy; its own
tables are written to the scratch paths given) and splits its hypothetical 1-share touch fills by the
momentum of the bought side's mid between placement-300 s and placement (known at placement).

usage: rn1_tape_momentum.py <scratch_dir> <out.txt>
  (inputs: the committed evidence copies listed in queue_position_tape.py's header)
"""
import os
import random
import runpy
import sys
from collections import defaultdict

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
Q = os.path.join(REPO, "reports/evidence/queue_position_20261205")


def main():
    scratch, out = sys.argv[1], sys.argv[2]
    os.makedirs(scratch, exist_ok=True)
    sys.argv = ["queue_position_tape.py", os.path.join(Q, "tape_ws_status_touch_1800_1940Z.jsonl.gz"),
                os.path.join(Q, "tape_markets_public_bbo.json"),
                os.path.join(REPO, "reports/evidence/sports_winwin_20261205/phase3/catalogue_index.json"),
                os.path.join(scratch, "qp.md"), os.path.join(scratch, "qp.json"),
                os.path.join(Q, "tape_trade_rows_1800_1950Z.json.gz")]
    g = runpy.run_path(os.path.join(REPO, "scripts/l5_sports_eval/queue_position_tape.py"), run_name="__main__")
    rows, mid_at, cut = g["rows"], g["mid_at"], g.get("cut")
    fills = [r for r in rows if r["filled"]]
    for r in fills:
        a, b = mid_at(r["slug"], r["t0"]), mid_at(r["slug"], r["t0"] - 300)
        if a is None or b is None:
            r["mom"] = None
        else:
            r["mom"] = (a - b) if r["side"] == "YES" else (b - a)
    rng = random.Random(3)

    def boot(R, key):
        R = [x for x in R if x.get(key) is not None]
        if len(R) < 3:
            return None
        by = defaultdict(list)
        for x in R:
            by[x["slug"]].append(x[key])
        ks = list(by)
        est = 100 * sum(x[key] for x in R) / len(R)
        bs = []
        for _ in range(1000):
            s = [by[ks[rng.randrange(len(ks))]] for _ in ks]
            n = sum(len(v) for v in s)
            bs.append(100 * sum(sum(v) for v in s) / n)
        bs.sort()
        return est, bs[50], bs[949], len(R), len(ks)
    lines = ["HYPOTHETICAL 1-share touch orders on the PMUS sports recorder tape (5 Dec 18:00-19:50Z), split by",
             "the bought side's mid change over the 300 s before placement. edge60 = +60 s mid - price (markout,",
             "NOT P&L); settled = public final price - price. 90% CI: market bootstrap.",
             f"time split used by the tape script: {cut}", ""]
    bins = ((-1, -0.02, "fell >= 2c"), (-0.02, -0.005, "fell 0.5-2c"), (-0.005, 0.005, "flat"),
            (0.005, 0.02, "rose 0.5-2c"), (0.02, 1, "rose >= 2c"))
    for fam in ("tennis", "table tennis", "TT props", "ALL sports"):
        for qc in ("FRONT", "BACK"):
            lines.append(f"{fam} / {qc}")
            for lo, hi, nm in bins:
                R = [r for r in fills if r["qc"] == qc and r["mom"] is not None and lo < r["mom"] <= hi and
                     (r["fam"] == fam or (fam == "ALL sports" and r["fam"] != "BTC15m"))]
                e, s_ = boot(R, "edge"), boot(R, "settled")
                h = []
                if cut is not None:
                    for part in (lambda x: x["t0"] < cut, lambda x: x["t0"] >= cut):
                        RR = [x for x in R if part(x) and x.get("edge") is not None]
                        h.append(100 * sum(x["edge"] for x in RR) / len(RR) if RR else float("nan"))
                lines.append(f"  {nm:12s} " + (f"edge60 {e[0]:+6.2f} [{e[1]:+6.2f},{e[2]:+6.2f}] fills {e[3]:5d} mkts {e[4]:4d}"
                                              if e else "edge60 n/a") +
                             (f" | settled {s_[0]:+6.2f} [{s_[1]:+6.2f},{s_[2]:+6.2f}]" if s_ else " | settled n/a") +
                             (f" | edge60 halves {h[0]:+.2f} / {h[1]:+.2f}" if h else ""))
            lines.append("")
    open(out, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
