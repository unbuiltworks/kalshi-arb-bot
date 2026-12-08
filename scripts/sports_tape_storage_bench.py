"""Offline storage benchmark for the sports tape (src/pmus_sports_tape.py).

No network, no credentials. Drives the REAL Tape writer with a synthetic but
schema-faithful PMUS book stream (px as {"value","currency"}, qty strings,
top-3 levels; ACTIVE markets 5 levels + venue ts) and measures bytes per
written row for each storage mode on the identical frame stream. Then scales
to the zero-loss day volume implied by the observed drop rate.

    python scripts/sports_tape_storage_bench.py [--markets 120] [--seconds 3600]
        [--drop 0.947] [--cap 40000000] [--budget-gib 12]

zstd is measured only if the `zstandard` package is importable (it is NOT a
runtime dependency of the bot).
"""
from __future__ import annotations

import argparse
import gzip
import json
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import pmus_sports_tape as TP  # noqa: E402


def frames(markets: int, seconds: int, seed: int = 7):
    rnd = random.Random(seed)
    st = []
    for i in range(markets):
        mid = rnd.randint(8, 92)
        st.append({"slug": "aec-%s-%s-%s-2026-12-08" % (
            rnd.choice(["nba", "nhl", "nfl", "cbb", "epl", "atp"]),
            "t%03d" % i, "u%03d" % (i * 7 % 997)),
            "mid": mid, "q": [rnd.randint(5, 900) for _ in range(6)]})
    for s in range(seconds):
        out = []
        for m in st:
            # each market updates ~0.6/s; most updates change sizes only
            if rnd.random() > 0.6:
                continue
            if rnd.random() < 0.12:
                m["mid"] = min(97, max(3, m["mid"] + rnd.choice((-1, 1))))
            j = rnd.randrange(6)
            m["q"][j] = max(1, m["q"][j] + rnd.randint(-80, 80))
            b, a = m["mid"] - 1, m["mid"] + 1
            out.append({"marketData": {
                "marketSlug": m["slug"], "transactTime": 1796184844123 + s,
                "bids": [{"px": {"value": "%.2f" % ((b - k) / 100),
                                 "currency": "USD"}, "qty": "%d.000" % m["q"][k]}
                         for k in range(3)],
                "offers": [{"px": {"value": "%.2f" % ((a + k) / 100),
                                   "currency": "USD"},
                            "qty": "%d.000" % m["q"][3 + k]} for k in range(3)]}})
        yield s, out


def run(mode: dict, markets: int, seconds: int) -> dict:
    d = Path(tempfile.mkdtemp())
    t = {"now": 1_800_000_000.0}
    tape = TP.Tape(d, clock=lambda: t["now"], max_bytes_per_day=10 ** 12,
                   **mode)
    for s, fr in frames(markets, seconds):
        t["now"] = 1_800_000_000.0 + s
        for f in fr:
            tape.book(f)
    tape.close()
    disk = sum(p.stat().st_size for p in d.iterdir())
    raw = b"".join(l.encode() for p in TP.tape_files(d)
                   for l in TP.iter_lines(p))
    return {"rows": tape.written, "disk": disk, "raw": raw}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--markets", type=int, default=120)
    ap.add_argument("--seconds", type=int, default=1800)
    ap.add_argument("--drop", type=float, default=0.947)
    ap.add_argument("--cap", type=int, default=40_000_000)
    ap.add_argument("--budget-gib", type=float, default=12.0)
    a = ap.parse_args()
    book_kept = a.cap * TP.Tape.BOOK_SHARE
    need_full = book_kept / (1 - a.drop)           # zero-loss raw book bytes/day
    base = run({}, a.markets, a.seconds)
    rows_day = need_full / (len(base["raw"]) / base["rows"])
    try:
        import zstandard as zstd                   # optional, measurement only
    except ImportError:
        zstd = None
    out = []
    for name, mode in (("full jsonl (current)", {}),
                       ("delta+pruned jsonl", {"encoding": "delta"}),
                       ("full + gzip", {"compress": "gzip"}),
                       ("delta+pruned + gzip", {"encoding": "delta",
                                                "compress": "gzip"})):
        r = base if not mode else run(mode, a.markets, a.seconds)
        per_row = r["disk"] / max(1, r["rows"])
        out.append((name, per_row * rows_day))
        if zstd is not None and "compress" not in mode:
            z = len(zstd.ZstdCompressor(level=3).compress(r["raw"]))
            out.append((name.replace(" jsonl", "") + " + zstd-3",
                        z / max(1, r["rows"]) * rows_day))
    budget = a.budget_gib * 1024 ** 3
    print("rows/day (zero loss): %.2fM   avg full row %.0f B   "
          "book bytes kept now %.1f MB/day" % (
              rows_day / 1e6, len(base["raw"]) / base["rows"], book_kept / 1e6))
    print("| mode | MB/day | days in %.0f GiB |" % a.budget_gib)
    print("|---|---:|---:|")
    for name, b in out:
        print("| %s | %.0f | %.1f |" % (name, b / 1e6, budget / b))


if __name__ == "__main__":
    main()
