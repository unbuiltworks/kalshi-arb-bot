"""Controller comparison rerun with CALIBRATED fills and adverse selection.

Replaces the two unsupported constants of analysis/l5/btc5m_hybrid/
compare_controllers.py (independent maker fill p=0.3 in the engine and the
deterministic "ask traded through" fill rule in the simulator; adverse
allowance 0.01) with the measured models of calibrate.py:

  * SIMULATOR fill: P(post-only accepted) x P(fill within 10 s | accepted,
    offset from side bid, time to close, spread, queue at side bid, 30 s
    volatility, favourite, side) -- logistic model FIT ON 2026-12-04 ONLY.
    Two legs placed in the same step are drawn JOINTLY with the measured
    attempt-level dependence (P(both) = 1.125 x P(up)P(down), capped).
  * ADVERSE SELECTION: each maker fill is charged the measured 30 s mid
    drift after our fills (0.0233 / share; sensitivity at its CI bounds).
  * ENGINE beliefs (hybrid): PMUS_L5_HYBRID_MAKER_FILL_P = measured
    per-attempt fill at the touch, PMUS_L5_HYBRID_ADVERSE = measured drift.
  * Taker fee theta 0.095 (account Tier 1, venue feeCoefficient), banker's
    rounding to the cent per order. Maker fee 0, no rebate, NO REWARDS
    (BTC rewards: UNSUPPORTED, none verified -- not 0 by measurement).

TAPES:
  A  (primary, held out) analysis/l5/calibration/data/btc5m_book_series.jsonl.gz,
     2026-12-05 windows (never used to fit): authenticated-socket top of book
     WITH size at the touch, reference p_up, ~5-8 s cadence. NO trades.
     Settlement: the window is valued at the last recorded UP mid (t~265-270 s)
     -- a mark-to-market proxy (true settlement not in the log read). Also
     reported on the subset whose last mid is decisive (<=0.10 / >=0.90).
  B  analysis/l5/btc5m_accumulation/btc5m_aligned_20261112.jsonl.gz, true
     settled outcomes but NO depth: queue feature set to the training median,
     hybrid given the assumed depth (as in the original comparison).

Monte Carlo over fill draws (N seeds per window); per-window means are then
bootstrapped over windows. HOLD = 0 by definition.
Run from the repo root: python analysis/l5/calibration/compare_calibrated.py
"""
from __future__ import annotations

import collections
import gzip
import json
import math
import os
import random
import sys
from decimal import ROUND_HALF_EVEN, Decimal as D

sys.path.insert(0, ".")
sys.path.insert(0, "analysis/l5/calibration")
sys.path.insert(0, "analysis/l5/btc5m_hybrid")
os.environ["L5_BTC5M_CONTROLLER"] = "ON"
import calib_lib as L                                 # noqa: E402
import calibrate as CAL                               # noqa: E402
import compare_controllers as CC                      # noqa: E402
from src import l5_btc5m_controller as C              # noqa: E402
from src import l5_btc5m_hybrid_shadow as HY          # noqa: E402

OUT = "analysis/l5/calibration/comparison_calibrated.json"
N_SEEDS = int(os.environ.get("CAL_SEEDS", "12"))
#: measured 30 s mid drift after OUR taker fills (n=34, straddle completions;
#: a different selection than hybrid taker entry) -- sensitivity arm only
TAKER_ADVERSE = 0.1096
THETA = D("0.095")
JOINT_RATIO = 1.125          # calibrate.py joint_fill.attempt_level ratio
ADVERSE = {"central": 0.0233, "low": 0.0116, "high": 0.0364}
LIFE_S = 10.0


def fee(px, q):
    return (THETA * q * px * (1 - px)).quantize(D("0.01"), rounding=ROUND_HALF_EVEN)


