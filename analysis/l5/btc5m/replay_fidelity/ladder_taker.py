#!/usr/bin/env python3
"""Why the ladder (C) fires 204 taker legs and B fires 0. OFFLINE, MODELED.

Re-runs fill_lifecycle/hybrid_heldout.py on the same tapes, with the same
fill model, by calling its own `run_window` with three instruments injected
through the module's globals (no change to its logic):
  * HX.taker_completion is wrapped: every evaluation is logged with its
    outcome (`why`), so ATTEMPTS (evaluations), ADMITTED crosses (qty > 0),
    CANCEL_THEN_CROSS markers and FILLED legs can be separated;
  * C._place is wrapped to tag taker PLACEs;
  * a per-fill log (side, price, qty, time, inventory before) for the loss
    decomposition.
Counterfactual pairs: for every filled taker leg k of arm C in a window, the
window is re-run identically except that leg k alone is suppressed (the
state before it is the same by construction; later decisions follow from
the new state). Incremental all-in economics = net(with) - net(without).
Labels: MODELED counterfactual; taker depth ASSUMED clip x 100.
"""
import argparse, gzip, json, os, sys
from collections import Counter, defaultdict
from decimal import Decimal as D
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "fill_lifecycle"))
import hybrid_heldout as HH                     # noqa: E402

H, HX, C = HH.H, HH.HX, HH.C
LOG = {"evals": [], "fills": [], "skip": None, "leg": 0}
_orig_tc, _orig_place = HX.taker_completion, C._place


def tc(side, **kw):
    v = _orig_tc(side, **kw)
    LOG["evals"].append({"side": side, "policy": kw["policy"], "ladder": kw.get("maker_pfill") is not None,
                         "working": str(kw["working_same_side"]), "qty": str(v["qty"]),
                         "why": v.get("why") or "CROSS", "margin": v.get("margin"),
                         "hold_ev": v.get("hold_ev"), "maker_alt": v.get("maker_alt")})
    return v


HX.taker_completion = tc


def run(arm, ser, w, clip, room, pc, skip=None):
    """HH.run_window with inventory changes logged. `skip`: index of the
    filled taker leg to suppress (counterfactual)."""
    LOG["fills"], LOG["leg"], LOG["skip"] = [], 0, skip
    LOG["evals"] = []
    LOG["snaps"] = []
    inv_view = {}
    orig_D = HH.D

    # wrap the taker branch: HH applies taker legs inline; we intercept via
    # C._place (taker PLACE) and drop the skipped one before it is applied.
    def place(side, px, qty, reason, **kw):
        post_only = kw.get("post_only", True)
        o = _orig_place(side, px, qty, reason, **kw)
        if not post_only:
            o = dict(o, _leg=True)
        return o
    C._place = place
    orig_apply = HX.apply

    def apply(r, **kw):
        kw["_pc"] = pc
        LOG["snaps"].append((kw["_pc"].last[1], {k: (D(v["qty"]), D(v["cost"]))
                                                for k, v in kw["inventory"].items()}, kw["p_up"]))
        kw.pop("_pc", None)
        out = orig_apply(r, **kw)
        keep = []
        for o in out["orders"]:
            if o.get("_leg"):
                inv = kw["inventory"]
                other = "DOWN" if o["side"] == "UP" else "UP"
                unm = D(inv[other]["qty"]) - D(inv[o["side"]]["qty"]) - sum(
                    (D(x["qty"]) for x in kw["resting"] if x["side"] == o["side"]), D(0))
                if min(D(o["qty"]), max(D(0), unm)) > 0:     # will be filled by HH
                    idx = LOG["leg"]; LOG["leg"] += 1
                    if idx == LOG["skip"]:
                        continue
                    LOG["fills"].append({"kind": "TAKER", "side": o["side"], "inv": inv,
                                         "px": o["price"], "qty": str(min(D(o["qty"]), unm)),
                                         "p_up": str(kw["p_up"])})
            keep.append(o)
        out["orders"] = keep
        return out
    HH.HX.apply = apply
    try:
        res = HH.run_window(arm, ser, w[0], w[2], w[3], clip, room, pc)
    finally:
        HH.HX.apply = orig_apply
        C._place = _orig_place
    return res, list(LOG["evals"]), LOG["leg"]


class PC(dict):
    last = (None, None)

    def __getitem__(self, k):
        self.last = k
        return dict.__getitem__(self, k)


