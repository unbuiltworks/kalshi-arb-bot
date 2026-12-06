#!/usr/bin/env python3
"""Pre-registered HELD-OUT evaluation (reports/evidence/rn1_inventory_20261206/PREREGISTRATION.md).

    python3 scripts/rn1_inventory/inv_heldout.py OUT.json HO_A_TAPE HO_A_SETTLE T_CUT HO_B_SETTLE SEGDIR...

Applies the frozen rules only; prints and writes the verdicts. SIMULATED throughout; not P&L.
"""
import json
import multiprocessing as mp
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inv_q1 as Q1  # noqa: E402
import inv_q2 as Q2  # noqa: E402
import inv_sim as V  # noqa: E402

S = V.S
Q1_ARMS = ["NOINTL_D0", "CUR_D0", "CUR_D1", "M2_1_D0", "IMP_M1_0", "IMP_M2_1"]
Q1_CAND = ["CUR_D0", "CUR_D1", "M2_1_D0", "IMP_M1_0", "IMP_M2_1"]
Q2_ARMS = ["NOINTL|pc0.97|u2|cd60|d0", "CUR|pc0.97|u2|cd60|d0", "CUR|pc0.96|u1|cd60|d0",
           "M3_2|pc0.96|u2|cd300|d0"]
Q4_ARM, Q4_BASE = "CUR|pc0.97|u2|cd60|d0|TK3", "CUR|pc0.97|u2|cd60|d0"
MIN_FILLS, MIN_MKTS = 30, 8


def paired_diff(xf, nf, key, B=1000, seed=11):
    """90% CI of wmean(X) - wmean(NOINTL) with markets resampled jointly."""
    gx, gn = {}, {}
    for r in xf:
        gx.setdefault(r["slug"], []).append(r)
    for r in nf:
        gn.setdefault(r["slug"], []).append(r)
    keys = sorted(set(gx) | set(gn))
    if not keys:
        return [None, None, None]

    def st(ks):
        a = V.wmean([r for k in ks for r in gx.get(k, [])], key)
        b = V.wmean([r for k in ks for r in gn.get(k, [])], key)
        return None if a is None or b is None else a - b
    full = st(keys)
    rng = random.Random(seed)
    vals = []
    for _ in range(B):
        v = st([keys[rng.randrange(len(keys))] for _k in keys])
        if v is not None:
            vals.append(v)
    vals.sort()
    if not vals:
        return [full, None, None]
    return [full, vals[int(0.05 * len(vals))], vals[min(len(vals) - 1, int(0.95 * len(vals)))]]


