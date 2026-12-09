"""Per-market / per-sport decomposition: venue-settled trading P&L vs PAID rewards vs markout.

Offline, read-only. Inputs: committed data/sports_evidence (branch data/l5-sports-evidence, 213cc50c3).
Only PAID reward rows count as money; PENDING/SKIPPED shown separately, never netted.
Usage: python3 analysis/l5/sports_economics/market_decomp.py > analysis/l5/sports_economics/market_decomp.json
"""
import csv, glob, gzip, json, os, statistics as st
from collections import defaultdict

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../data/sports_evidence")
CAT = {"tennis": "atp atpdb wta wtadb itfme itfwo utr".split(),
       "table_tennis": "setkamecz setkamemd setkameua wtt".split(),
       "esports": "cs2 dota2".split(),
       "us_major": "nba nfl nhl cfb cbb".split(),
       "soccer_other": "lal sea engnl ligaf acb testcr".split()}
CAT_OF = {s: c for c, ss in CAT.items() for s in ss}


def sport_of(slug):
    return slug.split("-")[1] if slug.startswith("aec-") else slug.split("-")[0]


audit = json.loads(gzip.open(f"{ROOT}/account/account_audit_latest.jsonl.gz").read())
realized = {k: float(v) for k, v in audit["realized_by_market"].items()}

rew = defaultdict(lambda: defaultdict(float))
for r in csv.DictReader(open(f"{ROOT}/account/reward_rows.csv")):
    rew[r["marketSlug"]][r["status"]] += float(r["reward_usd"])

fills = [r for f in sorted(glob.glob(f"{ROOT}/campaigns/*/fills.csv")) for r in csv.DictReader(open(f))]
mk = defaultdict(lambda: defaultdict(list))
for r in fills:
    for h in ("5s", "300s"):
        if r[f"markout_{h}"]:
            mk[r["slug"]][h].append(float(r[f"markout_{h}"]))

pairs = defaultdict(lambda: [0.0, 0.0])  # qty, qty*cost
for f in glob.glob(f"{ROOT}/campaigns/*/markets.csv"):
    for r in csv.DictReader(open(f)):
        if r["completed_pairs"] and r["pair_cost"] and float(r["completed_pairs"]) > 0:
            q = float(r["completed_pairs"])
            pairs[r["slug"]][0] += q
            pairs[r["slug"]][1] += q * float(r["pair_cost"])

slugs = set(realized) | set(rew)
agg = defaultdict(lambda: dict(markets=0, settled=0.0, paid=0.0, pending=0.0, skipped=0.0,
                               net_pos_markets=0, mk5=[], mk300=[], pair_q=0.0, pair_qc=0.0))
for s in sorted(slugs):
    sp = sport_of(s)
    for key in (sp, "cat:" + CAT_OF.get(sp, "other"), "ALL"):
        a = agg[key]
        a["markets"] += 1
        a["settled"] += realized.get(s, 0.0)
        a["paid"] += rew[s]["PAID"]
        a["pending"] += rew[s]["PENDING"]
        a["skipped"] += rew[s]["SKIPPED"]
        a["net_pos_markets"] += (realized.get(s, 0.0) + rew[s]["PAID"]) > 0
        a["mk5"] += mk[s]["5s"]
        a["mk300"] += mk[s]["300s"]
        a["pair_q"] += pairs[s][0]
        a["pair_qc"] += pairs[s][1]


def fmt(a):
    m = lambda x: round(st.mean(x), 4) if x else None
    return dict(markets=a["markets"], settled_usd=round(a["settled"], 4), paid_usd=round(a["paid"], 4),
                net_settled_plus_paid=round(a["settled"] + a["paid"], 4),
                pending_usd_not_money=round(a["pending"], 4), skipped_usd_not_money=round(a["skipped"], 4),
                markets_net_positive=a["net_pos_markets"], markout_5s_mean=m(a["mk5"]),
                markout_300s_mean=m(a["mk300"]), markout_n=len(a["mk300"]), pairs_qty=round(a["pair_q"], 2),
                pair_cost_qty_wtd=round(a["pair_qc"] / a["pair_q"], 4) if a["pair_q"] else None)


out = {k: fmt(v) for k, v in sorted(agg.items(), key=lambda kv: kv[1]["settled"] + kv[1]["paid"])}
print(json.dumps(dict(source_audit_t=audit["t"], audit_walk_ended=audit["walk_ended"],
                      audit_markets=len(realized), reward_rows_markets=len(rew),
                      paid_markets_not_in_audit=sum(1 for s in rew if s not in realized and rew[s]["PAID"]),
                      fills_total=len(fills), by_group=out), indent=1))
