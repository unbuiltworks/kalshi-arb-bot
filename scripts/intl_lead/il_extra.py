"""Descriptive (NOT pre-registered) follow-ups to il_eval.py, on the same paired tapes:
  * the existing PMUS_EDGE_TAKER executor under env-only changes (thresholds, MIN_RT, MAX_USD, MAX_QTY);
  * a size ladder for the selected TT configuration beyond the pre-registered Q in {1, 2, 10};
  * $/day at each size.
HYPOTHETICAL tape replay; never realized P&L.

    G1_IN=<dir> IL_CACHE=<scratch> python3 scripts/intl_lead/il_extra.py \
        reports/evidence/rn1_g1_taker_20261205/settlements.json reports/evidence/intl_lead_20261205/result_extra.json
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import il_eval as E  # noqa: E402
import il_sim as S  # noqa: E402


def main(settle_fn, out_fn, procs=4):
    data = E.load_tapes(os.environ.get("IL_CACHE", "/tmp"))
    E.MK, _d, E.BOUNDARY = S.prepare(data, json.load(open(settle_fn)), latmax=15.0)
    TT = E.cfg(theta=0.02, H="dyn")
    EN = E.ENGINE
    jobs = {
        # executor env-only variants (classes stay US 3c / tennis singles 2c unless changed)
        "ENGINE_default (THR_US 0.03, MIN_RT 0.005, MAX_QTY 2, MAX_USD 1)": EN,
        "ENGINE THR_US 0.02": dict(EN, thr_us=0.02),
        "ENGINE MIN_RT off (-1)": dict(EN, min_rt=-1.0),
        "ENGINE THR_US 0.02 + MIN_RT off": dict(EN, thr_us=0.02, min_rt=-1.0),
        "ENGINE THR_US 0.02 + MIN_RT off + MAX_USD 2": dict(EN, thr_us=0.02, min_rt=-1.0, max_usd=2.0),
        "ENGINE MAX_USD 2 (Q 2 at any price)": dict(EN, max_usd=2.0),
        "ENGINE MAX_QTY 10 + MAX_USD 10": dict(EN, Q=10.0, max_usd=10.0),
        "ENGINE THR_US 0.02 + MIN_RT off + MAX_QTY 10 + MAX_USD 10": dict(EN, Q=10.0, max_usd=10.0,
                                                                          thr_us=0.02, min_rt=-1.0),
        "ENGINE default, fee 0.095": dict(EN, fee=0.095),
        "ENGINE default, L5": dict(EN, Lp=5.0, Lc=5.0),
        # size ladder, selected TT
        "TT Q1": dict(TT, Q=1.0), "TT Q2": TT, "TT Q10": dict(TT, Q=10.0), "TT Q25": dict(TT, Q=25.0),
        "TT Q50": dict(TT, Q=50.0), "TT Q100": dict(TT, Q=100.0),
        "TT Q10 fee 0.095": dict(TT, Q=10.0, fee=0.095), "TT Q10 L5": dict(TT, Q=10.0, Lp=5.0, Lc=5.0),
        "TT 30 s fixed (no dynamic exit)": dict(TT, H=30),
        # the executor's own in-play fair gate (src/pmus_sports_live_fair.combine as _et_fair accepts it)
        "ENGINE default, executor fair gate (intl only)": (EN, "gate_intl"),
        "ENGINE default, executor fair gate (intl + Kalshi confirm)": (EN, "gate_kalshi"),
        "ENGINE THR_US 0.02 + MIN_RT off + MAX_USD 2, executor fair gate (intl only)":
            (dict(EN, thr_us=0.02, min_rt=-1.0, max_usd=2.0), "gate_intl"),
        "ENGINE THR_US 0.02 + MIN_RT off + MAX_USD 2, executor fair gate (intl + Kalshi)":
            (dict(EN, thr_us=0.02, min_rt=-1.0, max_usd=2.0), "gate_kalshi"),
        "TT Q2, executor fair gate (intl only)": (TT, "gate_intl"),
        "TT Q2, executor fair gate (intl + Kalshi)": (TT, "gate_kalshi"),
    }
    names = list(jobs)
    jobs = {k: (v if isinstance(v, tuple) else (v, "own")) for k, v in jobs.items()}
    out = E.run_many([(jobs[k][0], jobs[k][1], 0) for k in names], procs)
    res = {"label": E.LABEL + "; DESCRIPTIVE, not pre-registered", "rows": {}}
    for k, (rts, st) in zip(names, out):
        h2 = E.summarize(rts, st, half="H2")
        res["rows"][k] = {"cfg": jobs[k][0], "fair": jobs[k][1], "H1": E.summarize(rts, st, half="H1", ci=False), "H2": h2,
                          "all": E.summarize(rts, st, ci=False),
                          "per_day_H2": E.per_day(h2, E.occupancy(st, rts, "H2"))}
        print(k, h2["rt"], h2["c_per_share"], h2.get("c_per_share_ci95"), h2["usd_per_mh"],
              (res["rows"][k]["per_day_H2"] or {}).get("lane_usd_day"), flush=True)
    json.dump(res, open(out_fn, "w"), indent=1, default=str)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(os.environ.get("IL_PROCS", "4")))
