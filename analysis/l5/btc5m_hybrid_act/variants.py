"""BTC5m hybrid execution variants on identical windows (offline, arithmetic replay).

Not an executable profit. No deploy, no orders. Reuses econ.py's calibrated inputs
unchanged (attempt-level maker fill by side, joint ratio, adverse drift charged once,
lag-aware fair, cent-rounded taker fee theta 0.095, per-side cap 6 clips, t <= 270 s).

Arms (all on the same windows, same parameter draws, same RNG streams per window/seed):
  ORIG  econ.run("MAKER_HYBRID") called unchanged: the frozen original configuration
        (+0.0095/window at q=1 on the 187-window Nov tape). Purity check: it has no
        taker and no reduction/sell code path.
  A     pure post-only maker accumulation + maker completion (== ORIG logic, traced).
  B     A + completion-only taker, notional <= $0.10 per order (winloss HYBRID_TC).
  C     taker-led directional accumulation: no maker; taker entry AND same-side taker
        additions whenever fair - ask - fee/q > MARGIN_T, no pair requirement;
        taker completion when fee-safe pair < 1. Offensive taker, simulation only.
  D     combined inventory-aware maker + taker (econ TAKER_HYBRID logic: maker as A,
        taker entry only while imbalance < 1 clip, taker completion when fee-safe).
Every arm also runs with FORCED rebalancing (suffix _F): at the first step with
t >= 240 s, any imbalance is closed by a taker buy of the light side at the next
step's ask regardless of price (fee charged). Without _F, residual is held to settlement.

Fill accounting separates DECISIONS (orders the policy would post/send) from simulated
FILLS. Fees are MODELLED (no venue fee is observed in this replay). Markouts are the
side mid on the tape 30 s after the fill minus the fill price (raw, path-based); for
maker fills the fill draw is independent of the path, so their raw markout is NOT
fill-conditional -- the calibrated adverse drift (econ ADV) is the conditional charge
and is reported separately, never added twice.

Queue (preserve vs churn): the calibration is per 10 s attempt (= churn: cancel/repost
each step). PRESERVE keeps an unfilled order resting while side and price are unchanged
(no repost); its per-step fill probability is p_attempt * h, with h UNKNOWN. h is swept
over {0.5, 1.0, 1.5}; it is a bound, not a measurement.
"""
from __future__ import annotations

import json
import random
import statistics as st
import sys
import zlib

sys.path[:0] = [".", "analysis/l5/btc5m_hybrid_act", "analysis/l5/calibration",
                "analysis/l5/btc5m_hybrid"]
import econ as E               # noqa: E402
import winloss as W            # noqa: E402

OUT = "analysis/l5/btc5m_hybrid_act/variants_result.json"
SEEDS = 40
TC_MAX_NOTIONAL = 0.10
FORCE_T = 240
MARK_S = 30
KINDS = ["maker_open", "maker_extend", "maker_complete", "taker_open", "taker_extend",
         "taker_complete", "forced_rebalance", "reduction_sell"]


def side_mid(r, x):
    m = r["_mid"]
    return None if m is None else (m if x == "UP" else 1 - m)


def mark(ok, i, x, px):
    t1 = ok[i]["t"] + MARK_S
    for r in ok[i:]:
        if r["t"] >= t1:
            m = side_mid(r, x)
            return None if m is None else m - px
    return None


def kind_of(n, x, y, pre):
    if n[y] > n[x] + 1e-9:
        return pre + "_complete"
    return pre + ("_open" if n[x] + n[y] < 1e-9 else "_extend")


