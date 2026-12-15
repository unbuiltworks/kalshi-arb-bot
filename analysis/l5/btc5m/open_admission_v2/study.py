"""OPENING ADMISSION STUDY on recorded BTC5m book + trade tape (OFFLINE; SIMULATED/REPLAY; not venue evidence).

Opening-only model of the MH opening (L5_BTC5M_MH_OPEN_REF_BID=ON pricing: each side at its best bid - 2 ticks,
shaded to the 0.96 all-in pair ceiling, never at/above the ask, >= 0.01), 0.50 shares a side, maker fee 0. From the
first second an arm admits an opening, both legs rest and fill against the recorded tape under a FILL MODEL:

  THROUGH  a resting buy fills only when the tape trades strictly through its price (UP bid p: a trade < p; DOWN bid
           x, which rests on the UP ask side at 1 - x: a trade > 1 - x) or the recorded book crosses it.
  QUEUE    THROUGH, or the volume traded AT its price since it was placed exceeds the size that was resting at that
           level when it was placed (queue ahead) plus its own size.

Placement latency 1 s (a leg can fill from second t_open + 1).

When exactly one leg has filled (at a), the light side is managed by the EXECUTION arm:
  MM  maker/maker (no taker): the light bid is re-priced each second to min(light best bid, 0.96 - a)
      (the CYCLE completion rung at the pair ceiling), post-only, filling under the same fill model.
  MT  bounded maker/taker = the EXISTING approved opening fallback: the light opening leg keeps resting at its price;
      the taker crosses at the light ask when (light bid >= resting + 3 ticks OR 20 s since the first fill) AND
      t <= 120 AND a + ask + fee <= 0.98 all-in AND the opening loss incl. fee <= 0.10, 1 retry (fee = 0.11 x q x
      p x (1 - p), rounded UP to the cent per order). Otherwise it keeps resting.

Settlement against the window's recorded outcome (last book at t >= 285: UP / DOWN; every window derivable).
Output: JSON tables + markdown. Nothing here touches a venue."""
from __future__ import annotations

import json
import math
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recorded as R  # noqa: E402

Q = 0.50
CEIL = 96          # cents, pair ceiling (maker opening + maker completion)
FB_CAP = 98        # cents all-in, approved fallback pair cap
FB_MAX_LOSS = 0.10
FB_MOVE, FB_WAIT, FB_DEADLINE, FB_RETRIES = 3, 20, 120, 1
FEE_COEF = 0.11


def cents(x: float) -> int:
    return int(round(x * 100))


def taker_fee(q: float, p_c: int) -> float:
    p = p_c / 100.0
    return math.ceil(FEE_COEF * q * p * (1 - p) * 100 - 1e-9) / 100.0


def quotes_c(bk) -> Optional[Dict[str, Dict[str, int]]]:
    if not R.two_sided(bk):
        return None
    b, a = cents(bk[0]), cents(bk[1])
    return {"UP": {"bid": b, "ask": a}, "DOWN": {"bid": 100 - a, "ask": 100 - b}}


def open_px(bk, ticks: int = 2) -> Optional[Dict[str, int]]:
    qs = quotes_c(bk)
    if qs is None:
        return None
    px = {s: qs[s]["bid"] - ticks for s in qs}
    if any(px[s] < 1 or px[s] >= qs[s]["ask"] for s in px):
        return None
    while px["UP"] + px["DOWN"] > CEIL:
        s = "UP" if px["UP"] >= px["DOWN"] else "DOWN"
        px[s] -= 1
        if px[s] < 1:
            return None
    return px


def mid_up(bk) -> float:
    return (bk[0] + bk[1]) / 2


