"""Offline MODELED reward analysis of sampled public books (read-only).

Uses the corrected src/pmus_sports_rewards.py from the worktree. Nothing
here is realized; every figure is MODELED from public book snapshots.
"""
import json, sys, math, statistics as st, collections, datetime as dt
sys.path.insert(0, sys.argv[1])                       # worktree root
from src import pmus_sports_rewards as R

SAMPLES = sys.argv[2]
OUT = sys.argv[3]
# markets of the same event in the same programme (full feed scan, 2 Dec)
M_EVENT = {"crypto_alt_above_day_20261110": 27,
           "kpic_20261116": 5,
           "nba_regular_player_props_live_20261125": 368,
           "nba_regular_player_props_day_of_20261125": 368}
M_PROGRAM = {"crypto_alt_above_day_20261110": 59, "kpic_20261116": 102,
             "nba_regular_player_props_live_20261125": 415,
             "nba_regular_player_props_day_of_20261125": 415}
NOTIONALS = [1, 2, 5, 10, 25]
CLIP = 0.2
RESID_CAP = 1.0


def periods_for(prog, t):
    pm = R.build_program_map({prog["marketSlug"]: prog})
    m = pm.get(prog["marketSlug"])
    if not m:
        return []
    est = R._ts(m.get("eventStartTime"))
    out = []
    for p in m["periods"]:
        paying, secs, basis = R.period_pacing(p, est, t, False)
        out.append(dict(p, paying=paying, period_s=secs, basis=basis))
    return out


