"""PMUS_EDGE_TAKER full-cost round-trip simulation (2 Dec 2026). SIMULATED,
never realized.

    MF_S=<scratch with tp_data/ rec_mkts/ rec_tennis/> \
        python3 analysis/l5/sports/edge_taker_20261202/sim.py

The engine rule, verbatim parameters (src/pmus_sports_two_sided.py
EDGE_TAKER_CFG defaults): intl band spread <= 5c and age <= 10 s; gross edge
= fair - ask - entry fee >= 3c (US sports) / 2c (tennis singles); expected
round trip = (bid + 0.6 x (fair - mid) - 0.005) - ask - entry fee - exit fee
>= 0.5c; size min(2, $1/ask, displayed ask size, displayed bid size).
Execution (conservative): the entry BUY fills at the NEXT tape sample's ask
(latency = one sample, ~1-3 s), the exit SELL at the next sample's bid after
the exit decision (remaining edge fair - bid <= 0; 30 s unless >= 1c;
300 s). Fees: src/pmus_fees.taker_fee_order (0.0695 p(1-p), banker's per
fill), both legs; no rebate. One position per market at a time.
FIT = 28 Nov cross-venue tapes; TEST = 29 Nov rec_mkts + tennis frames.
"""
import json
import os
import random
import sys
from decimal import Decimal as D

sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.join(os.getcwd(),
                                "analysis/l5/sports/market_fair_20261202"))
from src import pmus_fees as FEES                     # noqa: E402
import mf_data                                        # noqa: E402

US = ("nba", "nfl", "nhl", "mlb", "cfb", "cbb", "wnba")
TEN = ("atp", "wta", "itfme", "itfwo")
P = {"spread": 0.05, "age": 10.0, "thr_us": 0.03, "thr_ten": 0.02,
     "catchup": 0.6, "slip": 0.005, "min_rt": 0.005, "max_qty": 2.0,
     "max_usd": 1.0, "exit_s": 30.0, "hold": 0.01, "max_hold": 300.0}


def sport(slug):
    t = slug.split("-")
    return t[1] if t[0] == "aec" and len(t) > 2 else t[0]


def fee(px, q):
    if q <= 0:
        return 0.0
    return float(sum(FEES.taker_fee_order([(D(str(round(px, 4))),
                                            D(str(q)))]), D(0)))


def top(r):
    try:
        b = max(r["bids"], key=lambda x: float(x[0]))
        a = min(r["asks"], key=lambda x: float(x[0]))
        return float(b[0]), float(b[1] or 0), float(a[0]), float(a[1] or 0)
    except (ValueError, TypeError, IndexError):
        return None


def fair(r):
    f = r.get("intl")
    if not f or f.get("age") is None:
        return None
    if f["hi"] - f["lo"] > P["spread"] or f["age"] > P["age"]:
        return None
    return f["p"]


