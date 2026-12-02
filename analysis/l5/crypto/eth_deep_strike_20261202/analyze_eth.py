"""MODELED reward qualification, queue and touch dynamics for ETH above-day
strikes, from public book samples. Uses the corrected venue scoring in
src/pmus_sports_rewards.py (size-adjusted price = level that reaches Target
Size; Max Spread measured from the midpoint of the two size-adjusted prices).
Nothing here is money.

usage: analyze_eth.py WORKTREE OUT.json SAMPLES...  (jsonl or jsonl.gz; the
2 Dec 15:05-16:38Z scoring sample and/or the ladder_sampler output)
"""
import gzip, json, sys, statistics as st, collections
sys.path.insert(0, sys.argv[1])
from src import pmus_sports_rewards as R

OUT = sys.argv[2]
POOL, M_EVENT, TARGET, DF, MAXSPREAD, TICK = 175.0, 27, 500.0, 0.4, 0.05, 0.01
CALIB = 1 / 2.6          # event-split estimator, backtest median overstatement
PERIOD = {"df": DF, "targetSize": TARGET, "maxSpread": MAXSPREAD,
          "pool_rate_usd_s": 1.0}
# sizes per leg (contracts). YES leg price p_y, NO leg price p_n.
SCEN = {
    # code defaults: RA_CLIP=2 contracts, and the final gate holds a crypto
    # order to the sports per-market one-sided cap ($1) when no crypto cap is set
    "existing_clip2_cap$1": lambda py, pn: (min(2, int(1.0 / py)), min(2, int(1.0 / pn))),
    # 29 Nov Stage A packet values (clip 10, per-market unpaired $7): requested, not code default
    "packet_clip10_cap$7": lambda py, pn: (min(10, int(7.0 / py)), min(10, int(7.0 / pn))),
    # $1 per leg in dollars (scoring-validation basis). NOT admissible under
    # the lane's contract caps (clip 2 / unpaired 4) on a 0.01-0.04 leg
    "dollar1_per_leg": lambda py, pn: (1.0 / py, 1.0 / pn),
}


def load(paths):
    rows = []
    for p in paths:
        f = gzip.open(p, "rt") if p.endswith(".gz") else open(p)
        for line in f:
            r = json.loads(line)
            if r.get("kind") != "book" or r.get("err"):
                continue
            if "strike" in r:
                k = r["strike"]
            elif "eth-above" in r.get("slug", ""):
                k = int(r["slug"].rsplit("-", 1)[1])
            else:
                continue
            rows.append((r["t"], k, r["bids"], r["asks"], r.get("stats") or {},
                         float(r["traded"]) if r.get("traded") else None))
    rows.sort()
    return rows


