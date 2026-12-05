"""5-minute-block analogue of the BTC5m window-level win-win rate (REPLAY).

A (market, 5-minute block) counts once if any grid entry started in it (a
taker entry, or a maker entry filled on a trade-through) met an executable
taker win-win within 300 s of its fill.  BTC5m's 88/106 is a LIVE,
multi-order, window-level figure, so this is an analogue, not a like-for-like.

    python3 -I scripts/l5_sports_eval/window_level.py \
        reports/evidence/sports_winwin_20261205/entries.jsonl.gz
"""
import collections
import gzip
import json
import sys

g = collections.defaultdict(lambda: [False, False])
sp = {}
for ln in gzip.open(sys.argv[1], "rt"):
    r = json.loads(ln)
    if r["src"] != "tape" or r.get("h300") is None:
        continue
    k = (r["slug"], int(r["t_entry"] // 300), r["mode"])
    sp[k] = r["sport"]
    g[k][0] = True
    g[k][1] = g[k][1] or "taker_t" in r["h300"]
agg = collections.defaultdict(lambda: [0, 0])
for k, (_, ww) in g.items():
    for key in ((sp[k], k[2]), ("ALL", k[2])):
        agg[key][0] += 1
        agg[key][1] += ww
print("sport mode blocks share_with_exec_taker_ww_within_300s")
for k, v in sorted(agg.items()):
    print(k[0], k[1], v[0], round(v[1] / v[0], 3))
