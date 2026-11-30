"""Existing controller vs the Grok decision step, held out (30 Nov 2026).

OFFLINE / THEORETICAL. One replay harness (src/pmus_directional_backtest
via analysis/l5/sports/throughput/scale_common), one held-out tape (28 Nov
13:28-22:55Z, displayed depth + traded volume, recording holes > 60 s void
resting bids), identical markets, frames, international fair band, slot /
campaign / per-market / residual caps, pauses (pause-depth), opening pace
3/min, 3 s latency, the same three conservative fill models (touch,
through, queue) and the recorded settlements. The Grok fill model was
calibrated on the 21 Nov tape only (calibrate_fill.py); nothing was tuned
on 28 Nov.

  PROD  production config as the harness expresses it: trading-first,
        adaptive edge (conc 0.005 per unpaired contract), inside/quote
        search (TF_INSIDE + join_anchor), retain, ladder 2, adaptive size
        (2-5 by edge), hedge give 1c reprice, pause depth, pace 3/min.
  GROK  the same gates and completions; every opening/extension price and
        size from src/pmus_grok_controller.propose (PMUS_GROK_ENGINE).

Incentives (THEORETICAL, never realized, kept out of P&L): for every frame
while BOTH sides of a market rest within 3c of the mid (two-sided), the
public programme pool (assumed per 24 h, the active period by kick-off)
times the competition-adjusted share min(qY, qN) / (displayed size at or
better than our price + our size).

    python3 analysis/l5/sports/grok/head_to_head.py
"""
import bisect, json, math, multiprocessing as mp, os, sys
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from levers_scale import _markouts  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402
from decimal import Decimal as D  # noqa: E402

OUT = "analysis/l5/sports/grok/head_to_head_result.json"
PROG = json.load(open("analysis/l5/sports/grok/programmes_20261128.json")
                 )["rows"]
ADAPT = [["0.005", "3"], ["0.01", "4"], ["0.02", "5"]]
PROD = dict(SCM.LIVE_POL, conc="0.005", inside=True,
            price_mode="join_anchor", size_edge=ADAPT, retain=True,
            pause_depth=True, pause_completions_normal=True, pair_reopen=0)
GROK = dict(PROD, grok=True)
ARMS = {"PROD": PROD, "GROK": GROK}
_D = {}


def data():
    if "d" not in _D:
        _D["d"] = SCM.load("OOS_28nov")
    return _D["d"]


def _pool(slug, t, start):
    rows = (PROG.get(slug) or {}).get("timePeriods") or []
    want = "live" if start is not None and t >= start else "pregame"
    for p in rows:
        if p.get("status") == "active" and p.get("period") == want:
            return float(p.get("rewardPool") or 0)
    return 0.0


_orig = B.Market.decide


def decide(self, f, flip):
    """the harness's decide + time-weighted quote metrics (read-only)"""
    t = f["t"]
    lt = getattr(self, "_h2h_t", None)
    acc = self.__dict__.setdefault("_h2h", {"rest_cs": 0.0, "tick_cs": 0.0,
                                            "two_s": 0.0, "inc": 0.0,
                                            "rest_usd_s": 0.0})
    if lt is not None and 0 < t - lt <= 60.0:
        dt = t - lt
        tick = float(self.tick)
        mid = float(f["yes_bid"] + f["yes_ask"]) / 2
        q = {"YES": 0.0, "NO": 0.0}
        walk = {"YES": 0.0, "NO": 0.0}
        for o in self.orders.values():
            if o["active_t"] > t or o["left"] <= 0:
                continue
            sd, px, left = o["side"], float(o["px"]), float(o["left"])
            touch = float(f["yes_bid"]) if sd == "YES" else \
                1 - float(f["yes_ask"])
            acc["rest_cs"] += left * dt
            acc["rest_usd_s"] += left * px * dt
            acc["tick_cs"] += max(0.0, (touch - px) / tick) * left * dt
            ref = mid if sd == "YES" else 1 - mid
            if ref - px <= 0.03 + 1e-9:
                q[sd] += left
                lv = f.get("bl") if sd == "YES" else f.get("al")
                w = 0.0
                for p_, q_ in lv or []:
                    p_ = float(p_) if sd == "YES" else 1 - float(p_)
                    if p_ + 1e-9 >= px:
                        w += float(q_)
                walk[sd] = max(walk[sd], w)
        m = min(q["YES"], q["NO"])
        if m > 0:
            acc["two_s"] += m * dt
            pool = _pool(self.slug, t, self.start_t)
            if pool:
                sh = min(q[s] / (walk[s] + q[s]) for s in ("YES", "NO"))
                acc["inc"] += pool / 86400.0 * sh * dt
    self._h2h_t = t
    return _orig(self, f, flip)