class Leg:
    """A resting post-only buy of 0.5 shares on `side` at `px` cents, placed at second t_pl."""

    def __init__(self, side: str, px: int, t_pl: int, bk) -> None:
        self.side, self.px, self.t_pl = side, px, t_pl
        lvl = px / 100.0 if side == "UP" else round(1 - px / 100.0, 2)
        book_side = bk[4] if side == "UP" else bk[5]
        self.ahead = float(book_side.get(round(lvl, 2), 0.0))
        self.at_vol = 0.0
        self.filled_t: Optional[int] = None

    def step(self, t: int, bk, trades: List[Tuple[float, float, float]], model: str) -> bool:
        """Advance to second t (trades in (t-1, t]); True when it fills now."""
        if self.filled_t is not None or t <= self.t_pl:
            return False
        through = False
        for _tt, p, qq in trades:
            pc = cents(p)
            if self.side == "UP":
                if pc < self.px:
                    through = True
                elif pc == self.px:
                    self.at_vol += qq
            else:
                if pc > 100 - self.px:
                    through = True
                elif pc == 100 - self.px:
                    self.at_vol += qq
        if bk is not None:
            qs = quotes_c(bk) if R.two_sided(bk) else None
            if qs is not None and qs[self.side]["ask"] <= self.px:
                through = True
        if through or (model == "QUEUE" and self.at_vol >= self.ahead + Q):
            self.filled_t = t
            return True
        return False


def trades_by_sec(w) -> List[List[Tuple[float, float, float]]]:
    out: List[List[Any]] = [[] for _ in range(301)]
    for tt, p, qq in w["trades"]:
        s = int(math.ceil(tt)) if tt > 0 else 0
        if 0 <= s <= 300:
            out[s].append((tt, p, qq))
    return out


def run_opening(w, tbs, t_open: int, model: str, exec_arm: str) -> Dict[str, Any]:
    """Simulate one opening placed at t_open; returns the opening's outcome."""
    bk = w["book"][t_open]
    px = open_px(bk)
    legs = {s: Leg(s, px[s], t_open, bk) for s in ("UP", "DOWN")}
    first: Optional[Tuple[str, int, int]] = None      # side, price, t
    light: Optional[Leg] = None
    fb_attempts = 0
    res: Dict[str, Any] = {"t_open": t_open, "px": dict(px), "pair_px": px["UP"] + px["DOWN"],
                           "mid_up": mid_up(bk)}
    for t in range(t_open + 1, 300):
        b = w["book"][t]
        tr = tbs[t]
        if first is None:
            got = [s for s in ("UP", "DOWN") if legs[s].step(t, b, tr, model)]
            if len(got) == 2:
                res.update(state="COMPLETE_BOTH_SAME_S", first_t=t, complete_t=t,
                           cost={s: legs[s].px for s in legs}, fee=0.0)
                break
            if got:
                s = got[0]
                first = (s, legs[s].px, t)
                light = legs["DOWN" if s == "UP" else "UP"]
            continue
        hs, a, t1 = first
        ls = light.side
        qs = quotes_c(b) if b is not None else None
        if exec_arm == "MM" and qs is not None:
            want = min(qs[ls]["bid"], CEIL - a)
            if want >= 1 and want != light.px and light.filled_t is None:
                light = Leg(ls, want, t - 1, b)          # cancel/replace; queue restarts
        if light.step(t, b, tr, model):
            res.update(state="COMPLETE", first_t=t1, complete_t=t, cost={hs: a, ls: light.px}, fee=0.0)
            break
        if exec_arm == "MT" and qs is not None and t <= FB_DEADLINE and fb_attempts < 1 + FB_RETRIES:
            moved = qs[ls]["bid"] - light.px >= FB_MOVE
            waited = t - t1 >= FB_WAIT
            if moved or waited:
                ask = qs[ls]["ask"]
                fee = taker_fee(Q, ask)
                all_in = a / 100.0 + ask / 100.0 + fee / Q
                loss = Q * (a + ask) / 100.0 + fee - Q
                if all_in <= FB_CAP / 100.0 + 1e-9 and loss <= FB_MAX_LOSS + 1e-9:
                    fb_attempts += 1
                    # taker fills at the ask if the recorded ask size covers the gap (0.25 haircut)
                    sz = b[2] if ls == "DOWN" else b[3]      # DOWN ask = 1 - UP bid
                    if sz * 0.75 >= Q:
                        res.update(state="COMPLETE_TAKER", first_t=t1, complete_t=t,
                                   cost={hs: a, ls: ask}, fee=fee)
                        break
    if "state" not in res:
        if first is None:
            res.update(state="NO_FILL")
        else:
            res.update(state="ONE_LEG", first_t=first[2], cost={first[0]: first[1]}, fee=0.0)
    # settlement
    out = w["outcome"]
    cost = res.get("cost") or {}
    pay = Q * (1.0 if out in cost else 0.0) - Q * sum(cost.values()) / 100.0 - res.get("fee", 0.0)
    if res["state"] == "ONE_LEG":
        hs = first[0]
        pay = (Q if out == hs else 0.0) - Q * first[1] / 100.0
        res["heavy"] = hs
        # adverse selection: the light side's best bid at first fill + 40 s vs our light price
        t2 = min(299, first[2] + 40)
        b2 = w["book"][t2]
        if R.two_sided(b2):
            res["light_run_ticks_40s"] = quotes_c(b2)[light.side]["bid"] - legs[light.side].px
    if res["state"].startswith("COMPLETE"):
        pay = Q - Q * sum(cost.values()) / 100.0 - res.get("fee", 0.0)
        res["pair_cost_all_in"] = round(sum(cost.values()) / 100.0 + res.get("fee", 0.0) / Q, 4)
        res["time_to_complete_s"] = res["complete_t"] - res["first_t"]
    res["pnl"] = round(pay, 4)
    if res["state"] in ("ONE_LEG",) or res.get("first_t") is not None:
        res["instant_first_fill"] = res.get("first_t") is not None and res["first_t"] - t_open <= 3
    return res


