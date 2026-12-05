#!/usr/bin/env python3
"""Backtest the EXPECTED-reward allocation model (src/pmus_reward_allocation)
against our own venue reward rows (5 Dec 2026). Read-only, offline.

    python3 scripts/l5_sports_eval/reward_allocation_backtest.py [OUT_DIR]

Inputs (all in the repository):
  * analysis/l5/sports/reward_grouping_20261202/rows_116.csv -- every
    bot-era venue /v1/incentives/earnings row (PAID / SKIPPED / PENDING),
    with our resting contract-minutes per market (``rest_contract_min_
    approx``), mean order size and the market's start / end.
  * reports/evidence/pmus_reward_allocation_20261205/
    railway_reward_program_est_20261114_18.jsonl.gz -- the sports bot's own
    ``reward_program`` log lines (Railway get-logs, read-only), 14-18 Nov:
    one public-book read per quoted market about every 60 s with the
    venue-rule share of a REWARD_QTY probe at each touch, the touch, and the
    ladder price we were quoting. These are the TIME-ALIGNED competition.

Model per venue row (market x ET date):
  per sample i, side s: competing walk score C = q_probe (1/share - 1)
  (venue-rule inversion of the logged share); our score = DF^k x Q with k the
  ticks our quote sat behind the touch and Q our mean order size; our share
  x = ours / (C + ours). Variants: ``upper`` (our resting order was already
  inside C: x = ours / max(C, ours)); ``lower`` (an order behind the touch
  is outside the walk whenever C >= Target Size, x = 0).
  EXPECTED = per-side budget x our order-seconds x mean_i x_i, per-side
  budget = pool / period seconds / markets sharing / 2.
  Period seconds: ACTUAL (market end - event start) vs the bot's assumed
  10,800 s. Sharing: market (1), event (single-market events here: 1),
  program (programme markets the bot itself saw paying within +-15 min:
  a LOWER bound of the count, so an UPPER bound of the program split).

Compared with the venue's COMPUTED amount (PAID or SKIPPED); only PAID is
money. Nothing here is realized.
"""
import csv
import gzip
import json
import math
import os
import sys
from collections import defaultdict
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", ".."))
from src import pmus_reward_allocation as RA  # noqa: E402

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
EV = os.path.join(REPO, "reports/evidence/pmus_reward_allocation_20261205")
ROWS = os.path.join(REPO, "analysis/l5/sports/reward_grouping_20261202/"
                          "rows_116.csv")
SAMPLES = os.path.join(EV, "railway_reward_program_est_20261114_18.jsonl.gz")
DF = {"esports_moneyline_live_20261008": 0.4,      # inferred (rows_116)
      "atp_wta_moneyline_live_20261018": 0.3,
      "table_tennis_moneyline_live_20261018": 0.5,
      "doubles_moneyline_live_20261018": 0.3,
      "itf_ml_live_20261018": 0.5,
      "utr_moneyline_live_20261008": 0.3}
TICK = 0.01
BOT_PERIOD_S = 10800.0
CONCURRENCY_WINDOW_S = 900.0


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def load_samples():
    by = defaultdict(list)
    for ln in gzip.open(SAMPLES, "rt"):
        d = json.loads(ln)
        d["_t"] = ts(d["t"]).timestamp()
        by[d["slug"]].append(d)
    for v in by.values():
        v.sort(key=lambda d: d["_t"])
    return by


def program_concurrency(samples_by_slug):
    """{(slug, t): markets of the same programme the bot saw within +-15
    min} -- markets the bot did not read are missing, so this undercounts."""
    by_prog = defaultdict(list)
    for slug, ss in samples_by_slug.items():
        for d in ss:
            by_prog[d["program_id"]].append((d["_t"], slug))
    out = {}
    for slug, ss in samples_by_slug.items():
        for d in ss:
            peers = {s for t, s in by_prog[d["program_id"]]
                     if abs(t - d["_t"]) <= CONCURRENCY_WINDOW_S}
            out[(slug, d["t"])] = max(1, len(peers))
    return out


def ticks_behind(d):
    """(k_bid, k_ask) of our quote behind each touch, from the logged ladder
    price; None when no quote was priced in that sample."""
    q = d.get("quote") or {}
    try:
        bid, ask = float(d["bid"]), float(d["ask"])
    except (TypeError, ValueError, KeyError):
        return None
    try:
        y, n = float(q["YES"]), float(q["NO"])
    except (TypeError, ValueError, KeyError):
        return None
    kb = max(0, int(round((bid - y) / TICK)))
    ka = max(0, int(round(((1.0 - n) - ask) / TICK)))
    return kb, ka


def side_share(share_logged, k, df, q_own, q_probe, target, variant):
    comp = RA.competing_from_logged_share(share_logged, q_probe)
    if comp is None:
        return 0.0                         # side did not qualify
    own = (df ** k) * q_own
    if variant == "lower" and k > 0 and comp >= target:
        return 0.0                         # possibly outside the walk
    return RA.own_share_given_competing(own, comp,
                                        own_already_counted=(variant ==
                                                             "upper"))