def run(arm, rows, out_up, P, q, rng, force=False, preserve_h=None):
    maker = arm in ("A", "B", "D")
    inv = {"UP": [], "DOWN": []}
    cash = 0.0
    dec = {k: 0 for k in KINDS}
    fil = {k: 0 for k in KINDS}
    fees = 0.0
    fl = []
    reposts = 0
    resting = {}               # side -> price of the order kept resting (preserve mode)
    forced_done = False
    capital = 0.0
    ok = [r for r in rows if r.get("bid") is not None and r.get("ask") is not None]

    def nav():
        n = {x: sum(qq for _, qq in inv[x]) for x in inv}
        avg = {x: (sum(p * qq for p, qq in inv[x]) / n[x]) if n[x] else None for x in inv}
        return n, avg

    def take(i, x, lim, k, check_limit=True):
        nonlocal cash, fees
        if i + 1 >= len(ok):
            return False
        s2 = E.sides(ok[i + 1])
        px, depth = s2[x][1], s2[x][2]
        if (check_limit and px > lim + 1e-9) or (depth is not None and depth < q) or px >= 1:
            return False
        f = E.fee(px, q)
        inv[x].append((px + f / q, q)); cash -= px * q + f; fees += f
        fil[k] += 1
        fl.append({"k": k, "side": x, "px": px, "mo": mark(ok, i + 1, x, px), "taker": True,
                   "fee": f})
        return True

    for i, r in enumerate(ok):
        if r["t"] > 270:
            break
        s = E.sides(r)
        mid = r["_mid"]
        pu = r.get("p_up")
        fair_up = mid if pu is None else min(.99, max(.01, mid + P["beta"] * (float(pu) - mid)))
        fair = {"UP": fair_up, "DOWN": 1 - fair_up}
        n, avg = nav()
        if force and not forced_done and r["t"] >= FORCE_T:
            forced_done = True
            d = n["UP"] - n["DOWN"]
            if abs(d) > 1e-9:
                x = "DOWN" if d > 0 else "UP"
                for _ in range(int(round(abs(d) / q))):
                    dec["forced_rebalance"] += 1
                    take(i, x, 1.0, "forced_rebalance", check_limit=False)
            continue
        if forced_done:        # after the forced flatten, no new risk
            continue
        post = []
        if maker:
            for x, y in (("UP", "DOWN"), ("DOWN", "UP")):
                bid = s[x][0]
                if n[x] >= E.CAP_CLIPS * q - 1e-9 or bid <= 0:
                    continue
                if n[x] - n[y] >= 2 * q - 1e-9:
                    continue
                completes = n[y] > n[x] + 1e-9 and avg[y] is not None and \
                    bid + avg[y] + P["adv"] < 1.0
                if fair[x] - bid - P["adv"] > E.MARGIN_M or completes:
                    post.append(x)
            for x in post:
                dec[kind_of(n, x, "DOWN" if x == "UP" else "UP", "maker")] += 1
            for x in list(resting):
                if x not in post or resting[x] != s[x][0]:
                    del resting[x]
            for x in post:
                if x not in resting:
                    reposts += 1
            pf = {x: P["p_" + x] for x in post}
            if preserve_h is not None:
                pf = {x: min(1.0, pf[x] * (preserve_h if x in resting else 1.0)) for x in post}
            got = set()
            if len(post) == 2:
                pb = min(pf["UP"], pf["DOWN"], P["joint"] * pf["UP"] * pf["DOWN"])
                u = rng.random()
                if u < pb: got = {"UP", "DOWN"}
                elif u < pf["UP"]: got = {"UP"}
                elif u < pf["UP"] + pf["DOWN"] - pb: got = {"DOWN"}
            elif post:
                if rng.random() < pf[post[0]]: got = {post[0]}
            for x in sorted(got):
                px = s[x][0]
                k = kind_of(n, x, "DOWN" if x == "UP" else "UP", "maker")
                inv[x].append((px + P["adv"], q)); cash -= px * q
                fil[k] += 1
                fl.append({"k": k, "side": x, "px": px, "mo": mark(ok, i, x, px),
                           "taker": False, "fee": 0.0})
            if preserve_h is not None:
                for x in post:
                    if x in got:
                        resting.pop(x, None)
                    else:
                        resting[x] = s[x][0]
        if arm in ("B", "C", "D") and i + 1 < len(ok):
            n, avg = nav()
            for x, y in (("UP", "DOWN"), ("DOWN", "UP")):
                lim = s[x][1]
                if n[x] >= E.CAP_CLIPS * q - 1e-9 or lim >= 1:
                    continue
                fq = E.fee(lim, q) / q
                completion = n[y] > n[x] + 1e-9 and lim + avg[y] + fq < 1.0
                if arm == "B":
                    completion = completion and lim * q <= TC_MAX_NOTIONAL + 1e-12
                    entry = False
                elif arm == "C":
                    entry = fair[x] - lim - fq > E.MARGIN_T        # same-side adds allowed
                else:
                    entry = n[x] - n[y] < q and fair[x] - lim - fq > E.MARGIN_T
                if not (completion or entry):
                    continue
                k = "taker_complete" if completion else kind_of(n, x, y, "taker")
                dec[k] += 1
                if take(i, x, lim, k):
                    break
        capital = max(capital, -cash)
    nu, nd = sum(qq for _, qq in inv["UP"]), sum(qq for _, qq in inv["DOWN"])
    payoff = nu * out_up + nd * (1 - out_up)
    net = payoff - sum(p * qq for p, qq in inv["UP"] + inv["DOWN"])
    pairs = min(nu, nd)
    au = sum(p * qq for p, qq in inv["UP"]) / nu if nu else 0
    ad = sum(p * qq for p, qq in inv["DOWN"]) / nd if nd else 0
    matched = pairs * (1 - au - ad) if pairs > 1e-12 else 0.0
    # same-side accumulation: P&L of extend fills held to settlement
    ext = 0.0
    for f in fl:
        if f["k"] in ("maker_extend", "taker_extend"):
            won = (out_up if f["side"] == "UP" else 1 - out_up)
            cost = f["px"] + (P["adv"] if not f["taker"] else f["fee"] / q)
            ext += q * (won - cost)
    return dict(net=net, matched=matched, residual=net - matched, extend_pnl=ext, fees=fees,
                dec=dec, fil=fil, fills=fl, capital=capital, traded=int(bool(fl)),
                reposts=reposts, adv=P["adv"])


