"""CONSERVATIVE per-UTC-day forecast for a one-market-at-a-time campaign at
$1 per order (MODELLED; never realized). Inputs: eligible_markets.json (the
fresh public read), the live-sample reward per match at $1 per leg and the
inventory cost per match (REWARD_SCORING_VALIDATION_20261202.md s.0, both
UNCALIBRATED), the history-anchored ATP/WTA figure (REWARD_PAYOUT_GROUPING
s.7, per-programme calibrated, so its calibration is divided out first).

ONE calibration method, applied exactly once: raw estimator x CAL (0.43,
src/pmus_reward_campaign.CAL). The per-programme calibrations are not
stacked on it (asserted below). The day law is
src/pmus_reward_campaign.day_dist (lognormal, calibration-IQR log-sd).

    python3 analysis/l5/sports/reward_campaign_20261202/forecast.py
"""
import json
import os
import sys
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.getcwd())
from src import pmus_reward_campaign as RC  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
import gzip
D = json.load(gzip.open(os.path.join(HERE, "eligible_markets.json.gz")))

#: RAW (uncalibrated) reward per match at $1 per leg (live sample 2 Dec,
#: event split): live table tennis / ITF $0.12 .. $0.57
RAW_TT_ITF = (0.12, 0.57)
#: ATP/WTA live, per market per day at $1: 0.34 / 6 markets, calibrated
#: with the programme median 1.94 -> raw = 0.34 / 6 / 1.94
RAW_ATP = (0.14 / 6 / 1.94, 1.4 / 6 / 1.94)
#: inventory cost per match at $1 per leg (markouts -1.6..-7c, 5-7.4
#: filled contracts per resting contract-hour; residual ~29c/contract)
INV = (0.22, 1.75)
#: sequential capacity, one market at a time (typical match lengths and
#: ~16 h of play per UTC day); a CAP, the slate may give fewer
SEQ = {"itf": 10, "atp_wta": 6, "table_tennis": 30}
#: which families the engine can quote LIVE today (independent fair):
#: ITF via Kalshi (PMUS_RN1_REWARD_LED_FAIR=1, unverified live), ATP via
#: intl name match + Kalshi, WTA via intl name match; table tennis,
#: doubles, UTR and esports: no usable live fair (fail closed)
QUOTABLE = {"itf", "atp_wta"}


def fam(lg):
    if lg in ("itfme", "itfwo"):
        return "itf"
    if lg in ("atp", "wta"):
        return "atp_wta"
    if lg.startswith("setka") or lg == "wtt":
        return "table_tennis"
    return None


def day_of(r):
    s = r.get("eventStartTime") or r.get("event_start") or ""
    try:
        return datetime.fromisoformat(
            str(s).replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def main():
    cnt = Counter()
    for r in D["rows"]:
        f = fam(r["league"])
        if f and any(p["period"] == "live" for p in r["periods"]):
            cnt[(day_of(r), f)] += 1
    assert RC.CAL_METHOD == "raw_estimator_event_split_x_cal_once"
    out = {"read_at": D["read_at"], "calibration": RC.CAL,
           "calibration_method": RC.CAL_METHOD, "days": {}}
    for day in sorted({d for d, _f in cnt if d}):
        res = {}
        for label, fams in (("quotable_now", QUOTABLE),
                            ("if_table_tennis_had_a_fair",
                             QUOTABLE | {"table_tennis"})):
            n_tot, items_lo, items_hi = 0, [], []
            inv_lo = inv_hi = 0.0
            for f in sorted(fams):
                n = min(cnt.get((day, f), 0), SEQ[f])
                n_tot += n
                raw = RAW_ATP if f == "atp_wta" else RAW_TT_ITF
                sg = RC.sigma_for({"itf": "aec-itfme-a-b-x",
                                   "atp_wta": "aec-atp-a-b-x",
                                   "table_tennis": "aec-setkameua-a-b-x"}[f],
                                  "live")[0]
                # calibration applied ONCE here, nowhere else
                items_lo += [(raw[0] * RC.CAL, sg)] * n
                items_hi += [(raw[1] * RC.CAL, sg)] * n
                inv_lo += n * INV[0]
                inv_hi += n * INV[1]
            lo, hi = RC.day_dist(items_lo), RC.day_dist(items_hi)
            res[label] = {
                "markets_sequential": n_tot,
                "modelled_reward_usd": [lo["modelled_usd"],
                                        hi["modelled_usd"]],
                "p_clear_1usd": [lo["p_clear"], hi["p_clear"]],
                "payable_conservative_usd": [lo["e_payable_usd"],
                                             hi["e_payable_usd"]],
                "inventory_cost_usd": [round(inv_lo, 2), round(inv_hi, 2)],
                "net_modelled_usd": [round(lo["e_payable_usd"] - inv_hi, 2),
                                     round(hi["e_payable_usd"] - inv_lo,
                                           2)]}
        out["days"][day] = {"live_programme_markets": {
            f: cnt.get((day, f), 0) for f in SEQ}, **res}
    json.dump(out, open(os.path.join(HERE, "forecast.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