def forecast_row(r, ss, conc, q_probe, variant, period_mode, sharing):
    quoted = [d for d in ss if ticks_behind(d) is not None]
    if not quoted:
        return None
    prog = quoted[0]["program_id"]
    df = DF.get(prog)
    if df is None:
        return None
    q_own = float(r["mean_qty"] or 1.0)
    rest_cmin = float(r["rest_contract_min_approx"] or 0.0)
    if rest_cmin <= 0:
        return None
    order_s = rest_cmin * 60.0 / q_own
    if period_mode == "actual":
        per = RA.period_seconds("live", ts(r["event_start"]),
                                ts(r["market_end"]))
    else:
        per = BOT_PERIOD_S
    if not per:
        return None
    pool = float(quoted[0]["pool"])
    target = float(quoted[0]["targetSize"])
    terms = RA.ProgramTerms(prog, pool, per, df, target, None, TICK, "live")
    xs = []
    for d in quoted:
        kb, ka = ticks_behind(d)
        xb = side_share(d.get("bid_share"), kb, df, q_own, q_probe, target,
                        variant)
        xa = side_share(d.get("ask_share"), ka, df, q_own, q_probe, target,
                        variant)
        n = conc[(r["marketSlug"], d["t"])] if sharing == "program" else 1
        xs.append(0.5 * (xb + xa) / n)
    x = sum(xs) / len(xs)
    usd = RA.budget_per_side_second(terms, 1) * order_s * x
    return {"forecast_usd": usd, "samples": len(quoted), "period_s": per,
            "order_s": order_s, "mean_share": x, "program_id": prog,
            "pool": pool}


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else EV
    os.makedirs(out_dir, exist_ok=True)
    rows = list(csv.DictReader(open(ROWS)))
    ss = load_samples()
    conc = program_concurrency(ss)
    variants = [("central", "actual", "market", 10.0),
                ("lower", "actual", "market", 10.0),
                ("upper", "actual", "market", 10.0),
                ("central", "bot3h", "market", 10.0),
                ("central", "actual", "program", 10.0),
                ("central", "actual", "market", 5.0)]
    per_row = []
    summary = {}
    for var, pm, sh, qp in variants:
        name = "%s|%s|%s|q%g" % (var, pm, sh, qp)
        res = []
        for r in rows:
            if r["status"] not in ("PAID", "SKIPPED"):
                continue
            f = forecast_row(r, ss.get(r["marketSlug"], []), conc, qp, var,
                             pm, sh)
            if f is None:
                continue
            day = r["utc_period_end_group"]
            rec = {"variant": name, "slug": r["marketSlug"],
                   "date_et": r["date_et"], "utc_end_day": day,
                   "status": r["status"],
                   "venue_usd": float(r["reward_usd"]),
                   "cluster": r["marketSlug"], "day": day, **f}
            res.append(rec)
        cmp_ = RA.compare_to_venue(res)
        boot = RA.cluster_bootstrap_ratio(res, n_boot=4000, seed=11)
        boot_day = RA.cluster_bootstrap_ratio(res, n_boot=4000, seed=11,
                                              cluster_key="day")
        grp = RA.payable_by_period_end_day(
            [{"usd": x["forecast_usd"], "period_end": x["utc_end_day"]}
             for x in res])
        venue_days = defaultdict(float)
        for x in res:
            venue_days[x["utc_end_day"]] += x["venue_usd"]
        summary[name] = {**cmp_, "boot_market": boot, "boot_day": boot_day,
                         "day_groups_forecast": grp["days"],
                         "day_groups_venue_rows_covered": dict(venue_days)}
        per_row.extend(res)
    # coverage: venue rows not forecastable time-aligned
    have = {x["slug"] for x in per_row if x["variant"].startswith(
        "central|actual|market|q10")}
    miss = [r for r in rows if r["status"] in ("PAID", "SKIPPED")
            and r["marketSlug"] not in have]
    summary["coverage"] = {
        "rows_final": sum(1 for r in rows if r["status"] in ("PAID",
                                                             "SKIPPED")),
        "rows_forecast": len(have),
        "usd_forecast_rows": sum(float(r["reward_usd"]) for r in rows
                                 if r["marketSlug"] in have),
        "rows_missing": len(miss),
        "usd_missing": sum(float(r["reward_usd"]) for r in miss),
        "missing_by_reason": {
            "no_time_aligned_book_log (25 Nov onward the bot logged no "
            "share line)": sum(1 for r in miss if r["date_et"] > "2026-11-18"),
            "no_sample_or_no_programme_terms (14-18 Nov)":
                sum(1 for r in miss if r["date_et"] <= "2026-11-18")}}
    with open(os.path.join(out_dir, "backtest_rows.csv"), "w",
              newline="") as fh:
        keys = ["variant", "slug", "date_et", "utc_end_day", "status",
                "venue_usd", "forecast_usd", "samples", "period_s",
                "order_s", "mean_share", "program_id", "pool"]
        w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for x in per_row:
            w.writerow(x)
    json.dump(summary, open(os.path.join(out_dir, "backtest_summary.json"),
                            "w"), indent=1, default=str)
    for k, v in summary.items():
        if k == "coverage":
            print(k, json.dumps(v))
            continue
        print("%-34s n=%d F=%.2f V=%.2f ratio=%.3f [%s,%s] med_log=%.2f "
              "mae=%.2f w2=%.2f w3=%.2f" % (
                  k, v["rows"], v["forecast_usd"], v["venue_computed_usd"],
                  v["aggregate_ratio"] or float("nan"),
                  "%.3f" % v["boot_market"]["lo90"],
                  "%.3f" % v["boot_market"]["hi90"],
                  v["log10_ratio_median"], v["median_abs_log10_error"],
                  v["within_2x"], v["within_3x"]))


if __name__ == "__main__":
    main()
