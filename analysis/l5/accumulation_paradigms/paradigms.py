#!/usr/bin/env python3
"""Part 2: paradigm replay A/B/C/D (+STOP variants) on recorded PMUS sports books. REPLAY/THEORETICAL only.

Implements PREREGISTRATION.md exactly (written and pushed before this file produced any result).
Fill models: STRICT (opposite ask strictly below our bid) and OPTIMISTIC (ask <= bid), 3 s latency both ways,
displayed size cap, 60 s recording gap cancels resting orders. Maker fee 0, no taker, rewards 0 credited.

    python3 analysis/l5/accumulation_paradigms/paradigms.py
"""
import json, math, os, statistics as st, sys
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402

LAT, GAP, CLIP, SIDE_CAP, IMB_CAP, A_CAP, D_FLOOR = 3.0, 60.0, 5.0, 10.0, 10.0, 0.96, -2.0
SIDES = ("YES", "NO")
HERE = os.path.dirname(os.path.abspath(__file__))


def opp(s):
    return "NO" if s == "YES" else "YES"


def sim(frames, outcome_yes, tick, pol, fill_mode, a_adv):
    q = {"YES": 0.0, "NO": 0.0}; c = {"YES": 0.0, "NO": 0.0}
    orders = []; fills = []; prev_t = None; hist = []; done = False; a_phase = "open"; a_side = None
    t_end = frames[-1]["t"]
    for f in frames:
        t = f["t"]
        if prev_t is not None and t - prev_t > GAP:
            orders = []
        prev_t = t
        if f.get("state") not in (None, "MARKET_STATE_OPEN"):
            continue
        yb, ya = float(f["yes_bid"]), float(f["yes_ask"])
        if ya <= yb:
            continue
        ask = {"YES": ya, "NO": 1 - yb}; bid = {"YES": yb, "NO": 1 - ya}
        size = {"YES": f.get("ask_q"), "NO": f.get("bid_q")}
        mid_y = (yb + ya) / 2; mid = {"YES": mid_y, "NO": 1 - mid_y}
        for o in orders:
            if o["left"] <= 0 or t < o["active_t"] or (o["dead_t"] is not None and t > o["dead_t"]):
                continue
            hit = ask[o["side"]] < o["px"] - 1e-9 or (fill_mode == "optimistic" and ask[o["side"]] <= o["px"] + 1e-9)
            if hit:
                k = o["left"] if size[o["side"]] is None else min(o["left"], float(int(size[o["side"]])))
                if k > 0:
                    o["left"] -= k; s = o["side"]; q[s] += k; c[s] += k * o["px"]
                    fills.append(dict(t=t, side=s, px=o["px"], q=k, mid=mid[s]))
        orders = [o for o in orders if o["left"] > 1e-9 and (o["dead_t"] is None or t <= o["dead_t"])]
        hist = [(tt, m) for tt, m in hist if t - tt <= 75] + [(t, mid_y)]
        old = [m for tt, m in hist if t - tt >= 60]
        mv_y = (mid_y - old[-1]) if old else 0.0
        C = c["YES"] + c["NO"]
        floor = min(q["YES"], q["NO"]) - C
        want = {"YES": None, "NO": None}
        if pol.endswith("STOP") and floor > 1e-9:
            done = True
        base = pol.split("-")[0]
        if base == "A":
            if a_phase == "open":
                if q["YES"] + q["NO"] > 0:
                    a_side = "YES" if q["YES"] > 0 else "NO"; a_phase = "complete"
                else:
                    want = {s: (bid[s], CLIP) for s in SIDES}
            if a_phase == "complete":
                o = opp(a_side); need = q[a_side] - q[o]
                if need <= 1e-9:
                    a_phase = "done"
                else:
                    cap = math.floor((A_CAP - c[a_side] / q[a_side]) / tick + 1e-9) * tick
                    px = min(bid[o], cap)
                    if px > 0:
                        want[o] = (round(px, 4), need)
        elif not done:
            for s in SIDES:
                px = bid[s]
                if px <= 0 or c[s] + px * CLIP > SIDE_CAP or q[s] + CLIP - q[opp(s)] > IMB_CAP:
                    continue
                ok = base == "B"
                if base in ("C", "D"):
                    o = opp(s)
                    light_pair = q[s] < q[o] and q[o] > 0 and (c[o] / q[o]) + px <= 0.99
                    ok = (mid[s] - px - a_adv) > 0 or light_pair
                    if not ok and base == "D" and q[s] >= q[o]:
                        mv = mv_y if s == "YES" else -mv_y
                        Cn = C + px * CLIP
                        fl_after = min(q[s] + CLIP, q[o]) - Cn
                        ok = mv > 0 and fl_after >= D_FLOOR
                if ok:
                    want[s] = (round(px, 4), CLIP)
        live = {s: None for s in SIDES}
        for o in orders:
            if o["dead_t"] is None:
                live[o["side"]] = o
        for s in SIDES:
            w, cur = want[s], live[s]
            if cur is not None and w is not None and abs(cur["px"] - w[0]) < 1e-9:
                continue
            if cur is not None:
                cur["dead_t"] = t + LAT
            if w is not None:
                orders.append(dict(side=s, px=w[0], left=w[1], active_t=t + LAT, dead_t=None))
    # markouts
    ts = [f["t"] for f in frames]; mids = [(float(f["yes_bid"]) + float(f["yes_ask"])) / 2 for f in frames]
    import bisect
    for fl in fills:
        for h in (30, 60, 300):
            i = bisect.bisect_left(ts, fl["t"] + h)
            if i < len(ts):
                m = mids[i] if fl["side"] == "YES" else 1 - mids[i]
                fl[f"mo{h}"] = m - fl["px"]
    win = "YES" if outcome_yes == 1 else "NO"
    C = c["YES"] + c["NO"]
    net = q[win] - C
    M = min(q["YES"], q["NO"])
    matched = M * (1 - (c["YES"] / q["YES"] + c["NO"] / q["NO"])) if M > 0 else 0.0
    return dict(net=net, matched=matched, resid=net - matched, floor=min(q["YES"], q["NO"]) - C if C else 0.0,
                cost=C, exp=sum(f["q"] * (f["mid"] - f["px"]) for f in fills),
                cap_s=sum(f["q"] * f["px"] * (t_end - f["t"]) for f in fills), fills=fills, traded=bool(fills))


