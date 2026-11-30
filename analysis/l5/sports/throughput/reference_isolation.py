"""Reference isolation (30 Nov, operator #251): the two positive-campaign
releases (010af7729 = trading-first, 2 slots; 1c92611cf = four-market,
pause-depth, rotation, pace 3/min) against production da0efe140 (code
ab3c592f3: adaptive edge base 0.01 + 0.01/unpaired contract + uncertainty
+ volatility, adaptive size 2-5, 3 slots, ladder 2), one term at a time,
on identical recorded inputs.

OFFLINE / THEORETICAL / PRE-REWARD: modelled maker fills (touch; queue on
the 28 Nov depth tape), 3 s latency, maker fee 0, settled = recorded
settlement of the modelled fills. Rewards, Kalshi live fair and reward
admission are NOT on these tapes (not modelled). Production values are as
its own boot / RN1_QUOTE logs show them (adaptive base 0.01, inv 0.01);
the adaptive size is the harness's size_edge proxy. IS_21nov in-sample,
OOS_28nov held out. Nothing here is realized.

Competitive residence = seconds a level-0 opening/extension bid rested at
or ahead of the venue touch (decompose rest_at + rest_ahead).

    python3 analysis/l5/sports/throughput/reference_isolation.py
"""
import json
import multiprocessing as mp
import sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402
from levers_scale import _markouts  # noqa: E402

OUT = "analysis/l5/sports/throughput/reference_isolation_result.json"
L = dict(SCM.LIVE_POL)
PD = {"pause_depth": True, "pause_min_size": True,
      "pause_completions_normal": True}
ROT = {"econ_rotate": True, "rot_margin": "0.02", "rot_min_edge": "0",
       "rot_min_hold_s": 300.0, "rot_backoff_s": 600.0, "rot_gap_s": 600.0,
       "rot_persist_s": 600.0}
ADAPT = [["0.005", "3"], ["0.01", "4"], ["0.02", "5"]]
AE = {"base": "0.01", "inv": "0.01", "unc_k": "1", "vol_k": "1"}
PROD_POL = dict(L, ae=AE, size_edge=ADAPT, **PD)
PROD_SIM = dict(SCM.LIVE_SIM, max_markets=3, ladder_levels=2,
                campaign_usd="60", open_pace_per_min=3)


def _ae(**kw):
    return dict(PROD_POL, ae=dict(AE, **kw))


def _drop(d, *ks):
    return {k: v for k, v in d.items() if k not in ks}


VARIANTS = {
    "PROD da0efe140": (PROD_POL, PROD_SIM),
    "REF 010af7729": (L, dict(SCM.LIVE_SIM)),
    "REF 1c92611cf": (dict(L, **PD),
                      dict(SCM.LIVE_SIM, max_markets=4, open_pace_per_min=3,
                           **ROT)),
    # adaptive penalties, one at a time
    "base 0.01->0.02 flat": (_ae(base="0.02"), PROD_SIM),
    "inv 0.01->0": (_ae(inv="0"), PROD_SIM),
    "unc 1->0": (_ae(unc_k="0"), PROD_SIM),
    "vol 1->0": (_ae(vol_k="0"), PROD_SIM),
    "adaptive edge off (ref formula)": (_drop(PROD_POL, "ae"), PROD_SIM),
    # fair veto
    "intl guard margin 1->0 tick": (PROD_POL,
                                    dict(PROD_SIM, guard_margin_ticks=0)),
    # sizing
    "adaptive size off (qty 2)": (_drop(PROD_POL, "size_edge"), PROD_SIM),
    "pause min size off": (dict(PROD_POL, pause_min_size=False), PROD_SIM),
    # rotation
    "rotation on": (PROD_POL, dict(PROD_SIM, **ROT)),
    # candidate correction: volatility term off AND inventory charged on
    # the existing unpaired exposure only
    "vol 1->0 + inv 0.005": (_ae(vol_k="0", inv="0.005"), PROD_SIM),
}
JOBS = [("IS_21nov", "touch"), ("OOS_28nov", "touch"), ("OOS_28nov", "queue")]
_D = {}


def _data(n):
    if n not in _D:
        _D[n] = SCM.load(n)
    return _D[n]


def job(arg):
    name, fill, var = arg
    pol, sim = VARIANTS[var]
    B.PRODUCTION_CFG["qty"] = "2"
    d = _data(name)
    r = SCM.run(d, pol, dict(sim, decompose=True, keep_fills=True), fill)
    s = SCM.summary(r)
    T = {}
    for m in r.pop("markets_obj").values():
        for k, v in m.dec_t.items():
            T[k] = T.get(k, 0.0) + v
    s["comp_res_s"] = round(T.get("rest_at", 0) + T.get("rest_ahead", 0))
    s["rest_s"] = round(T.get("side_resting", 0))
    s["behind_s"] = round(sum(T.get(k, 0) for k in
                              ("rest_le1c", "rest_le2c", "rest_gt2c")))
    s["markouts"] = _markouts(d, r)
    return (name, fill, var), s, r


def main():
    args = [(n, f, v) for n, f in JOBS for v in VARIANTS]
    with mp.Pool(4) as p:
        got = p.map(job, args)
    res = {k: (s, r) for k, s, r in got}
    out = {"label": "OFFLINE THEORETICAL modelled fills; settled = recorded "
                    "settlement of modelled fills; rewards not modelled; "
                    "NOT realized", "rows": []}
    for n, f in JOBS:
        b, rb = res[(n, f, "PROD da0efe140")]
        for v in VARIANTS:
            s, r = res[(n, f, v)]
            diff, se, k = SCM.paired(r, rb)
            mo = s["markouts"]
            m300 = [x for kk, x in mo.items() if kk.endswith("open_300s")]
            row = {"set": n, "fill": f, "variant": v, **s,
                   "paired_vs_prod": round(diff, 3), "paired_se": round(se, 3),
                   "open_markout300_c": (round(sum(x["mean_c"] * x["n"]
                                                   for x in m300) /
                                               max(1, sum(x["n"]
                                                          for x in m300)), 2))}
            out["rows"].append(row)
            print("%-9s %-5s %-34s comp %6d rest %6d fills %4d pnl %7.2f "
                  "worst %6.2f mo300 %6s d %6.2f+-%.2f" % (
                      n, f, v, s["comp_res_s"], s["rest_s"], s["fills"],
                      s["pnl"], s["worst"], row["open_markout300_c"], diff,
                      se))
    open(OUT, "w").write(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
