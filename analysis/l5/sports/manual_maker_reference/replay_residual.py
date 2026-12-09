"""REPLAY (THEORETICAL): residual (lone-leg) diagnosis and residual controls.

Out-of-sample discipline: the control grid is scored on IS_21nov ONLY; the
chosen parameters are then evaluated once on OOS_28nov.

Like-for-like with A: B..F run only on A's universe (markets A's engine
admits: settled outcome and an aligned international reference, flip not
None) and under the SAME fill rule as A's "through" model (resting bid
fills only when that side's ask is strictly below it, size capped by the
displayed size, 3 s order latency both ways, 60 s gap guard). The order
lifecycles differ (A's own engine vs this one); see README in the result.

    python3 analysis/l5/sports/manual_maker_reference/replay_residual.py
"""
import itertools
import json
import multiprocessing as mp
import statistics as st
import sys
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, 'analysis/l5/sports/manual_maker_reference')
import scale_common as SCM  # noqa: E402
import replay_abcd as R  # noqa: E402
from src import sports_winwin_maker as W  # noqa: E402

OUT = "analysis/l5/sports/manual_maker_reference/replay_residual_result.json"
_DATA = {}


def data(name):
    if name not in _DATA:
        fr, meta = SCM.load(name)
        keep = {s: f for s, f in fr.items()
                if (meta.get(s) or {}).get("outcome_yes") is not None
                and (meta.get(s) or {}).get("flip") is not None}
        _DATA[name] = (keep, meta)
    return _DATA[name]


def run(name, cfg, diag=False):
    fr, meta = data(name)
    tot = defaultdict(D)
    n = defaultdict(int)
    pdt, per, lone_rows, mkt_rows = [], [], [], []
    for s, frames in sorted(fr.items()):
        m = meta[s]
        feats = [] if diag else None
        e, cnt, pd, _ = R.sim(frames, m["outcome_yes"], cfg,
                              start_t=m.get("start_t"), feats=feats)
        n["markets"] += 1
        if not cnt["fills"]:
            continue
        n["traded"] += 1
        n["fills"] += cnt["fills"]
        n["taker_fills"] += cnt["taker"]
        for k in ("matched_contracts", "residual_contracts", "matched_gross",
                  "residual_pnl", "fees", "net"):
            tot[k] += e[k]
        per.append(float(e["net"]))
        pdt += pd
        if diag:
            # features of the fills that remained LONE at settlement
            lone_t = {(sd, t0) for sd, t0, _ in e["lone_units"]}
            won = "YES" if m["outcome_yes"] == 1 else "NO"
            for f in feats:
                if (f["side"], f["t"]) in lone_t:
                    k = next(k for sd, t0, k in e["lone_units"]
                             if sd == f["side"] and t0 == f["t"])
                    lone_rows.append(dict(
                        f, loss=float(k * ((1 if f["side"] == won else 0) - f["px"]))))
            mkt_rows.append(dict(
                paired=float(e["matched_contracts"]) > 0
                and float(e["residual_contracts"]) == 0,
                residual=float(e["residual_pnl"]),
                inplay_share=sum(f.get("inplay", False) for f in feats) / len(feats),
                med_spread=st.median(f.get("spread", 0) for f in feats),
                jump_share=sum(bool(f.get("jump")) for f in feats) / len(feats)))
    out = {k: round(float(v), 2) for k, v in tot.items()}
    out.update(n)
    out.update(median_time_to_pair_s=round(st.median(pdt)) if pdt else None,
               worst_market=round(min(per), 2) if per else None,
               rewards_credited=0.0)
    if diag:
        out["diag"] = diagnose(lone_rows, mkt_rows)
    return out


def bucket(rows, key, fn):
    b = defaultdict(lambda: [0, 0.0])
    for r in rows:
        k = fn(r.get(key))
        b[k][0] += 1
        b[k][1] += r["loss"]
    return {str(k): {"lone_fills": v[0], "pnl": round(v[1], 2)}
            for k, v in sorted(b.items(), key=lambda x: str(x[0]))}


