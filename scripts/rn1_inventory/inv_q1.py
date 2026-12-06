#!/usr/bin/env python3
"""Q1: intl fair value for MAKER acquisition -- policy grid, summaries and controls.

    python3 scripts/rn1_inventory/inv_q1.py design OUT.json            # five paired tapes (DESIGN)
    python3 scripts/rn1_inventory/inv_q1.py fwd TAPE.jsonl SETTLE.json OUT.json T_CUT   # HELD-OUT
    python3 scripts/rn1_inventory/inv_q1.py prosp SETTLE.json OUT.json SEGDIR...        # HELD-OUT (PT only)

Everything is SIMULATED (1-share hypothetical bids on recorded public books). Not P&L.
"""
import json
import multiprocessing as mp
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inv_sim as V  # noqa: E402

S = V.S
MK = []


def policies():
    pols = [V.P_NOINTL(0), V.P_NOINTL(1), V.P_CUR(0), V.P_CUR(1)]
    for mp_, mq in ((0.01, 0.0), (0.02, 0.01), (0.03, 0.02), (0.05, 0.03), (0.02, 0.02),
                    (0.03, 0.03)):
        pols.append(V.P_MARGIN(mp_, mq, 0))
    for x, w in ((0.01, 10), (0.01, 30), (0.02, 30)):
        pols.append(V.P_DRIFT(V.P_CUR(0), x, w))
        pols.append(V.P_DRIFT(V.P_MARGIN(0.02, 0.01, 0), x, w))
    pols.append(V.P_IMPROVE())
    for mp_, mq in ((0.0, -0.01), (0.01, 0.0), (0.02, 0.01), (0.03, 0.02)):
        pols.append(V.P_IMPROVE(mp_, mq))
    pols.append(V.P_DRIFT(V.P_IMPROVE(0.01, 0.0), 0.01, 10))
    return pols


def _job(args):
    idx, pname, queue, extra = args
    pol = POLS[pname] if extra is None else V.P_RANDOM(extra[0], extra[1], extra[2], extra[3] * 1000 + idx)
    m = MK[idx]
    fills, st = V.run(m, pol, queue=queue)
    return idx, fills, st


POLS = {p["name"]: p for p in policies()}


def run_policy(pool, pname, queue="BACK", extra=None):
    res = pool.map(_job, [(i, pname, queue, extra) for i in range(len(MK))])
    fills, st = [], {}
    for _i, f, s in res:
        fills.extend(f)
        for k, v in s.items():
            st[k] = st.get(k, 0) + v
    return fills, st


def summarize(fills, st, mh, boundary=None, ci=True):
    def stat_mo(h):
        return lambda rows: V.wmean(rows, lambda r: None if r["mo"][h] is None else 100 * r["mo"][h])

    def stat_set(rows):
        return V.wmean(rows, lambda r: 100 * r["settled"])

    def per_dollar(rows):
        cost = sum(r["q"] * r["P"] for r in rows)
        return None if cost <= 0 else sum(r["q"] * r["settled"] for r in rows) / cost
    groups = {}
    for r in fills:
        groups.setdefault(V.cluster_key(r), []).append(r)
    o = {"fills": round(sum(r["q"] for r in fills), 2), "fill_events": len(fills),
         "markets": len(groups), "market_hours": round(mh, 2),
         "fills_per_mh": round(sum(r["q"] for r in fills) / mh, 3) if mh else None,
         "placed": st.get("placed"), "pulled": st.get("pulled"), "repriced": st.get("repriced"),
         "eligible": st.get("eligible"), "rest_h": round(st.get("rest_s", 0) / 3600, 2)}
    q = sum(r["q"] for r in fills)
    o["pt_share"] = round(sum(r["q"] for r in fills if r["cls"] == "PT") / q, 3) if q else None
    for name, fn in [("settled_c", stat_set), ("usd_per_usd", per_dollar)] + \
            [("mo%d_c" % h, stat_mo(h)) for h in V.HZ]:
        if ci:
            v, lo, hi = V.boot_ci(groups, fn)
            o[name] = [None if x is None else round(x, 3) for x in (v, lo, hi)]
        else:
            v = fn(fills)
            o[name] = None if v is None else round(v, 3)
    o["usd_per_mh"] = round(sum(r["q"] * r["settled"] for r in fills) / mh, 4) if mh else None
    for cls in ("PT", "Q"):
        rows = [r for r in fills if r["cls"] == cls]
        o["cls_" + cls] = {"fills": round(sum(r["q"] for r in rows), 2),
                           "settled_c": None if not rows else round(stat_set(rows), 3),
                           "mo30_c": None if not rows else _r(stat_mo(30)(rows)),
                           "mo300_c": None if not rows else _r(stat_mo(300)(rows))}
    if boundary is not None:
        for hn, sel in (("H1", lambda r: r["t"] < boundary), ("H2", lambda r: r["t"] >= boundary)):
            rows = [r for r in fills if sel(r)]
            o[hn] = {"fills": round(sum(r["q"] for r in rows), 2),
                     "settled_c": _r(stat_set(rows)) if rows else None,
                     "mo30_c": _r(stat_mo(30)(rows)) if rows else None,
                     "mo300_c": _r(stat_mo(300)(rows)) if rows else None}
    return o


