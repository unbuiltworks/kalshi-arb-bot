"""Paired difference (REPLAY): complete at the first executable taker win-win
minus hold-to-settlement, per contract, market-clustered t.  Also the same for
the conservative maker completion at pair <= 0.96.

    python3 -I scripts/l5_sports_eval/take_vs_hold.py \
        reports/evidence/sports_winwin_20261205/entries.jsonl.gz
"""
import collections
import gzip
import json
import math
import sys

D = collections.defaultdict(lambda: collections.defaultdict(list))
for ln in gzip.open(sys.argv[1], "rt"):
    r = json.loads(ln)
    for H in ("300", "1800", "full"):
        x = r.get("h" + H)
        if x is None:
            continue
        hold = r["settle_val"] - r["k1"]
        take = (1 - x["taker_pair"]) if "taker_t" in x else hold
        m96 = (1 - x["maker0.96_pair"]) if "maker0.96_t" in x else hold
        for sp in (r["sport"], "ALL"):
            k = (r["src"], sp, r["mode"], H)
            D[k][r["slug"]].append((take - hold, m96 - hold))


def t(vals):
    n = len(vals)
    if n < 3:
        return float("nan"), float("nan")
    m = sum(vals) / n
    sd = math.sqrt(sum((v - m) ** 2 for v in vals) / (n - 1))
    return m, (m / (sd / math.sqrt(n)) if sd else float("nan"))


print("src sport mode H markets  take-hold c/ct (t)   maker96-hold c/ct (t)")
for k in sorted(D):
    by = D[k]
    a = [sum(v[0] for v in L) / len(L) for L in by.values()]
    b = [sum(v[1] for v in L) / len(L) for L in by.values()]
    ma, ta = t(a)
    mb, tb = t(b)
    print("%s %s %s %s %d  %+.2f (%.1f)  %+.2f (%.1f)" % (
        k[0], k[1], k[2], k[3], len(by), 100 * ma, ta, 100 * mb, tb))
