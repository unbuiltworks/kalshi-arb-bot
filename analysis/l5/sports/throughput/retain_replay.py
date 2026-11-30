"""PMUS_RN1_RETAIN on the held-out 28 Nov tape (#251). OFFLINE /
THEORETICAL / PRE-REWARD: modelled maker fills, recorded settlement;
nothing here is realized. Base = live policy (ladder 2, pace 3/min);
retain = the same plus the harness's retention rule (see the engine's
RN1_RETAIN). Markouts: fair of our side 60/300 s after an opening fill
minus its price (cents; lower = more adverse selection).

    python3 analysis/l5/sports/throughput/retain_replay.py
"""
import json, sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from levers_scale import _markouts  # noqa: E402

D_ = SCM.load("OOS_28nov")
out = {}
for slots in (2, 16):
    sim = dict(SCM.LIVE_SIM, ladder_levels=2, open_pace_per_min=3,
               max_markets=slots, keep_fills=True)
    for fill in ("touch", "through", "queue"):
        for lab, pol in (("base", SCM.LIVE_POL),
                         ("retain", dict(SCM.LIVE_POL, retain=True))):
            r = SCM.run(D_, pol, sim, fill)
            s = SCM.summary(r)
            s["cancels"] = sum(int(x["cancels"]) for x in r["rows"])
            s["retained"] = sum(int(x["decisions"].get("retained", 0))
                                for x in r["rows"])
            s["cancels_per_order"] = round(s["cancels"] / max(1, s["orders"]), 3)
            mo = _markouts(D_, r)
            for h in ("60s", "300s"):
                k = [v for kk, v in mo.items() if kk.endswith("open_" + h)]
                n = sum(v["n"] for v in k)
                s["mo_open_" + h] = round(sum(v["mean_c"] * v["n"] for v in k)
                                          / n, 2) if n else None
            key = "%d_slots/%s/%s" % (slots, fill, lab)
            out[key] = {k: s[k] for k in ("pnl", "fills", "orders", "cancels",
                                          "cancels_per_order", "retained",
                                          "cap_tw", "mo_open_60s",
                                          "mo_open_300s", "worst")}
            print(key, json.dumps(out[key]), flush=True)
json.dump({"label": "OFFLINE THEORETICAL pre-reward settled trading P&L; "
                    "never realized", "rows": out},
          open("analysis/l5/sports/throughput/retain_replay_result.json", "w"),
          indent=1)
