"""Owner #251: linear prospective-quantity inventory charge (a) vs marginal
whole-book risk (b, src/pmus_rn1_marginal_inv) in the adaptive entry edge.
OFFLINE / THEORETICAL / PRE-REWARD (modelled maker fills; settled = the
recorded settlement of the modelled fills). Nothing here is realized.
Adaptive-edge proxy: base 0.005 + inventory term, conservative fair
(AE_UNC_K=1), independent fair required; vol term not modelled.
OOS_28nov is held out; IS_21nov shown for reference.

    python3 analysis/l5/sports/throughput/marginal_inv.py
"""
import json, multiprocessing as mp, os, sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402
from levers_scale import _markouts  # noqa: E402

OUT = "analysis/l5/sports/throughput/marginal_inv_result.json"
AE = dict(SCM.LIVE_POL, ev_fill_loss="0.005")
VARIANTS = {"a_linear": dict(AE, conc="0.005"),
            "b_marginal": dict(AE, marg_inv=["0.01", "0.005"]),
            "b_marginal_sig2x": dict(AE, marg_inv=["0.02", "0.005"])}
_D = {}


def job(a):
    name, label, qty, fill = a
    B.PRODUCTION_CFG["qty"] = qty
    if name not in _D:
        _D[name] = SCM.load(name)
    d = _D[name]
    r = SCM.run(d, VARIANTS[label], dict(SCM.LIVE_SIM, keep_fills=True), fill)
    s = SCM.summary(r)
    s["contracts"] = sum(float(x["contracts"]) for x in r["rows"])
    s["tf_neg_ev"] = sum(int(x["decisions"].get("tf_negative_ev", 0))
                         for x in r["rows"])
    mo = _markouts(d, r)
    for h in ("60s", "300s"):
        k = [v for kk, v in mo.items() if kk.endswith("open_" + h)]
        n = sum(v["n"] for v in k)
        s["mo_open_" + h] = round(sum(v["mean_c"] * v["n"] for v in k) / n,
                                  2) if n else None
    return a, s


def main():
    jobs = [(n, lb, q, f) for n in ("OOS_28nov", "IS_21nov")
            for f in (("touch", "through", "queue") if n == "OOS_28nov"
                      else ("touch", "through"))
            for q in ("2", "5") for lb in VARIANTS]
    with mp.Pool(min(4, os.cpu_count() or 1)) as p:
        res = p.map(job, jobs)
    json.dump({"label": "OFFLINE THEORETICAL pre-reward, never realized",
               "rows": [dict(set=k[0], variant=k[1], qty=k[2], fill=k[3], **v)
                        for k, v in res]}, open(OUT, "w"), indent=1,
              default=str)
    print("%-9s %-7s %-3s %-17s %6s %6s %5s %6s %8s %7s %6s %6s" % (
        "set", "fill", "q", "variant", "orders", "negEV", "fills", "ctrs",
        "settled", "worst", "mo60c", "mo300"))
    for k, v in res:
        print("%-9s %-7s %-3s %-17s %6d %6d %5d %6.0f %8.2f %7.2f %6s %6s" % (
            k[0], k[3], k[2], k[1], v["orders"], v["tf_neg_ev"], v["fills"],
            v["contracts"], v["pnl"], v["worst"], v["mo_open_60s"],
            v["mo_open_300s"]))


if __name__ == "__main__":
    main()
