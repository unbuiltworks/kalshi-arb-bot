#!/usr/bin/env python3
"""Decompose the dynamic-sizing robust edge and measure the realised
conditional-on-fill maker edge on held-out data. OFFLINE.

Data: BRTI 1 s + recorder 2 s quotes 2026-11-17..20 (same loader and
chronological 60/40 split as accum_selection/calibrated_ev.py).
Per evaluation (t = 30..240 s) and side, a maker BUY at the side's bid.
Fill proxy (COUNTERFACTUAL): within FILL_S seconds the side's bid trades
below our price (bid_t < px) -- the touch level was consumed. Value =
outcome - px (maker fee 0, no rewards). Window-bootstrap 95% CIs.

Robust edge (src/l5_btc5m_dynamic_sizing.py):
  q - px - adverse(0.02) - 0.10*sqrt(q(1-q))
Controller admission (_accumulate): q_fill - px >= 0.01,
  q_fill = q - 0.04*(1+4q(1-q))/2
Usage: edge_decomposition.py --brti <gz> --quotes <gz>
"""
import argparse, gzip, json, math, os, random, sys
from datetime import datetime, timezone
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "accum_selection"))
import calibrated_ev as CE  # noqa: E402

FILL_S = 30.0


def load_with_path(a):
    wins = CE.load(a)
    quotes = {}
    for l in gzip.open(a.quotes, "rt"):
        r = json.loads(l)
        if r.get("bid") is None or r.get("ask") is None:
            continue
        hh = r["slug"].split("-")[-1].rstrip("z")
        day = "-".join(r["slug"].split("-")[-4:-1])
        ws = int(datetime.fromisoformat(f"{day}T{hh[:2]}:{hh[2:]}:00+00:00").timestamp())
        quotes.setdefault(ws, []).append((float(r["t"]), float(r["bid"]), float(r["ask"])))
    for v in quotes.values():
        v.sort()
    return wins, quotes


def rows(wins, quotes, cal):
    out = []
    for ws, y, evs in wins:
        qs = quotes.get(ws, [])
        for off, p, bid, ask in evs:
            fut = [x for x in qs if off < x[0] <= off + FILL_S]
            mid_up = (bid + ask) / 2
            for side, q, px, pask, win in (("UP", p, bid, ask, y), ("DOWN", 1 - p, 1 - ask, 1 - bid, 1 - y)):
                if not 0.05 <= px <= 0.95:
                    continue
                if side == "UP":
                    filled = any(b < px - 1e-9 for _, b, _ in fut)
                    mid_after = fut[-1][1] / 2 + fut[-1][2] / 2 if fut else None
                else:
                    filled = any((1 - a) < px - 1e-9 for _, _, a in fut)
                    mid_after = 1 - (fut[-1][1] + fut[-1][2]) / 2 if fut else None
                mid = (px + pask) / 2
                qc = cal(p, mid_up, off)
                qc = qc if side == "UP" else 1 - qc
                out.append(dict(ws=ws, side=side, q=q, px=px, mid=mid, off=off, win=win,
                                filled=filled, qcal=qc, mid_after=mid_after,
                                hair=0.04 * (1 + 4 * q * (1 - q)) / 2,
                                unc=0.10 * math.sqrt(q * (1 - q))))
    return out


