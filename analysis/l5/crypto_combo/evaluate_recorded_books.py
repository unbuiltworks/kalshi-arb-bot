"""Offline evaluation of recorded BTC hourly/daily strike and range books.

Reads the recorder's raw tape (`<root>/raw/pmus_ws_*.jsonl[.gz]`, e.g. a volume
export) and a JSON list of market objects (GET /v1/events -> markets[], saved
once while the markets were open; the tape does not carry contract terms).
At every sample time it rebuilds each market's last recorded book and, per
single-variable group (same index, method, observation time T), reports:

  * taker_cover: the depth-limited greedy cover from
    src/pmus_crypto_combo.scan_group (displayed asks + conservative taker fee).
    Label EXECUTABLE-AT-SNAPSHOT only in the sense of "displayed on the
    recorded book"; it is NOT a fill, and stale legs are flagged.
  * maker_bid_cover: cheapest unit cover at best bids (COUNTERFACTUAL: every
    leg would have to fill as a maker; no fill evidence is implied).

Nothing here is realized P&L. Output: aggregates per group, JSON.

Assumption to check on the first real tape: each recorded book message is a
full book snapshot for its slug (latest message wins). If the venue sends
deltas, the book here is the last delta and the result is wrong; the script
reports `book_msgs` per slug so this can be checked.

Usage:
  python analysis/l5/crypto_combo/evaluate_recorded_books.py \
      --root /path/to/export --markets markets.json --every 60 --out out.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from fractions import Fraction as F
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from src import pmus_crypto_combo as cc  # noqa: E402
from src import pmus_ws_evidence_recorder as R  # noqa: E402

#: series whose books this script is for (RECORDER_COVERAGE_PLAN.md step B)
SERIES = ("btc-strike-hourly", "btc-range-hourly",
          "btc-strike-daily", "btc-range-daily")


def tape_rows(root: Path) -> Iterable[Tuple[float, Any]]:
    """(epoch_t, msg) for every `kind == "ws"` row of every tape part, oldest
    part first. Malformed lines are skipped."""
    for part in R.tape_parts(root):
        try:
            fh = R.open_tape_text(part)
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    row = json.loads(line)
                    if row.get("kind") != "ws":
                        continue
                    t = datetime.fromisoformat(str(row["t"]).replace("Z", "+00:00"))
                    if t.tzinfo is None:
                        t = t.replace(tzinfo=timezone.utc)
                    yield t.timestamp(), row.get("msg")
                except Exception:              # noqa: BLE001
                    continue


def book_events(rows: Iterable[Tuple[float, Any]], slugs: set
                ) -> List[Tuple[float, str, cc.Book]]:
    out = []
    for t, msg in rows:
        evs: list = []
        R._walk_market_events(msg, evs)
        for ev in evs:
            if ev["kind"] != "book" or ev["slug"] not in slugs:
                continue
            if ev.get("bids") is None and ev.get("asks") is None:
                continue                       # BBO-only message: no depth
            out.append((t, ev["slug"], cc.book_from_payload(
                {"bids": ev.get("bids"), "offers": ev.get("asks")}, t)))
    out.sort(key=lambda x: x[0])
    return out


def evaluate(contracts: Dict[str, cc.Contract],
             events: List[Tuple[float, str, cc.Book]],
             every_s: float = 60.0, stale_s: float = 120.0,
             max_cost: Optional[F] = None) -> Dict[str, Any]:
    groups = {k: g for k, g in cc.single_variable_groups(contracts.values()).items()
              if len(g) >= 2}
    by_group: Dict[str, Dict[str, Any]] = {}
    msgs: Dict[str, int] = {}
    if not events:
        return {"groups": [], "book_msgs": {}, "samples": 0}
    books: Dict[str, cc.Book] = {}
    i, t, end = 0, events[0][0], events[-1][0]
    samples = 0
    while t <= end + 1e-9:
        while i < len(events) and events[i][0] <= t:
            _, slug, b = events[i]
            books[slug] = b
            msgs[slug] = msgs.get(slug, 0) + 1
            i += 1
        samples += 1
        for key, g in groups.items():
            gk = "|".join(str(x) for x in key)
            row = by_group.setdefault(gk, {
                "group": gk, "n_contracts": len(g), "samples": 0,
                "samples_all_books": 0, "samples_stale": 0,
                "taker_positive": 0, "taker_best_net": None,
                "taker_best_cost": None, "maker_min_cover_cost": None,
                "maker_below_1": 0})
            gb = {c.slug: books[c.slug] for c in g if c.slug in books}
            if T_passed(key, t):
                continue
            row["samples"] += 1
            if len(gb) == len(g):
                row["samples_all_books"] += 1
            if any(t - b.t > stale_s for b in gb.values()):
                row["samples_stale"] += 1
            ev = cc.scan_group(g, gb, max_cost=max_cost) if gb else None
            if ev is not None:
                row["taker_positive"] += 1
                net = float(ev.guaranteed_net)
                if row["taker_best_net"] is None or net > row["taker_best_net"]:
                    row["taker_best_net"] = round(net, 6)
                    row["taker_best_cost"] = round(float(ev.cost), 6)
            mk = cc.maker_bid_cover(g, gb) if gb else None
            if mk is not None:
                c = float(mk[0])
                if row["maker_min_cover_cost"] is None or c < row["maker_min_cover_cost"]:
                    row["maker_min_cover_cost"] = round(c, 6)
                if mk[0] < 1:
                    row["maker_below_1"] += 1
        t += every_s
    return {"labels": {"taker": "DISPLAYED-BOOK (not a fill)",
                       "maker": cc.COUNTERFACTUAL,
                       "realized": "none: nothing here is realized P&L"},
            "samples": samples, "book_msgs": msgs,
            "groups": sorted(by_group.values(), key=lambda r: r["group"])}


def T_passed(key: Tuple, t: float) -> bool:
    """True once the group's observation time T (key[4], ISO) has passed."""
    try:
        return datetime.fromisoformat(str(key[4]).replace("Z", "+00:00")).timestamp() <= t
    except (ValueError, IndexError):
        return False


def load_contracts(path: Path) -> Dict[str, cc.Contract]:
    data = json.loads(Path(path).read_text())
    items = data.get("markets", data) if isinstance(data, dict) else data
    out = {}
    for m in items:
        fam = ""
        if isinstance(m, list) and len(m) == 2:      # cc.discover() pairs
            fam, m = m
        c = cc.contract_from_market(m, fam)
        if c is not None:
            out[c.slug] = c
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--markets", required=True, type=Path)
    ap.add_argument("--every", type=float, default=60.0)
    ap.add_argument("--stale", type=float, default=120.0)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    cs = load_contracts(a.markets)
    res = evaluate(cs, book_events(tape_rows(a.root), set(cs)), a.every, a.stale)
    txt = json.dumps(res, indent=1, default=str)
    if a.out:
        a.out.write_text(txt)
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