def halves(fills):
    ts = sorted(r["t"] for r in fills)
    if not ts:
        return None, None
    b = ts[len(ts) // 2]
    return [r for r in fills if r["t"] < b], [r for r in fills if r["t"] >= b]


def q1_block(MKS, tag, with_controls):
    Q1.MK = MKS
    mh = sum(V.hours(m) for m in MKS)
    out = {"markets": len(MKS), "market_hours": round(mh, 2), "arms": {}, "verdicts": {}}
    with mp.Pool(int(os.environ.get("INV_PROCS", "4"))) as pool:
        cache = {}
        for nm in Q1_ARMS:
            f, st = Q1.run_policy(pool, nm, "BACK")
            cache[nm] = (f, st)
            out["arms"][nm] = Q1.summarize(f, st, mh, None)
            out["arms"][nm]["front_descriptive"] = None
        ctrls = {}
        if with_controls:
            for nm in Q1_CAND:
                f, st = cache[nm]
                if sum(r["q"] for r in f) <= 0:
                    continue
                p, h, reps = Q1.matched_control(pool, f, st, Q1.POLS[nm]["depth"], reps=8)
                ctrls[nm] = [Q1.summarize(rf, rs, mh, None, ci=False) for rf, rs in reps]
    nf = cache["NOINTL_D0"][0]
    for nm in Q1_CAND:
        f, st = cache[nm]
        a = out["arms"][nm]
        q = a["fills"]
        v = {"fills": q, "markets": a["markets"]}
        if q < MIN_FILLS or a["markets"] < MIN_MKTS:
            v["PASS_PROFIT"] = "BLOCKED"
        else:
            h1, h2 = halves(f)

            def pos_half(rows):
                s_ = V.wmean(rows, lambda r: r["settled"])
                m_ = V.wmean(rows, lambda r: None if r["mo"][300] is None else r["mo"][300])
                return s_ is not None and m_ is not None and s_ > 0 and m_ > 0
            ok = a["settled_c"][1] is not None and a["settled_c"][1] > 0 and \
                a["mo300_c"][1] is not None and a["mo300_c"][1] > 0 and pos_half(h1) and pos_half(h2)
            v["PASS_PROFIT"] = "PASS" if ok else "FAIL"
        d30 = paired_diff(f, nf, lambda r: None if r["mo"][30] is None else 100 * r["mo"][30])
        d300 = paired_diff(f, nf, lambda r: None if r["mo"][300] is None else 100 * r["mo"][300])
        dset = paired_diff(f, nf, lambda r: 100 * r["settled"])
        v["diff_vs_NOINTL_mo30_c"] = [None if x is None else round(x, 3) for x in d30]
        v["diff_vs_NOINTL_mo300_c"] = [None if x is None else round(x, 3) for x in d300]
        v["diff_vs_NOINTL_settled_c"] = [None if x is None else round(x, 3) for x in dset]
        if nm in ctrls:
            cs = ctrls[nm]

            def beats(key):
                rv = a[key][0]
                vals = [c[key] for c in cs if c[key] is not None]
                return None if rv is None or not vals else sum(rv > x for x in vals)
            v["beats_random_of_8"] = {k: beats(k) for k in ("mo30_c", "mo300_c", "settled_c")}
            v["random_controls"] = [{k: c[k] for k in ("fills", "mo30_c", "mo300_c", "settled_c")} for c in cs]
        if q < MIN_FILLS or a["markets"] < MIN_MKTS:
            v["PASS_AS"] = "BLOCKED"
        elif nm in ctrls:
            b = v["beats_random_of_8"]
            ok = d30[1] is not None and d30[1] > 0 and d300[1] is not None and d300[1] > 0 and \
                (b["mo30_c"] or 0) >= 7 and (b["mo300_c"] or 0) >= 7
            v["PASS_AS"] = "PASS" if ok else "FAIL"
        out["verdicts"][nm] = v
    a = out["arms"]["NOINTL_D0"]
    out["mechanism_PT"] = {"pt_share": a["pt_share"], "cls_PT": a["cls_PT"], "cls_Q": a["cls_Q"],
                           "H_PT_share_ge_0.80": None if a["pt_share"] is None else a["pt_share"] >= 0.80,
                           "PT_mo30_below_Q_mo30": (a["cls_PT"]["mo30_c"] < a["cls_Q"]["mo30_c"])
                           if a["cls_Q"]["fills"] >= 20 and a["cls_PT"]["mo30_c"] is not None and
                           a["cls_Q"]["mo30_c"] is not None else "descriptive_only(<20 Q fills)"}
    return out, cache


def q2_block(MKS):
    Q2.MK = MKS
    mh = sum(V.hours(m) for m in MKS)
    out = {"configs": {}, "verdicts": {}}
    cfgs = {Q2.name(c): c for c in Q2.grid()}
    with mp.Pool(int(os.environ.get("INV_PROCS", "4"))) as pool:
        for nm in Q2_ARMS + [Q4_ARM]:
            rows = pool.map(Q2._job, [(i, cfgs[nm]) for i in range(len(MKS))])
            out["configs"][nm] = Q2.summarize(rows, mh, None)
    for nm in Q2_ARMS:
        o = out["configs"][nm]
        if o["markets_traded"] < MIN_MKTS:
            out["verdicts"][nm] = "BLOCKED"
        else:
            out["verdicts"][nm] = "PASS" if o["usd_per_mh_ci"][1] is not None and o["usd_per_mh_ci"][1] > 0 \
                else "FAIL"
    tk = out["configs"][Q4_ARM].get("taker_complete_fill_value")
    base = out["configs"][Q4_BASE]
    if not tk or tk["fills"] < 20:
        out["verdicts"]["Q4_" + Q4_ARM] = "BLOCKED"
    else:
        ok = tk["settled_c_net_fee"][1] is not None and tk["settled_c_net_fee"][1] > 0 and \
            out["configs"][Q4_ARM]["total_usd"] > base["total_usd"]
        out["verdicts"]["Q4_" + Q4_ARM] = "PASS" if ok else "FAIL"
    return out


def main():
    out_fn, tape, settle_a, t_cut, settle_b = sys.argv[1:6]
    segs = sys.argv[6:]
    t0 = time.time()
    res = {"label": "HELD-OUT, SIMULATED (1-share hypothetical orders on public books); not P&L",
           "t_cut": float(t_cut), "computed_at": time.time()}
    data = V.load_fwd(tape, float(t_cut))
    sa = json.load(open(settle_a)).get("markets") or {}
    MKA, dropped, _b = S.prepare(data, sa, latmax=15.0)
    res["HO_A_dropped"] = {k: v for k, v in dropped.items()}
    res["HO_A_families"] = {}
    for m in MKA:
        res["HO_A_families"][m["fam"]] = res["HO_A_families"].get(m["fam"], 0) + 1
    print("HO-A", len(MKA), "markets", flush=True)
    res["Q1_HO_A"], _c = q1_block(MKA, "A", True)
    res["Q2_Q4_HO_A"] = q2_block(MKA)
    if segs:
        dB = V.load_prosp(segs)
        sb = json.load(open(settle_b)).get("markets") or {}
        MKB, dropb, _b = S.prepare(dB, sb, latmax=15.0)
        res["HO_B_dropped"] = {k: len(v) for k, v in dropb.items()}
        print("HO-B", len(MKB), "markets", flush=True)
        res["Q1_HO_B_through_only"], _c = q1_block(MKB, "B", False)
    res["runtime_s"] = round(time.time() - t0, 1)
    json.dump(res, open(out_fn, "w"), indent=1, default=str)
    print(json.dumps({"Q1_A": res["Q1_HO_A"]["verdicts"], "Q2": res["Q2_Q4_HO_A"]["verdicts"],
                      "PT": res["Q1_HO_A"]["mechanism_PT"]}, indent=1, default=str))


if __name__ == "__main__":
    main()
