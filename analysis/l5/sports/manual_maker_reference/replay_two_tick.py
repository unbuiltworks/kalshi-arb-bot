"""REPLAY (THEORETICAL, nothing realized): the "two-tick passive maker"
(config B of src/sports_winwin_maker: rest both sides two ticks behind the
touch, fixed qty, replenish) evaluated against the existing Sports
controller (A) under STRICT and OPTIMISTIC fill bounds, with and without
Win-Win payoff-vector admission, on a chronological holdout.

Arms (same frames, 3 s latency, 60 s gap guard, PMUS fees, rewards 0):
  A          existing controller, own engine ("through" = strict, "queue" =
             its probabilistic queue model = optimistic bound for A)
  B_noadmit  two-tick both sides, NO payoff admission (floor/pair cap off)
  B          two-tick + Win-Win admission (worst-case floor >= -$5 over all
             outstanding-order fill subsets, quoted pair <= 0.96, $12/mkt)
  C          B + Win-Win inventory-aware sizing and patient completion
Fill bounds for B*/C:
  strict     opposite ask strictly below our bid (level traded through)
  optimistic opposite ask at or below our bid (touch = full queue credit),
             capped by displayed size
Chronology: parameters were fixed before 28 Nov; 21 Nov is in-sample, 28 Nov
is the holdout. Rewards: 0 credited for every replayed market (the venue
earnings ledger paid $0 on these markets); nothing estimated is added.

    python3 analysis/l5/sports/manual_maker_reference/replay_two_tick.py
"""
import bisect
import json
import statistics as st
import sys
from dataclasses import replace
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/manual_maker_reference')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import replay_abcd as R  # noqa: E402
import scale_common as SCM  # noqa: E402
from src import sports_winwin_maker as W  # noqa: E402

OUT = "analysis/l5/sports/manual_maker_reference/replay_two_tick_result.json"
MARK_S = 60.0
B_NOADMIT = replace(W.CONFIG_B, name="B_noadmit", max_loss_usd=D(10 ** 6),
                    pair_cap=D("1.00"))
ARMS = (B_NOADMIT, W.CONFIG_B, W.CONFIG_C)


def _mid_at(ts, mids, t):
    i = bisect.bisect_left(ts, t)
    return mids[min(i, len(ts) - 1)]


def run(data, cfg, fill_mode):
    fr, meta = data
    agg = dict(net=D(0), matched_gross=D(0), residual_pnl=D(0), fees=D(0),
               matched_contracts=D(0), residual_contracts=D(0))
    filled = D(0)
    n = dict(markets=0, traded=0, fills=0)
    per, mk = [], []
    for s, frames in sorted(fr.items()):
        oc = (meta.get(s) or {}).get("outcome_yes")
        if oc is None:
            continue
        n["markets"] += 1
        marks = []
        e, cnt, _, _ = R.sim(frames, oc, cfg, fill_mode=fill_mode,
                             marks=marks)
        if not cnt["fills"]:
            continue
        n["traded"] += 1
        n["fills"] += cnt["fills"]
        for k in agg:
            agg[k] += e[k]
        per.append(float(e["net"]))
        good = [f for f in frames if f["yes_ask"] > f["yes_bid"]]
        ts = [f["t"] for f in good]
        mids = [(f["yes_bid"] + f["yes_ask"]) / 2 for f in good]
        for t, side, px, q in marks:
            filled += q
            m = _mid_at(ts, mids, t + MARK_S)
            v = m if side == "YES" else W.ONE - m
            mk += [float(v - px)] * int(q)
    out = {k: round(float(v), 2) for k, v in agg.items()}
    out.update(n)
    out["completion_rate"] = round(float(2 * agg["matched_contracts"] /
                                         filled), 3) if filled else None
    out["markout_60s_c_per_contract"] = round(100 * st.mean(mk), 2) \
        if mk else None
    out["residual_per_lone_contract_c"] = round(
        100 * float(agg["residual_pnl"] / agg["residual_contracts"]), 1) \
        if agg["residual_contracts"] else None
    out["net_per_traded_market"] = round(float(agg["net"]) / n["traded"], 3) \
        if n["traded"] else None
    out["worst_market"] = round(min(per), 2) if per else None
    out.update(rewards_credited=0.0, fill_bound=fill_mode,
               label="REPLAY/THEORETICAL")
    return out


def main():
    res = {}
    for name in ("IS_21nov", "OOS_28nov"):
        data = SCM.load(name)
        r = {"A_strict": R.run_a(data, "through"),
             "A_optimistic": R.run_a(data, "queue")}
        for cfg in ARMS:
            for fm in ("strict", "optimistic"):
                r[f"{cfg.name}_{fm}"] = run(data, cfg, fm)
        res[name] = r
        print(name, json.dumps(r, indent=1), flush=True)
    with open(OUT, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