def boot(rs, f, W, n=2000, seed=7):
    by = {}
    for r in rs:
        by.setdefault(r["ws"], []).append(r)
    rng = random.Random(seed)
    tot = lambda s: (sum(f(r) for r in s) / len(s)) if s else float("nan")
    pt = tot(rs)
    bs = sorted(tot([r for w in (rng.choice(W) for _ in W) for r in by.get(w, [])]) for _ in range(n))
    return [round(pt, 4), round(bs[int(.025 * n)], 4), round(bs[int(.975 * n)], 4), len(rs)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--brti", required=True)
    ap.add_argument("--quotes", required=True)
    a = ap.parse_args()
    wins, quotes = load_with_path(a)
    ntr = int(len(wins) * CE.TRAIN_FRAC)
    tr, te = wins[:ntr], wins[ntr:]
    X = [(p, (b + k) / 2, off, y) for ws, y, evs in tr for off, p, b, k in evs]
    w = CE.fit_logit([CE.feats("blend", r[0], r[1], r[2]) for r in X], [r[3] for r in X])
    cal = lambda q, mid, off: CE.pred(w, CE.feats("blend", q, mid, off))
    R = rows(te, quotes, cal)
    W = [x[0] for x in te]
    F = [r for r in R if r["filled"]]
    res = {"label": "HELD-OUT COUNTERFACTUAL maker-at-bid; fill proxy = bid traded through within %ds; BRTI-proxy outcome; no rewards" % FILL_S,
           "test_windows": len(te), "side_evals": len(R), "filled_proxy": len(F),
           "fmt": "[point, ci_lo, ci_hi, n]"}
    # 1. penalty means on the population the controller admitted (EV >= 0.01)
    adm = [r for r in R if r["q"] - r["hair"] - r["px"] >= 0.01]
    admF = [r for r in adm if r["filled"]]
    def comp(rs):
        return {k: boot(rs, f, W) for k, f in (
            ("raw_edge_q_minus_px", lambda r: r["q"] - r["px"]),
            ("ctrl_haircut", lambda r: r["hair"]),
            ("dyn_adverse_allowance", lambda r: 0.02),
            ("dyn_uncertainty", lambda r: r["unc"]),
            ("dyn_robust_edge", lambda r: r["q"] - r["px"] - 0.02 - r["unc"]),
            ("calibration_gap_q_minus_qcal", lambda r: r["q"] - r["qcal"]),
            ("half_spread_mid_minus_px", lambda r: r["mid"] - r["px"]),
            ("realised_value_win_minus_px", lambda r: r["win"] - r["px"]),
            ("realised_minus_q_model_error", lambda r: r["win"] - r["q"]),
            ("realised_minus_mid", lambda r: r["win"] - r["mid"]),
            ("mid_markout_30s", lambda r: (r["mid_after"] - r["mid"]) if r["mid_after"] is not None else 0.0))}
    res["admitted_all"] = comp(adm)
    res["admitted_filled"] = comp(admF)
    res["all_filled"] = comp(F)
    res["all_unfilled"] = comp([r for r in R if not r["filled"]])
    # 2. conditional-on-fill value by bucket
    def bucket(rs, key, edges):
        out = {}
        for lo, hi in edges:
            s = [r for r in rs if lo <= key(r) < hi]
            if len(s) >= 20:
                out[f"{lo}..{hi}"] = boot(s, lambda r: r["win"] - r["px"], W)
        return out
    res["filled_value_by_raw_edge"] = bucket(F, lambda r: r["q"] - r["px"], [(-1, -.05), (-.05, 0), (0, .03), (.03, .06), (.06, .1), (.1, 1)])
    res["filled_value_by_robust_edge"] = bucket(F, lambda r: r["q"] - r["px"] - .02 - r["unc"], [(-1, -.05), (-.05, 0), (0, .02), (.02, .05), (.05, 1)])
    res["filled_value_by_calibrated_edge"] = bucket(F, lambda r: r["qcal"] - r["px"], [(-1, -.02), (-.02, 0), (0, .02), (.02, .05), (.05, 1)])
    res["filled_value_by_mid"] = bucket(F, lambda r: r["mid"], [(0, .2), (.2, .35), (.35, .5), (.5, .65), (.65, .8), (.8, 1)])
    res["filled_value_by_time"] = bucket(F, lambda r: r["off"], [(0, 90), (90, 150), (150, 241)])
    res["unfilled_value_by_mid"] = bucket([r for r in R if not r["filled"]], lambda r: r["mid"], [(0, .2), (.2, .35), (.35, .5), (.5, .65), (.65, .8), (.8, 1)])
    # 3. best ex-ante rule: any held-out positive?  marginal-EV vs guard on filled
    rules = {
        "robust_edge_gt0": lambda r: r["q"] - r["px"] - .02 - r["unc"] > 0,
        "ctrl_ev_ge_0.01": lambda r: r["q"] - r["hair"] - r["px"] >= .01,
        "ctrl_ev_and_guard_mid_ge_0.35": lambda r: r["q"] - r["hair"] - r["px"] >= .01 and r["mid"] >= .35,
        "calibrated_ev_gt_0.01": lambda r: r["qcal"] - r["px"] > .01,
        "leader_mid_ge_0.5": lambda r: r["mid"] >= .5,
        "underdog_mid_lt_0.5": lambda r: r["mid"] < .5}
    res["filled_value_by_rule"] = {k: boot([r for r in F if f(r)], lambda r: r["win"] - r["px"], W) for k, f in rules.items()}
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
