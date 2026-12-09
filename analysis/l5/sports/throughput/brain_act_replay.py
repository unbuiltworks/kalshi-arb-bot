"""PMUS_L5_BRAIN_ACT against the D ladder on IDENTICAL recorded tapes.
REPLAY / SIMULATED (as best_bid_ladder_replay.py: conservative queue fills,
3 s latency, maker fee 0, recorded settlement of simulated fills, rewards
$0). Nothing here is realized. The backtest mirror applies the same pure
chooser as the engine (src.pmus_rn1_adaptive_size act_plans / act_evaluate /
choose_plan) to the NEW levels the D ladder admitted.

  D            persistent ladder 0,1,2,3 (the baseline)
  ACT_prior    ACT with nothing learned: allowance 1c, costs unpriced
  ACT_learned  ACT with the adverse-selection cost LEARNED from D's own
               simulated fills on the 21 Nov tape (120 s markout, fills of
               one market within 120 s = one observation, shrunk k=30,
               minimum 8, hard bounds), by sport. In-sample on 21 Nov,
               OUT-OF-SAMPLE on 28 Nov.
  ACT_risk     ACT_prior with worst-case unpaired exposure priced at 1c/$

    python3 analysis/l5/sports/throughput/brain_act_replay.py
"""
import bisect
import json
import sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, '.')
import scale_common as SCM  # noqa: E402
from levers_scale import _fair_series  # noqa: E402
import best_bid_ladder_replay as BBR  # noqa: E402
from src import pmus_rn1_adaptive_size as AS  # noqa: E402

OUT = "analysis/l5/sports/throughput/brain_act_replay_result.json"
POL, SIM = BBR.VARIANTS["D_ladder_0123"]
CFG = dict(k=30, min_n=8, step=0.002, lo=0.005, hi=0.10, down_min_n=40)


def run(name, pol):
    d = BBR._data(name)
    r = SCM.run(d, pol, dict(SIM, keep_fills=True), "queue")
    s = SCM.summary(r)
    dec = {}
    for x in r["rows"]:
        for k, v in x["decisions"].items():
            dec[k] = dec.get(k, 0) + int(v)
    return d, r, {
        "orders": s["orders"], "fills": s["fills"],
        "contracts": sum(float(x["contracts"]) for x in r["rows"]),
        "cancels": sum(int(x["cancels"]) for x in r["rows"]),
        "pnl_simulated_usd": s["pnl"], "matched": s["matched"],
        "residual": s["residual"], "worst": s["worst"],
        "brain_dropped": dec.get("brain_act_dropped", 0),
        "brain_shrunk": dec.get("brain_act_shrunk", 0),
        "markouts": BBR.markouts(d, r)}


def learn(d, r, h=120):
    """Per sport: the engine's learning rule on the tape's simulated fills."""
    fr, meta = d
    obs = []
    for row in r["rows"]:
        fl = row.get("fill_list") or []
        if not fl:
            continue
        ts, vs = _fair_series(fr[row["slug"]], meta[row["slug"]]["flip"])
        for f in fl:
            i = bisect.bisect_left(ts, f["t"] + h) if ts else 0
            if not ts or i >= len(ts):
                continue
            fy = vs[i]
            mo = (fy if f["side"] == "YES" else 1 - fy) - float(f["px"])
            obs.append((f["t"], row["slug"], -mo))
    seen, tab, raw = set(), {}, {}
    for t, slug, x in sorted(obs):
        ck = (slug, int(t // 120))
        sp = slug.split("-")[1]
        raw[sp] = raw.get(sp, 0) + 1
        if ck in seen:
            continue
        seen.add(ck)
        tab[sp] = AS.learn_update(tab.get(sp), x, 0.01, **CFG)
    return ({sp: round(b["est"], 5) for sp, b in tab.items()},
            {sp: {"fills": raw[sp], "n_eff": b["n"], "mean_obs": round(
                b["mean"], 5), "est": round(b["est"], 5),
                "weight": round(b["w"], 3)} for sp, b in tab.items()})


def main():
    out = {"label": "REPLAY / SIMULATED queue fills; settled = recorded "
                    "settlement of simulated fills; rewards $0; NOT "
                    "realized", "rows": []}
    d, r, _s = run("IS_21nov", POL)
    table, detail = learn(d, r)
    out["learned_from_IS_21nov_D"] = detail
    variants = {
        "D": POL,
        "ACT_prior": dict(POL, bb_brain_act=True),
        "ACT_learned": dict(POL, bb_brain_act=True, bb_brain_as=table),
        "ACT_risk": dict(POL, bb_brain_act=True,
                         bb_brain_risk_per_usd="0.01")}
    for name in BBR.SETS:
        base = None
        for v, pol in variants.items():
            _d, _r, s = run(name, pol)
            base = base or s
            s.update(set=name, variant=v, vs_D={
                k: round(s[k] - base[k], 2) for k in (
                    "orders", "fills", "cancels", "pnl_simulated_usd")})
            out["rows"].append(s)
            print("%-9s %-12s ord %4d fills %3d canc %4d pnl %7.2f "
                  "dropped %4d shrunk %4d  vs D: %s" % (
                      name, v, s["orders"], s["fills"], s["cancels"],
                      s["pnl_simulated_usd"], s["brain_dropped"],
                      s["brain_shrunk"], s["vs_D"]))
    print("learned (IS 21 Nov, D):", json.dumps(detail))
    json.dump(out, open(OUT, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
