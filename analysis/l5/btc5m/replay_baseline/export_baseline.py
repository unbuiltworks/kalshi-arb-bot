"""Immutable replay baseline: sanitize Railway get-logs slices into per-campaign
replay inputs and write a manifest with counts and sha256 (OFFLINE, no network).

Input: a directory of raw get-logs JSON results, one file per 30-minute slice,
named ``slice_<YYYY-MM-DDTHHMMZ>.json`` (filter: "L5_BTC5M_STEP" OR
"L5_BTC5M_SETTLE_RECON", limit 500, lane service).  Raw files are never
committed.  Slices queried but empty are passed with --empty.

Rules (fixed; changing any of them changes the hashes):
  * parse:    message = "<LABEL> <json>", LABEL in {L5_BTC5M_STEP,
              L5_BTC5M_SETTLE_RECON, L5_BTC5M_SETTLE_RECON_UNVERIFIED};
  * dedup:    exact (timestamp, message) pairs across all slices;
  * sort:     by (railway timestamp, label, message);
  * sanitize: src/l5_btc5m_capacity_report.sanitize (drops "account",
              replaces order ids by sha256-8 tokens), then every 0x-address
              is replaced by a token; JSON re-serialized with sort_keys;
  * campaign: a market belongs to the campaign_loss.campaign_id seen on its
              STEP lines (majority); SETTLE lines follow their market;
              markets without a campaign id go to "_uncampaigned".
Output line format: "<LABEL> <json>" (what replay_eval.load_lines reads).

  python export_baseline.py RAW_DIR OUT_DIR [--empty 2026-12-11T0130Z ...]
  python export_baseline.py RAW_DIR OUT_DIR --verify MANIFEST.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
from l5_btc5m_capacity_report import sanitize  # noqa: E402

LABELS = {"L5_BTC5M_STEP", "L5_BTC5M_SETTLE_RECON", "L5_BTC5M_SETTLE_RECON_UNVERIFIED"}
LIMIT = 500
CAMP = re.compile(r'"campaign_id": "(btc5m-[a-z0-9]+-\d{8}-\d{4}z)"')
ADDR = re.compile(r"0x[0-9a-fA-F]{16,}")


def _addr(m):
    return "addr-" + hashlib.sha256(m.group(0).lower().encode()).hexdigest()[:8]


def build(raw_dir: Path, empty: list[str]):
    slices, seen, rows = [], set(), []
    for f in sorted(raw_dir.glob("slice_*.json")):
        ents = json.loads(f.read_text()).get("deploy", [])
        kinds = Counter(e["message"].split(" ", 1)[0] for e in ents)
        ts = sorted(e["timestamp"] for e in ents)
        slices.append({"slice": f.stem[6:], "entries": len(ents),
                       "hits_limit": len(ents) >= LIMIT,
                       "first_ts": ts[0] if ts else None, "last_ts": ts[-1] if ts else None,
                       "kinds": dict(sorted(kinds.items()))})
        for e in ents:
            key = (e["timestamp"], e["message"])
            if key in seen:
                continue
            seen.add(key)
            rows.append(key)
    for s in empty:
        slices.append({"slice": s, "entries": 0, "hits_limit": False,
                       "first_ts": None, "last_ts": None, "kinds": {}})
    slices.sort(key=lambda s: s["slice"])
    recs = []
    for ts, msg in rows:
        lab, _, body = msg.partition(" ")
        if lab not in LABELS:
            continue
        try:
            r = json.loads(body)
        except ValueError:
            continue
        camp = CAMP.search(body)
        recs.append((ts, lab, r, camp.group(1) if camp else None))
    recs.sort(key=lambda x: (x[0], x[1], json.dumps(x[2], sort_keys=True)))
    votes = defaultdict(Counter)
    for _, lab, r, c in recs:
        if lab == "L5_BTC5M_STEP" and c and r.get("market"):
            votes[r["market"]][c] += 1
    m2c = {m: v.most_common(1)[0][0] for m, v in votes.items()}
    out = defaultdict(list)
    for ts, lab, r, _ in recs:
        line = lab + " " + ADDR.sub(_addr, json.dumps(sanitize(lab, r), sort_keys=True))
        out[m2c.get(r.get("market"), "_uncampaigned")].append(line)
    return slices, out, len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("raw_dir")
    ap.add_argument("out_dir")
    ap.add_argument("--empty", nargs="*", default=[])
    ap.add_argument("--verify")
    a = ap.parse_args()
    slices, out, n_unique = build(Path(a.raw_dir), a.empty)
    od = Path(a.out_dir)
    od.mkdir(parents=True, exist_ok=True)
    camps = {}
    for c in sorted(out):
        text = "\n".join(out[c]) + "\n"
        (od / f"{c}.txt").write_text(text)
        lines = out[c]
        mk = sorted({json.loads(x.split(" ", 1)[1]).get("market") for x in lines} - {None})
        settled = sorted({json.loads(x.split(" ", 1)[1])["market"] for x in lines
                          if x.startswith("L5_BTC5M_SETTLE_RECON ")})
        camps[c] = {"file": f"{c}.txt", "sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "lines": len(lines),
                    "lines_per_kind": dict(sorted(Counter(x.split(" ", 1)[0] for x in lines).items())),
                    "markets": len(mk), "first_market": mk[0] if mk else None,
                    "last_market": mk[-1] if mk else None,
                    "markets_with_settle_recon": len(settled)}
    man = {"source": "Railway get-logs (read-only), lane service, 30-minute slices",
           "filter": '"L5_BTC5M_STEP" OR "L5_BTC5M_SETTLE_RECON"', "limit_per_slice": LIMIT,
           "rules": {"dedup": "exact (timestamp, message)",
                     "sort": "(timestamp, label, canonical json)",
                     "sanitize": "capacity_report.sanitize + 0x-address tokens, sort_keys",
                     "campaign": "majority campaign_loss.campaign_id per market"},
           "slices": slices, "slices_hitting_limit": [s["slice"] for s in slices if s["hits_limit"]],
           "unique_entries": n_unique, "campaigns": camps}
    if a.verify:
        old = json.loads(Path(a.verify).read_text())
        bad = [c for c in set(old["campaigns"]) | set(camps)
               if old["campaigns"].get(c, {}).get("sha256") != camps.get(c, {}).get("sha256")]
        print("VERIFY", "OK" if not bad else f"MISMATCH {bad}")
        sys.exit(1 if bad else 0)
    (od / "MANIFEST.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n")
    for c, v in camps.items():
        print(c, v["lines"], v["markets"], v["markets_with_settle_recon"], v["sha256"][:16])


if __name__ == "__main__":
    main()
