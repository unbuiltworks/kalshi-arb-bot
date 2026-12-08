"""REPLAY (THEORETICAL, nothing realized): extra COLUMNS and a volume /
per-contract DECOMPOSITION for the arms already evaluated by
replay_corrections.py. NO new tuning and no new arm: the chosen points are
read from replay_corrections_tune_IS.json, the simulator is
replay_corrections.sim unchanged, and every arm's net is asserted equal to
the published replay_corrections_result.json before anything is written.

Added per arm / day / envelope:
  contracts            filled contracts (YES + NO)
  capital_total_usd    acquisition cost incl. fees, summed over the slate
  capital_peak_usd     largest single-market cost (the live campaign runs
                       ONE market at a time; nothing is sold before
                       settlement, so a market's cost only rises)
  net_per_contract     net / contracts
  reward qualification markets / contracts in a market with a LIVE
                       programme, and with a programme whose target size is
                       <= 10,000 (correction 5's a-priori bound). 28 Nov =
                       recorded programme snapshot; 21 Nov = sport-median
                       PROXY (no snapshot). Being in a programme market is a
                       necessary condition only; $ credited = 0.

Decomposition against BASE of the same day and envelope:
  volume_only   = BASE net per contract * arm contracts
  volume_effect = volume_only - BASE net          (from trading less/more)
  per_contract_effect = arm net - volume_only     (selection + execution)
For arms that select markets (5, 1-5) the per-contract effect is split
again with BASE restricted to the SAME traded markets:
  market_mix    = BASE(same markets) net/contract * arm contracts - volume_only
  within_market = arm net - BASE(same markets) net/contract * arm contracts

    python3 analysis/l5/sports/accumulator_corrections/decompose_columns.py
"""
import json
import multiprocessing as mp
import sys
from dataclasses import replace
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/accumulator_corrections')
import replay_corrections as R  # noqa: E402

OUT = R.HERE + "decompose_columns_result.json"
SMALL_TARGET = D(10000)
DAYS = ("IS_21nov", "OOS_28nov")


def arms():
    chosen = {c: {k: R._de(k, v) for k, v in kw.items()}
              for c, kw in json.load(open(R.TUNE))["chosen"].items()}
    c14 = {}
    for c in R.GRIDS:
        c14.update(chosen[c])
    return [("BASE", {})] + sorted(chosen.items()) + \
        [("COMBINED_1_4", c14), ("COMBINED_1_5", dict(c14, **R.REWARD_FIXED))]


def _one(args):
    name, env, kw = args
    fr, meta = R.data(name)
    cfg = replace(R.base_cfg(env), **R.expand(kw))
    rows = {}
    for s, frames in sorted(fr.items()):
        e, cnt = R.sim(frames, meta[s], cfg)
        if not cnt["fills"]:
            continue
        m, r = e["matched_contracts"], e["residual_contracts"]
        rt = meta[s].get("reward_target")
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
            reward_target=None if rt is None else float(rt))
    return rows


def table(rows):
    t = lambda k: sum(r[k] for r in rows.values())            # noqa: E731
    c = t("contracts")
    pairs = t("matched_pairs")
    pc = sum(r["pair_cost"] * r["matched_pairs"] for r in rows.values()
             if r["pair_cost"] is not None)
    prog = [r for r in rows.values() if r["reward_target"] is not None]
    small = [r for r in prog if r["reward_target"] <= float(SMALL_TARGET)]
    return dict(
        markets_traded=len(rows), fills=t("fills"), taker_fills=t("taker"),
        contracts=c, matched_pairs=pairs, residual_contracts=t("residual"),
        capital_total_usd=round(t("cost"), 2),
        capital_peak_usd=round(max((r["cost"] for r in rows.values()),
                                   default=0.0), 2),
        unpaired_peak_usd=round(max((r["unpaired_cost"]
                                     for r in rows.values()), default=0.0), 2),
        matched_usd=round(t("matched_gross"), 2),
        pair_cost=round(pc / pairs, 4) if pairs else None,
        residual_usd=round(t("residual_pnl"), 2),
        taker_fees_usd=round(t("fees"), 2), net=round(t("net"), 2),
        net_per_contract=round(t("net") / c, 4) if c else None,
        net_per_usd=round(t("net") / t("cost"), 4) if c else None,
        residual_per_residual_contract=round(
            t("residual_pnl") / t("residual"), 4) if t("residual") else None,
        reward_programme_markets=len(prog),
        reward_programme_contracts=sum(r["contracts"] for r in prog),
        reward_small_target_markets=len(small),
        reward_small_target_contracts=sum(r["contracts"] for r in small),
        rewards_credited_usd=0.0)


def decompose(arm, base, base_same):
    c = arm["contracts"]
    bpc = base["net"] / base["contracts"]
    vol_only = bpc * c
    out = dict(
        base_net=base["net"], arm_net=arm["net"],
        improvement=round(arm["net"] - base["net"], 2),
        base_net_per_contract=round(bpc, 4),
        volume_only_net=round(vol_only, 2),
        volume_effect=round(vol_only - base["net"], 2),
        per_contract_effect=round(arm["net"] - vol_only, 2))
    if base_same["contracts"]:
        spc = base_same["net"] / base_same["contracts"]
        out.update(
            base_same_markets_net_per_contract=round(spc, 4),
            base_same_markets_contracts=base_same["contracts"],
            market_mix_effect=round(spc * c - vol_only, 2),
            within_market_effect=round(arm["net"] - spc * c, 2))
    return out


def main():
    A = arms()
    for nm in DAYS:
        R.data(nm)
    jobs = [(nm, env, kw) for env in R.ENVELOPES for nm in DAYS
            for _, kw in A]
    with mp.Pool(4) as pool:
        outs = pool.map(_one, jobs)
    pub = json.load(open(R.OUT))
    res = {"note": "REPLAY/THEORETICAL; columns + decomposition for the "
           "arms of replay_corrections_result.json; no new tuning; nets "
           "asserted equal to the published file; rewards credited 0; "
           "21 Nov programme data is a sport-median PROXY"}
    i = 0
    for env in R.ENVELOPES:
        for nm in DAYS:
            per = {}
            for an, _ in A:
                per[an] = outs[i]
                i += 1
            tabs = {an: table(r) for an, r in per.items()}
            for an, t in tabs.items():
                p = pub[env][nm][an]
                assert abs(t["net"] - p["net"]) < 0.011, (env, nm, an)
                assert t["fills"] == p["fills"], (env, nm, an)
            dec = {}
            for an, t in tabs.items():
                if an == "BASE":
                    continue
                same = table({s: r for s, r in per["BASE"].items()
                              if s in per[an]})
                dec[an] = decompose(t, tabs["BASE"], same)
            res.setdefault(env, {})[nm] = {"table": tabs, "decomposition": dec}
            print("==", env, nm)
            for an, t in tabs.items():
                print(an, t["contracts"], t["capital_total_usd"],
                      t["capital_peak_usd"], t["net"], t["net_per_contract"],
                      t["residual_usd"], t["matched_usd"], t["pair_cost"],
                      t["taker_fees_usd"], t["reward_programme_markets"],
                      t["reward_programme_contracts"],
                      t["reward_small_target_markets"],
                      t["reward_small_target_contracts"])
            for an, d in dec.items():
                print("  dec", an, d)
    with open(OUT, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
