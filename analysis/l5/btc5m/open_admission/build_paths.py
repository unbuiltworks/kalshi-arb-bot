"""Build paths.json: per-window recorded top-of-book paths (UP terms) with touch sizes and a settlement outcome.

PUBLIC MARKET DATA ONLY (bid, ask, touch sizes, outcome). No order ids, fills, balances or account data are kept.
Sources (scratchpad, read-only):
  LIVE150   econ/steps/<w>.jsonl: lane STEP lines of 150 armed windows 2026-12-12 19:35Z..12-14 19:15Z (~5.3 s,
            authenticated-socket touch sizes); outcome = public settlement recorder (econ/outcomes.json).
  DEC0405   oa/data/btc5m_book_series.jsonl.gz (dev/l5-btc5m-replay-parity): 112 windows 2026-12-04/05, ~5-8 s;
            outcome = Friday venue settlement (friday_reference settlement.csv) where present, else a PROXY
            (last recorded UP mid; flagged outcome_src=LAST_MID_PROXY).
  MHLIVE    oa/mh_live_0210z.json: the 5 logged windows of maker-hybrid campaign btc5m-mhfb-20261215-0210z
            (lane 455e6e7f); outcome = last mid / terminal book (the two Win-Win windows settle the same either way).
Usage: python3 build_paths.py <scratchpad dir> <out json>"""
import collections
import csv
import gzip
import json
import os
import sys

SP = sys.argv[1]
OUT = sys.argv[2]


def f(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v


def outcome_from_path(rows):
    for t, b, a, _bs, _as in reversed(rows):
        if b is None and a is not None and a <= 0.02:
            return "DOWN"
        if a is None and b is not None and b >= 0.98:
            return "UP"
        if b is not None and a is not None:
            return "UP" if (b + a) / 2 > 0.5 else "DOWN"
    return None


def clean(rows):
    rows = sorted(rows)
    return [r for r in rows if r[1] is not None and r[2] is not None and 0 < r[1] < r[2] < 1]


out = {}
oc = json.load(open(os.path.join(SP, "econ", "outcomes.json")))
for fn in sorted(os.listdir(os.path.join(SP, "econ", "steps"))):
    w = fn[:-6]
    rows = []
    for line in open(os.path.join(SP, "econ", "steps", fn)):
        j = json.loads(line)
        rows.append([round(float(j["t"]), 2), f(j.get("bid")), f(j.get("ask")), f(j.get("bsz")), f(j.get("asz"))])
    p = clean(rows)
    if w in oc and len(p) >= 15:
        out["L:" + w] = {"set": "LIVE150", "outcome": oc[w], "outcome_src": "SETTLEMENT_RECORDER", "path": p}

fri = {}
fp = os.path.join(SP, "fri", "analysis", "l5", "btc5m", "friday_reference", "data", "settlement.csv")
for r in csv.DictReader(open(fp)):
    fri[r["market"][-16:]] = r["winner"]
by = collections.defaultdict(list)
for line in gzip.open(os.path.join(SP, "oa", "data", "btc5m_book_series.jsonl.gz")):
    j = json.loads(line)
    by[j["market"][-16:]].append([round(float(j["t"]), 2), f(j.get("bid")), f(j.get("ask")),
                                  f(j.get("bid_shares")), f(j.get("ask_shares"))])
for w, rows in sorted(by.items()):
    p = clean(rows)
    if len(p) < 15:
        continue
    if w in fri:
        o, src = fri[w], "VENUE_SETTLEMENT"
    else:
        o, src = outcome_from_path(sorted(rows)), "LAST_MID_PROXY"
    out["C:" + w] = {"set": "DEC0405", "outcome": o, "outcome_src": src, "path": p}

mh = json.load(open(os.path.join(SP, "oa", "mh_live_0210z.json")))
for w, r in sorted(mh.items()):
    rows = [[x[0], f(x[1]), f(x[2]), f(x[3]), f(x[4])] for x in r["path"]]
    out["M:" + w] = {"set": "MHLIVE", "outcome": outcome_from_path(rows), "outcome_src": "LAST_MID_PROXY",
                     "path": clean(rows)}
json.dump(out, open(OUT, "w"), separators=(",", ":"), sort_keys=True)
c = collections.Counter((v["set"], v["outcome_src"]) for v in out.values())
print(len(out), dict(c))