def run(data, pol, fill_mode, a_adv):
    fr, meta = data; per = []; allf = []
    for s, frames in sorted(fr.items()):
        oc = (meta.get(s) or {}).get("outcome_yes")
        if oc is None or not frames:
            continue
        tick = float((meta.get(s) or {}).get("tick") or 0.01)
        r = sim(frames, oc, tick, pol, fill_mode, a_adv); per.append(r); allf += r["fills"]
    n = len(per); nets = sorted(r["net"] for r in per)
    sh = sum(f["q"] for f in allf)
    mo = lambda h: round(sum(f["q"] * f[f"mo{h}"] for f in allf if f"mo{h}" in f) /
                         max(sum(f["q"] for f in allf if f"mo{h}" in f), 1e-9), 4)
    tr = [r for r in per if r["traded"]]
    return dict(markets=n, traded=len(tr), fills=len(allf), contracts=round(sh, 1),
                net_per_market=round(sum(nets) / n, 4),
                net_se=round(st.stdev(nets) / math.sqrt(n), 4) if n > 1 else None,
                expected_per_market=round(sum(r["exp"] for r in per) / n, 4),
                matched=round(sum(r["matched"] for r in per), 3), residual=round(sum(r["resid"] for r in per), 3),
                floor_mean_traded=round(st.mean([r["floor"] for r in tr]), 4) if tr else None,
                floor_nonneg_share_traded=round(sum(r["floor"] >= -1e-9 for r in tr) / len(tr), 3) if tr else None,
                cost_per_market=round(sum(r["cost"] for r in per) / n, 3),
                capital_usd_s_per_market=round(sum(r["cap_s"] for r in per) / n, 1),
                markout30=mo(30) if allf else None, markout60=mo(60) if allf else None,
                markout300=mo(300) if allf else None,
                worst_market=round(nets[0], 3), p5_market=round(nets[int(.05 * (n - 1))], 3),
                label="REPLAY/THEORETICAL")


def main():
    data = {k: SCM.load(k) for k in ("IS_21nov", "OOS_28nov")}
    # the one fitted quantity, on TRAIN only: adverse drift of B STRICT fills over 60 s (mid_t - mid_t+60)
    _, meta = data["IS_21nov"]; drift = []; w = 0
    for s, frames in sorted(data["IS_21nov"][0].items()):
        oc = (meta.get(s) or {}).get("outcome_yes")
        if oc is None:
            continue
        r = sim(frames, oc, float(meta[s].get("tick") or .01), "B", "strict", 0.0)
        for f in r["fills"]:
            if "mo60" in f:
                drift.append(f["q"] * ((f["mid"] - f["px"]) - f["mo60"])); w += f["q"]
    a_adv = max(0.0, sum(drift) / w) if w else 0.0
    res = {"a_adv_fitted_on_train": round(a_adv, 5), "sets": {}}
    for name, d in data.items():
        res["sets"][name] = {}
        for pol in ("A", "B", "B-STOP", "C", "C-STOP", "D", "D-STOP"):
            for fm in ("strict", "optimistic"):
                res["sets"][name][f"{pol}|{fm}"] = run(d, pol, fm, a_adv)
                print(name, pol, fm, res["sets"][name][f"{pol}|{fm}"]["net_per_market"], flush=True)
    json.dump(res, open(os.path.join(HERE, "paradigms_result.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
