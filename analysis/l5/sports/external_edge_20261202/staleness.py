#!/usr/bin/env python3
"""Freshness of the PMUS public gateway book: request time minus the book's
transactTime, at the polls where transactTime advanced (a change we observed).
If the gateway served a cached book, the minimum lag would sit at the cache
age. usage: EE_S=<scratch> python3 staleness.py"""
import collections, datetime, glob, json, os
import ee_lib as L


def ts(x):
    x = x.rstrip("Z")
    a, b = (x.split(".") + ["0"])[:2]
    return datetime.datetime.fromisoformat(a).replace(tzinfo=datetime.timezone.utc).timestamp() + float("0." + b)


rows = collections.defaultdict(list)
for fn in glob.glob(os.path.join(L.S, "eecap", "out", "ee_*.jsonl.gz")):
    for line in L.gz_lines(fn):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("k") == "U" and d.get("utt"):
            rows[d["s"]].append(d)
lags, allg = [], []
for s, v in rows.items():
    v.sort(key=lambda d: d["t"])
    prev = None
    for d in v:
        tt = ts(d["utt"])
        allg.append(d["t"] - tt)
        if prev is not None and tt > prev + 1e-6:
            lags.append(d["t"] - tt)
        prev = tt
lags.sort()
q = lambda xs, p: xs[int(p * (len(xs) - 1))] if xs else None
print("polls with transactTime", len(allg), "advanced", len(lags))
print("lag (s) at advanced polls: min %.2f p01 %.2f p05 %.2f p25 %.2f median %.2f p75 %.2f p95 %.2f" % tuple(
    q(lags, p) for p in (0, .01, .05, .25, .5, .75, .95)))
