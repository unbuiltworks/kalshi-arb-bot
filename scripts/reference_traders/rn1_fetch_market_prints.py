#!/usr/bin/env python3
"""Public market prints (everyone's taker trades) for a stratified sample of RN1 markets.

READ-ONLY, keyless public GETs: data-api.polymarket.com/v2/trades?condition=<cid>&takerOnly=true
(one row per taker match; the maker side is implied). Paced, resumable. Wallet names, pseudonyms,
bios and proxy wallets are NOT kept: each row keeps only ts, taker side, outcome index, price,
size and a 16-hex prefix of the transaction hash (to join RN1's own fills).

Sample (seeded, reproducible; weights = stratum size / sampled):
  TOP  : RN1 market cost >= $12,000 (the markets carrying 50% of RN1's $) -> all
  MID  : $1,170 .. $12,000 -> 600 at random
  LOW  : < $1,170           -> 400 at random

usage: rn1_fetch_market_prints.py <rn1_markets.csv.gz> <out_dir> [worker_index n_workers]
Writes <out_dir>/sample.json (once) and <out_dir>/prints/<cid>.json.gz per market.
"""
import csv
import gzip
import json
import os
import random
import sys
import time
import urllib.parse
import urllib.request

URL = "https://data-api.polymarket.com/v2/trades"
TOP, MID = 12000.0, 1170.0
N_MID, N_LOW = 600, 400
MAX_PAGES = 40


def make_sample(markets_csv, out_dir):
    p = os.path.join(out_dir, "sample.json")
    if os.path.exists(p):
        return json.load(open(p))
    rows = list(csv.DictReader(gzip.open(markets_csv, "rt")))
    strata = {"TOP": [], "MID": [], "LOW": []}
    for r in rows:
        c = float(r["cost"])
        strata["TOP" if c >= TOP else "MID" if c >= MID else "LOW"].append(r["cid"])
    rng = random.Random(20261205)
    pick = {"TOP": sorted(strata["TOP"]),
            "MID": sorted(rng.sample(sorted(strata["MID"]), N_MID)),
            "LOW": sorted(rng.sample(sorted(strata["LOW"]), N_LOW))}
    s = {"strata_size": {k: len(v) for k, v in strata.items()},
         "sampled": {k: len(v) for k, v in pick.items()},
         "weight": {k: len(strata[k]) / len(pick[k]) for k in pick},
         "cid_stratum": {c: k for k, v in pick.items() for c in v}}
    json.dump(s, open(p, "w"))
    return s


def get(url):
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "research-client"})
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.loads(r.read().decode())
        except Exception as exc:  # noqa: BLE001
            print("retry", attempt, type(exc).__name__, flush=True)
            time.sleep(3 * (attempt + 1))
    return None


def fetch(cid, path):
    out, cursor = [], None
    for _ in range(MAX_PAGES):
        q = {"condition": cid, "limit": 1000, "takerOnly": "true"}
        if cursor:
            q["cursor"] = cursor
        d = get(URL + "?" + urllib.parse.urlencode(q))
        if d is None:
            return False
        rows = d.get("data") or []
        for r in rows:
            out.append([r["timestamp"], r["side"][0], int(r["outcome_index"]), float(r["price"]),
                        float(r["size"]), (r.get("transaction_hash") or "")[:18]])
        pg = d.get("pagination") or {}
        cursor = pg.get("next_cursor")
        if not rows or not pg.get("has_more") or not cursor:
            break
        time.sleep(0.3)
    out.sort()
    with gzip.open(path + ".tmp", "wt") as fh:
        json.dump(out, fh, separators=(",", ":"))
    os.replace(path + ".tmp", path)
    return True


def main():
    markets_csv, out_dir = sys.argv[1], sys.argv[2]
    wi, nw = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (0, 1)
    os.makedirs(os.path.join(out_dir, "prints"), exist_ok=True)
    s = make_sample(markets_csv, out_dir)
    cids = sorted(s["cid_stratum"])[wi::nw]
    done = 0
    for cid in cids:
        path = os.path.join(out_dir, "prints", cid + ".json.gz")
        if os.path.exists(path):
            continue
        ok = fetch(cid, path)
        done += 1
        if done % 50 == 0:
            print("worker", wi, "done", done, "of", len(cids), flush=True)
        if not ok:
            print("FAILED", cid, flush=True)
        time.sleep(0.3)
    print("worker", wi, "FINISHED", flush=True)


if __name__ == "__main__":
    main()
