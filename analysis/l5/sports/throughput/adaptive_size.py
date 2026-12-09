"""Opening / extension / ladder SIZE on both recorded slates (29 Nov).
OFFLINE / THEORETICAL / PRE-REWARD trading P&L; settled = recorded
settlement of the modelled fills. Fixed sizes 2 / 5 / 10 / 20 (10 and 20 are
RESEARCH ONLY) and an adaptive 2-5 proxy (the harness's size_edge: the clip
rises with the bid's edge over the required edge -- the engine's
PMUS_RN1_ADAPTIVE_SIZE additionally tests every cap and the inventory term
at the final quantity). Live caps: $12 a market, $5 residual, $60 campaign,
2 slots (as common.LIVE_SIM). IS_21nov is in-sample (the lever was tuned on
nothing here); OOS_28nov is the held-out slate, and the only one with
displayed depth (queue fills) and programme rows for reward qualification.

Reward columns (OOS only, THEORETICAL, never realized): per fill, the
side's displayed depth from the touch through our level plus our size
compared with the programme's targetSize ("qual" = reaches it) and our
naive share of the walked size there (competition-adjusted share proxy).

    python3 analysis/l5/sports/throughput/adaptive_size.py [programmes.json]
"""
import json
import multiprocessing as mp
import os
import sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402
from levers_scale import _markouts  # noqa: E402

OUT = "analysis/l5/sports/throughput/adaptive_size_result.json"
L = SCM.LIVE_POL
SIM = dict(SCM.LIVE_SIM)
ADAPT = [["0.005", "3"], ["0.01", "4"], ["0.02", "5"]]
VARIANTS = {"Q2 (live)": ("2", L), "Q5": ("5", L),
            "Q10 research": ("10", L), "Q20 research": ("20", L),
            "A2-5 adaptive proxy": ("2", dict(L, size_edge=ADAPT))}
PROG = {}
_D = {}


def _data(n):
    if n not in _D:
        _D[n] = SCM.load(n)
    return _D[n]


def _reward(d, r):
    fr, _m = d
    n = qual = 0
    sh = 0.0
    for row in r["rows"]:
        tp = None
        for p in (PROG.get(row["slug"]) or {}).get("timePeriods") or []:
            tp = float(p.get("targetSize") or 0) or tp
        if not tp:
            continue
        ts = [f["t"] for f in fr[row["slug"]]]
        import bisect
        for f in row.get("fill_list") or []:
            i = max(0, bisect.bisect_right(ts, f["t"]) - 1)
            fz = fr[row["slug"]][i]
            lv = fz.get("bl") if f["side"] == "YES" else fz.get("al")
            px = float(f["px"]) if f["side"] == "YES" else 1 - float(f["px"])
            walk = 0.0
            for p_, q_ in lv or []:
                p_ = float(p_)
                if (f["side"] == "YES" and p_ + 1e-9 >= px) or \
                        (f["side"] == "NO" and p_ - 1e-9 <= px):
                    walk += float(q_)
            q = float(f["qty"])
            n += 1
            qual += (walk + q) >= tp
            sh += q / (walk + q)
    return {"fills_with_programme": n,
            "qual_frac": round(qual / n, 3) if n else None,
            "mean_share_proxy": round(sh / n, 5) if n else None}


def job(a):
    name, label, fill = a
    qty, pol = VARIANTS[label]
    B.PRODUCTION_CFG["qty"] = qty
    d = _data(name)
    r = SCM.run(d, pol, dict(SIM, keep_fills=True), fill)
    s = SCM.summary(r)
    s["contracts"] = sum(float(x["contracts"]) for x in r["rows"])
    mo = _markouts(d, r)
    for h in ("60s", "300s"):
        k = [v for kk, v in mo.items() if kk.endswith("open_" + h)]
        n = sum(v["n"] for v in k)
        s["mo_open_" + h] = round(sum(v["mean_c"] * v["n"] for v in k) / n,
                                  2) if n else None
    s["reward"] = _reward(d, r) if name == "OOS_28nov" else None
    return (name, label, fill), s


def main():
    if len(sys.argv) > 1:
        PROG.update(json.load(open(sys.argv[1])))
    jobs = [(n, lb, f) for n in ("IS_21nov", "OOS_28nov")
            for f in (("touch", "through") if n == "IS_21nov"
                      else ("touch", "through", "queue"))
            for lb in VARIANTS]
    with mp.Pool(min(4, os.cpu_count() or 1)) as p:
        res = dict(p.map(job, jobs))
    out = {"label": "OFFLINE THEORETICAL pre-reward; reward columns are "
                    "THEORETICAL qualification proxies, never realized",
           "rows": [dict(set=k[0], variant=k[1], fill=k[2], **v)
                    for k, v in res.items()]}
    json.dump(out, open(OUT, "w"), indent=1, default=str)
    print("%-9s %-6s %-20s %5s %7s %8s %7s %7s %7s %6s %6s" % (
        "set", "fill", "variant", "fills", "ctrs", "settled", "worst",
        "mo60c", "mo300c", "qual", "share"))
    for k, v in res.items():
        rw = v["reward"] or {}
        print("%-9s %-6s %-20s %5d %7.0f %8.2f %7.2f %7s %7s %6s %6s" % (
            k[0], k[2], k[1], v["fills"], v["contracts"], v["pnl"],
            v["worst"], v["mo_open_60s"], v["mo_open_300s"],
            rw.get("qual_frac"), rw.get("mean_share_proxy")))


if __name__ == "__main__":
    main()
