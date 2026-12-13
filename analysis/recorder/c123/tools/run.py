import itertools, json, statistics, sys, os
from multiprocessing import Pool
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim

PKL = sys.argv[1]
OUT = sys.argv[2]
CAMPAIGNS = {"c1": (1797102000, 1797109200),   # 2026-12-12T19:00Z-21:00Z
             "c2": (1797121200, 1797128400),   # 2026-12-13T00:20Z-02:20Z
             "c3": (1797132600, 1797136800)}   # 2026-12-13T03:30Z-04:40Z
WS = None


def init():
    global WS
    WS = sim.load(PKL)


def camp_of(w):
    for c, (s, e) in CAMPAIGNS.items():
        if s <= w.t0 and w.t0 + 300 <= e:
            return c
    return "other"


def agg(rs):
    fills = [f for r in rs for f in r["fills"]]
    nets = [r["net"] for r in rs]
    one = [r for r in rs if r["resid_qty"] >= 0.01]
    one_loss = [r["resid"] for r in one if r["resid"] < 0]
    d30 = [f["d30"] for f in fills if f["d30"] is not None]
    d60 = [f["d60"] for f in fills if f["d60"] is not None]
    blocks = {}
    for r in rs:
        for k, v in r["blocks"].items():
            blocks[k] = blocks.get(k, 0) + v
    return {
        "windows": len(rs),
        "net": round(sum(nets), 4),
        "matched_seed": round(sum(r["matched_seed"] for r in rs), 4),
        "matched_clip": round(sum(r["matched_clip"] for r in rs), 4),
        "resid": round(sum(r["resid"] for r in rs), 4),
        "w_traded": sum(1 for r in rs if r["fills"]),
        "w_seed_paired": sum(1 for r in rs if r["seed_eff"]),
        "pairs_qty": round(sum(r["pairs_qty"] for r in rs), 2),
        "adds": sum(r["adds"] for r in rs),
        "w_pos": sum(1 for x in nets if x > 1e-9), "w_neg": sum(1 for x in nets if x < -1e-9),
        "worst_w": round(min(nets), 4) if nets else None,
        "best_w": round(max(nets), 4) if nets else None,
        "one_sided_w": len(one), "one_sided_loss_w": len(one_loss),
        "one_sided_loss_sum": round(sum(one_loss), 4),
        "one_sided_loss_med": round(statistics.median(one_loss), 4) if one_loss else None,
        "one_sided_win_sum": round(sum(r["resid"] for r in one if r["resid"] > 0), 4),
        "fills": len(fills), "through_share": round(sum(f["how"] == "through" for f in fills) / len(fills), 3) if fills else None,
        "adv_d30_mean": round(statistics.fmean(d30), 4) if d30 else None,
        "adv_d60_mean": round(statistics.fmean(d60), 4) if d60 else None,
        "adv_dset_mean": round(statistics.fmean([f["dset"] for f in fills]), 4) if fills else None,
        "adv_d30_complete": (round(statistics.fmean([f["d30"] for f in fills if f["kind"] == "complete" and f["d30"] is not None]), 4)
                             if any(f["kind"] == "complete" and f["d30"] is not None for f in fills) else None),
        "max_cost_w": round(max(r["max_cost"] for r in rs), 3) if rs else None,
        "blocks": blocks,
    }


def run_arm(arm_kw):
    a = sim.Arm(**arm_kw)
    rs = [sim.simulate(w, a) for w in WS]
    out = {"arm": arm_kw, "all": agg(rs)}
    for c in ("c1", "c2", "c3"):
        out[c] = agg([r for r, w in zip(rs, WS) if camp_of(w) == c])
    out["per_window"] = [{"w": r["w"][-15:], "c": camp_of(w), "up": r["up"], "net": round(r["net"], 4),
                          "resid": round(r["resid"], 4), "seed": r["seed_eff"], "adds": r["adds"]}
                         for r, w in zip(rs, WS)]
    return out


if __name__ == "__main__":
    grid = [dict(seed=s, clip=c, comp=cp, mode=m, qm=q)
            for q in (1.0, 2.0) for m in ("below", "join") for cp in ("existing", "breakeven", "ev", "hold")
            for s in (0.5, 0.75, 1.0) for c in (0.0, 0.05, 0.10, 0.15)]
    if len(sys.argv) > 3:
        grid = grid[: int(sys.argv[3])]
    with Pool(4, initializer=init) as p:
        res = p.map(run_arm, grid, chunksize=4)
    init()
    meta = {"windows": len(WS), "outcome_src": {w.name[-15:]: w.src for w in WS if w.src != "venue"},
            "campaign_windows": {c: sum(camp_of(w) == c for w in WS) for c in CAMPAIGNS},
            "ups": sum(w.up for w in WS)}
    json.dump({"meta": meta, "rows": res}, open(OUT, "w"))
    print(json.dumps(meta))