def run(obs_by):
    trades, hours = [], {}
    for slug, obs in obs_by.items():
        sp = sport(slug)
        thr = P["thr_us"] if sp in US else P["thr_ten"] if sp in TEN \
            else None
        if thr is None or len(obs) < 3:
            continue
        hours[slug] = max(0.0, obs[-1]["t"] - obs[0]["t"]) / 3600.0
        pos = None
        i = 0
        while i < len(obs) - 1:
            r, nx = obs[i], obs[i + 1]
            tp, f = top(r), fair(r)
            if pos is None:
                if tp is None or f is None:
                    i += 1
                    continue
                b, bq, a, aq = tp
                best = None
                for side in ("YES", "NO"):
                    ax, bx = (a, b) if side == "YES" else (1 - b, 1 - a)
                    fs = f if side == "YES" else 1 - f
                    dep = min(aq, bq)
                    if not (0 < bx < ax < 1) or dep <= 0:
                        continue
                    q = int(min(P["max_qty"], P["max_usd"] / ax, dep)
                            * 100) / 100
                    if q <= 0:
                        continue
                    fe = fee(ax, q) / q
                    e = fs - ax - fe
                    xb = min(0.99, bx + P["catchup"] * (fs - (ax + bx) / 2)
                             - P["slip"])
                    rt = xb - ax - fe - fee(xb, q) / q
                    if e >= thr and rt >= P["min_rt"] and \
                            (best is None or rt > best[1]):
                        best = (side, rt, q, e)
                if best is None:
                    i += 1
                    continue
                t2 = top(nx)                      # latency: next sample
                if t2 is None:
                    i += 1
                    continue
                side, rt, q, e = best
                px = t2[2] if side == "YES" else 1 - t2[0]
                pos = {"side": side, "q": q, "px": px, "t": nx["t"],
                       "edge": e, "rt": rt}
                i += 1
                continue
            # holding
            if tp is None:
                i += 1
                continue
            b, bq, a, aq = tp
            h = pos["side"]
            sell = b if h == "YES" else 1 - a
            rem = None if f is None else (f if h == "YES" else 1 - f) - sell
            age = r["t"] - pos["t"]
            ex = (rem is not None and rem <= 0) or age >= P["max_hold"] or \
                (age >= P["exit_s"] and (rem is None or rem < P["hold"]))
            if ex:
                t2 = top(nx)
                if t2 is not None:
                    xp = t2[0] if h == "YES" else 1 - t2[2]
                    q = pos["q"]
                    net = q * (xp - pos["px"]) - fee(pos["px"], q) - \
                        fee(xp, q)
                    trades.append({"slug": slug, "sport": sp, "q": q,
                                   "net": net, "net_pc": net / q,
                                   "hold_s": nx["t"] - pos["t"],
                                   "edge": pos["edge"], "exp_rt": pos["rt"]})
                    pos = None
            i += 1
    return trades, hours


def summ(trades, hours, nb=4000, seed=5):
    if not trades:
        return {"trades": 0}
    by = {}
    for t in trades:
        by.setdefault(t["slug"], []).append(t)
    mk = list(by)
    rnd = random.Random(seed)

    def pc(ms):
        n = sum(t["net"] for m in ms for t in by[m])
        q = sum(t["q"] for m in ms for t in by[m])
        return n / q if q else 0.0
    bs = sorted(pc([rnd.choice(mk) for _ in mk]) for _ in range(nb))
    hrs = sum(hours.get(m, 0.0) for m in hours)
    tot = sum(t["net"] for t in trades)
    return {"trades": len(trades), "markets_traded": len(mk),
            "markets_eligible": len(hours),
            "contracts": round(sum(t["q"] for t in trades), 2),
            "net_usd": round(tot, 4),
            "net_per_contract": round(pc(mk), 4),
            "net_pc_90ci": [round(bs[int(.05 * nb)], 4),
                            round(bs[int(.95 * nb)], 4)],
            "win_rate": round(sum(1 for t in trades if t["net"] > 0)
                              / len(trades), 3),
            "mean_hold_s": round(sum(t["hold_s"] for t in trades)
                                 / len(trades), 1),
            "mean_expected_rt_pc": round(sum(t["exp_rt"] for t in trades)
                                         / len(trades), 4),
            "eligible_market_hours": round(hrs, 2),
            "usd_per_market_hour": round(tot / hrs, 4) if hrs else None,
            "max_usd_per_trade": P["max_usd"]}


def main():
    out = {"params": P, "label": "SIMULATED (tape replay, next-sample "
           "execution at the displayed touch, both taker fees, no rebate); "
           "not realized"}
    fit, _ = mf_data.train()
    tm, _ = mf_data.test_mkts()
    tt, _ = mf_data.test_tennis()
    test = dict(tm)
    test.update(tt)
    for name, d in (("FIT_28Nov", fit), ("TEST_29Nov", test)):
        tr, hrs = run(d)
        out[name] = {"all": summ(tr, hrs)}
        for cat, ss in (("us_sports", US), ("tennis_singles", TEN)):
            t2 = [t for t in tr if t["sport"] in ss]
            h2 = {k: v for k, v in hrs.items() if sport(k) in ss}
            out[name][cat] = summ(t2, h2)
    here = os.path.dirname(os.path.abspath(__file__))
    json.dump(out, open(os.path.join(here, "result.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
