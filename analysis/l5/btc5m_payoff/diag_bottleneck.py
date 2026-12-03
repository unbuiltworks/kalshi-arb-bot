"""DIAGNOSTIC (not achievable P&L): where does BTC5m lose -- opportunity,
acquisition, execution or inventory management? Same engine, same unseen
set, the two existing controllers; per-window fill logs; a perfect-
hindsight top-of-book bound; larger clips (replay-only cap scaling)."""
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
wins = sorted(ts)


def hindsight(smp, usd=0.05):
    """Cheapest executable ask per side over the window (t<270), as if both
    were lifted at clip size with real venue-rounded taker fees. Depth is
    UNKNOWN (top-of-book only), so this is an upper bound."""
    best = {}
    for row in smp:
        if row[0] >= 270:
            break
        for sd in S.SIDES:
            _b, a = S.book(row, sd)
            if 0.01 <= a <= 0.99 and (sd not in best or a < best[sd][0]):
                best[sd] = (a, row[0])
    if len(best) < 2:
        return None
    a1, a2 = best["UP"][0], best["DOWN"][0]
    q = round(usd / max(a1, a2), 2)
    fee = S.tfee([(a1, q)], "venue") + S.tfee([(a2, q)], "venue")
    return {"sum": round(a1 + a2, 4), "q": q, "pnl": round(q * (1 - a1 - a2) - fee, 6),
            "t_up": best["UP"][1], "t_dn": best["DOWN"][1]}


H = {w: hindsight(ts[w]) for w in wins}
opp = {w for w, h in H.items() if h and h["pnl"] >= 0.01 * h["q"]}
out = {"windows": len(wins), "opportunity_windows_1c_after_fee": len(opp),
       "hindsight_upper_bound_usd_DIAGNOSTIC": round(sum(H[w]["pnl"] for w in opp), 4),
       "hindsight_pair_sum_median": sorted(H[w]["sum"] for w in opp)[len(opp) // 2] if opp else None}

confs = [S.cfg("A_straddle", policy="A"),
         S.cfg("PAYOFF_ioc", taker=True, **{"as": 0.05}),
         S.cfg("PAYOFF_ioc_usd0.25", taker=True, usd=0.25, **{"as": 0.05}),
         S.cfg("PAYOFF_ioc_usd1", taker=True, usd=1.0, **{"as": 0.05}),
         S.cfg("A_straddle_usd0.25", policy="A", usd=0.25),
         S.cfg("A_straddle_usd1", policy="A", usd=1.0)]
S._DATA, S._CONFS = (ts, to), confs
import multiprocessing as mp
jobs = [(ci, w) for ci in range(len(confs)) for w in wins]
per = collections.defaultdict(list)
with mp.get_context("fork").Pool(os.cpu_count()) as pool:
    for ci, r in pool.imap_unordered(S._one, jobs, chunksize=16):
        per[ci].append(r)

for ci, c in enumerate(confs):
    rows = {r["slug"]: r for r in per[ci]}
    a = S.agg(list(rows.values()))
    d = {"net_usd": a["net_usd"], "c_per_window": round(100 * a["net_per_window"], 3),
         "ci95_c": [round(100 * x, 3) for x in a["net_per_window_ci95"]],
         "locked_pair_usd": a["locked_pair_usd"], "residual_loss_usd": a["residual_loss_usd"],
         "fees_usd": a["fees_usd"], "traded": a["traded"]}
    if "usd" not in c["name"]:
        cap = [w for w in opp if rows[w]["locked_end"] and rows[w]["pair"] > 0]
        miss = collections.Counter()
        for w in opp:
            r = rows[w]
            if w in cap:
                continue
            if not r["traded"]:
                miss["no_entry"] += 1
            elif not r["locked_end"]:
                miss["entered_never_completed"] += 1
            else:
                miss["completed_pair_not_profitable"] += 1
        fl = [r["log"] for r in rows.values() if r["log"]]
        first = [l[0] for l in fl]
        side_ct = collections.Counter()
        per_side_fills = []
        for l in fl:
            n = collections.Counter(x[1] for x in l)
            per_side_fills.append(max(n.values()))
            for x in l:
                side_ct[x[1]] += x[3]
        cost = sum(x[2] * x[3] for l in fl for x in l)
        ct = sum(x[3] for l in fl for x in l)
        fav_first = 0
        for w, r in rows.items():
            if r["log"] and r["log"][0][0] is not None:
                t0 = r["log"][0][0]
                row = next(x for x in ts[w] if x[0] == t0)
                m = (row[1] + row[2]) / 2
                fav_first += (r["log"][0][1] == "UP") == (m >= 0.5)
        lc = [r["lock_cycles"] for r in rows.values() if r["traded"]]
        d.update({
            "captured_of_opportunity": len(cap),
            "missed_reasons": dict(miss),
            "captured_outside_opportunity_set": sum(1 for w, r in rows.items() if w not in opp and r["locked_end"] and r["pair"] > 0),
            "first_fill_t_median_s": sorted(x[0] for x in first if x[0] is not None)[len(first) // 2],
            "first_fill_on_favourite_pct": round(100 * fav_first / len(fl), 1),
            "avg_acq_px": round(cost / ct, 4), "contracts_total": round(ct, 2),
            "contracts_per_traded_window": round(ct / len(fl), 3),
            "fills_per_traded_window": round(sum(len(l) for l in fl) / len(fl), 2),
            "windows_repeat_acq_same_side_ge2": sum(1 for x in per_side_fills if x >= 2),
            "windows_ge2_lock_cycles": sum(1 for x in lc if x >= 2),
            "traded_windows_ending_locked": sum(1 for r in rows.values() if r["traded"] and r["locked_end"]),
            "traded_windows_ending_unmatched": sum(1 for r in rows.values() if r["traded"] and not r["locked_end"]),
        })
    out[c["name"]] = d
json.dump(out, open(sys.argv[1], "w"), indent=1)
print(json.dumps(out, indent=1))
