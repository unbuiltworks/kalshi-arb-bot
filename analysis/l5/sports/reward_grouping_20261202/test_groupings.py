"""Re-run the payout-grouping tests on rows_116.csv (read-only, no network).

    python3 analysis/l5/sports/reward_grouping_20261202/test_groupings.py

A grouping predicts PAID for a row iff the summed reward of the row's group
is >= $1.00. Reports how many PAID/SKIPPED rows each grouping misexplains.
"""
import collections
import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
L = [r for r in csv.DictReader(open(os.path.join(HERE, "rows_116.csv")))
     if r["status"] in ("PAID", "SKIPPED")]
for r in L:
    r["usd"] = float(r["reward_usd"])
    r["n"] = int(r["n_orders"] or 0)


def fam(r):
    return r["marketSlug"].split("-")[1]


def prog(r):
    return r["programId"].replace("_live", "").replace("_day_of", "") \
        .replace("_dayof", "").replace("_pre_game", "")


def end_utc(r):          # day_of ends at event start, live at market end
    e = r["event_start"] if r["period"] == "day_of" else r["market_end"]
    return e[:10]


def batch(r):            # the venue's observed resolution batches
    d = r["date_et"]
    return ("A" if d <= "2026-11-16" else "B" if d <= "2026-11-18"
            else "C" if d <= "2026-11-22" else "D")


G = {
    "per row (market x ET date)": lambda r: (r["marketSlug"], r["date_et"]),
    "per market (lifetime)": lambda r: r["marketSlug"],
    "account x ET date": lambda r: r["date_et"],
    "programme x ET date": lambda r: (prog(r), r["date_et"]),
    "programme x period x ET date":
        lambda r: (prog(r), r["period"], r["date_et"]),
    "programme x UTC period-end date": lambda r: (prog(r), end_utc(r)),
    "account x payout batch": batch,
    "programme x payout batch": lambda r: (prog(r), batch(r)),
    "account x UTC period-end date": end_utc,
}
OUT = {}
for name, f in G.items():
    g = collections.defaultdict(float)
    for r in L:
        g[f(r)] += r["usd"]
    bad = [r for r in L if (g[f(r)] >= 0.995) != (r["status"] == "PAID")]
    print("%-34s groups=%3d misexplained=%3d/%d" % (name, len(g), len(bad),
                                                    len(L)))
    OUT[name] = {"groups": len(g), "misexplained": len(bad),
                 "misexplained_rows": [
                     [r["date_et"], r["marketSlug"], r["usd"], r["status"],
                      round(g[f(r)], 2)] for r in bad]}


def carry(keyf):         # sub-$1 amounts accumulate until the total >= $1
    acc, pend, pred = collections.defaultdict(float), \
        collections.defaultdict(list), {}
    for r in sorted(L, key=lambda r: (end_utc(r), r["marketSlug"])):
        k = keyf(r)
        acc[k] += r["usd"]
        pend[k].append(r)
        if acc[k] >= 0.995:
            for x in pend[k]:
                pred[id(x)] = "PAID"
            acc[k], pend[k] = 0.0, []
    for k in pend:
        for x in pend[k]:
            pred[id(x)] = "SKIPPED"
    return [[r["date_et"], r["marketSlug"], r["usd"], r["status"]]
            for r in L if pred[id(r)] != r["status"]]


for name, kf in (("account carry-over", lambda r: "acct"),
                 ("programme carry-over", prog)):
    bad = carry(kf)
    OUT[name] = {"misexplained": len(bad), "misexplained_rows": bad}
    print("%-34s misexplained=%3d/%d" % (name, len(bad), len(L)))
json.dump(OUT, open(os.path.join(HERE, "grouping_tests.json"), "w"),
          indent=1)
