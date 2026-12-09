"""TT / doubles / ITF / UTR reward-programme history and today's competition
(OFFLINE, read-only, MODELED where stated). From the repository root:

    python3 analysis/l5/sports/tt_reward_history_20261202/tt_history.py

Inputs (all in the repository):
  data/pmus/sports_incentives_2026-09-10/live_sports_programs.json.gz   10 Sep recorder
  data/pmus/incentives_2026-11-27/active_programs.json.gz               27 Nov active set
  data/pmus_crypto_rewards_20261129/rewards_page_programmes_20261128.json  28 Nov rewards page
  this dir: today_programmes_20261202.json   /v1/incentives, 2 Dec 17:26Z (public)
  this dir: logged_20261118_tt_shares.json   18 Nov Railway reward_program lines (shares only)
  analysis/l5/sports/reward_grouping_20261202/rows_116.csv              venue reward rows
  analysis/l5/sports/reward_scoring_20261202/book_samples_1505-1638Z.jsonl.gz  2 Dec TT books
Writes timeline.json and competition.json here.
"""
import collections, csv, gzip, json, os, statistics as st, sys
sys.path.insert(0, os.getcwd())
from src import pmus_sports_rewards as R          # noqa: E402

H = os.path.dirname(os.path.abspath(__file__))
FAM = ("table_tennis", "doubles", "itf", "utr", "setka")


def walk(o):
    if isinstance(o, dict):
        if "programId" in o and "rewardPool" in o:
            yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def load(p):
    return json.load(gzip.open(p, "rt") if p.endswith(".gz") else open(p))


SNAPS = [("2026-09-10", "data/pmus/sports_incentives_2026-09-10/live_sports_programs.json.gz"),
         ("2026-11-27", "data/pmus/incentives_2026-11-27/active_programs.json.gz"),
         ("2026-11-28", "data/pmus_crypto_rewards_20261129/rewards_page_programmes_20261128.json")]
tl = collections.defaultdict(dict)
for day, p in SNAPS:
    for tp in walk(load(p)):
        if any(k in tp["programId"] for k in FAM):
            tl[tp["programId"]][day] = dict(pool=tp.get("rewardPool"), target=tp.get("targetSize"),
                                            df=tp.get("discountFactor"), maxSpread=tp.get("maxSpread"),
                                            start=tp.get("start"), end=tp.get("end"),
                                            createdAt=tp.get("createdAt"), period=tp.get("period"))
today = json.load(open(os.path.join(H, "today_programmes_20261202.json")))
for k, vs in today["programmes"].items():
    pid, per = eval(k)                                  # "('id', 'period')" (own file)
    for v in vs:
        pool, tgt, df, ms, start, end, cr, stt = eval(v)
        tl[pid]["2026-12-02"] = dict(pool=pool, target=tgt, df=df, maxSpread=ms, start=start,
                                     end=end, createdAt=cr, period=per, markets_seen=vs[v])
# venue rows (programme parameters the paid rows were attributed to)
rows = list(csv.DictReader(open("analysis/l5/sports/reward_grouping_20261202/rows_116.csv")))
paid = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0, 0.0, set()]))
for r in rows:
    if any(k in r["programId"] for k in FAM):
        a = paid[r["programId"]][(r["utc_period_end_group"], r["status"])]
        a[0] += 1; a[1] += float(r["reward_usd"] or 0); a[2] += float(r["rest_contract_min_approx"] or 0)
        a[3].add((r["pool_usd"], r["target"], r["df"]))
out = {"timeline": tl, "venue_rows": {p: {"%s|%s" % k: dict(rows=v[0], usd=round(v[1], 2),
                                                          rest_contract_min=round(v[2]),
                                                          usd_per_100_contract_min=round(100 * v[1] / v[2], 3) if v[2] else None,
                                                          params=sorted(v[3]))
                                         for k, v in sorted(d.items())} for p, d in paid.items()}}
json.dump(out, open(os.path.join(H, "timeline.json"), "w"), indent=1, default=str)

# competition: 18 Nov logged shares (our ~5-contract quote 3 ticks behind,
# pre-correction scorer) vs 2 Dec books (corrected scorer, same quote)
lg = json.load(open(os.path.join(H, "logged_20261118_tt_shares.json")))
v18 = [s for p in lg["bid_ask_shares"] for s in p]
recs = [json.loads(l) for l in gzip.open("analysis/l5/sports/reward_scoring_20261202/book_samples_1505-1638Z.jsonl.gz", "rt")]
PER = {"df": 0.5, "targetSize": 4800.0, "maxSpread": None, "pool_rate_usd_s": 17 / 10800}
now = {0: [], 3: []}
for r in recs:
    if r["kind"] != "book" or not ("setka" in r["slug"] or "wtt" in r["slug"]) or not r.get("bids") or not r.get("asks"):
        continue
    md = {"bids": [{"px": p, "qty": q} for p, q in r["bids"]], "offers": [{"px": p, "qty": q} for p, q in r["asks"]]}
    bb, ba = max(p for p, q in r["bids"]), min(p for p, q in r["asks"])
    if not bb < ba:
        continue
    for d in (0, 3):
        e = R.ladder_quote_estimate(md, PER, [(round(bb - 0.01 * d, 2), 5.0)], [(round(1 - ba - 0.01 * d, 2), 5.0)], 0.01, [], [])
        now[d] += [e["bid_share"], e["ask_share"]]


def summ(v, d):
    comp = sorted(5 * 0.5 ** d * (1 - s) / s for s in v if s > 0)
    return dict(sides=len(v), mean_share=round(st.mean(v), 4), median_share=round(st.median(v), 5),
                share_gt_half=round(sum(1 for s in v if s > 0.5) / len(v), 3),
                zero_share=round(sum(1 for s in v if s == 0) / len(v), 3),
                implied_competing_score_median=round(st.median(comp), 1) if comp else None)


cmp_ = {"2026-11-18_logged_depth3": summ(v18, 3), "2026-12-02_books_depth3": summ(now[3], 3),
        "2026-12-02_books_touch": summ(now[0], 0),
        "label": "MODELED shares of a 5-contract YES+NO quote (TT live 17 / 4800 / 0.5, no maxSpread). "
                 "18 Nov: the bot's own logged estimate (pre-correction scorer, markets it selected); "
                 "2 Dec: corrected scorer on sampled books (5 live markets)."}
json.dump(cmp_, open(os.path.join(H, "competition.json"), "w"), indent=1)
print(json.dumps(cmp_, indent=1))
