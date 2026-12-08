#!/usr/bin/env python3
"""BTC5m completion-policy comparison (OFFLINE, read-only).

Replays completion policies on every opening fill against recorder tape,
per PREREGISTRATION.md. Reuses the exp40 analyzer (branch
dev/l5-btc5m-exp40) for parsing and tape. Writes aggregates only.

usage: compare.py --exp40 PATH/analyze.py --lane ... --recorder ... \
                  --campaign C1630=1630,... [--out results.json]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import statistics

FEE = 0.095
LAT = {"strict": 1.59, "optimistic": 0.052}
STEP = 5.13
END_PAD = 5.0
TICK = 0.01
FIXED_WINDOWS = {"2135"}       # second opening filled before any completion
TRAIN = {"C1630", "C1845"}


def tfloor(x):
    return math.floor(x / TICK + 1e-6) * TICK


def fee(p):
    return FEE * p * (1 - p)


def load_ax(path):
    spec = importlib.util.spec_from_file_location("ax", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Sim:
    def __init__(self, ax, tape, slug, side, a, q, t0, t_place, close, mode):
        self.ax, self.tape, self.slug = ax, tape, slug
        self.o = "DOWN" if side == "UP" else "UP"
        self.a, self.q, self.t0, self.tp = a, q, t0, t_place
        self.end = close - END_PAD
        self.mode, self.lat = mode, LAT[mode]

    def view(self, t):
        return self.tape.asof(self.slug, t, self.o)

    def maker_fill(self, c, t1, t2):
        """First fill time of a resting buy of self.o at c live on (t1, t2]."""
        if t2 <= t1:
            return None
        v = self.view(t1)
        ahead = None
        if v:
            for p, sz in v["bids"] or []:
                if p is not None and abs(p - c) < 1e-9:
                    ahead = sz
            if ahead is None and v.get("bid") is not None and c > v["bid"] + 1e-9:
                ahead = 0.0
        cum = 0.0
        for t, p, sz, d in self.tape.trades_between(self.slug, t1, t2):
            if p is None:
                continue
            px = p if self.o == "UP" else round(1 - p, 4)
            if px < c - 1e-9:
                return t
            if abs(px - c) < 1e-9:
                if self.mode == "optimistic":
                    return t
                cum += sz or 0
                if ahead is not None and cum > ahead + 1e-9:
                    return t
        if self.mode == "optimistic":
            for row in self.tape.book.get(self.slug, []):
                if t1 < row[0] <= t2:
                    ask = self.tape.side_view(row, self.o)["ask"]
                    if ask is not None and ask <= c + 1e-9:
                        return row[0]
        return None

    def taker(self, t, thr):
        """Decide at t: take if all-in pair <= thr. Returns (price, fee) or None/'MISS'."""
        v = self.view(t)
        if not v or v["ask"] is None:
            return None
        lim = v["ask"]
        if self.a + lim + fee(lim) > thr + 1e-9 or lim * self.q > 0.20:
            return None
        x = self.view(t + self.lat)
        if not x:
            return "MISS"
        got, cost = 0.0, 0.0
        for p, sz in x["asks"] or []:
            if p is None or p > lim + 1e-9:
                break
            take = min(sz or 0, self.q - got)
            got += take; cost += take * p
            if got >= self.q - 1e-9:
                break
        if got < self.q - 1e-9:
            return "MISS"
        px = cost / self.q
        return px, fee(px)

    def run(self, plan):
        """plan: list of (t_rel_from_t0 or None for placement, maker_cap or None,
        taker_thr_fn or None). Evaluated as phases."""
        cap, thr_fn = plan["cap0"], None
        changes = sorted(plan.get("changes", []))  # (t_rel, cap, thr_fn)
        t = self.tp + self.lat
        misses = 0
        # decision times: placement then every STEP
        while t < self.end:
            nxt = min(t + STEP, self.end)
            for tr, c2, f2 in changes:
                if self.t0 + tr <= t + 1e-9:
                    cap = c2 if c2 is not None else cap
                    thr_fn = f2 if f2 is not None else thr_fn
            if plan.get("thr_always"):
                thr_fn = plan["thr_always"]
            if thr_fn is not None:
                r = self.taker(t, thr_fn(self.end + END_PAD - t))
                if r == "MISS":
                    misses += 1
                elif r:
                    return {"done": True, "c": r[0], "fee": r[1] * self.q,
                            "how": "TAKER", "t": t - self.t0, "misses": misses}
            c = tfloor(cap - self.a)
            ft = self.maker_fill(c, t, nxt)
            if ft is not None:
                return {"done": True, "c": c, "fee": 0.0, "how": "MAKER",
                        "t": ft - self.t0, "misses": misses}
            t = nxt
        return {"done": False, "misses": misses}


def policies():
    P = {"LIVE_SIM": {"cap0": 0.96},
         "PATIENT_094": {"cap0": 0.94},
         "PATIENT_095": {"cap0": 0.95},
         "PATIENT_094_FLOOR60": {"cap0": 0.94, "changes": [(60, 0.96, None)]}}
    for T in (3, 5, 10, 15, 20):
        P[f"ADAPT_T{T}_TAKER"] = {"cap0": 0.96, "changes": [(T, None, lambda rem: 1.00)]}
        P[f"ADAPT_T{T}_REPRICE"] = {"cap0": 0.96, "changes": [(T, 0.98, None)]}
    P["INV_AWARE"] = {"cap0": 0.96, "thr_always":
                      lambda rem: 0.96 if rem > 150 else (0.99 if rem > 60 else 1.02)}
    return P


def boot(xs, B=10000, seed=11):
    if not xs:
        return None
    r = random.Random(seed)
    n = len(xs)
    ms = sorted(sum(r.choice(xs) for _ in range(n)) / n for _ in range(B))
    return [round(ms[int(.025 * B)], 5), round(ms[int(.975 * B)], 5)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp40", required=True)
    ap.add_argument("--lane", nargs="*", default=[])
    ap.add_argument("--recorder", nargs="*", default=[])
    ap.add_argument("--campaign", action="append", default=[])
    ap.add_argument("--out")
    a = ap.parse_args()
    ax = load_ax(a.exp40)
    camps = {k: v.split(",") for k, v in (c.split("=", 1) for c in a.campaign)}
    rows, windows, tape = ax.analyze(a.lane, a.recorder, camps)
    W = {w["market"]: w for w in windows}
    by_m = {}
    for r in rows:
        if r.get("role") in ("OPENING", "COMPLETION") and (r.get("filled_qty") or 0) > 0:
            by_m.setdefault(r["market"], []).append(r)
    comp_delays = []
    anchors = []
    for m, rs in by_m.items():
        rs.sort(key=lambda r: r["fill"]["t_in_window_s"])
        op = rs[0]
        comp = next((r for r in rs[1:] if r["side"] != op["side"]), None)
        if comp and comp["role"] == "COMPLETION":
            comp_delays.append(comp["t_in_window_at_create_s"] - op["fill"]["t_in_window_s"])
        anchors.append((m, op, comp))
    med_delay = statistics.median(comp_delays)
    P = policies()
    out = {"labels": "SETTLEMENT ARITHMETIC on counterfactual completions; not realized P&L. Queue = ESTIMATE.",
           "median_completion_delay_s": round(med_delay, 2), "policies": {}, "parity": {}}
    per = {}   # (pol, mode) -> list of window dicts
    for mode in LAT:
        par = []
        for pol, plan in P.items():
            res = []
            for m, op, comp in sorted(anchors):
                w = W[m]
                out_up = w["outcome_up"]
                w0 = ax.window_start(m)
                side, px, q = op["side"], op["price"], op["filled_qty"]
                pay = out_up if side == "UP" else 1 - out_up
                actual = (w["matched_pnl"] or 0) + (w["residual_pnl"] or 0) - (w["fees"] or 0)
                hh = w["window_start"]
                if hh in FIXED_WINDOWS:
                    r = {"done": True, "fixed": True}
                    pnl = actual
                    mt, rs_ = w["matched_pnl"], w["residual_pnl"]
                else:
                    t0 = w0 + op["fill"]["t_in_window_s"]
                    tp = (w0 + comp["t_in_window_at_create_s"]) if comp else t0 + med_delay
                    s = Sim(ax, tape, m, side, px, q, t0, tp, w0 + 300, mode)
                    r = s.run(plan)
                    if r["done"]:
                        mt = q * (1 - px - r["c"]) - r["fee"]; rs_ = 0.0
                    else:
                        mt = 0.0; rs_ = q * (pay - px)
                    pnl = mt + rs_
                    if pol == "LIVE_SIM":
                        par.append({"window": hh, "live_completed": comp is not None,
                                    "sim_completed": r["done"],
                                    "live_t": None if not comp else round(comp["fill"]["t_in_window_s"] - op["fill"]["t_in_window_s"], 1),
                                    "sim_t": r.get("t") and round(r["t"], 1)})
                res.append({"campaign": w["campaign"], "window": hh, "net": round(pnl, 5),
                            "matched": round(mt, 5), "residual": round(rs_, 5),
                            "actual": round(actual, 5), "completed": r["done"],
                            "how": r.get("how"), "t_complete_s": r.get("t") and round(r["t"], 1),
                            "taker_misses": r.get("misses", 0)})
            per[(pol, mode)] = res
        agree = sum(p["live_completed"] == p["sim_completed"] for p in par)
        out["parity"][mode] = {"agree": agree, "n": len(par), "rows": par}
    # all windows with no opening fill contribute 0 under every policy
    nwin = len(windows)
    for (pol, mode), res in per.items():
        base = {r["window"]: r["net"] for r in per[("LIVE_SIM", mode)]}
        d_all = [r["net"] - base[r["window"]] for r in res] + [0.0] * (nwin - len(res))
        tr = [r["net"] - base[r["window"]] for r in res if r["campaign"] in TRAIN]
        te = [r["net"] - base[r["window"]] for r in res if r["campaign"] not in TRAIN]
        nets = [r["net"] for r in res]
        out["policies"].setdefault(pol, {})[mode] = {
            "anchors": len(res), "completed": sum(r["completed"] for r in res),
            "taker_completions": sum(r["how"] == "TAKER" for r in res),
            "net_total": round(sum(nets), 5),
            "matched_total": round(sum(r["matched"] for r in res), 5),
            "residual_total": round(sum(r["residual"] for r in res), 5),
            "net_per_window": round(sum(nets) / nwin, 5),
            "worst_window": min(nets),
            "delta_vs_live_sim_train_mean": round(sum(tr) / 24, 5),
            "delta_vs_live_sim_test_mean": round(sum(te) / 12, 5),
            "delta_vs_live_sim_all_mean": round(sum(d_all) / nwin, 5),
            "delta_all_ci95": boot(d_all),
            "net_ci95_per_window": boot(nets + [0.0] * (nwin - len(res))),
            "per_window": res,
        }
    act = per[("LIVE_SIM", "strict")]
    out["LIVE_ACTUAL"] = {"net_total": round(sum(r["actual"] for r in act), 5),
                          "completed": sum(1 for r in act if r["actual"] > 0),
                          "worst_window": min(r["actual"] for r in act)}
    # pre-registered decision
    st = {p: v["strict"] for p, v in out["policies"].items()}
    cands = [p for p in st if p != "LIVE_SIM"]
    best = max(cands, key=lambda p: st[p]["delta_vs_live_sim_train_mean"])
    b, o = st[best], out["policies"][best]["optimistic"]
    ls = st["LIVE_SIM"]
    checks = {
        "parity_strict_ge_80pct": out["parity"]["strict"]["agree"] >= 0.8 * out["parity"]["strict"]["n"],
        "a_test_delta_pos_strict": b["delta_vs_live_sim_test_mean"] > 0,
        "a_test_delta_pos_optimistic": o["delta_vs_live_sim_test_mean"] > 0,
        "b_all_ci_lower_pos": b["delta_all_ci95"][0] > 0,
        "c_worst_not_worse": b["worst_window"] >= ls["worst_window"] - 1e-12,
        "d_completion_ge_live": b["completed"] >= ls["completed"],
    }
    out["decision"] = {"selected_on_train": best, "checks": checks,
                       "robust": all(checks.values())}
    js = json.dumps(out, indent=1, default=str)
    if a.out:
        open(a.out, "w").write(js)
    print(json.dumps({"decision": out["decision"], "parity": {k: (v["agree"], v["n"]) for k, v in out["parity"].items()},
                      "LIVE_ACTUAL": out["LIVE_ACTUAL"]}, indent=1))
    for p in P:
        s, op_ = out["policies"][p]["strict"], out["policies"][p]["optimistic"]
        print(f"{p:22s} S: comp {s['completed']:2d}/{s['anchors']} tk {s['taker_completions']:2d} net {s['net_total']:+.4f} "
              f"m {s['matched_total']:+.4f} r {s['residual_total']:+.4f} worst {s['worst_window']:+.4f} "
              f"dTr {s['delta_vs_live_sim_train_mean']:+.5f} dTe {s['delta_vs_live_sim_test_mean']:+.5f} CI {s['delta_all_ci95']} | "
              f"O: comp {op_['completed']:2d} net {op_['net_total']:+.4f} dTe {op_['delta_vs_live_sim_test_mean']:+.5f} CI {op_['delta_all_ci95']}")


if __name__ == "__main__":
    main()
