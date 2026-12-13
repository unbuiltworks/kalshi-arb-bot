#!/usr/bin/env python3
"""Verify a downloaded recorder export against its MANIFEST.json (schema 2).

    python3 -I scripts/verify_calib_download.py <download_dir>
        [--campaign NAME=START/END ...] [--gap-s 180]

<download_dir> holds MANIFEST.json (and COMPLETE.json) plus the objects at
their manifest keys (calib/<hour>.jsonl, md/<part>.jsonl.gz), as downloaded
from the bucket prefix recorder-export/<start>_<end>/.

Checks:
  * COMPLETE.json names the sha256 of MANIFEST.json;
  * per object: byte count, sha256, record count, per-hour record counts,
    every record inside the window (calib: recv_t, md: rw), no md decode
    error;
  * completeness per hour: every manifest hour has calib and md records;
    md receive-time holes longer than --gap-s (window edges included) must
    be covered by a recorded gap marker (start_rw..end_rw), else they are
    reported as "unexplained gap";
  * per campaign: its range lies inside the window, every hour of it has
    data, and no unexplained gap overlaps it.
Prints one line per check and exits 0 only if everything passes.
Read-only; stdlib only. The data is PRIVATE: keep it out of git.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import sys
import zlib
from pathlib import Path
from typing import Dict, List, Tuple

UTC = dt.timezone.utc


def _ts(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _hour(t: float) -> str:
    return dt.datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%HZ")


def _lines(path: Path, gz: bool):
    if not gz:
        with open(path, "rb") as f:
            yield from f
        return
    with gzip.open(path, "rb") as f:
        yield from f


def verify(root: Path, campaigns: List[Tuple[str, float, float]],
           gap_s: float = 180.0) -> int:
    raw = (root / "MANIFEST.json").read_bytes()
    m = json.loads(raw)
    bad = 0
    done = root / "COMPLETE.json"
    if done.is_file():
        if json.loads(done.read_text()).get("manifest_sha256") != \
                hashlib.sha256(raw).hexdigest():
            print("BAD   COMPLETE.json: manifest sha256 mismatch")
            bad += 1
        else:
            print("OK    COMPLETE.json matches MANIFEST.json")
    else:
        print("BAD   COMPLETE.json missing (upload not finished)")
        bad += 1
    lo, hi = _ts(m["start"]), _ts(m["end"])
    rws: List[int] = []
    markers: List[Tuple[float, float]] = []
    seen: Dict[str, Dict[str, int]] = {}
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
        body = path.read_bytes()
        probs = []
        if len(body) != e["bytes"]:
            probs.append(f"bytes {len(body)}!={e['bytes']}")
        if hashlib.sha256(body).hexdigest() != e["sha256"]:
            probs.append("sha256 mismatch")
        if e.get("decode_error"):
            probs.append(f"source decode error {e['decode_error']}")
        md = e["source"] == "md"
        n, rowerr, hours = 0, 0, {}
        try:
            for line in _lines(path, md):
                n += 1
                try:
                    r = json.loads(line)
                    t = r["rw"] / 1e9 if md else r["recv_t"]
                    if not lo <= t < hi:
                        rowerr += 1
                        continue
                except (ValueError, TypeError, KeyError, AttributeError):
                    rowerr += 1
                    continue
                hours[_hour(t)] = hours.get(_hour(t), 0) + 1
                src = seen.setdefault(e["source"], {})
                src[_hour(t)] = src.get(_hour(t), 0) + 1
                if md:
                    rws.append(r["rw"])
                    if r.get("k") == "gap" and isinstance(
                            r.get("start_rw"), int) and isinstance(
                            r.get("end_rw"), int):
                        markers.append((r["start_rw"] / 1e9,
                                        r["end_rw"] / 1e9))
        except (OSError, EOFError, zlib.error, gzip.BadGzipFile) as x:
            probs.append(f"unreadable ({type(x).__name__})")
        if n != e["records"]:
            probs.append(f"records {n}!={e['records']}")
        if hours != {h: v["records"] for h, v in e["hours"].items()}:
            probs.append("per-hour counts differ from manifest")
        if rowerr:
            probs.append(f"{rowerr} records unparsable or outside window")
        print(("OK    " if not probs else "BAD   ") + e["key"]
              + (": " + "; ".join(probs) if probs else
                 f" ({len(body)} bytes, {n} records)"))
        bad += bool(probs)
    # completeness per hour
    empty: Dict[str, List[str]] = {}
    for src in m.get("sources", []):
        for h in m["hours"]:
            if not seen.get(src, {}).get(h):
                empty.setdefault(h, []).append(src)
                print(f"BAD   hour {h}: no {src} records")
                bad += 1
    # md holes
    holes: List[Tuple[float, float]] = []
    if "md" in m.get("sources", []):
        pts = [lo] + sorted(x / 1e9 for x in rws) + [hi]
        for a, b in zip(pts, pts[1:]):
            if b - a <= gap_s:
                continue
            if any(s <= a + gap_s and e >= b - gap_s for s, e in markers):
                print(f"NOTE  explained gap {_iso(a)}..{_iso(b)} "
                      f"({b - a:.0f}s, gap marker)")
                continue
            holes.append((a, b))
            print(f"BAD   unexplained gap {_iso(a)}..{_iso(b)} ({b - a:.0f}s)")
            bad += 1
    for name, cs, ce in campaigns:
        why = []
        if cs < lo or ce > hi:
            why.append("outside export window")
        t = cs
        while t < ce:
            if _hour(t) in empty or not lo <= t < hi:
                why.append(f"hour {_hour(t)} missing")
            t += 3600
        if any(a < ce and b > cs for a, b in holes):
            why.append("unexplained gap inside")
        print(f"{'OK   ' if not why else 'BAD  '} {name} "
              + ("covered" if not why else "NOT covered: " + "; ".join(
                  sorted(set(why)))))
        bad += bool(why)
    print(f"{len(m['files'])} objects, total bytes={m.get('total_bytes')} "
          f"records={m.get('total_records')}; problems={bad}")
    return 1 if bad else 0


def _iso(t: float) -> str:
    return dt.datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("dir")
    ap.add_argument("--campaign", action="append", default=[],
                    help="NAME=START/END (ISO UTC)")
    ap.add_argument("--gap-s", type=float, default=180.0)
    a = ap.parse_args(argv)
    camps = []
    for c in a.campaign:
        name, _, rng = c.partition("=")
        s, _, e = rng.partition("/")
        camps.append((name, _ts(s), _ts(e)))
    return verify(Path(a.dir), camps, a.gap_s)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
