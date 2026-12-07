"""Held-out, causal economics of the BTC5m hybrid variants (offline).

Arms: HOLD, STRADDLE (current: post-only at both bids every step), MAKER_HYBRID
(post-only only where lag-aware fair edge clears the measured adverse drift,
inventory-skewed, maker completion), TAKER_HYBRID (MAKER_HYBRID + selective
HYPOTHETICAL taker entry and separately-labelled taker completion).

Inputs (all from analysis/l5/calibration, fit on TRAIN_DAY only):
  * maker fill per ATTEMPT (rejection = no fill) by side, Beta posterior; joint
    via the measured attempt-level ratio (never an independence default);
  * maker adverse selection: measured 30 s drift, drawn per seed from its CI.
    Charged once, because simulated fills are drawn independently of the path;
    the terminal value comes from the real path. Taker fills execute on the real
    path at a real ask, so no extra drift is charged to them (no double count);
  * lag-aware fair: mid + beta * (p_up - mid), beta = OLS of next-step mid change
    on (p_up - mid) at the decision step (train day);
  * gross taker fee rounded to the cent per order (theta 0.095), maker fee 0;
  * taker entry is CAUSAL: decided on step i, executed at step i+1's ask only if
    that ask <= the step-i limit, size capped by the step-i+1 touch size.
Rewards: none assumed. Unsupported inputs are listed in the output, never zeroed.
"""
from __future__ import annotations

import json
import random
import statistics as st
import sys
import zlib
from decimal import Decimal as D

sys.path[:0] = [".", "analysis/l5/calibration", "analysis/l5/btc5m_hybrid"]
import calib_lib as L          # noqa: E402
import calibrate as CAL        # noqa: E402
import compare_controllers as CC  # noqa: E402

THETA = D("0.095")
JOINT = (1.125, 1.02, 1.23)
ADV = (0.0233, 0.012, 0.036)
CAP_CLIPS = 6            # per side, per window (existing straddle-like cap)
MARGIN_M = 0.0           # maker edge margin beyond the adverse drift
MARGIN_T = 0.03          # taker entry margin (HYPOTHETICAL)
SEEDS = 40
OUT = "analysis/l5/btc5m_hybrid_act/econ_result.json"
UNSUPPORTED = [
    "taker-entry adverse selection beyond the real path (no BTC trades tape)",
    "path-conditional maker fill (fill drawn independently of the book path)",
    "depth beyond the touch (Dec) / any depth (Nov-12 tape: taker size assumed to fit)",
    "settlement for Dec test windows (MTM proxy = last mid; decisive subset reported)",
    "BTC rewards (none verified; not assumed)",
    "taker fee coefficient 0.095 vs 0.11 (no fill large enough to distinguish)",
]


def fee(px, q):
    return float(L.fee_cents(THETA, D(str(q)), D(str(round(px, 4)))))


def fit(orders, series):
    """Attempt-level maker fill by side and lag beta, train day only."""
    k = {"UP": [0, 0], "DOWN": [0, 0]}
    for o in orders:
        if not o["market"].split("-5m-")[1].startswith(CAL.TRAIN_DAY) or not o["post_only"] \
                or not o.get("book"):
            continue
        bk = o["book"]
        sb, *_ = L.side_book(bk["bid"], bk["ask"], bk["bid_shares"], bk["ask_shares"], o["side"])
        if sb is None or L.offset_ticks(float(o["price"]), sb) != 0:
            continue
        k[o["side"]][1] += 1
        k[o["side"]][0] += o["state"] == "FILLED"
    xs, ys = [], []
    for m, rows in series.items():
        if not m.split("-5m-")[1].startswith(CAL.TRAIN_DAY):
            continue
        for a, b in zip(rows, rows[1:]):
            if a["_mid"] is None or b["_mid"] is None or a.get("p_up") is None:
                continue
            xs.append(float(a["p_up"]) - a["_mid"]); ys.append(b["_mid"] - a["_mid"])
    mx, my = st.mean(xs), st.mean(ys)
    beta = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    return k, beta, len(xs)


def sides(r):
    b, a = float(r["bid"]), float(r["ask"])
    bs = float(r["bid_shares"]) if r.get("bid_shares") else None
    as_ = float(r["ask_shares"]) if r.get("ask_shares") else None
    # UP bid/ask; DOWN bid = 1 - UP ask (size = UP ask size), DOWN ask = 1 - UP bid
    return {"UP": (b, a, as_), "DOWN": (round(1 - a, 4), round(1 - b, 4), bs)}