def main():
    rows = load(sys.argv[3:])
    by = collections.defaultdict(list)
    for r in rows:
        by[r[1]].append(r)
    res = {}
    for k, rs in sorted(by.items()):
        n = len(rs)
        acc = {s: {"share": 0.0, "pays": 0, "yes_c": [], "no_c": []} for s in SCEN}
        book_pays = empty = 0
        q_yes, q_no, sadj_gap, prev, changes, mids = [], [], [], None, 0, []
        for t, _, bids_l, asks_l, stats, traded in rs:
            bk = {"bids": [{"px": p, "qty": q} for p, q in bids_l],
                  "offers": [{"px": p, "qty": q} for p, q in asks_l]}
            bids, asks = R.book_sides(bk)
            touch = (bids[0][0] if bids else None, asks[0][0] if asks else None)
            if prev is not None and touch != prev:
                changes += 1
            prev = touch
            if not bids or not asks:
                empty += 1
                continue
            bb, ba = bids[0][0], asks[0][0]
            mids.append((bb + ba) / 2)
            q_yes.append(bids[0][1]); q_no.append(asks[0][1])
            sb = R.ladder_side_score(bids, [], TICK, DF, TARGET, True, [])
            sa = R.ladder_side_score(asks, [], TICK, DF, TARGET, False, [])
            ok, _ = R.max_spread_check(sb, sa, MAXSPREAD)
            book_pays += bool(ok)
            if sb["size_adj_px"] is not None and sa["size_adj_px"] is not None:
                sadj_gap.append(sa["size_adj_px"] - sb["size_adj_px"])
            py, pn = bb, round(1 - ba, 6)
            for s, fn in SCEN.items():
                qy, qn = fn(py, pn)
                e = R.ladder_quote_estimate(bk, PERIOD, [(py, qy)] if qy > 0 else [],
                                            [(pn, qn)] if qn > 0 else [], TICK, [], [])
                acc[s]["share"] += e["share"]
                acc[s]["pays"] += bool(e["max_spread_ok"]) and e["share"] > 0
                acc[s]["yes_c"].append(qy); acc[s]["no_c"].append(qn)
        dur_h = max(1e-9, (rs[-1][0] - rs[0][0]) / 3600)
        tr = [x[5] for x in rs if x[5] is not None] or \
            [float(x[4]["sharesTraded"]) for x in rs if x[4].get("sharesTraded")]
        sc = {}
        for s, a in acc.items():
            sh = a["share"] / n                    # empty-book snapshots count as 0
            mod = POOL / M_EVENT * sh              # $/day, event split, full day at this share
            sc[s] = {"avg_share": sh, "pays_frac": a["pays"] / n,
                     "yes_contracts_median": st.median(a["yes_c"]) if a["yes_c"] else None,
                     "no_contracts_median": st.median(a["no_c"]) if a["no_c"] else None,
                     "modeled_usd_day_event_split_uncal": mod,
                     "calibrated_usd_day": mod * CALIB}
        res[str(k)] = {
            "strike": k, "snapshots": n, "hours": dur_h,
            "first_t": rs[0][0], "last_t": rs[-1][0],
            "one_side_empty_frac": empty / n,
            "book_qualifies_without_us_frac": book_pays / n,
            "mid_first_last": [mids[0], mids[-1]] if mids else None,
            "queue_at_best_yes_bid_median": st.median(q_yes) if q_yes else None,
            "queue_at_best_yes_offer_median": st.median(q_no) if q_no else None,
            "size_adj_gap_median": st.median(sadj_gap) if sadj_gap else None,
            "touch_changes_per_h": changes / dur_h,
            "traded_contracts": (tr[-1] - tr[0]) if len(tr) > 1 else None,
            "traded_per_h": ((tr[-1] - tr[0]) / dur_h) if len(tr) > 1 else None,
            "lifetime_traded_last": tr[-1] if tr else None,
            "scenarios": sc, "label": "MODELED"}
    json.dump({"calibration": "event split x 1/2.6 (backtest median overstatement), applied once",
               "pool": POOL, "M_event": M_EVENT, "markets": res}, open(OUT, "w"), indent=1)
    for k, v in res.items():
        s = v["scenarios"]
        print("%s n=%3d empty=%.2f bookQ=%.2f qY=%s qN=%s chg/h=%.1f tr/h=%s | ex %.4f/%.2f  pk %.4f/%.2f  $1 %.3f/%.2f (cal $/day / pays)" % (
            k, v["snapshots"], v["one_side_empty_frac"], v["book_qualifies_without_us_frac"],
            v["queue_at_best_yes_bid_median"], v["queue_at_best_yes_offer_median"],
            v["touch_changes_per_h"],
            None if v["traded_per_h"] is None else round(v["traded_per_h"], 2),
            s["existing_clip2_cap$1"]["calibrated_usd_day"], s["existing_clip2_cap$1"]["pays_frac"],
            s["packet_clip10_cap$7"]["calibrated_usd_day"], s["packet_clip10_cap$7"]["pays_frac"],
            s["dollar1_per_leg"]["calibrated_usd_day"], s["dollar1_per_leg"]["pays_frac"]))


if __name__ == "__main__":
    main()
