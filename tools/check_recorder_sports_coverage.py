#!/usr/bin/env python3
"""Recorder Sports-coverage and BTC-continuity check, from saved Railway
`get-logs` dumps.

OFFLINE AND READ-ONLY. Inputs are the JSON the read-only `get-logs` call
returns ({"deploy": [{"timestamp", "message"}, ...]}), filtered on any of
PMUS_BOOK_ROWS, PMUS_LADDER_ROWS, PMUS_TRADE_ROWS, PMUS_WS_GAP. It opens no
socket and reads no credential. Duplicate entries across overlapping dumps
are counted once.

Per tape (book, ladder, trade) and per market it reports rows, lines, the
covered span, inter-row gaps (max, p99, count over --gap-s) and how many
emissions hit their cap. It also reports every unparseable tape line and
the largest line (the platform truncates at 81920 bytes), and the
PMUS_WS_GAP records (seconds, reasons, Sports markets affected).

PASS (exit 0) requires, over the AFTER files:
  * no unparseable tape line and no line >= 81920 bytes (no truncation);
  * BTC: book and ladder rows for at least one market matching each of
    --btc-require (default updown-5m, updown-15m); with --before, BTC ladder
    rows per covered minute after >= --btc-min-ratio x before;
  * Sports: at most --max-sports distinct Sports markets per tape, and at
    least --min-sports markets with book rows (default 1) -- each of those
    must also have ladder rows when --expect-ladder is given;
  * no Sports market with an inter-row gap over --max-gap-s while it was
    covered, other than gaps that overlap a PMUS_WS_GAP record (those are
    reported, not failed: a disconnect is recorded, never backfilled).
Exit 2 fail, 3 no data.

  python3 tools/check_recorder_sports_coverage.py --before b*.json \
      --after a*.json --sports-prefixes aec-nba-,aec-nhl- --max-sports 12 \
      --expect-ladder
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys

TAGS = {"PMUS_BOOK_ROWS": "book", "PMUS_LADDER_ROWS": "ladder",
        "PMUS_TRADE_ROWS": "trade"}
TRUNC_BYTES = 81920
_SPLIT = re.compile(r'(?=PMUS_[A-Z_]+ \{)')


def entries(paths):
    seen = set()
    for p in paths or []:
        try:
            with open(p) as fh:
                doc = json.load(fh)
        except Exception as e:                            # noqa: BLE001
            print(f"WARN unreadable {p}: {e}", file=sys.stderr)
            continue
        for e in doc.get("deploy", []) if isinstance(doc, dict) else []:
            m = e.get("message", "") or ""
            k = (e.get("timestamp"), hashlib.sha1(m.encode()).hexdigest())
            if k in seen:
                continue
            seen.add(k)
            yield e.get("timestamp"), m


def _q(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))], 3)


def parse(paths):
    """{tape: {slug: [t...]}}, cap hits, lines, bad lines, max bytes, gaps."""
    rows = {k: collections.defaultdict(list) for k in TAGS.values()}
    caps = {k: collections.Counter() for k in TAGS.values()}
    emis = {k: collections.Counter() for k in TAGS.values()}
    lines = collections.Counter()
    bad: list = []
    max_bytes = 0
    gaps: list = []
    for ts, m in entries(paths):
        # a get-logs entry can hold more than one printed line
        for line in _SPLIT.split(m):
            if not line.startswith("PMUS_"):
                continue
            tag, _, body = line.partition(" ")
            if tag == "PMUS_WS_GAP":
                try:
                    gaps.append(json.loads(body))
                except Exception:                         # noqa: BLE001
                    bad.append(("gap", ts, len(line)))
                continue
            tape = TAGS.get(tag)
            if tape is None:
                continue
            n = len(line.encode())
            max_bytes = max(max_bytes, n)
            lines[tape] += 1
            try:
                doc = json.loads(body)
            except Exception:                             # noqa: BLE001
                bad.append((tape, ts, n))
                continue
            cap = doc.get("cap_per_market")
            for slug, rs in (doc.get("markets") or {}).items():
                emis[tape][slug] += 1
                if cap is not None and len(rs) >= int(cap):
                    caps[tape][slug] += 1
                for r in rs:
                    t = r.get("t")
                    if isinstance(t, (int, float)):
                        rows[tape][slug].append(float(t))
    return rows, caps, emis, lines, bad, max_bytes, gaps


def _gap_windows(gaps):
    from datetime import datetime
    out = []
    for g in gaps:
        try:
            a = datetime.fromisoformat(str(g["start"])).timestamp()
            b = datetime.fromisoformat(str(g["end"])).timestamp()
            out.append((a, b, set(g.get("markets") or [])))
        except Exception:                                 # noqa: BLE001
            continue
    return out


def market_stats(ts, gap_s, windows=(), slug=None):
    ts = sorted(set(ts))
    d = [b - a for a, b in zip(ts, ts[1:])]
    long = [(a, b) for a, b in zip(ts, ts[1:]) if b - a > gap_s]
    explained = [x for x in long if any(
        w0 <= x[1] and w1 >= x[0] and (not ms or slug in ms)
        for w0, w1, ms in windows)]
    return {"rows": len(ts),
            "span_s": round(ts[-1] - ts[0], 1) if ts else 0.0,
            "gap_max_s": round(max(d), 3) if d else None,
            "gap_p99_s": _q(d, 0.99), "gap_p50_s": _q(d, 0.5),
            "gaps_over": len(long),
            "gaps_over_unexplained": len(long) - len(explained),
            "gap_over_max_s": round(max((b - a for a, b in long),
                                        default=0.0), 1)}


def summarise(paths, sports, btc, gap_s):
    rows, caps, emis, lines, bad, max_bytes, gaps = parse(paths)
    win = _gap_windows(gaps)
    out = {"lines": dict(lines), "unparseable": len(bad),
           "unparseable_detail": bad[:20], "max_line_bytes": max_bytes,
           "ws_gaps": {"n": len(gaps),
                       "max_s": max((float(g.get("seconds") or 0)
                                     for g in gaps), default=0.0),
                       "sports_markets_in_gaps": sorted(
                           {m for g in gaps for m in g.get("markets") or []
                            if any(m.startswith(p) for p in sports)})},
           "tapes": {}}
    for tape, per in rows.items():
        sp = {s: v for s, v in per.items()
              if any(s.startswith(p) for p in sports)}
        bt = {s: v for s, v in per.items() if any(b in s for b in btc)}
        out["tapes"][tape] = {
            "sports_markets": len(sp), "btc_markets": len(bt),
            "sports": {s: {**market_stats(v, gap_s, win, s),
                           "emissions": emis[tape][s],
                           "at_cap": caps[tape][s]}
                       for s, v in sorted(sp.items())},
            "btc": {s: {**market_stats(v, gap_s, win, s),
                        "emissions": emis[tape][s], "at_cap": caps[tape][s]}
                    for s, v in sorted(bt.items())},
        }
    return out


def _btc_rate(summary, tape="ladder"):
    """BTC rows per covered minute, summed over markets."""
    m = summary["tapes"].get(tape, {}).get("btc", {})
    rows = sum(v["rows"] for v in m.values())
    span = sum(v["span_s"] for v in m.values())
    return rows / (span / 60.0) if span > 0 else None


def verdict(after, before, a):
    fails = []
    if after["unparseable"]:
        fails.append("unparseable_lines=%d" % after["unparseable"])
    if after["max_line_bytes"] >= TRUNC_BYTES:
        fails.append("line_at_truncation_limit=%d" % after["max_line_bytes"])
    for tape in ("book", "ladder"):
        names = list(after["tapes"][tape]["btc"])
        for req in a.btc_require:
            if not any(req in s for s in names):
                fails.append("btc_missing:%s:%s" % (tape, req))
    for tape in ("book", "ladder", "trade"):
        n = after["tapes"][tape]["sports_markets"]
        if n > a.max_sports:
            fails.append("sports_over_max:%s=%d>%d" % (tape, n, a.max_sports))
    book_sp = after["tapes"]["book"]["sports"]
    if len(book_sp) < a.min_sports:
        fails.append("sports_book_markets=%d<%d" % (len(book_sp),
                                                    a.min_sports))
    if a.expect_ladder:
        miss = sorted(set(book_sp) - set(after["tapes"]["ladder"]["sports"]))
        if miss:
            fails.append("sports_without_ladder=%s" % ",".join(miss[:5]))
    for tape in ("book", "ladder"):
        for s, v in after["tapes"][tape]["sports"].items():
            if v["gaps_over_unexplained"]:
                fails.append("sports_gap:%s:%s:%.1fs" % (
                    tape, s, v["gap_over_max_s"]))
    ratio = None
    if before is not None:
        rb, ra = _btc_rate(before), _btc_rate(after)
        if rb and ra is not None:
            ratio = round(ra / rb, 3)
            if ratio < a.btc_min_ratio:
                fails.append("btc_ladder_rate_ratio=%.3f" % ratio)
    return fails, ratio


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("after", nargs="*")
    ap.add_argument("--after", dest="after2", nargs="*", default=[])
    ap.add_argument("--before", nargs="*", default=None)
    ap.add_argument("--sports-prefixes", default="aec-nba-,aec-nhl-")
    ap.add_argument("--btc", default="btc-updown")
    ap.add_argument("--btc-require", default="updown-5m,updown-15m")
    ap.add_argument("--max-sports", type=int, default=12)
    ap.add_argument("--min-sports", type=int, default=1)
    ap.add_argument("--expect-ladder", action="store_true")
    ap.add_argument("--gap-s", type=float, default=60.0)
    ap.add_argument("--max-gap-s", type=float, default=None,
                    help="alias of --gap-s for the failing threshold")
    ap.add_argument("--btc-min-ratio", type=float, default=0.8)
    a = ap.parse_args(argv)
    if a.max_gap_s is not None:
        a.gap_s = a.max_gap_s
    sports = [p.strip() for p in a.sports_prefixes.split(",") if p.strip()]
    btc = [p.strip() for p in a.btc.split(",") if p.strip()]
    a.btc_require = [p.strip() for p in a.btc_require.split(",") if p.strip()]
    after_paths = list(a.after) + list(a.after2)
    after = summarise(after_paths, sports, btc, a.gap_s)
    before = summarise(a.before, sports, btc, a.gap_s) if a.before else None
    if not any(after["lines"].values()):
        print(json.dumps({"verdict": "NO_DATA"}))
        return 3
    fails, ratio = verdict(after, before, a)
    rep = {"verdict": "FAIL" if fails else "PASS", "fails": fails,
           "btc_ladder_rows_per_min": {
               "before": round(_btc_rate(before), 1)
               if before and _btc_rate(before) else None,
               "after": round(_btc_rate(after), 1)
               if _btc_rate(after) else None,
               "ratio": ratio},
           "after": after}
    print(json.dumps(rep, indent=1, sort_keys=True))
    return 2 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
