"""Scaling levers on both recorded slates under THREE fill models (touch,
through, queue). OFFLINE / THEORETICAL / PRE-REWARD. Every market quotes
(no slot noise) unless the variant says otherwise. Paired = sum over the
markets traded by either policy of (variant - L0) settled P&L, +/- SE.

    python3 analysis/l5/sports/throughput/levers_scale.py [group ...]

Groups: levers (default), slots. Results are merged into
analysis/l5/sports/throughput/levers_scale_result.json."""
import bisect
import json
import multiprocessing as mp
import os
import sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from decimal import Decimal as D  # noqa: E402

OUT = "analysis/l5/sports/throughput/levers_scale_result.json"
L = SCM.LIVE_POL
U = SCM.UNL
NOW = {"stop": "6.5", "unpaired": "10"}        # campaign 89 limits


def _sc(n, alloc, **kw):
    return dict(U, campaign_usd="60",
                scale=dict(NOW, slots=n, alloc=alloc, **kw))


VARIANTS = {
    "levers": {
        "L0 live": (L, U),
        "I1 inside (fair-2c at/inside touch)": (dict(L, inside=True), U),
        "I4 inside, at the touch only (0 ticks above)": (
            dict(L, inside=True, inside_max_ticks=0), U),
        "R1 pair re-open (cooldown 0 once a pair is locked)": (
            dict(L, pair_reopen=0.0), U),
        "R3 refill cooldown 0 everywhere (NOT proposed)": (
            dict(L, refill_cooldown_s=0.0), U),
        "E2 extend needs +0.5c per unpaired contract": (
            dict(L, conc="0.005"), U),
        "E3 extend needs +1c per unpaired contract": (
            dict(L, conc="0.01"), U),
        "P1 in-play only": (dict(L, phase="live"), U),
        "P2 pre-game only": (dict(L, phase="pregame"), U),
        "K1 keep a bid 1 tick deeper than target": (
            L, dict(U, keep_deeper_ticks=1)),
        "C1 continuous resting at fair-2c (anchor)": (
            dict(L, price_mode="anchor"), U),
        "X1 inside + pair re-open": (
            dict(L, inside=True, pair_reopen=0.0), U),
    },
    "slots": {
        **{"S%d first-come, stop 6.50 / unpaired 10 / spend 60" % n:
           (L, _sc(n, False)) for n in (8, 16)},
        **{"A%d allocator, stop 6.50 / unpaired 10 / spend 60" % n:
           (L, _sc(n, True)) for n in (8, 16)},
        **{"AX%d allocator + inside + pair re-open" % n:
           (dict(L, inside=True, pair_reopen=0.0), _sc(n, True))
           for n in (8, 16)},
        **{"AC%d allocator, continuous resting (anchor)" % n:
           (dict(L, price_mode="anchor"), _sc(n, True))
           for n in (8, 16)},
    },
}
_DATA = {}


def _data(name):
    if name not in _DATA:
        _DATA[name] = SCM.load(name)
    return _DATA[name]


def _fair_series(fr, flip):
    ts, vs = [], []
    for f in fr:
        if f["ib"] is None or f["ia"] is None or f["ia"] <= f["ib"]:
            continue
        m = (f["ib"] + f["ia"]) / 2
        ts.append(f["t"])
        vs.append(float((1 - m) if flip else m))
    return ts, vs


def _markouts(data, r):
    """Mean (fair of our side h seconds after the fill - fill price), in
    cents, by horizon, split inside / ordinary and opening / completion."""
    fr, meta = data
    acc = {}
    for row in r["rows"]:
        fl = row.get("fill_list") or []
        if not fl:
            continue
        ts, vs = _fair_series(fr[row["slug"]], meta[row["slug"]]["flip"])
        if not ts:
            continue
        for f in fl:
            for h in (60, 300):
                i = bisect.bisect_left(ts, f["t"] + h)
                if i >= len(ts):
                    continue
                fy = vs[i]
                mo = (fy if f["side"] == "YES" else 1 - fy) - float(f["px"])
                k = "%s_%s_%ds" % ("inside" if f.get("inside") else "rest",
                                   "complete" if f["role"] == "complete"
                                   else "open", h)
                a = acc.setdefault(k, [0.0, 0])
                a[0] += mo * 100
                a[1] += 1
    return {k: {"mean_c": round(a[0] / a[1], 2), "n": a[1]}
            for k, a in sorted(acc.items())}


def job(arg):
    group, name, label, fill = arg
    pol, sim = VARIANTS[group][label]
    d = _data(name)
    r = SCM.run(d, pol, dict(sim, keep_fills=True), fill)
    s = SCM.summary(r)
    s["cancels"] = sum(int(x.get("cancels", 0)) for x in r["rows"])
    s["rest_tw"] = r["capital"]["time_weighted_resting_usd"]
    s["scale"] = r["capital"].get("scale")
    s["markouts"] = _markouts(d, r)
    s["contracts"] = sum(float(x["contracts"]) for x in r["rows"])
    s["inside_fills"] = sum(1 for x in r["rows"]
                            for f in x.get("fill_list") or []
                            if f.get("inside"))
    per = {x["slug"]: (float(x["trading_pnl"] or 0), int(x["fills"]))
           for x in r["rows"]}
    return group, name, label, fill, s, per


def main():
    groups = sys.argv[1:] or ["levers"]
    jobs = [(g, n, lab, f) for g in groups for n in SCM.SETS
            for lab in VARIANTS[g] for f in SCM.FILLS]
    res = json.load(open(OUT)) if os.path.exists(OUT) else {}
    per_all = {}
    with mp.Pool(int(os.getenv("NPROC", "3"))) as pool:
        for g, n, lab, f, s, per in pool.imap_unordered(job, jobs):
            res.setdefault(g, {}).setdefault(n, {}).setdefault(
                lab, {})[f] = s
            per_all[(g, n, lab, f)] = per
            print(g, n, f, lab, s["pnl"], s["fills"], flush=True)
    import math
    for g in groups:
        base = next(iter(VARIANTS[g]))
        for n in SCM.SETS:
            for f in SCM.FILLS:
                b = per_all[(g, n, base, f)]
                for lab in VARIANTS[g]:
                    v = per_all[(g, n, lab, f)]
                    d = [v[s][0] - b[s][0] for s in b
                         if b[s][1] or v[s][1]]
                    k = len(d)
                    m = sum(d) / k if k else 0.0
                    se = math.sqrt(sum((x - m) ** 2 for x in d) /
                                   (k - 1) / k) * k if k > 1 else 0.0
                    res[g][n][lab][f]["paired"] = [round(m * k, 3),
                                                   round(se, 3), k]
    res["hours"] = {n: round(SCM.hours(_data(n)), 2) for n in SCM.SETS}
    json.dump(res, open(OUT, "w"), indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