def simulate(windows, outs, base, q, arm, force=False, preserve_h=None, seeds=SEEDS,
             beta=None):
    """beta overrides the lag-aware fair weight (1.0 = raw reference p_up as fair)."""
    if beta is not None:
        base = dict(base, beta=beta)
    res = {}
    for m in sorted(windows):
        res[m] = []
        for sd in range(seeds):
            P = W.draw_params(base, sd)
            rng = W.wrng(sd, m, "MAKER_HYBRID")
            if arm == "ORIG":
                r = E.run("MAKER_HYBRID", windows[m], outs[m], P, q, rng)
                r.update(matched=None, residual=None, extend_pnl=None, fees=0.0, dec=None,
                         fil=None, fills=[], reposts=None)
                res[m].append(r)
            else:
                res[m].append(run(arm, windows[m], outs[m], P, q, rng, force, preserve_h))
    return res


def summarise(sim, ref=None):
    ms = sorted(sim)
    mw = [st.mean(c["net"] for c in sim[m]) for m in ms]
    cells = [c for m in ms for c in sim[m]]
    allw = sorted(c["net"] for c in cells)
    dd = []
    for sd in range(len(sim[ms[0]])):
        c = pk = mdd = 0.0
        for m in ms:
            c += sim[m][sd]["net"]; pk = max(pk, c); mdd = min(mdd, c - pk)
        dd.append(mdd)
    out = {"windows": len(ms), "net_per_window": round(st.mean(mw), 5), "ci95": W.boot(mw),
           "skip_rate": round(1 - st.mean(c["traded"] for c in cells), 3),
           "windows_profitable": sum(v > 1e-9 for v in mw),
           "windows_losing": sum(v < -1e-9 for v in mw),
           "windows_flat": sum(abs(v) <= 1e-9 for v in mw),
           "worst_window": round(allw[0], 4), "p5_window": round(allw[int(.05 * len(allw))], 4),
           "max_drawdown_mean": round(st.mean(dd), 4), "max_drawdown_worst_seed": round(min(dd), 4),
           "peak_capital_usd": round(st.mean(c["capital"] for c in cells), 4)}
    if cells[0].get("dec") is not None:
        S = len(sim[ms[0]])
        out["decisions_per_seed"] = {k: round(sum(c["dec"][k] for c in cells) / S, 1) for k in KINDS}
        out["fills_per_seed"] = {k: round(sum(c["fil"][k] for c in cells) / S, 1) for k in KINDS}
        out["fees_modelled_usd_per_seed"] = round(sum(c["fees"] for c in cells) / S, 4)
        out["fees_actual_usd"] = None
        out["matched_pnl_per_window"] = round(st.mean(c["matched"] for c in cells), 5)
        out["residual_pnl_per_window"] = round(st.mean(c["residual"] for c in cells), 5)
        out["same_side_extend_pnl_per_window"] = round(st.mean(c["extend_pnl"] for c in cells), 5)
        out["maker_reposts_per_window"] = round(st.mean(c["reposts"] for c in cells), 2)
        mk = {"maker": [], "taker": []}
        for c in cells:
            for f in c["fills"]:
                if f["mo"] is not None:
                    mk["taker" if f["taker"] else "maker"].append(f["mo"])
        advs = [c["adv"] for c in cells]
        out["markout30s_raw"] = {k: {"n_per_seed": round(len(v) / S, 1),
                                     "mean": round(st.mean(v), 4) if v else None}
                                 for k, v in mk.items()}
        out["maker_adverse_charge_modelled"] = round(st.mean(advs), 4)
    if ref is not None:
        d = [a - st.mean(c["net"] for c in ref[m]) for a, m in zip(mw, ms)]
        out["paired_vs_ORIG"] = [round(st.mean(d), 5)] + W.boot(d, seed=9)
    return out


