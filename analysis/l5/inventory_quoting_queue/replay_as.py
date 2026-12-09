"""REPLAY (THEORETICAL): AS-binary vs arm A and config C on Sports recorder
tapes. Train IS_21nov, holdout OOS_28nov. Strict and optimistic fill bounds.

    python3 analysis/l5/inventory_quoting_queue/replay_as.py
"""
import bisect
import json
import statistics as st
import sys
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, 'analysis/l5/sports/manual_maker_reference')
sys.path.insert(0, 'analysis/l5/inventory_quoting_queue')
import replay_abcd as R  # noqa: E402
import scale_common as SCM  # noqa: E402
import common as C  # noqa: E402
import as_binary as A  # noqa: E402
from src import sports_winwin_maker as W  # noqa: E402

OUT = "analysis/l5/inventory_quoting_queue/replay_as_result.json"
_orig = W.decide


def _dispatch(cfg, venue, book, inv, live):
    if isinstance(cfg, A.ASConfig):
        return A.decide(cfg, venue, book, inv, live)
    return _orig(cfg, venue, book, inv, live)


W.decide = _dispatch
GRID = [A.ASConfig(f"AS_g{g}_h{h}", g, h)
        for g in (0.005, 0.01, 0.02) for h in (1, 2, 3)]


def mids(frames):
    ts, ms = [], []
    for f in frames:
        if f["yes_ask"] > f["yes_bid"]:
            ts.append(f["t"]); ms.append(float(f["yes_bid"] + f["yes_ask"]) / 2)
    return ts, ms


def run(data, cfg, mode):
    fr, meta = data
    tot = dict(markets=0, traded=0, fills=0, net=0.0, matched=0.0,
               residual=0.0, cost=0.0, cap_sec=0.0)
    per, floors, mo, mo_w = [], [], [], 0.0
    for s, frames in sorted(fr.items()):
        oc = (meta.get(s) or {}).get("outcome_yes")
        if oc is None:
            continue
        tot["markets"] += 1
        marks = []
        e, cnt, _, _ = R.sim(frames, oc, cfg, fill_mode=mode, marks=marks)
        if not cnt["fills"]:
            continue
        tot["traded"] += 1
        tot["fills"] += cnt["fills"]
        tot["net"] += float(e["net"]); tot["matched"] += float(e["matched_gross"])
        tot["residual"] += float(e["residual_pnl"]); tot["cost"] += float(e["cost"])
        per.append(float(e["net"])); floors.append(float(min(e["payoff_vector"].values())))
        ts, ms = mids(frames)
        tend = frames[-1]["t"]
        for t, side, px, q in marks:
            tot["cap_sec"] += float(px * q) * (tend - t)
            i = bisect.bisect_left(ts, t + 60)
            if i < len(ts):
                m = ms[i] if side == "YES" else 1 - ms[i]
                mo.append((m - float(px)) * float(q)); mo_w += float(q)
    n = tot["markets"]
    return {**{k: round(v, 4) if isinstance(v, float) else v for k, v in tot.items()},
            "net_per_market": round(tot["net"] / n, 4) if n else None,
            "worst_market": round(min(per), 2) if per else None,
            "mean_final_floor": round(st.mean(floors), 3) if floors else None,
            "markout60_per_contract": round(sum(mo) / mo_w, 4) if mo_w else None,
            "net_per_1k_capital_hours": round(1000 * tot["net"] / (tot["cap_sec"] / 3600), 4) if tot["cap_sec"] else None,
            "fill_mode": mode, "label": "REPLAY/THEORETICAL", "rewards_credited": 0.0}


def arm_a(data, fill):
    out = R.run_a(data, fill)
    out["net_per_market"] = round(out["net"] / sum(
        1 for s in data[0] if (data[1].get(s) or {}).get("outcome_yes") is not None), 4)
    return out


def main():
    res = {"train": {}, "holdout": {}}
    tr = SCM.load("IS_21nov")
    for cfg in GRID:
        res["train"][cfg.name] = {m: run(tr, cfg, m) for m in ("strict", "optimistic")}
        print(cfg.name, res["train"][cfg.name]["strict"]["net"], flush=True)
    best = max(GRID, key=lambda c: res["train"][c.name]["strict"]["net"])
    res["selected_on_train"] = best.name
    res["train"]["C"] = {m: run(tr, W.CONFIG_C, m) for m in ("strict", "optimistic")}
    res["train"]["A"] = {f: arm_a(tr, f) for f in ("through", "touch", "queue")}
    ho = SCM.load("OOS_28nov")
    res["holdout"]["SELECTED_" + best.name] = {m: run(ho, best, m) for m in ("strict", "optimistic")}
    res["holdout"]["C"] = {m: run(ho, W.CONFIG_C, m) for m in ("strict", "optimistic")}
    res["holdout"]["A"] = {f: arm_a(ho, f) for f in ("through", "touch", "queue")}
    res["holdout_posthoc_all_grid"] = {c.name: {m: run(ho, c, m)["net"] for m in ("strict", "optimistic")} for c in GRID}
    with open(OUT, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True))
    print(json.dumps({k: res[k] for k in ("selected_on_train", "holdout")}, indent=1))


if __name__ == "__main__":
    main()
