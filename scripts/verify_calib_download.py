#!/usr/bin/env python3
"""Verify a downloaded calib upload against its MANIFEST.json.

    python3 -I scripts/verify_calib_download.py <download_dir>

<download_dir> holds MANIFEST.json and the objects at their manifest keys
(e.g. depth/btc5m_20261210_23.depth.jsonl), as downloaded from the bucket
prefix calib-upload/<start>_<end>/. Checks, per file: byte count, sha256,
row count, every row is JSON of the manifest's kind with start <= recv_t <
end. Prints one line per file and exits 0 only if everything matches.
Read-only; stdlib only. The data is PRIVATE: keep it out of git.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

ROW_KIND = {"depth": "depth", "trades": "trade"}


def _ts(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def verify(root: Path) -> int:
    m = json.loads((root / "MANIFEST.json").read_text())
    lo, hi = _ts(m["start"]), _ts(m["end"])
    bad = 0
    for e in m["files"]:
        path = (root / e["key"]).resolve()
        if root.resolve() not in path.parents:
            print(f"BAD   {e['key']}: path escapes download dir")
            bad += 1
            continue
        if not path.is_file():
            print(f"MISS  {e['key']}")
            bad += 1
            continue
        h, n, rows, rowerr = hashlib.sha256(), 0, 0, 0
        want = ROW_KIND.get(e["kind"])
        with open(path, "rb") as f:
            for line in f:
                h.update(line)
                n += len(line)
                rows += 1
                try:
                    r = json.loads(line)
                    t = r.get("recv_t")
                    if r.get("kind") != want or not (lo <= t < hi):
                        rowerr += 1
                except (ValueError, TypeError, AttributeError):
                    rowerr += 1
        probs = []
        if n != e["bytes"]:
            probs.append(f"bytes {n}!={e['bytes']}")
        if h.hexdigest() != e["sha256"]:
            probs.append("sha256 mismatch")
        if rows != e["rows"]:
            probs.append(f"rows {rows}!={e['rows']}")
        if rowerr:
            probs.append(f"{rowerr} rows of wrong kind or out of range")
        print(("OK    " if not probs else "BAD   ") + e["key"]
              + (": " + "; ".join(probs) if probs else
                 f" ({n} bytes, {rows} rows)"))
        bad += bool(probs)
    tot = m.get("total_bytes"), m.get("total_rows")
    print(f"{len(m['files']) - bad}/{len(m['files'])} files OK; manifest "
          f"totals bytes={tot[0]} rows={tot[1]}")
    return 1 if bad else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(verify(Path(sys.argv[1])))