def main(q_list=(0.05, 1.0), seeds=SEEDS):
    base, tapes, orders = W.load_tapes()
    nov_all = {}, {}
    for tn in ("train_nov_first60", "heldout_nov_last40"):
        nov_all[0].update(tapes[tn][0]); nov_all[1].update(tapes[tn][1])
    tapes = dict(tapes, full_nov_187=nov_all)
    out = {"split": {k: len(v[0]) for k, v in tapes.items()}, "seeds": seeds,
           "label": "ARITHMETIC REPLAY ON PUBLIC QUOTES; not executable profit; fees modelled",
           "unsupported": E.UNSUPPORTED, "by_q": {}}
    for q in q_list:
        Q = out["by_q"][str(q)] = {}
        for tn, (w, o) in tapes.items():
            T = Q[tn] = {}
            ref = simulate(w, o, base, q, "ORIG", seeds=seeds)
            T["ORIG"] = summarise(ref)
            for a in ("A", "B", "C", "D"):
                for force in (False, True):
                    T[a + ("_F" if force else "")] = summarise(
                        simulate(w, o, base, q, a, force, seeds=seeds), ref)
            for h in (0.5, 1.0, 1.5):
                T["A_preserve_h%s" % h] = summarise(
                    simulate(w, o, base, q, "A", False, h, seeds=seeds), ref)
            print(q, tn, {k: (v["net_per_window"], v["ci95"]) for k, v in T.items()}, flush=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, default=str)


def main_rawfair(q_list=(0.05, 1.0), seeds=SEEDS):
    """Supplement: C and D with fair = raw reference p_up (beta = 1) -- the only
    directional signal on these tapes. The reference model already forecasts worse
    than the market (WEIGHTING_AUDIT_20261120); this measures what acting on it costs."""
    base, tapes, _ = W.load_tapes()
    out = {"beta": 1.0, "seeds": seeds, "by_q": {}}
    for q in q_list:
        Q = out["by_q"][str(q)] = {}
        for tn, (w, o) in tapes.items():
            T = Q[tn] = {}
            ref = simulate(w, o, base, q, "ORIG", seeds=seeds)
            for a in ("A", "C", "D"):
                for force in (False, True):
                    T[a + ("_F" if force else "") + "_rawfair"] = summarise(
                        simulate(w, o, base, q, a, force, seeds=seeds, beta=1.0), ref)
            print(q, tn, {k: (v["net_per_window"], v["ci95"]) for k, v in T.items()}, flush=True)
    with open(OUT.replace("_result", "_rawfair_result"), "w") as fh:
        json.dump(out, fh, indent=1, default=str)


if __name__ == "__main__":
    main_rawfair() if "--rawfair" in sys.argv else main()