def main():
    progs, specs, books = {}, {}, collections.defaultdict(list)
    for line in open(SAMPLES):
        r = json.loads(line)
        if r["kind"] == "programs":
            progs.update(r["progs"])
        elif r["kind"] == "spec":
            specs[r["slug"]] = r["spec"]
        elif r["kind"] == "book" and not r.get("err"):
            books[r["slug"]].append(r)
    res = {}
    for slug, bs in books.items():
        prog = progs.get(slug)
        if not prog or len(bs) < 3:
            continue
        tick = float((specs.get(slug) or {}).get("orderPriceMinTickSize") or 0)
        if tick <= 0:
            continue                                  # never assume a tick
        t_first, t_last = bs[0]["t"], bs[-1]["t"]
        pers = periods_for(prog, t_last)
        for per in pers:
            pid = per["programId"]
            ms = per.get("maxSpread")
            period = {"df": per["df"], "targetSize": per["target"],
                      "maxSpread": ms, "pool_rate_usd_s": 1.0}
            me = M_EVENT.get(pid, 1)
            mp = M_PROGRAM.get(pid, 1)
            secs = per["period_s"] or (3 * 3600 if per["period"] == "live"
                                       else 6 * 3600 if per["period"] == "day_of"
                                       else 86400)
            pool_rate = per["pool"] / secs
            scen = {}
            n_two_sided = n_pays = 0
            comp_b, comp_a, comp_d_b, comp_d_a = [], [], [], []
            touch = []
            for b in bs:
                bk = {"bids": [{"px": p, "qty": q} for p, q in b["bids"]],
                      "offers": [{"px": p, "qty": q} for p, q in b["asks"]]}
                bids, asks = R.book_sides(bk)
                if not bids or not asks:
                    touch.append(None)
                    continue
                n_two_sided += 1
                bb, ba = bids[0][0], asks[0][0]
                touch.append((b["t"], bb, ba))
                # competition only (no own order)
                e0 = R.ladder_quote_estimate(bk, period, [], [], tick, [], [])
                sb = R.ladder_side_score(bids, [], tick, per["df"],
                                         per["target"], True, [])
                sa = R.ladder_side_score(asks, [], tick, per["df"],
                                         per["target"], False, [])
                comp_b.append(sb["total_score"])
                comp_a.append(sa["total_score"])
                comp_d_b.append(sb["in_range_size"])
                comp_d_a.append(sa["in_range_size"])
                yes_px, no_px = bb, round(1.0 - ba, 6)   # join both touches
                sizes = {"$%d" % n: (n / yes_px, n / no_px) for n in NOTIONALS}
                sizes["clip0.2"] = (CLIP, CLIP)
                sizes["resid$1"] = (RESID_CAP / yes_px, RESID_CAP / no_px)
                for name, (qy, qn) in sizes.items():
                    e = R.ladder_quote_estimate(
                        bk, period, [(yes_px, qy)], [(no_px, qn)], tick, [], [])
                    s = scen.setdefault(name, {"share": [], "pays": 0,
                                               "inside": 0})
                    s["share"].append(e["share"])
                    pays = (e["max_spread_ok"] is not False) and (
                        e["bid_share"] > 0 or e["ask_share"] > 0)
                    s["pays"] += bool(pays)
                    s["inside"] += bool(e["bid_inside"] and e["ask_inside"])
                if e0["max_spread_ok"] is not False and (
                        sb["qualifies"] or sa["qualifies"]):
                    n_pays += 1
            n = len(bs)
            # ETH-style inventory model: a touch YES bid is "filled" when the
            # next snapshot's best ask <= our bid or best bid < our bid
            # (level consumed or pulled: UPPER bound on fills); adverse move
            # = our price - mid 5 samples (~225-300 s) later.
            fills, adv = 0, []
            tt = [x for x in touch if x]
            for i in range(len(tt) - 1):
                t0, b0, a0 = tt[i]
                _, b1, a1 = tt[i + 1]
                for side, hit in (("Y", b1 < b0 - 1e-9 or a1 <= b0 + 1e-9),
                                  ("N", a1 > a0 + 1e-9 or b1 >= a0 - 1e-9)):
                    if hit:
                        fills += 1
                        j = min(len(tt) - 1, i + 6)
                        midj = (tt[j][1] + tt[j][2]) / 2.0
                        adv.append((midj - b0) if side == "Y" else (a0 - midj))
            dur_s = max(1.0, t_last - t_first)
            per_sample_s = dur_s / max(1, n - 1)
            out_s = {}
            for name, s in scen.items():
                sh = sum(s["share"]) / n              # zeros for empty books
                rate = pool_rate * sh
                out_s[name] = {
                    "avg_share": sh, "pays_frac": s["pays"] / n,
                    "inside_both_frac": s["inside"] / n,
                    "usd_h_per_market_pool": rate * 3600,
                    "usd_h_event_split": rate * 3600 / me,
                    "usd_h_program_split": rate * 3600 / mp,
                    "usd_period_per_market_pool": rate * secs,
                    "usd_period_event_split": rate * secs / me,
                    "usd_period_program_split": rate * secs / mp}
            res["%s|%s" % (slug, pid)] = {
                "slug": slug, "programId": pid, "period": per["period"],
                "paying_now": per["paying"], "pool": per["pool"],
                "target": per["target"], "df": per["df"], "maxSpread": ms,
                "period_s_assumed": secs, "pool_basis": per["basis"],
                "M_event": me, "M_program": mp, "tick": tick,
                "samples": n, "two_sided_frac": n_two_sided / n,
                "book_pays_frac_without_us": n_pays / n,
                "first": dt.datetime.utcfromtimestamp(t_first).isoformat() + "Z",
                "last": dt.datetime.utcfromtimestamp(t_last).isoformat() + "Z",
                "comp_score_bid_median": st.median(comp_b) if comp_b else None,
                "comp_score_ask_median": st.median(comp_a) if comp_a else None,
                "comp_score_bid_p10_p90": [sorted(comp_b)[len(comp_b)//10], sorted(comp_b)[len(comp_b)*9//10]] if comp_b else None,
                "comp_score_ask_p10_p90": [sorted(comp_a)[len(comp_a)//10], sorted(comp_a)[len(comp_a)*9//10]] if comp_a else None,
                "touch_spread_median": st.median([a - b for _, b, a in tt]) if tt else None,
                "mid_first_last": [(tt[0][1] + tt[0][2]) / 2, (tt[-1][1] + tt[-1][2]) / 2] if tt else None,
                "touch_changes_per_h_upper": fills / dur_s * 3600,
                "adverse_per_contract_mean": (sum(adv) / len(adv)) if adv else None,
                "scenarios": out_s, "label": "MODELED"}
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    for k, v in res.items():
        s = v["scenarios"]
        print(k, v["period"], "paying" if v["paying_now"] else "NOT-paying",
              "n=%d" % v["samples"], "2s=%.2f" % v["two_sided_frac"],
              "bookpays=%.2f" % v["book_pays_frac_without_us"],
              "comp b/a=%s/%s" % (v["comp_score_bid_median"], v["comp_score_ask_median"]),
              "| $10: share %.4f pays %.2f $/h mkt %.4f ev %.5f | resid$1 $/h mkt %.4f ev %.5f"
              % (s["$10"]["avg_share"], s["$10"]["pays_frac"],
                 s["$10"]["usd_h_per_market_pool"], s["$10"]["usd_h_event_split"],
                 s["resid$1"]["usd_h_per_market_pool"], s["resid$1"]["usd_h_event_split"]))


if __name__ == "__main__":
    main()