class Model:
    def __init__(self, res, orders, series):
        # refit on TRAIN day only (held-out evaluation)
        acc = []
        for o in orders:
            if not o["post_only"] or not o["book"] or not o["market"].split("-5m-")[1].startswith(CAL.TRAIN_DAY):
                continue
            f = CAL.features(o, series)
            if f is None:
                continue
            fill = float(o["filled_qty"] or 0) > 0
            ttf = (L.ts(o["last"]) - L.ts(o["create"])) if fill else None
            acc.append((f, o["venue_state"] == "ORDER_STATE_REJECTED",
                        1 if fill and ttf is not None and ttf <= LIFE_S else 0))
        ok = [a for a in acc if not a[1]]
        self.w = L.logistic_fit([CAL.xrow(f) for f, _, _ in ok], [y for _, _, y in ok], l2=1.0)
        self.rej = sum(1 for a in acc if a[1]) / len(acc)
        qs = sorted(f["queue"] for f, _, _ in ok)
        self.q_med = qs[len(qs) // 2]
        self.touch_attempt_p = (1 - self.rej) * (sum(y for f, _, y in ok if f["off"] == 0) /
                                                 max(1, sum(1 for f, _, _ in ok if f["off"] == 0)))
        self.n_train = len(acc)

    def p(self, f):
        if f.get("marketable"):
            return 0.0   # post-only would be rejected
        return (1 - self.rej) * L.logistic_predict(self.w, [CAL.xrow(f)])[0]


def feat(row, side, px, vol):
    sb, sa, sbs, _ = L.side_book(row["bid"], row["ask"], row.get("bid_shares"), row.get("ask_shares"), side)
    if sb is None or sa is None:
        return None
    return {"off": L.offset_ticks(px, sb), "spread": int(round((sa - sb) / L.TICK)),
            "tte": 300 - row["t"], "queue": sbs if sbs is not None else row["_qmed"],
            "vol": vol, "fav": px > 0.5, "up": side == "UP", "px": px, "marketable": px >= sa - 1e-9}


def draw_pair(rng, ps):
    """ps: list of (side, p). Returns set of indices that fill."""
    if len(ps) == 2 and {s for s, _ in ps} == {"UP", "DOWN"}:
        a, b = ps[0][1], ps[1][1]
        pb = min(a, b, JOINT_RATIO * a * b)
        u = rng.random()
        if u < pb:
            return {0, 1}
        if u < a:
            return {0}
        if u < a + (b - pb):
            return {1}
        return set()
    return {i for i, (_, p) in enumerate(ps) if rng.random() < p}


class Sim(CC.Sim):
    def __init__(self, adverse, taker_adv=0.0):
        super().__init__()
        self.tadv = D(str(taker_adv))
        self.adv = D(str(adverse))
        self.maker_fills = 0
        self.adv_cost = D(0)

    def maker(self, side, px, q):
        self.buy(side, px, q)
        self.maker_fills += 1
        self.adv_cost += self.adv * q

    def buy(self, side, px, q, taker=False):
        self.inv[side][0] += q
        self.inv[side][1] += q * px
        if taker:
            f = fee(px, q)
            self.inv[side][1] += f
            self.fees += f
            self.adv_cost += self.tadv * q
        self.fills += 1

    def sell(self, side, px, q):
        q = min(q, self.inv[side][0])
        if q <= 0:
            return
        avg = self.inv[side][1] / self.inv[side][0]
        self.inv[side][0] -= q
        self.inv[side][1] -= avg * q
        f = fee(px, q)
        self.cash_sale = getattr(self, "cash_sale", D(0)) + q * px - q * avg
        self.inv[side][1] += f
        self.fees += f
        self.fills += 1

    def value(self, p_up):
        """Expected settlement value at probability p_up (1/0 for a known
        outcome), net of cost, fees and the adverse-selection charge."""
        pu = D(str(p_up))
        return float(self.inv["UP"][0] * pu + self.inv["DOWN"][0] * (1 - pu)
                     - self.inv["UP"][1] - self.inv["DOWN"][1]
                     + getattr(self, "cash_sale", D(0)) - self.adv_cost)

    def worst(self):
        c = self.inv["UP"][1] + self.inv["DOWN"][1] - getattr(self, "cash_sale", D(0)) + self.adv_cost
        return float(min(self.inv["UP"][0], self.inv["DOWN"][0]) - c)

    def unmatched_usd(self):
        u, d = self.inv["UP"], self.inv["DOWN"]
        if u[0] == d[0]:
            return 0.0
        hi = u if u[0] > d[0] else d
        avg = hi[1] / hi[0] if hi[0] else D(0)
        return float(abs(u[0] - d[0]) * avg)


def vol_at(rows, i):
    t0 = rows[i]["_t"]
    prev = [r for r in rows[:i + 1] if t0 - 35 <= r["_t"] and r["_mid"] is not None]
    return None if len(prev) < 2 else abs(prev[-1]["_mid"] - prev[0]["_mid"]) / L.TICK


def run(kind, rows, model, rng, adverse, fair=True, taker_entry=True, taker_adv=0.0):
    sim, nxt, acts = Sim(adverse, taker_adv), -1.0, collections.Counter()
    for i, r in enumerate(rows):
        t = r["t"]
        if t < nxt or r["bid"] is None or r["ask"] is None:
            continue
        nxt = t + LIFE_S
        bk = {"bid": str(r["bid"]), "ask": str(r["ask"]), "age_s": 0.1}
        if r.get("bid_shares") is not None:
            bk.update(bid_shares=str(r["bid_shares"]), ask_shares=str(r["ask_shares"]))
        pu = None if r["p_up"] is None else str(round(r["p_up"], 6))
        vol = vol_at(rows, i)
        makers = []   # (side, px, q)
        if kind == "straddle":
            d = C.decide(book=bk, t_in_window_s=t, inventory=sim.inventory(), resting=[],
                         params=CC.PAR, p_up=pu, p_source="VENUE_INDEX", p_age_s=0.5)
            places = [o for o in d["orders"] if o.get("op", "PLACE") == "PLACE"]
            acts["PLACE" if places else "HOLD"] += 1
            for o in places:
                px, q = D(str(o["price"])), D(str(o["qty"]))
                if o.get("post_only", True):
                    makers.append((o["side"], px, q))
                else:
                    sim.buy(o["side"], px, q, taker=True)
        else:
            inv = sim.inventory()
            floor = min(inv[s]["qty"] for s in C.SIDES) - sum(inv[s]["cost"] for s in C.SIDES)
            lr = max(D(0), CC.PAR.straddle_max_window_loss_usd + min(D(0), floor))
            env = dict(os.environ, PMUS_L5_HYBRID_MAKER_FILL_P="%.4f" % model.touch_attempt_p,
                       PMUS_L5_HYBRID_ADVERSE="%.4f" % adverse)
            rec = HY.evaluate_step(market=r["market"], book=bk, t_in_window_s=t, inventory=inv,
                                   resting=[], params=CC.PAR, p_up=pu if fair else None,
                                   loss_room_usd=lr, taker_entry=taker_entry, env=env,
                                   exposure_ceiling_usd=CC.PAR.max_exposure_usd)
            ch = rec["chosen"]
            acts[rec["chosen_btc"]] += 1
            if ch == "HOLD":
                continue
            al = next(x for x in rec["alternatives"] if x["alternative"] == ch)
            q = D(str(al["qty"]))
            if ch == "TAKER_COMPLETE" or ch.startswith("TAKER_ENTER"):
                for px, qq in al["fills_full"]:
                    sim.buy(CC.MAP[al["side"]], D(px), D(qq), taker=True)
            elif ch == "SELL":
                for px, qq in al["fills_full"]:
                    sim.sell(CC.MAP[al["side"]], D(px), D(qq))
            elif ch == "OPEN_PAIR":
                for s, px in al["price"].items():
                    makers.append((CC.MAP[s], D(str(px)), q))
            else:
                makers.append((CC.MAP[al["side"]], D(str(al["price"])), q))
        ps = []
        for s, px, q in makers:
            f = feat(r, s, float(px), vol)
            ps.append((s, 0.0 if f is None else model.p(f)))
        for k in draw_pair(rng, ps):
            s, px, q = makers[k]
            sim.maker(s, px, q)
    return sim, acts


def summ(v):
    return CC.summary(v) if len(v) > 1 else {"n": len(v)}


def evaluate(tag, windows, model, settle, adverse, seeds):
    arms = {"straddle": dict(kind="straddle"),
            "hybrid_reference_fair": dict(kind="hybrid"),
            "hybrid_maker_only": dict(kind="hybrid", taker_entry=False),
            "hybrid_mid_fair": dict(kind="hybrid", fair=False),
            "hybrid_reference_fair_taker_adverse": dict(kind="hybrid", taker_adv=TAKER_ADVERSE)}
    per = {a: {} for a in arms}
    acts = {a: collections.Counter() for a in arms}
    for m, rows in windows.items():
        for a, kw in arms.items():
            nets, fills, mf, unm, worst, traded = [], [], [], [], [], 0
            for s in range(seeds):
                rng = random.Random(hash((m, s)) & 0xffffffff)
                sim, ac = run(rows=rows, model=model, rng=rng, adverse=adverse, **kw)
                acts[a].update(ac)
                nets.append(sim.value(settle[m]))
                fills.append(sim.fills)
                mf.append(sim.maker_fills)
                unm.append(sim.unmatched_usd())
                worst.append(sim.worst() if sim.fills else 0.0)
                traded += sim.fills > 0
            per[a][m] = {"net": sum(nets) / seeds, "fills": sum(fills) / seeds,
                         "maker_fills": sum(mf) / seeds, "unmatched_usd": sum(unm) / seeds,
                         "worst_case_usd": min(worst), "p_traded": traded / seeds}
    out = {"windows": len(windows), "seeds": seeds, "adverse_per_share": adverse, "arms": {}}
    ms = list(windows)
    for a in arms:
        p = per[a]
        out["arms"][a] = {
            "net_per_window": summ([p[m]["net"] for m in ms]),
            "vs_HOLD": "HOLD = 0; see net_per_window",
            "expected_fills_total": round(sum(p[m]["fills"] for m in ms), 2),
            "expected_maker_fills_total": round(sum(p[m]["maker_fills"] for m in ms), 2),
            "expected_windows_traded": round(sum(p[m]["p_traded"] for m in ms), 2),
            "mean_end_unmatched_usd": round(sum(p[m]["unmatched_usd"] for m in ms) / len(ms), 4),
            "worst_case_window_usd(min over windows and draws)": round(min(p[m]["worst_case_usd"] for m in ms), 4),
            "mean_worst_case_window_usd": round(sum(p[m]["worst_case_usd"] for m in ms) / len(ms), 4),
            "actions": dict(acts[a].most_common(8))}
        if a != "straddle":
            out["arms"]["paired_%s_minus_straddle" % a] = summ(
                [p[m]["net"] - per["straddle"][m]["net"] for m in ms])
    return out


def main():
    orders, series = CAL.load()
    model = Model(None, orders, series)
    res = {"model": {"trained_on": CAL.TRAIN_DAY, "train_orders": model.n_train,
                     "post_only_reject_rate": round(model.rej, 4),
                     "touch_attempt_fill_p(engine belief)": round(model.touch_attempt_p, 4),
                     "coef": [round(float(c), 4) for c in model.w], "names": ["intercept"] + CAL.XNAMES,
                     "joint_ratio": JOINT_RATIO, "taker_theta": str(THETA)}, "tapes": {}}
    # ---- tape A: held-out day, depth present
    test = {m: [dict(r, _qmed=model.q_med) for r in rows] for m, rows in series.items()
            if m.split("-5m-")[1].startswith(CAL.TEST_DAY) and len(rows) > 10}
    last = {}
    decisive = {}
    for m, rows in test.items():
        lm = [r for r in rows if r["_mid"] is not None][-1]
        last[m] = lm["_mid"]
        oc = L.outcome_from_last_mid(lm["_mid"], lm["t"])
        if oc:
            decisive[m] = 1.0 if oc == "UP" else 0.0
    for lab, adv in ADVERSE.items():
        res["tapes"]["A_dec05_heldout_mtm_adverse_%s" % lab] = evaluate(
            "A", test, model, last, adv, N_SEEDS if lab == "central" else max(10, N_SEEDS // 3))
    res["tapes"]["A_dec05_heldout_decisive_only"] = evaluate(
        "A", {m: test[m] for m in decisive}, model, decisive, ADVERSE["central"], N_SEEDS)
    # ---- tape B: Nov-12 true outcomes, no depth
    nov = {}
    for m, rows in CC.load().items():
        rr = []
        for r in rows:
            b, a = r["up"].get("bid"), r["up"].get("ask")
            rr.append({"market": m, "t": r["t_in_window_s"], "_t": r["t_in_window_s"],
                       "bid": b, "ask": a, "bid_shares": CC.DEPTH_ASSUMED, "ask_shares": CC.DEPTH_ASSUMED,
                       "_mid": None if b is None or a is None else (float(b) + float(a)) / 2,
                       "p_up": None if CC.pup(r) is None else float(CC.pup(r)), "_qmed": model.q_med,
                       "_out": 1.0 if r["settled_outcome"] == "UP" else 0.0})
        nov[m] = rr
    # queue feature: tape B has no depth -> use the training median, not the assumed 1000
    for rows in nov.values():
        for r in rows:
            r["_qfeat"] = model.q_med
    res["tapes"]["B_nov12_true_outcome_no_depth"] = evaluate(
        "B", nov, model, {m: rows[0]["_out"] for m, rows in nov.items()}, ADVERSE["central"],
        max(5, N_SEEDS // 3))
    with open(OUT, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True, default=str)
    for k, v in res["tapes"].items():
        print(k, v["windows"])
        for a, x in v["arms"].items():
            print("  ", a, json.dumps({kk: vv for kk, vv in x.items() if kk != "actions"}, default=str))


if __name__ == "__main__":
    main()