def admitted(arm: Dict[str, Any], bk, t: int, table=None) -> Tuple[bool, str]:
    if not R.two_sided(bk):
        return False, "BOOK"
    px = open_px(bk)
    if px is None:
        return False, "OPEN_PRICE_INVALID"
    m = mid_up(bk)
    if arm["kind"] == "BAND":
        lo, hi = arm["band"]
        ok = lo <= m <= hi and lo <= 1 - m <= hi
        return ok, "OK" if ok else "OUTSIDE_BAND"
    # PAIR_COST: fitted pair <= ceiling (by construction) and the EV test on the completion table
    if table is None:
        return True, "OK"
    p, loss1 = table_lookup(table, abs(m - 0.5), 300 - t)
    gain = Q * (1 - (px["UP"] + px["DOWN"]) / 100.0)
    ev = p * gain - (1 - p) * loss1
    return ev > 0, "OK" if ev > 0 else "EV_NEGATIVE"


SKEW_EDGES = [0.0, 0.10, 0.20, 0.30, 0.50]
TREM_EDGES = [0, 120, 180, 240, 301]


def bucket(x: float, edges: List[float]) -> int:
    for i in range(len(edges) - 1):
        if edges[i] <= x < edges[i + 1]:
            return i
    return len(edges) - 2


def skew_label(i: int) -> str:
    return "abs(mid-0.5) %.2f-%.2f (UP mid %s)" % (SKEW_EDGES[i], SKEW_EDGES[i + 1], {
        0: "0.40-0.60", 1: "0.30-0.40/0.60-0.70", 2: "0.20-0.30/0.70-0.80", 3: "<0.20/>0.80"}[i])


