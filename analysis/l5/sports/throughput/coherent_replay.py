"""Coherent controller pass (30 Nov): production configuration vs the
coherent release's selection rule on the recorded two-venue tapes.
OFFLINE / THEORETICAL / PRE-REWARD: modelled maker fills (touch, and the
"queue" model where the tape has displayed depth + traded volume), 3 s
latency, maker fee 0, recorded settlement of the modelled fills. Rewards
are NOT modelled. Nothing here is realized.

  PROD      live trading-first policy (common.LIVE_POL), 3 slots, ladder 2,
            $60 campaign, pauses on, open pace 3/min, 120 s idle release
  COHERENT  PROD + activity-aware slots (engine PMUS_RN1_ACTIVITY_SELECT,
            sim activity_s=900): an inactive market cannot take a free
            slot, and a flat inactive holder yields to an active waiting one

IS_21nov is in-sample for every earlier lever (nothing here was tuned on
it); OOS_28nov is HELD OUT (the 900 s window is the engine default chosen
before this replay, not fitted).

    python3 analysis/l5/sports/throughput/coherent_replay.py
"""
import json
import multiprocessing as mp
import sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from levers_scale import _markouts  # noqa: E402

OUT = "analysis/l5/sports/throughput/coherent_replay_result.json"
BASE = dict(SCM.LIVE_SIM, max_markets=3, ladder_levels=2,
            campaign_usd="60", open_pace_per_min=3)
VARIANTS = {"PROD": BASE, "COHERENT": dict(BASE, activity_s=900.0),
            # upper bound for ANY selection rule: every market quotes
            "UNLIMITED_SLOTS": dict(BASE, max_markets=None)}
JOBS = [("IS_21nov", "touch"), ("OOS_28nov", "touch"), ("OOS_28nov", "queue")]
_D = {}


def _data(n):
    if n not in _D:
        _D[n] = SCM.load(n)
    return _D[n]


def job(arg):
    name, fill, var = arg
    d = _data(name)
    r = SCM.run(d, SCM.LIVE_POL, VARIANTS[var], fill)
    s = SCM.summary(r)
    s["activity_yields"] = r["capital"].get("activity_yields", 0)
    s["markouts"] = _markouts(d, r)
    s["hours"] = round(SCM.hours(d), 2)
    return (name, fill, var), s, r


def main():
    args = [(n, f, v) for n, f in JOBS for v in VARIANTS]
    with mp.Pool(min(4, len(args))) as p:
        got = p.map(job, args)
    res = {k: (s, r) for k, s, r in got}
    out = {"label": "OFFLINE THEORETICAL modelled fills; settled = recorded "
                    "settlement of modelled fills; rewards not modelled; "
                    "NOT realized", "rows": []}
    for n, f in JOBS:
        b, rb = res[(n, f, "PROD")]
        c, rc = res[(n, f, "COHERENT")]
        u, _ru = res[(n, f, "UNLIMITED_SLOTS")]
        diff, se, k = SCM.paired(rc, rb)
        out["rows"].append({"set": n, "fill": f, "prod": b, "coherent": c,
                            "unlimited_slots": u,
                            "paired_diff_usd": round(diff, 3),
                            "paired_se_usd": round(se, 3),
                            "paired_markets": k})
        print("%-10s %-6s PROD pnl %7.2f fills %4d orders %4d traded %3d "
              "worst %6.2f slots %.2f | COH pnl %7.2f fills %4d orders %4d "
              "traded %3d worst %6.2f slots %.2f yields %d | diff %.2f "
              "+- %.2f (n=%d)" % (
                  n, f, b["pnl"], b["fills"], b["orders"], b["traded"],
                  b["worst"], b["slots"], c["pnl"], c["fills"], c["orders"],
                  c["traded"], c["worst"], c["slots"], c["activity_yields"],
                  diff, se, k))
        print("%-10s %-6s UNLIMITED pnl %7.2f fills %4d traded %3d worst "
              "%6.2f" % (n, f, u["pnl"], u["fills"], u["traded"],
                         u["worst"]))
    open(OUT, "w").write(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
