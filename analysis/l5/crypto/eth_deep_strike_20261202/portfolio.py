"""Portfolio Monte Carlo: sports-only, crypto-only, combined (MODELED).

ONE calibration path, applied exactly once to every modeled reward:
  event-split estimator (REWARD_SCORING_VALIDATION_20261202 sec. 4) x a
  venue/estimate factor with mean 1/2.6 (backtest median overstatement) and
  log-sd 0.48 dex (backtest MAE), per market or one per day.
The grouping agent's per-programme scenarios ($6.17/day mid) are a
different path and are NOT mixed in; they are quoted separately in the doc.

Payout floor: account x UTC calendar day of period end, all programmes
pooled, $1.00 minimum, no carry-over (REWARD_PAYOUT_GROUPING_20261202).

usage: portfolio.py OUT.json QUAL.json [QUAL.json ...]  (analyze_eth.py
outputs; the crypto day = the mean over the given windows of the best 3
strikes in each window)
"""
import json, random, statistics as st, sys

random.seed(20261202)
OUT, QUALS = sys.argv[1], sys.argv[2:]
N_SIM = 20000
# live TT/ITF per-match MODELED reward at $1/leg, event split, uncalibrated
# (sec. 2 table; pangra-jampik excluded as stale)
TT_UNCAL = [0.57, 0.50, 0.37, 0.29, 0.12, 0.47]
FILLS = (13, 25)          # filled contracts per 40-min match at $1/leg
MARKOUT = (0.016, 0.070)  # adverse markout per filled contract, $
SPORTS_STOP = 3.0         # campaign stop (owner limit)
# sensitivity: the grouping agent's per-market inventory cost (0.5-1.7c
# markout + 27% one-sided residual), $2.2-11.6/day over 26 markets
LOW_COST = (2.2 / 26, 11.6 / 26)
COST = {"low": False}


import math
CAL_MEAN = 1 / 2.6                     # backtest median estimate/venue = 2.6
CAL_SIG = 0.48 * math.log(10)          # backtest MAE 0.48 dex as log-sd
MODE = {"day_factor": None}


def cal():
    """venue/estimate factor, mean 1/2.6, lognormal. Idiosyncratic per
    market by default; with MODE['day_factor'] set, one factor per day."""
    if MODE["day_factor"] is not None:
        return MODE["day_factor"]
    return CAL_MEAN * math.exp(random.gauss(-CAL_SIG ** 2 / 2, CAL_SIG))


def sports_day(n):
    rew = cost = 0.0
    for _ in range(n):
        rew += random.choice(TT_UNCAL) * cal()
        cost += (random.uniform(*LOW_COST) if COST["low"] else
                 random.uniform(*FILLS) * random.uniform(*MARKOUT))
    return rew, cost


QS = [json.load(open(f))["markets"] for f in QUALS]


def crypto_day(scen, k=3):
    """best k strikes by modeled reward in each sampled window (lane
    MAX_MARKETS=3), averaged over windows, each strike re-calibrated."""
    tot = 0.0
    for q in QS:
        vals = sorted((v["scenarios"][scen]["modeled_usd_day_event_split_uncal"]
                       for v in q.values()), reverse=True)[:k]
        tot += sum(x * cal() for x in vals)
    return tot / len(QS)


# expected inventory cost per strike-day, uniform range (doc sec. 4):
#  existing caps: 1 YES contract (EV per fill -0.03..+0.03, adverse fill
#  assumed) + 2 NO contracts at 0.01 (lose ~0.01 each if filled) -> 0..0.03
#  $1/leg: + the 100-contract NO lottery leg, which loses ~$0.90-1.00 when
#  filled. Observed 2 Dec 17:24Z: a 101-contract YES bid at 0.01 on the
#  1860 strike (+11.6%, 4.5 h to fix) was filled in full, one of ~9 resting
#  lottery bids over 30 min. P(filled in a day) taken as 0.05..0.5
CRYPTO_COST = {"existing_clip2_cap$1": (0.0, 0.03),
               "dollar1_per_leg": (0.05, 0.50)}


def run(n_matches, crypto_scen):
    days = []
    for _ in range(N_SIM):
        MODE["day_factor"] = (CAL_MEAN * math.exp(random.gauss(-CAL_SIG ** 2 / 2, CAL_SIG))
                              if SYSTEMATIC else None)
        r_s, c_s = sports_day(n_matches) if n_matches else (0.0, 0.0)
        r_c = crypto_day(crypto_scen) if crypto_scen else 0.0
        c_c = sum(random.uniform(*CRYPTO_COST[crypto_scen]) for _ in range(3)) \
            if crypto_scen else 0.0
        tot = r_s + r_c
        pay = tot if tot >= 1.0 else 0.0
        days.append((tot, pay, c_s + c_c, pay - c_s - c_c))
    tot = [d[0] for d in days]; pay = [d[1] for d in days]
    cost = [d[2] for d in days]; net = [d[3] for d in days]
    srt = sorted(net)
    return {"n_matches": n_matches, "crypto": crypto_scen,
            "modeled_reward_mean": st.mean(tot), "modeled_reward_p10_p50_p90":
                [sorted(tot)[N_SIM // 10], st.median(tot), sorted(tot)[N_SIM * 9 // 10]],
            "payable_mean": st.mean(pay),
            "p_day_total_ge_1": sum(1 for x in tot if x >= 1.0) / N_SIM,
            "inventory_cost_mean": st.mean(cost),
            "net_mean": st.mean(net), "net_p05": srt[N_SIM // 20],
            "net_p95": srt[N_SIM * 19 // 20],
            "p_net_positive": sum(1 for x in net if x > 0) / N_SIM}


res = {"calibration": "event-split estimate x lognormal(mean 1/2.6, sd 0.48 dex) - applied once",
       "runs": []}
for SYSTEMATIC in (False, True):
    for n in (0, 4, 8, 16):
        for c in (None, "existing_clip2_cap$1", "dollar1_per_leg"):
            if n == 0 and c is None:
                continue
            r = run(n, c)
            r["calibration_error"] = "one factor per day" if SYSTEMATIC else "independent per market"
            res["runs"].append(r)
COST["low"] = True
SYSTEMATIC = False
for n in (8, 16):
    r = run(n, "existing_clip2_cap$1")
    r["calibration_error"] = "independent per market"
    r["sports_cost"] = "LOW sensitivity: grouping-agent per-market cost"
    res["runs"].append(r)
json.dump(res, open(OUT, "w"), indent=1)
for r in res["runs"]:
    print(r["calibration_error"][:5], "LOWCOST" if r.get("sports_cost") else "", "matches %2d crypto %-22s reward %.2f [%.2f %.2f %.2f] P(>=1) %.3f payable %.2f cost %.2f net %+.2f [p05 %+.2f p95 %+.2f] P(net>0) %.2f" % (
        r["n_matches"], r["crypto"], r["modeled_reward_mean"], *r["modeled_reward_p10_p50_p90"],
        r["p_day_total_ge_1"], r["payable_mean"], r["inventory_cost_mean"], r["net_mean"],
        r["net_p05"], r["net_p95"], r["p_net_positive"]))