def build_table(ws, model: str, exec_arm: str, step: int = 10, t_max: int = 240) -> Dict[str, Any]:
    """Opening completion probability and one-leg loss by (skew, time remaining), from openings started at every
    `step` seconds of every window (each start simulated independently)."""
    cells: Dict[Tuple[int, int], Dict[str, Any]] = {}
    for w in ws:
        tbs = trades_by_sec(w)
        for t in range(1, t_max + 1, step):
            bk = w["book"][t]
            if open_px(bk) is None if R.two_sided(bk) else True:
                continue
            r = run_opening(w, tbs, t, model, exec_arm)
            if r["state"] == "NO_FILL":
                continue
            k = (bucket(abs(r["mid_up"] - 0.5), SKEW_EDGES), bucket(300 - t, TREM_EDGES))
            c = cells.setdefault(k, {"n": 0, "complete": 0, "one_leg": 0, "one_leg_loss": [], "one_leg_pnl": [],
                                     "instant": 0,
                                     "instant_runaway": 0, "pnl": []})
            c["n"] += 1
            c["pnl"].append(r["pnl"])
            if r["state"].startswith("COMPLETE"):
                c["complete"] += 1
            else:
                c["one_leg"] += 1
                c["one_leg_loss"].append(-min(0.0, r["pnl"]))
                c["one_leg_pnl"].append(r["pnl"])
            if r.get("instant_first_fill"):
                c["instant"] += 1
                if r["state"] == "ONE_LEG" and (r.get("light_run_ticks_40s") or 0) >= 5:
                    c["instant_runaway"] += 1
    return {"cells": cells}


def table_lookup(table, skew: float, trem: float) -> Tuple[float, float]:
    """(P(complete | a leg filled), expected one-leg LOSS in $ = -mean settled one-leg P&L, signed, so a one-leg
    win counts) with a Beta(1,1) prior on P and one prior one-leg observation of -$0.125 (half a 0.5-share leg)
    so thin cells stay conservative. Empty cell: refuse (P = 0)."""
    c = table["cells"].get((bucket(skew, SKEW_EDGES), bucket(trem, TREM_EDGES)))
    if not c:
        return 0.0, Q * 0.5
    p = (c["complete"] + 1) / (c["n"] + 2)
    ll = -(sum(c["one_leg_pnl"]) - Q * 0.25) / (len(c["one_leg_pnl"]) + 1)
    return p, max(0.0, ll)


ARMS = {"a_band_40_60": {"kind": "BAND", "band": (0.40, 0.60)},
        "b_band_30_70": {"kind": "BAND", "band": (0.30, 0.70)},
        "c_band_20_80": {"kind": "BAND", "band": (0.20, 0.80)},
        "d_pair_cost": {"kind": "PAIR_COST"}}


def run_arm(ws, arm, deadline, model, exec_arm, table) -> Dict[str, Any]:
    rows = []
    for w in ws:
        tbs = trades_by_sec(w)
        t_open = None
        for t in range(1, deadline + 1):
            ok, _why = admitted(arm, w["book"][t], t, table)
            if ok:
                t_open = t
                break
        if t_open is None:
            rows.append({"slug": w["slug"], "opened": False, "pnl": 0.0})
            continue
        r = run_opening(w, tbs, t_open, model, exec_arm)
        r.update(slug=w["slug"], opened=True)
        rows.append(r)
    return summarise(rows)