def run(arm, rows, out_up, P, q, rng):
    if arm == "HOLD":
        return dict(net=0.0, fills=0, taker=0, unmatched=0.0, capital=0.0, traded=0)
    inv = {"UP": [], "DOWN": []}   # list of (price, qty)
    cash = 0.0; nf = nt = 0; capital = 0.0
    ok = [r for r in rows if r.get("bid") is not None and r.get("ask") is not None]
    for i, r in enumerate(ok):
        if r["t"] > 270:        # existing entry cutoff region; no new risk near close
            break
        s = sides(r)
        mid = r["_mid"]
        pu = r.get("p_up")
        fair_up = mid if pu is None else min(.99, max(.01, mid + P["beta"] * (float(pu) - mid)))
        fair = {"UP": fair_up, "DOWN": 1 - fair_up}
        n = {x: sum(qq for _, qq in inv[x]) for x in inv}
        avg = {x: (sum(p * qq for p, qq in inv[x]) / n[x]) if n[x] else None for x in inv}
        post = []
        for x, y in (("UP", "DOWN"), ("DOWN", "UP")):
            bid = s[x][0]
            if n[x] >= CAP_CLIPS * q - 1e-9 or bid <= 0:
                continue
            if arm == "STRADDLE":
                post.append(x); continue
            if n[x] - n[y] >= 2 * q - 1e-9:       # inventory skew: never extend the heavy side
                continue
            completes = n[y] > n[x] + 1e-9 and avg[y] is not None and \
                bid + avg[y] + P["adv"] < 1.0
            if fair[x] - bid - P["adv"] > MARGIN_M or completes:
                post.append(x)
        # maker draws (attempt level, joint ratio)
        pf = {x: P["p_" + x] for x in post}
        got = set()
        if len(post) == 2:
            pb = min(pf["UP"], pf["DOWN"], P["joint"] * pf["UP"] * pf["DOWN"])
            u = rng.random()
            if u < pb: got = {"UP", "DOWN"}
            elif u < pf["UP"]: got = {"UP"}
            elif u < pf["UP"] + pf["DOWN"] - pb: got = {"DOWN"}
        elif post:
            if rng.random() < pf[post[0]]: got = {post[0]}
        for x in got:
            px = s[x][0]
            inv[x].append((px + P["adv"], q))       # adverse selection charged once
            cash -= px * q; nf += 1
        # selective taker (HYPOTHETICAL), causal: execute at next step
        if arm == "TAKER_HYBRID" and i + 1 < len(ok):
            s2 = sides(ok[i + 1])
            n = {x: sum(qq for _, qq in inv[x]) for x in inv}
            avg = {x: (sum(p * qq for p, qq in inv[x]) / n[x]) if n[x] else None for x in inv}
            for x, y in (("UP", "DOWN"), ("DOWN", "UP")):
                lim = s[x][1]
                if n[x] >= CAP_CLIPS * q - 1e-9:
                    continue
                completion = n[y] > n[x] + 1e-9 and lim + avg[y] + fee(lim, q) / q < 1.0
                entry = n[x] - n[y] < q and fair[x] - lim - fee(lim, q) / q > MARGIN_T
                if not (completion or entry):
                    continue
                px, depth = s2[x][1], s2[x][2]
                if px > lim + 1e-9 or (depth is not None and depth < q):
                    continue
                f = fee(px, q)
                inv[x].append((px + f / q, q)); cash -= px * q + f; nt += 1; nf += 1
                capital = max(capital, -cash)
                break
        capital = max(capital, -cash)
    nu, nd = sum(qq for _, qq in inv["UP"]), sum(qq for _, qq in inv["DOWN"])
    payoff = nu * out_up + nd * (1 - out_up)
    # stored prices carry the maker adverse charge / the rounded taker fee
    net = payoff - sum(p * qq for p, qq in inv["UP"] + inv["DOWN"])
    um = abs(nu - nd)
    heavy = "UP" if nu > nd else "DOWN"
    um_cost = um * (st.mean(p for p, _ in inv[heavy]) if um > 1e-9 else 0)
    return dict(net=net, fills=nf, taker=nt, unmatched=um_cost, capital=capital,
                traded=int(nf > 0))