def _r(x):
    return None if x is None else round(x, 3)


def matched_control(pool, target_fills, target_st, depth, reps=8, seed0=100):
    """Same-volume random control: pull hazard = the rule's pulls per pull-decision; place
    probability bisected so total filled shares match the rule's (within 5%)."""
    h = (target_st.get("pulled", 0) / target_st["pull_decisions"]) if target_st.get("pull_decisions") else 0.0
    tq = sum(r["q"] for r in target_fills)
    lo, hi = 0.0, 1.0
    p = target_st["placed"] / max(1, target_st["eligible"])
    best = None
    for _ in range(9):
        f, s = run_policy(pool, None, extra=(p, h, depth, seed0))
        q = sum(r["q"] for r in f)
        if best is None or abs(q - tq) < abs(best[1] - tq):
            best = (p, q)
        if abs(q - tq) <= 0.05 * max(1.0, tq):
            break
        if q > tq:
            hi = p
        else:
            lo = p
        p = (lo + hi) / 2
    p = best[0]
    reps_out = []
    for k in range(reps):
        f, s = run_policy(pool, None, extra=(p, h, depth, seed0 + 1 + k))
        reps_out.append((f, s))
    return p, h, reps_out


def main():
    global MK
    mode = sys.argv[1]
    t0 = time.time()
    if mode == "design":
        out_fn = sys.argv[2]
        data = V.load_design(os.environ.get("IL_CACHE", "/tmp"))
        settle = json.load(open(os.path.join(V.REPO, "reports/evidence/rn1_g1_taker_20261205/settlements.json")))
        latmax = 15.0
    elif mode == "fwd":
        tape, settle_fn, out_fn, t_cut = sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5])
        data = V.load_fwd(tape, t_cut)
        settle = json.load(open(settle_fn)).get("markets") or {}
        latmax = 15.0
    elif mode == "prosp":
        settle_fn, out_fn = sys.argv[2], sys.argv[3]
        data = V.load_prosp(sys.argv[4:])
        settle = json.load(open(settle_fn)).get("markets") or {}
        latmax = 15.0
    else:
        raise SystemExit(__doc__)
    MK, dropped, boundary = S.prepare(data, settle, latmax=latmax)
    mh = sum(V.hours(m) for m in MK)
    print("prepared", len(MK), "markets", round(mh, 1), "mh", {k: len(v) for k, v in dropped.items()},
          flush=True)
    res = {"label": "SIMULATED (1-share hypothetical maker bids on public books; not P&L)",
           "mode": mode, "markets": len(MK), "market_hours": round(mh, 2),
           "boundary": boundary, "dropped": {k: len(v) for k, v in dropped.items()},
           "families": {}, "policies": {}, "controls": {}}
    for m in MK:
        res["families"][m["fam"]] = res["families"].get(m["fam"], 0) + 1
    queues = ["BACK", "FRONT"] if mode != "prosp" else ["BACK"]
    with mp.Pool(int(os.environ.get("INV_PROCS", "4"))) as pool:
        names = list(POLS) if not os.environ.get("INV_POLS") else os.environ["INV_POLS"].split(",")
        cache = {}
        for q in queues:
            for nm in names:
                f, st = run_policy(pool, nm, q)
                cache[(nm, q)] = (f, st)
                res["policies"]["%s|%s" % (nm, q)] = summarize(f, st, mh, boundary)
                print(q, nm, json.dumps({k: res["policies"]["%s|%s" % (nm, q)][k] for k in
                                         ("fills", "markets", "pt_share", "settled_c", "mo30_c", "mo300_c",
                                          "usd_per_mh")}), flush=True)
        ctrl_for = os.environ.get("INV_CTRL", "CUR_D0,M2_1_D0,CUR_D0+DR1_30,NOINTL_D0").split(",")
        for nm in ctrl_for:
            if nm not in POLS or (nm, "BACK") not in cache:
                continue
            f, st = cache[(nm, "BACK")]
            p, h, reps = matched_control(pool, f, st, POLS[nm]["depth"])
            cs = [summarize(rf, rs, mh, None, ci=False) for rf, rs in reps]
            rule = res["policies"]["%s|BACK" % nm]

            def frac_beat(key):
                rv = rule[key][0] if isinstance(rule[key], list) else rule[key]
                vals = [c[key] for c in cs if c[key] is not None]
                return None if rv is None or not vals else round(sum(rv > v for v in vals) / len(vals), 3)
            res["controls"][nm] = {"p_place": round(p, 4), "h_pull": round(h, 4),
                                   "reps": [{k: c[k] for k in ("fills", "settled_c", "mo30_c", "mo300_c",
                                                               "usd_per_mh", "pt_share")} for c in cs],
                                   "rule_beats_share": {k: frac_beat(k) for k in
                                                        ("settled_c", "mo30_c", "mo300_c", "usd_per_mh")}}
            print("CTRL", nm, json.dumps(res["controls"][nm]["rule_beats_share"]), flush=True)
    res["runtime_s"] = round(time.time() - t0, 1)
    json.dump(res, open(out_fn, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
