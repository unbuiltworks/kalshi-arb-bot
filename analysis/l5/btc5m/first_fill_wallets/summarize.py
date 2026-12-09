"""Data-availability summary of capped wallet pulls (public data only).

usage: summarize.py <scratch_dir> <out.json>
Counts BTC 5m up/down ("btc-updown-5m-<start>") windows per wallet. A window
counts as COMPLETE only if its start is after the oldest row pulled + 0 and
before the newest row - 600s (so its trades are not cut by the page cap).
"""
import collections
import datetime as dt
import glob
import json
import os
import sys

PFX = "btc-updown-5m-"


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def main():
    d, out = sys.argv[1], sys.argv[2]
    res = {}
    for f in sorted(glob.glob(os.path.join(d, "*.jsonl"))):
        name = os.path.basename(f)[:-6]
        rows = [json.loads(x) for x in open(f)]
        if not rows:
            res[name] = {"rows": 0}
            continue
        ts = [r["timestamp"] for r in rows]
        lo, hi = min(ts), max(ts)
        trades = [r for r in rows if r["type"] == "TRADE"]
        slugs = collections.Counter((r.get("slug") or "").rsplit("-", 1)[0]
                                    for r in trades)
        b5 = [r for r in trades if (r.get("slug") or "").startswith(PFX)]
        wins = collections.Counter(r["slug"] for r in b5)
        complete = [s for s in wins
                    if lo < int(s[len(PFX):]) and int(s[len(PFX):]) + 600 < hi]
        res[name] = {
            "rows_pulled": len(rows), "trades": len(trades),
            "oldest": iso(lo), "newest": iso(hi),
            "btc5m_trades": len(b5), "btc5m_buys": sum(r["side"] == "BUY" for r in b5),
            "btc5m_sells": sum(r["side"] == "SELL" for r in b5),
            "btc5m_windows": len(wins), "btc5m_windows_complete": len(complete),
            "btc5m_trade_share": round(len(b5) / max(1, len(trades)), 3),
            "top_market_families": slugs.most_common(4),
        }
    json.dump(res, open(out, "w"), indent=1)
    for k, v in res.items():
        print(k, {x: v.get(x) for x in ("oldest", "newest", "trades", "btc5m_trades",
                                         "btc5m_windows_complete", "btc5m_trade_share")},
              v.get("top_market_families", [])[:3])


if __name__ == "__main__":
    main()
