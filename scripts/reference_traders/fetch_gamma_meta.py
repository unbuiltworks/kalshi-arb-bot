#!/usr/bin/env python3
"""Small public top-up: slim gamma market metadata for a list of condition ids.

Keyless public GETs only (gamma-api.polymarket.com/markets?condition_ids=...),
batched, paced. Writes one slim JSON object per condition to a .jsonl.gz.
Existing output is read first and only missing ids are fetched, so re-running
never refetches.

usage: fetch_gamma_meta.py <condition_ids.txt> <out.jsonl.gz> [batch]
"""
import gzip
import json
import os
import sys
import time
import urllib.parse
import urllib.request

KEEP = ("conditionId", "slug", "outcomes", "outcomePrices", "clobTokenIds", "closedTime",
        "gameStartTime", "eventStartTime", "endDate", "sportsMarketType",
        "negRisk", "umaResolutionStatus", "feeType", "feeSchedule",
        "rewardsMaxSpread", "rewardsMinSize", "line")


def slim(m):
    out = {k: m.get(k) for k in KEEP}
    ev = (m.get("events") or [{}])[0]
    out["seriesSlug"] = ev.get("seriesSlug")
    out["eventSlug"] = ev.get("slug")
    return out


def main():
    ids_path, out_path = sys.argv[1], sys.argv[2]
    batch = int(sys.argv[3]) if len(sys.argv) > 3 else 50
    want = [l.strip() for l in open(ids_path) if l.strip()]
    have = set()
    rows = []
    if os.path.exists(out_path):
        for l in gzip.open(out_path, "rt"):
            d = json.loads(l)
            have.add(d["conditionId"])
            rows.append(d)
    todo = [c for c in want if c not in have]
    print(f"want {len(want)} have {len(have)} todo {len(todo)}", flush=True)
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        q = urllib.parse.urlencode([("condition_ids", c) for c in chunk] + [("limit", str(len(chunk) * 2))])
        url = "https://gamma-api.polymarket.com/markets?" + q
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=60) as r:
                    data = json.load(r)
                break
            except Exception as e:  # noqa: BLE001
                print("retry", i, e, flush=True)
                time.sleep(3 * (attempt + 1))
        else:
            data = []
        got = {m.get("conditionId"): m for m in data}
        # closed and open markets come back from the same query only if not filtered;
        # if a condition is missing, try again with closed=true
        missing = [c for c in chunk if c not in got]
        if missing:
            q2 = urllib.parse.urlencode([("condition_ids", c) for c in missing] + [("closed", "true"), ("limit", str(len(missing) * 2))])
            try:
                with urllib.request.urlopen("https://gamma-api.polymarket.com/markets?" + q2, timeout=60) as r:
                    for m in json.load(r):
                        got[m.get("conditionId")] = m
            except Exception as e:  # noqa: BLE001
                print("missing-retry failed", e, flush=True)
        for c, m in got.items():
            if c in chunk or c in missing:
                rows.append(slim(m))
                have.add(c)
        if (i // batch) % 20 == 0:
            print(f"{i + len(chunk)}/{len(todo)} rows {len(rows)}", flush=True)
            with gzip.open(out_path, "wt") as f:
                for d in rows:
                    f.write(json.dumps(d, separators=(",", ":")) + "\n")
        time.sleep(0.25)
    with gzip.open(out_path, "wt") as f:
        for d in rows:
            f.write(json.dumps(d, separators=(",", ":")) + "\n")
    print(f"done rows {len(rows)} missing {len(set(want) - have)}")


if __name__ == "__main__":
    main()