def fill_steps(w, snaps, res):
    """Inventory changes between consecutive decision steps (all fills of
    that interval, maker and taker, aggregated per side)."""
    rows, prev = [], {"UP": (D(0), D(0)), "DOWN": (D(0), D(0))}
    for off, inv, p in snaps:
        for s in ("UP", "DOWN"):
            dq, dc = inv[s][0] - prev[s][0], inv[s][1] - prev[s][1]
            if dq > 0:
                rows.append({"window": w[1], "off": off, "side": s, "qty": str(dq),
                             "cost": str(dc), "winner": w[3], "p_up": str(p),
                             "before": {k: [str(v[0]), str(v[1])] for k, v in prev.items()}})
        prev = inv
    return rows


def net(r):
    return r["matched_pnl"] + r["resid_pnl"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--brti", required=True); ap.add_argument("--quotes", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    for k in ("L5_BTC5M_HYBRID_EXEC", "L5_BTC5M_HYBRID_TAKER_POLICY"):
        os.environ.pop(k, None)
    HH.ARMS["C_EV"] = {"L5_BTC5M_HYBRID_EXEC": "C", "L5_BTC5M_HYBRID_TAKER_POLICY": "EV"}
    ser, wins = H.load(a.brti, a.quotes)
    held = wins[len(wins) // 2:]
    clip, room, pc = D("0.17"), D("0.20"), PC()
    out = {"label": "MODELED; held-out half of hybrid_heldout.py; depth ASSUMED clip x 100",
           "windows": len(held)}
    for arm in ("B_LOCK", "B_EV", "C", "C_EV", "C_MAKER_ONLY"):
        ev, tot, nets = Counter(), Counter(), []
        margins = defaultdict(list)
        for w in held:
            r, evals, legs = run(arm, ser, w, clip, room, pc)
            nets.append(float(net(r)))
            tot["legs_filled"] += r["taker_legs"]; tot["taker_qty_x100"] += int(r["taker_qty"] * 100)
            tot["taker_fee_x1e4"] += int(r["taker_fee"] * 10000)
            for e in evals:
                k = ("ladder_" if e["ladder"] else "") + ("w_" if e["working"] != "0" else "") + e["why"]
                ev[k] += 1
                if e["margin"] is not None:
                    margins[e["why"]].append(float(e["margin"]))
        out[arm] = {"net": round(sum(nets), 4), "evaluations": dict(ev), **dict(tot),
                    "margin_by_outcome": {k: {"n": len(v), "min": min(v), "max": max(v),
                                              "mean": round(sum(v) / len(v), 4)}
                                          for k, v in margins.items()}}
        print(arm, json.dumps(out[arm]), file=sys.stderr)
    out["fill_steps"], out["window_totals"] = {}, {}
    for arm in ("A", "C", "C_MAKER_ONLY"):
        fs, wt = [], []
        for w in held:
            r, _, _ = run(arm, ser, w, clip, room, pc)
            fs += fill_steps(w, list(LOG["snaps"]), r)
            wt.append({"window": w[1], "qty": str(r["qty"]), "capital": str(r["capital"]),
                       "net": str(net(r)), "matched": str(r["matched_pnl"]), "resid": str(r["resid_pnl"])})
        out["fill_steps"][arm], out["window_totals"][arm] = fs, wt
    # matched counterfactual paths for arm C
    for carm in ("C", "C_EV"):
      pairs = []
      for w in held:
        base, _, nlegs = run(carm, ser, w, clip, room, pc)
        legs = list(LOG["fills"])
        for k in range(nlegs):
            alt, _, _ = run(carm, ser, w, clip, room, pc, skip=k)
            lg = legs[k]
            px = D(lg["px"]); fee = D("0.11") * px * (1 - px)
            inv = lg["inv"]; side = lg["side"]; other = "DOWN" if side == "UP" else "UP"
            basis = D(inv[other]["cost"]) / D(inv[other]["qty"])
            pairs.append({"window": w[1], "k": k, "side": side, "px": str(px), "qty": lg["qty"],
                          "won": w[3] == side, "pair_cost_allin": str(round(basis + px + fee, 4)),
                          "locked_margin": str(round(1 - basis - px - fee, 4)),
                          "edge_vs_model": str(round((D(lg["p_up"]) if side == "UP" else 1 - D(lg["p_up"])) - px - fee, 4)),
                          "d_net": str(round(net(base) - net(alt), 5)),
                          "d_contracts": str(base["qty"] - alt["qty"]),
                          "d_fees": str(round(base["taker_fee"] - alt["taker_fee"], 5)),
                          "d_matched": str(round(base["matched_pnl"] - alt["matched_pnl"], 5)),
                          "d_resid": str(round(base["resid_pnl"] - alt["resid_pnl"], 5))})
      out[carm + "_counterfactual_legs"] = pairs
    json.dump(out, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
