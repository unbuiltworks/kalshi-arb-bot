"""REPLAY (THEORETICAL, nothing realized): the selective PRICE-CAPPED taker
completion (src/sports_winwin_maker.taker_completion, the decision the
engine asks behind SPORTS_ACC_TAKER_COMPLETE) on the recorded PMUS books.

No tuning. Every value is fixed a priori:
  taker_pair_cap 1.00, taker_min_margin 0.01  -> completed pair cost + taker
                                                 fee <= 0.99
  taker_min_gain_usd 0.01                     -> whole-inventory worst-case
                                                 floor must rise >= 1c
  taker_max_usd 1.00, slippage 0 ticks
  taker_gate_pair_cap = the envelope's pair cap: the engine's final gate
    refuses limit + other side's average above it (ex fee)
  reward gate: programme present and target size <= 10,000 (unchanged)

Simulator and fill model: replay_corrections.sim, UNCHANGED (strict
through-fills for makers, 3 s latency, taker at the ask of the first frame
>= 3 s after the decision and only if still <= the decided limit; maker fee
0, taker 0.0695 p (1-p) banker's cent per order; rewards $0).

Envelopes:
  approved  the last approved and currently running Sports envelope (issue
            #251 comment 7501015157, service boot log 2026-12-08T04:16Z):
            1 contract per order, $5 per market, unpaired <= $1.00, pair cap
            0.97
  request   the 7 Dec request envelope the earlier tables used (2 contracts,
            $6, unpaired <= $1.00, pair cap 0.96), for comparison only

Four configurations per day and envelope: BASE, REWARD_GATE, TAKER_COMPLETE,
REWARD_GATE+TAKER_COMPLETE. Columns and the volume / per-contract
decomposition are decompose_columns.py's, plus taker completions and the
settlement floor per market.

    python3 analysis/l5/sports/taker_completion/replay_taker_completion.py
"""
import json
import multiprocessing as mp
import statistics as st
import sys
from dataclasses import replace
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/accumulator_corrections')
import replay_corrections as R  # noqa: E402
import decompose_columns as DC  # noqa: E402

OUT = "analysis/l5/sports/taker_completion/replay_taker_completion_result.json"
DAYS = ("IS_21nov", "OOS_28nov")
ENVELOPES = {
    "approved": dict(qty=D(1), max_qty=D(1), per_market_usd=D(5),
                     max_unpaired_usd=D(1), pair_cap=D("0.97")),
    "request": dict(qty=D(2), max_qty=D(4), per_market_usd=D(6),
                    max_unpaired_usd=D(1), pair_cap=D("0.96")),
}
TAKER = dict(taker_completion=True, taker_pair_cap=D("1.00"),
             taker_min_margin=D("0.01"), taker_min_gain_usd=D("0.01"),
             taker_max_usd=D("1.00"), taker_slippage_ticks=0)
ARMS = ("BASE", "REWARD_GATE", "TAKER_COMPLETE", "REWARD_GATE+TAKER_COMPLETE")


def cfg_for(env, arm):
    e = ENVELOPES[env]
    c = replace(R.W.CONFIG_C, name=arm, open_pair_gate=False, **e)
    if "REWARD_GATE" in arm:
        c = replace(c, **R.REWARD_FIXED)
    if "TAKER_COMPLETE" in arm:
        c = replace(c, taker_clip=e["max_qty"],
                    taker_gate_pair_cap=e["pair_cap"], **TAKER)
    return c


def _one(args):
    name, env, arm = args
    fr, meta = R.data(name)
    cfg = cfg_for(env, arm)
    rows = {}
    for s, frames in sorted(fr.items()):
        e, cnt = R.sim(frames, meta[s], cfg)
        if not cnt["fills"]:
            continue
        m, r = e["matched_contracts"], e["residual_contracts"]
        rt = meta[s].get("reward_target")
        pv = e["payoff_vector"]
        rows[s] = dict(
            contracts=float(2 * m + r), matched_pairs=float(m),
            residual=float(r), cost=float(e["cost"]),
            unpaired_cost=float(e["cost"] - e["fees"] - m * e["pair_cost"])
            if m else float(e["cost"] - e["fees"]),
            matched_gross=float(e["matched_gross"]),
            residual_pnl=float(e["residual_pnl"]), fees=float(e["fees"]),
            net=float(e["net"]), fills=cnt["fills"], taker=cnt["taker"],
            pair_cost=None if e["pair_cost"] is None
            else float(e["pair_cost"]),
            floor=float(min(pv.values())), best=float(max(pv.values())),
            reward_target=None if rt is None else float(rt))
    return rows