def summarise(rows) -> Dict[str, Any]:
    op = [r for r in rows if r["opened"]]
    filled = [r for r in op if r["state"] != "NO_FILL"]
    comp = [r for r in op if r["state"].startswith("COMPLETE")]
    one = [r for r in op if r["state"] == "ONE_LEG"]
    pn = [r["pnl"] for r in rows]
    by: Dict[int, Dict[str, Any]] = {}
    for r in filled:
        b = by.setdefault(bucket(abs(r["mid_up"] - 0.5), SKEW_EDGES), {"n": 0, "complete": 0, "one_leg": 0,
                                                                       "pnl": 0.0, "one_leg_pnl": 0.0})
        b["n"] += 1
        b["pnl"] += r["pnl"]
        if r["state"].startswith("COMPLETE"):
            b["complete"] += 1
        else:
            b["one_leg"] += 1
            b["one_leg_pnl"] += r["pnl"]
    return {"windows": len(rows), "opened": len(op), "any_fill": len(filled), "completed": len(comp),
            "completed_taker": len([r for r in comp if r["state"] == "COMPLETE_TAKER"]),
            "one_leg": len(one), "no_fill": len(op) - len(filled),
            "p_complete_given_fill": None if not filled else round(len(comp) / len(filled), 3),
            "median_pair_cost": None if not comp else sorted(r["pair_cost_all_in"] for r in comp)[len(comp) // 2],
            "mean_pair_cost": None if not comp else round(sum(r["pair_cost_all_in"] for r in comp) / len(comp), 4),
            "median_t_complete_s": None if not comp else sorted(r["time_to_complete_s"] for r in comp)[
                len(comp) // 2],
            "complete_pnl": round(sum(r["pnl"] for r in comp), 4),
            "one_leg_pnl": round(sum(r["pnl"] for r in one), 4),
            "one_leg_losses": round(sum(min(0.0, r["pnl"]) for r in one), 4),
            "net_total": round(sum(pn), 4), "net_per_window": round(sum(pn) / len(rows), 4),
            "worst_window": round(min(pn), 4),
            "by_skew": {skew_label(k): {kk: (round(vv, 4) if isinstance(vv, float) else vv) for kk, vv in v.items()}
                        for k, v in sorted(by.items())}}


def main(root: str, out_dir: str, cache: str) -> None:
    ws = R.complete(R.load(root, cache))
    half = len(ws) // 2
    result: Dict[str, Any] = {"windows": len(ws), "first": ws[0]["slug"], "last": ws[-1]["slug"],
                              "outcomes": {o: sum(1 for w in ws if w["outcome"] == o) for o in ("UP", "DOWN")},
                              "label": "SIMULATED/REPLAY on recorded public book+tape; opening-only model",
                              "tables": {}, "arms": {}}
    for model in ("THROUGH", "QUEUE"):
        for ex in ("MM", "MT"):
            tab = build_table(ws, model, ex)
            tab_train = build_table(ws[:half], model, ex)
            result["tables"]["%s/%s" % (model, ex)] = {
                "%s | t_rem %d-%d" % (skew_label(k[0]), TREM_EDGES[k[1]], TREM_EDGES[k[1] + 1]): {
                    "n_filled_openings": c["n"], "p_complete": round(c["complete"] / c["n"], 3),
                    "one_leg": c["one_leg"],
                    "mean_one_leg_loss": round(sum(c["one_leg_loss"]) / max(1, len(c["one_leg_loss"])), 4),
                    "mean_one_leg_pnl": round(sum(c["one_leg_pnl"]) / max(1, len(c["one_leg_pnl"])), 4),
                    "mean_pnl": round(sum(c["pnl"]) / c["n"], 4),
                    "instant_first_fill": c["instant"], "instant_then_runaway": c["instant_runaway"],
                    "adverse_rate": None if not c["instant"] else round(c["instant_runaway"] / c["instant"], 3)}
                for k, c in sorted(tab["cells"].items())}
            for name, arm in ARMS.items():
                for dl in (60, 120, 180):
                    key = "%s|%s|%s|%ds" % (name, model, ex, dl)
                    if arm["kind"] == "PAIR_COST":
                        # in-sample table, and an honest holdout: table from the first half, scored on the second
                        result["arms"][key] = run_arm(ws, arm, dl, model, ex, tab)
                        result["arms"][key + "|HOLDOUT_2nd_half"] = run_arm(ws[half:], arm, dl, model, ex, tab_train)
                    else:
                        result["arms"][key] = run_arm(ws, arm, dl, model, ex, None)
                        result["arms"][key + "|HOLDOUT_2nd_half"] = run_arm(ws[half:], arm, dl, model, ex, None)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "study_results.json"), "w") as fh:
        json.dump(result, fh, indent=1, sort_keys=True, default=str)
    print(json.dumps({k: {kk: v[kk] for kk in ("opened", "completed", "one_leg", "net_total", "worst_window")}
                      for k, v in result["arms"].items() if "HOLDOUT" not in k}, indent=0))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