B.Market.decide = decide
_orig_res = B.Market.result


def result(self):
    r = _orig_res(self)
    r["h2h"] = dict(getattr(self, "_h2h", {}))
    return r


B.Market.result = result


def job(a):
    arm, slots, fill = a
    d = data()
    sim = dict(SCM.LIVE_SIM, ladder_levels=2, open_pace_per_min=3,
               max_markets=slots, keep_fills=True)
    r = SCM.run(d, ARMS[arm], sim, fill)
    s = SCM.summary(r)
    s["slot_occupancy"] = s.pop("slots")
    rows = r["rows"]
    s["cancels"] = sum(int(x["cancels"]) for x in rows)
    s["cancel_rate"] = round(s["cancels"] / max(1, s["orders"]), 3)
    s["contracts"] = sum(float(x["contracts"]) for x in rows)
    h = {k: sum(float((x.get("h2h") or {}).get(k, 0.0)) for x in rows)
         for k in ("rest_cs", "tick_cs", "two_s", "inc", "rest_usd_s")}
    s["ticks_from_touch_tw"] = round(h["tick_cs"] / h["rest_cs"], 2) \
        if h["rest_cs"] else None
    s["resting_contract_h"] = round(h["rest_cs"] / 3600, 1)
    s["two_sided_contract_h"] = round(h["two_s"] / 3600, 2)
    s["incentive_est_usd"] = round(h["inc"], 4)
    s["hours"] = round(SCM.hours(d), 2)
    mo = _markouts(d, r)
    for hh in ("60s", "300s"):
        k = [v for kk, v in mo.items() if kk.endswith("open_" + hh)]
        n = sum(v["n"] for v in k)
        s["mo_open_" + hh] = round(sum(v["mean_c"] * v["n"] for v in k) / n,
                                   2) if n else None
        s["n_open_" + hh] = n
    # worst-case exposure: everything committed fills, the unpaired part
    # worthless (peak committed), and the peak unpaired cost
    s["grok_refusals"] = {}
    for x in rows:
        for k_, v_ in (x.get("decisions") or {}).items():
            if str(k_).startswith("grok:"):
                s["grok_refusals"][k_] = s["grok_refusals"].get(k_, 0) + v_
    s["per_market"] = {x["slug"]: [x["trading_pnl"], int(x["fills"])]
                       for x in rows}
    return (arm, slots, fill), s


def paired(a, b):
    d = [float(a[k][0] or 0) - float(b[k][0] or 0) for k in b
         if b[k][1] or a[k][1]]
    n = len(d)
    if n < 2:
        return 0.0, 0.0, n
    m = sum(d) / n
    se = math.sqrt(sum((x - m) ** 2 for x in d) / (n - 1) / n)
    return round(m * n, 2), round(se * n, 2), n


def main():
    jobs = [(a, s, f) for s in (2, 16) for f in SCM.FILLS for a in ARMS]
    with mp.Pool(min(6, os.cpu_count() or 1)) as p:
        res = dict(p.map(job, jobs))
    out = {"label": "OFFLINE THEORETICAL, held-out 28 Nov tape; trading "
                    "P&L = recorded settlement of modelled fills, pre-"
                    "reward; incentives a theoretical proxy; never "
                    "realized", "rows": []}
    for (arm, slots, fill), s in sorted(res.items()):
        row = dict(arm=arm, slots=slots, fill=fill,
                   **{k: v for k, v in s.items() if k != "per_market"})
        if arm == "GROK":
            row["paired_vs_prod"] = paired(s["per_market"],
                                           res[("PROD", slots, fill)]
                                           ["per_market"])
        out["rows"].append(row)
        print(json.dumps(row, default=str), flush=True)
    json.dump(out, open(OUT, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