def evaluate(windows, outs, base, q, seeds=SEEDS):
    arms = ["HOLD", "STRADDLE", "MAKER_HYBRID", "TAKER_HYBRID"]
    per = {a: [] for a in arms}             # per seed list of per-window dicts
    ms = sorted(windows)
    for sd in range(seeds):
        rng = random.Random(sd)
        P = dict(base)
        for x in ("UP", "DOWN"):
            k, n = base["k_" + x]
            P["p_" + x] = rng.betavariate(k + 1, n - k + 1)
        P["joint"] = min(max(rng.gauss(JOINT[0], (JOINT[2] - JOINT[1]) / 3.92), 0.9), 1.4)
        P["adv"] = max(0.0, rng.gauss(ADV[0], (ADV[2] - ADV[1]) / 3.92))
        for a in arms:
            per[a].append([run(a, windows[m], outs[m], P, q, random.Random(zlib.crc32(('%d|%s|%s' % (sd, m, a)).encode())))
                           for m in ms])
    res = {}
    for a in arms:
        mean_w = [st.mean(s[j]["net"] for s in per[a]) for j in range(len(ms))]   # E over params
        allw = [w["net"] for s in per[a] for w in s]
        boot = []
        r = random.Random(7)
        for _ in range(2000):
            boot.append(st.mean(r.choice(mean_w) for _ in mean_w))
        boot.sort()
        dd = []
        for s in per[a]:
            c = pk = mdd = 0.0
            for w in s:
                c += w["net"]; pk = max(pk, c); mdd = min(mdd, c - pk)
            dd.append(mdd)
        allw.sort()
        res[a] = {
            "net_per_window": round(st.mean(mean_w), 5),
            "ci95": [round(boot[50], 5), round(boot[1949], 5)],
            "one_sided_lb95": round(boot[100], 5),
            "p5_window": round(allw[int(0.05 * len(allw))], 4),
            "worst_window": round(allw[0], 4),
            "max_drawdown_mean": round(st.mean(dd), 4),
            "max_drawdown_worst_seed": round(min(dd), 4),
            "fills_per_window": round(st.mean(w["fills"] for s in per[a] for w in s), 3),
            "taker_fills_per_window": round(st.mean(w["taker"] for s in per[a] for w in s), 3),
            "windows_traded_share": round(st.mean(w["traded"] for s in per[a] for w in s), 3),
            "end_unmatched_usd": round(st.mean(w["unmatched"] for s in per[a] for w in s), 4),
            "peak_capital_usd": round(st.mean(w["capital"] for s in per[a] for w in s), 4),
        }
    for a in arms[1:]:
        d = [st.mean(s[j]["net"] for s in per[a]) - st.mean(s[j]["net"] for s in per["STRADDLE"])
             for j in range(len(ms))]
        r = random.Random(9); b = sorted(st.mean(r.choice(d) for _ in d) for _ in range(2000))
        res[a]["paired_vs_straddle"] = [round(st.mean(d), 5), round(b[50], 5), round(b[1949], 5)]
    return {"windows": len(ms), "arms": res}


def main():
    orders, series = CAL.load()
    k, beta, nb = fit(orders, series)
    base = {"beta": beta, "k_UP": k["UP"], "k_DOWN": k["DOWN"]}
    out = {"fit": {"train_day": CAL.TRAIN_DAY, "maker_touch_attempts": k, "lag_beta": round(beta, 4),
                   "lag_beta_n": nb, "joint_ratio": JOINT, "adverse": ADV, "theta": str(THETA),
                   "cap_clips_per_side": CAP_CLIPS, "taker_margin": MARGIN_T},
           "unsupported": UNSUPPORTED, "tapes": {}}
    test = {m: r for m, r in series.items()
            if m.split("-5m-")[1].startswith(CAL.TEST_DAY) and len(r) > 10}
    last, dec = {}, {}
    for m, rows in test.items():
        lm = [r for r in rows if r["_mid"] is not None][-1]
        last[m] = lm["_mid"]
        oc = L.outcome_from_last_mid(lm["_mid"], lm["t"])
        if oc:
            dec[m] = 1.0 if oc == "UP" else 0.0
    nov, nout = {}, {}
    for m, rows in CC.load().items():
        rr = []
        for r in rows:
            b, a = r["up"].get("bid"), r["up"].get("ask")
            pu = CC.pup(r)
            rr.append({"t": r["t_in_window_s"], "bid": b, "ask": a, "bid_shares": None,
                       "ask_shares": None, "_mid": None if b is None or a is None else (b + a) / 2,
                       "p_up": None if pu is None else float(pu)})
        nov[m] = rr
        nout[m] = 1.0 if rows[0]["settled_outcome"] == "UP" else 0.0
    for q in (0.05, 1.0):
        out["tapes"]["A_dec05_heldout_mtm_q%s" % q] = evaluate(test, last, base, q)
        out["tapes"]["A_dec05_decisive_true_proxy_q%s" % q] = evaluate(
            {m: test[m] for m in dec}, dec, base, q)
        out["tapes"]["B_nov12_true_outcome_q%s" % q] = evaluate(nov, nout, base, q, seeds=SEEDS // 2)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    print(json.dumps(out["fit"], default=str))
    for t, v in out["tapes"].items():
        print(t, v["windows"])
        for a, x in v["arms"].items():
            print("  %-13s" % a, json.dumps(x))


if __name__ == "__main__":
    main()
