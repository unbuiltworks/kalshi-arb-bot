"""OFFLINE REPLAY (not realized): category unpaired caps / adaptive inventory
over the committed sports fills. Issue #251.

Inputs: data/sports_evidence campaigns/*/fills.csv (211 venue-reported fills,
69 markets, all with settle_px_yes in markets.csv). For every arm the fill
sequence of each market is re-walked through src/l5_sports_unpaired_caps
(policy.allowed_add on the arm's OWN inventory); a fill the policy would not
have placed is dropped or shrunk. Per-market P&L = sum qty * (payout - px)
at the venue settlement price (maker fills, fee 0 as booked).

Strong assumptions (read before quoting any number):
  * dropping a fill does not change later fills/prices (no path effects);
  * suppressed quotes earn no reward and change nothing else;
  * adaptive tightening feeds the ledger with an arm's residual P&L of
    markets whose LAST fill precedes the current market's FIRST fill
    (settlement time is not in the data; this is a proxy).
CIs: paired percentile bootstrap over markets (10,000 resamples, seed 7).
Usage: python3 analysis/l5/sports_economics/unpaired_caps_replay.py > .../unpaired_caps_replay.json
"""
import csv, glob, json, os, random, sys
from collections import defaultdict
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "../../..")
sys.path.insert(0, REPO)
from src import l5_sports_unpaired_caps as U  # noqa: E402

ROOT = os.path.join(REPO, "data/sports_evidence")
settle = {}
for f in glob.glob(f"{ROOT}/campaigns/*/markets.csv"):
    for r in csv.DictReader(open(f)):
        if r["settle_px_yes"]:
            settle[r["slug"]] = D(r["settle_px_yes"])
fills = sorted((r for f in glob.glob(f"{ROOT}/campaigns/*/fills.csv")
                for r in csv.DictReader(open(f)) if r["slug"] in settle),
               key=lambda r: r["t"])
by_mkt = defaultdict(list)
for r in fills:
    by_mkt[r["slug"]].append(r)
order = sorted(by_mkt, key=lambda s: by_mkt[s][0]["t"])


def pnl(pos, cost, sy):
    pay = pos["YES"] * sy + pos["NO"] * (1 - sy)
    m = min(pos["YES"], pos["NO"])
    tot = pay - cost["YES"] - cost["NO"]
    # matched part: m pairs at each side's average cost
    avg = {k: (cost[k] / pos[k] if pos[k] else D(0)) for k in pos}
    matched = m - m * (avg["YES"] + avg["NO"])
    return tot, matched, tot - matched


def run(policy):
    res, done = {}, []
    for s in order:
        if policy is not None and policy.adaptive:
            t0 = by_mkt[s][0]["t"]
            for s2 in [x for x in done if by_mkt[x][-1]["t"] < t0]:
                policy.ledger.record_settled_residual(U.sport_of(s2), res[s2]["residual"])
                done.remove(s2)
        pos, cost = {"YES": D(0), "NO": D(0)}, {"YES": D(0), "NO": D(0)}
        kept = 0
        for r in by_mkt[s]:
            q, px = D(r["qty"]), D(r["px"])
            if policy is not None:
                q, _ = policy.allowed_add(U.sport_of(s), pos, cost, r["side"], px, q)
            if q > 0:
                pos[r["side"]] += q
                cost[r["side"]] += q * px
                kept += 1
        t, m, rr = pnl(pos, cost, settle[s])
        res[s] = dict(total=t, matched=m, residual=rr, fills_kept=kept,
                      unpaired=abs(pos["YES"] - pos["NO"]))
        done.append(s)
    return res


def boot(deltas, n=10000, seed=7):
    rnd, k = random.Random(seed), len(deltas)
    xs = sorted(sum(deltas[rnd.randrange(k)] for _ in range(k)) for _ in range(n))
    return [round(xs[int(.025 * n)], 2), round(xs[int(.975 * n)], 2)]


def summ(res, base):
    tot = [float(res[s]["total"]) for s in order]
    d = [float(res[s]["total"] - base[s]["total"]) for s in order]
    worst10 = sorted(tot)[:10]
    cats = defaultdict(float)
    for s in order:
        cats[U.category_of(U.sport_of(s))] += float(res[s]["total"])
    return dict(total_usd=round(sum(tot), 2),
                matched_usd=round(sum(float(res[s]["matched"]) for s in order), 2),
                residual_usd=round(sum(float(res[s]["residual"]) for s in order), 2),
                negative_markets_sum_usd=round(sum(x for x in tot if x < 0), 2),
                worst10_sum_usd=round(sum(worst10), 2),
                fills_kept=sum(res[s]["fills_kept"] for s in order),
                delta_vs_baseline_usd=round(sum(d), 2),
                delta_ci95_bootstrap=boot(d),
                markets_changed=sum(1 for x in d if abs(x) > 1e-9),
                by_category_usd={k: round(v, 2) for k, v in sorted(cats.items())})


ON = {U.FLAG_CAPS: "1"}
ARMS = {
    "baseline_all_fills": None,
    "static_category_caps": lambda: U.policy_from_env(ON),
    "static_caps_plus_adaptive": lambda: U.policy_from_env({**ON, U.FLAG_ADAPTIVE: "1"}),
    # sensitivity: same caps for every sport (no category exclusions)
    "uniform_default_cap_only": lambda: U.UnpairedPolicy(
        caps={"default": U.parse_caps(None)["default"]}),
    "uniform_default_cap_plus_adaptive": lambda: U.UnpairedPolicy(
        caps={"default": U.parse_caps(None)["default"]}, adaptive=True),
}
base = run(None)
out = dict(label="OFFLINE REPLAY over venue-reported fills at venue settlement prices; "
                 "NOT realized, NOT a profit rule; caps derived in-sample from the same data",
           markets=len(order), fills=len(fills),
           arms={k: summ(run(v() if v else None), base) for k, v in ARMS.items()})
print(json.dumps(out, indent=1))