def diagnose(lone, mk):
    tts = lambda m: "none" if m is None else ("inplay" if m <= 0 else
                                              "<60m" if m < 60 else ">=60m")
    out = {
        "lone_by_phase": bucket(lone, "to_start_min", tts),
        "lone_by_jump30s": bucket(lone, "jump", bool),
        "lone_by_velocity10s_ticks": bucket(lone, "vel", lambda v: min(v or 0, 3)),
        "lone_by_spread_ticks": bucket(lone, "spread", lambda v: min(v or 0, 4)),
        "lone_by_depth": bucket(lone, "depth", lambda v: "na" if v is None else
                                "<500" if v < 500 else "<5000" if v < 5000 else ">=5000"),
        "lone_by_taker": bucket(lone, "taker", bool),
    }
    for lab, grp in (("paired_markets", [m for m in mk if m["paired"]]),
                     ("unpaired_markets", [m for m in mk if not m["paired"]])):
        out[lab] = {"n": len(grp), "residual": round(sum(m["residual"] for m in grp), 2),
                    **{k: round(st.mean(m[k] for m in grp), 3) if grp else None
                       for k in ("inplay_share", "med_spread", "jump_share")}}
    return out


GRID = dict(max_spread_ticks=[2, 3, None], prematch_only=[True, False],
            pull_on_jump=[True, False], max_lone_qty=[D(5), D(10)],
            lone_max_age_s=[300.0, 900.0])


def _grid_one(args):
    base, kw = args
    cfg = replace(base, velocity_ticks=3, breakeven_after_age=True, **kw)
    r = run("IS_21nov", cfg)
    return kw, r.get("net", 0.0), r.get("worst_market")


def main():
    res = {"note": "REPLAY/THEORETICAL; tuned on IS_21nov only; rewards 0"}
    # 1. diagnosis on the untuned configs (both sets)
    for name in ("IS_21nov", "OOS_28nov"):
        res[name] = {c.name: run(name, c, diag=True)
                     for c in (W.CONFIG_B, W.CONFIG_C, W.CONFIG_D)}
        print(name, json.dumps({k: {x: v[x] for x in ("net", "residual_pnl")}
                                for k, v in res[name].items()}), flush=True)
    # 2. tune residual controls on IS only (C and D bases)
    keys = list(GRID)
    combos = [dict(zip(keys, v)) for v in itertools.product(*GRID.values())]
    chosen = {}
    with mp.Pool(8) as pool:
        for base in (W.CONFIG_C, W.CONFIG_D):
            sc = pool.map(_grid_one, [(base, kw) for kw in combos])
            sc.sort(key=lambda x: (x[1], x[2] or 0), reverse=True)
            chosen[base.name] = sc[0][0]
            res.setdefault("grid_IS_top5", {})[base.name] = [
                {"params": {k: str(v) for k, v in kw.items()}, "net": nt,
                 "worst": w} for kw, nt, w in sc[:5]]
    # 3. evaluate chosen params once on both sets
    E = replace(W.CONFIG_C, name="E_tuned", velocity_ticks=3,
                breakeven_after_age=True, **chosen["C"])
    F = replace(W.CONFIG_D, name="F_tuned", velocity_ticks=3,
                breakeven_after_age=True, **chosen["D"])
    for name in ("IS_21nov", "OOS_28nov"):
        for c in (W.CONFIG_E, W.CONFIG_F, E, F):
            res[name][c.name] = run(name, c)
        res[name]["A_through"] = R.run_a(data(name), "through")
        res[name]["A_queue"] = R.run_a(data(name), "queue")
    res["chosen"] = {k: {a: str(b) for a, b in v.items()} for k, v in chosen.items()}
    with open(OUT, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True, default=str))
    print(json.dumps(res["chosen"]))


if __name__ == "__main__":
    main()
