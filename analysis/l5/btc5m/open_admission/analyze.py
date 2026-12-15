"""Summarise the opening-admission grid (MODELLED; nothing here is realized). Usage: analyze.py <grid dir>

Per policy and fill configuration: windows, opening rate, mean opening time, windows one-sided at the end,
completed pairs (matched shares), maker fills and the unfilled share of post-only orders (missed fills),
adverse selection (own-side mid 30 s after a maker fill minus the mid at the fill, per share; negative = against
us), residual (unmatched) P&L at settlement, net per window, and the PAIRED difference vs BAND_40_60 on the same
windows (mean +- SE, 95% window-bootstrap CI)."""
import collections
import glob
import json
import os
import random
import sys

G = sys.argv[1]
POLS = ["BAND_40_60", "BAND_30_70", "BAND_20_80", "PAIR_ECON"]


def load(pol, cfg):
    f = os.path.join(G, "%s_%s.jsonl" % (pol, cfg))
    if not os.path.exists(f):
        return {}
    return {r["w"]: r for r in (json.loads(l) for l in open(f))}


def opened_t(r):
    for t, why, owhy, _m in r["whys"]:
        pass
    ts = [f["t"] for f in r["fills"]]
    return min(ts) if ts else None


def stats(rows):
    n = len(rows)
    op = [r for r in rows if r["sent_post_only"] > 0]
    mk = [f for r in rows for f in r["fills"] if f["maker"]]
    sh = sum(f["qty"] for f in mk)
    adv = sum(f["qty"] * (f["m30"] - f["m0"]) for f in mk) / sh if sh else float("nan")
    edge = sum(f["qty"] * (f["m30"] - f["px"]) for f in mk) / sh if sh else float("nan")
    unfilled = sum(r["sent_post_only"] for r in rows) - len(mk)
    return {"n": n, "open": len(op), "one_sided": sum(1 for r in rows if r["resid_qty"] >= 0.01),
            "pairs": sum(r["matched"] for r in rows), "mfills": len(mk), "msh": sh,
            "unfilled_frac": unfilled / max(1, sum(r["sent_post_only"] for r in rows)),
            "adv30": adv, "edge30": edge, "taker": sum(r["taker_sent"] for r in rows),
            "matched_pnl": sum(r["matched_pnl"] for r in rows), "resid_pnl": sum(r["resid_pnl"] for r in rows),
            "net": sum(r["net"] for r in rows)}


def paired(a, b, seed=7):
    ws = sorted(set(a) & set(b))
    d = [b[w]["net"] - a[w]["net"] for w in ws]
    n = len(d)
    if n < 2:
        return n, float("nan"), float("nan"), (float("nan"), float("nan")), 0
    m = sum(d) / n
    se = (sum((x - m) ** 2 for x in d) / (n - 1) / n) ** 0.5
    rnd = random.Random(seed)
    bs = sorted(sum(rnd.choice(d) for _ in range(n)) / n for _ in range(2000))
    return n, m, se, (bs[49], bs[1949]), sum(1 for x in d if abs(x) > 1e-9)


def main():
    cfgs = sorted({os.path.basename(f)[len(p) + 1:-6] for p in POLS for f in glob.glob(os.path.join(G, p + "_*.jsonl"))})
    out = []
    for sets in (("LIVE150",), ("DEC0405",), ("LIVE150", "DEC0405")):
        out.append("\n### windows: %s\n" % "+".join(sets))
        out.append("| cfg | policy | n | opened | one-sided | pairs sh | maker fills (sh) | unfilled PO | adv30 /sh | "
                   "mid30-px /sh | taker | matched $ | residual $ | net $ | net/w | paired diff/w vs BAND_40_60 +- SE "
                   "[95% CI] (windows changed) |")
        out.append("|" + "---|" * 16)
        for cfg in cfgs:
            base = {w: r for w, r in load("BAND_40_60", cfg).items() if r["set"] in sets}
            for pol in POLS:
                d = {w: r for w, r in load(pol, cfg).items() if r["set"] in sets}
                if not d:
                    continue
                s = stats(list(d.values()))
                n, m, se, ci, ch = paired(base, d)
                out.append("| %s | %s | %d | %d | %d | %.2f | %d (%.2f) | %.2f | %+.4f | %+.4f | %d | %+.3f | %+.3f | "
                           "%+.3f | %+.4f | %s |" % (
                               cfg, pol, s["n"], s["open"], s["one_sided"], s["pairs"], s["mfills"], s["msh"],
                               s["unfilled_frac"], s["adv30"], s["edge30"], s["taker"], s["matched_pnl"],
                               s["resid_pnl"], s["net"], s["net"] / max(1, s["n"]),
                               "-" if pol == "BAND_40_60" else "%+.4f +- %.4f [%+.4f, %+.4f] (%d)" % (m, se, ci[0], ci[1], ch)))
    # seed-averaged central HAZ, LIVE150 + DEC0405
    out.append("\n### HAZ central, mean of seeds 0-2 per window, paired vs BAND_40_60\n")
    out.append("| windows | policy | n | net/w | paired diff/w +- SE | 95% CI |")
    out.append("|---|---|---|---|---|---|")
    for sets in (("LIVE150",), ("DEC0405",), ("LIVE150", "DEC0405")):
        avg = {}
        for pol in POLS:
            acc = collections.defaultdict(list)
            for s_ in (0, 1, 2):
                for w, r in load(pol, "HAZ_central_s%d_lat0" % s_).items():
                    if r["set"] in sets:
                        acc[w].append(r["net"])
            avg[pol] = {w: {"net": sum(v) / len(v)} for w, v in acc.items() if len(v) == 3}
        for pol in POLS:
            n, m, se, ci, _ = paired(avg["BAND_40_60"], avg[pol])
            nw = sum(r["net"] for r in avg[pol].values()) / max(1, len(avg[pol]))
            out.append("| %s | %s | %d | %+.4f | %s | %s |" % ("+".join(sets), pol, len(avg[pol]), nw,
                                                                "-" if pol == "BAND_40_60" else "%+.4f +- %.4f" % (m, se),
                                                                "-" if pol == "BAND_40_60" else "[%+.4f, %+.4f]" % ci))
    # where the policies differ: windows the band refused, by first-book mid bucket
    out.append("\n### Windows the 0.40-0.60 band never opened (HAZ central s0, LIVE150+DEC0405): what PAIR_ECON did\n")
    b = load("BAND_40_60", "HAZ_central_s0_lat0")
    p = load("PAIR_ECON", "HAZ_central_s0_lat0")
    ws = [w for w in b if w in p and b[w]["sent_post_only"] == 0 and b[w]["set"] != "MHLIVE"]
    s = stats([p[w] for w in ws])
    out.append("band-refused windows: %d; PAIR_ECON opened %d, one-sided at end %d, pairs %.2f sh, maker fills %d, "
               "adv30 %+.4f/sh, matched %+.3f, residual %+.3f, net %+.3f (%+.4f/w)" % (
                   len(ws), s["open"], s["one_sided"], s["pairs"], s["mfills"], s["adv30"], s["matched_pnl"],
                   s["resid_pnl"], s["net"], s["net"] / max(1, len(ws))))
    print("\n".join(out))


main()