def floors(rows):
    f = sorted(r["floor"] for r in rows.values())
    if not f:
        return dict(markets=0)
    return dict(markets=len(f), worst=round(f[0], 2),
                median=round(st.median(f), 2), best=round(f[-1], 2),
                sum=round(sum(f), 2),
                markets_floor_ge_0=sum(1 for x in f if x >= 0),
                markets_floor_lt_minus_1=sum(1 for x in f if x < -1))


def main():
    for nm in DAYS:
        R.data(nm)
    jobs = [(nm, env, arm) for env in ENVELOPES for nm in DAYS
            for arm in ARMS]
    with mp.Pool(4) as pool:
        outs = pool.map(_one, jobs)
    res = {"note": "REPLAY/THEORETICAL; nothing realized; no tuning (all "
           "values fixed a priori); strict through fills; rewards credited "
           "0; 21 Nov programme data is a sport-median PROXY; slate sums, "
           "not a campaign P&L",
           "taker": {k: str(v) for k, v in TAKER.items()},
           "envelopes": {k: {a: str(b) for a, b in v.items()}
                         for k, v in ENVELOPES.items()}}
    i = 0
    for env in ENVELOPES:
        for nm in DAYS:
            per = {}
            for arm in ARMS:
                per[arm] = outs[i]
                i += 1
            tabs = {}
            for arm, rows in per.items():
                t = DC.table(rows)
                t["taker_completions"] = t.pop("taker_fills")
                t["floor_per_market"] = floors(rows)
                t["per_market"] = {
                    s: dict(contracts=r["contracts"], cost=round(r["cost"], 2),
                            net=round(r["net"], 2), floor=round(r["floor"], 2),
                            taker=r["taker"], reward_target=r["reward_target"])
                    for s, r in rows.items()} if "REWARD" in arm else None
                tabs[arm] = t
            if env == "request":
                # PARITY: the unchanged simulator reproduces the published
                # decomposition rows for the arms the two files share
                pub = json.load(open(DC.OUT))["live"][nm]["table"]
                for arm, old in (("BASE", "BASE"),
                                 ("REWARD_GATE", "5_reward_select")):
                    assert abs(tabs[arm]["net"] - pub[old]["net"]) < 0.011
                    assert tabs[arm]["fills"] == pub[old]["fills"]
            dec = {}
            for arm, t in tabs.items():
                if arm == "BASE":
                    continue
                same = DC.table({s: r for s, r in per["BASE"].items()
                                 if s in per[arm]})
                dec[arm] = DC.decompose(t, tabs["BASE"], same)
            # the taker's own effect inside the reward-eligible markets
            rg, rt_ = tabs["REWARD_GATE"], tabs["REWARD_GATE+TAKER_COMPLETE"]
            if rg["contracts"]:
                same = DC.table({s: r for s, r in per["REWARD_GATE"].items()
                                 if s in per["REWARD_GATE+TAKER_COMPLETE"]})
                dec["TAKER_WITHIN_REWARD_GATE"] = DC.decompose(rt_, rg, same)
            res.setdefault(env, {})[nm] = {"table": tabs,
                                           "decomposition": dec}
            print("==", env, nm)
            for arm, t in tabs.items():
                print(arm, t["contracts"], t["fills"], t["taker_completions"],
                      t["capital_total_usd"], t["capital_peak_usd"],
                      t["net"], t["net_per_contract"], t["residual_usd"],
                      t["residual_per_residual_contract"], t["matched_usd"],
                      t["pair_cost"], t["taker_fees_usd"],
                      t["reward_programme_markets"],
                      t["reward_programme_contracts"],
                      t["reward_small_target_markets"],
                      t["reward_small_target_contracts"],
                      t["floor_per_market"])
            for arm, d in dec.items():
                print("  dec", arm, d)
    with open(OUT, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
