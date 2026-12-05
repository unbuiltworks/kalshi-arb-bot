#!/usr/bin/env python3
"""Adapter: PMUS recorder touch tape -> rn1_front_queue_harness.py inputs (research only, offline).

The 5 Dec recorder tape holds only the touch (best bid/ask with displayed size) plus authenticated trade rows,
not raw depth deltas. Converting it lets the harness run on sports today as a PREVIEW: queue-ahead and cancels
are tracked at the touch only, which is where every placement starts.

usage: rn1_front_queue_adapt_pmus_touch.py STATUS_JSONL.gz TRADE_DUMP.json.gz BBO_JSON[,BBO_JSON...] OUT_DIR
writes OUT_DIR/books.jsonl.gz, trades.jsonl.gz, settle.json
"""
import datetime as dt
import gzip
import json
import os
import sys


def tts(x):
    x = x.replace("Z", "")
    base, _, frac = x.partition(".")
    return dt.datetime.fromisoformat(base).replace(tzinfo=dt.timezone.utc).timestamp() + float("0." + (frac or "0"))


def main():
    st_fn, tr_fn, bbo_fns, out = sys.argv[1:5]
    os.makedirs(out, exist_ok=True)
    with gzip.open(st_fn, "rt") as fh, gzip.open(os.path.join(out, "books.jsonl.gz"), "wt") as B:
        for ln in fh:
            d = json.loads(ln)
            try:
                b, a, bq, aq = float(d["bid"]), float(d["ask"]), float(d["bq"]), float(d["aq"])
            except (TypeError, ValueError, KeyError):
                continue
            if 0 < b < a < 1:
                B.write(json.dumps({"t": dt.datetime.fromisoformat(d["t"]).timestamp(), "slug": d["slug"],
                                    "bids": [[b, bq]], "asks": [[a, aq]]}) + "\n")
    seen = set()
    with gzip.open(os.path.join(out, "trades.jsonl.gz"), "wt") as T:
        for x in json.load(gzip.open(tr_fn, "rt"))["deploy"]:
            m = x["message"]
            if not m.startswith("PMUS_TRADE_ROWS"):
                continue
            try:
                j = json.loads(m.split(" ", 1)[1])
            except ValueError:
                continue
            for s, rr in j["markets"].items():
                for r in rr:
                    k = (s, r["trade_time"], r["px"], r["qty"], r["dir"])
                    if k in seen:
                        continue
                    seen.add(k)
                    T.write(json.dumps({"t": tts(r["trade_time"]), "slug": s, "px": r["px"], "qty": r["qty"],
                                        "dir": r["dir"]}) + "\n")
    M = {}
    for fn in bbo_fns.split(","):
        for s, v in json.load(open(fn))["markets"].items():
            px = v.get("settlementPx")
            px = px.get("value") if isinstance(px, dict) else px
            if v.get("state") == "MARKET_STATE_EXPIRED" and px is not None:
                M[s] = {"state": v["state"], "settlementPx": px}
    json.dump({"markets": M}, open(os.path.join(out, "settle.json"), "w"))
    print(f"books/trades/settle written to {out}; settled markets {len(M)}")


if __name__ == "__main__":
    main()
