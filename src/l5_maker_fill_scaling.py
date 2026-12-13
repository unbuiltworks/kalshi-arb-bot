"""Measured maker fill scaling from the recorder's md_capture tape.

READ-ONLY, OFFLINE. Reads gzip parts written by ``src.md_capture`` (full
depth + trade prints with size). Places nothing, signs nothing, opens no
socket. Output labels are HYPOTHETICAL (resting orders that never existed)
over MEASURED book and print data.

For a hypothetical resting maker BID of size ``s`` placed at time t0:

* UP leg at price q: queue ahead = UP bid qty resting at q at t0.
* DOWN leg at price q: on a single UP-leg book a DOWN bid at q is an UP
  offer at 1-q; queue ahead = UP ask qty resting at 1-q.

Prints consume the queue in FIFO order. A print at our level consumes queue
ahead first, then us; a print strictly through our level (UP px < q for an
UP bid, UP px > 1-q for a DOWN bid) means our level was cleared, so it fills
us up to its size. Two queue models bound the truth:

* ``pess``: only prints reduce queue ahead (cancels ahead never help us);
* ``opt``: queue ahead also shrinks whenever the visible level shrinks
  below it (cancels ahead of us are assumed).

The fill fraction within a horizon is filled/s; fill-scaling for size s is
that fraction, replacing the assumed 1.0/0.8/0.55/0.30 decay.
"""
from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

SIZES = (0.5, 1.25, 2.5, 5.0)
LABEL = ("HYPOTHETICAL resting maker bids over MEASURED md_capture depth "
         "and prints. Not fills, not P&L.")


def _f(x) -> Optional[float]:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def level_qty(levels: Optional[list], px: float, tol: float = 1e-9) -> float:
    for lv in levels or ():
        p, q = _f(lv[0]), _f(lv[1])
        if p is not None and q is not None and abs(p - px) <= tol:
            return q
    return 0.0


@dataclass
class Resting:
    side: str            # UP | DOWN
    q: float             # our bid price on that leg
    size: float
    t0: int              # receive ns
    ahead: float
    filled: float = 0.0
    t_fill: Dict[str, Optional[int]] = field(default_factory=dict)

    @property
    def up_px(self) -> float:
        return self.q if self.side == "UP" else round(1.0 - self.q, 6)

    def touches(self, px: float) -> Optional[str]:
        """'at', 'through' or None for an UP-leg print price."""
        u = self.up_px
        if abs(px - u) <= 1e-9:
            return "at"
        if (self.side == "UP" and px < u) or (self.side == "DOWN" and px > u):
            return "through"
        return None


def simulate(events: Iterable[dict], side: str, q: float, size: float,
             t0: int, horizon_s: float, model: str = "pess") -> dict:
    """events: dicts {k: book|trade, rw, b, a, px, qty} for ONE market,
    receive-time ordered, starting at or before t0. Returns filled qty and
    receive-time-to-fill (s) of the first and the complete fill."""
    end = t0 + int(horizon_s * 1e9)
    r: Optional[Resting] = None
    bids = asks = None
    first = full = None
    for e in events:
        rw = int(e.get("rw", 0))
        if e.get("k") == "book":
            bids = e.get("b") if e.get("b") is not None else bids
            asks = e.get("a") if e.get("a") is not None else asks
        if rw > end:
            break
        if rw < t0:
            continue
        if r is None:  # join the back of the queue at the book known at t0
            levels = bids if side == "UP" else asks
            upx = q if side == "UP" else round(1.0 - q, 6)
            r = Resting(side, q, size, t0, level_qty(levels, upx))
            ahead0 = r.ahead
            if e.get("k") == "book":
                continue
        if e.get("k") == "book" and model == "opt":
            levels = bids if side == "UP" else asks
            r.ahead = min(r.ahead, level_qty(levels, r.up_px))
        elif e.get("k") == "trade":
            px, qty = _f(e.get("px")), _f(e.get("qty"))
            if px is None or not qty:
                continue
            how = r.touches(px)
            if how == "at":
                use = min(r.ahead, qty)
                r.ahead -= use
                qty -= use
            if how is not None and qty > 0:
                r.filled = min(r.size, r.filled + qty)
                if first is None:
                    first = rw
                if r.filled >= r.size - 1e-12 and full is None:
                    full = rw
                    break
    if r is None:
        return {"filled": 0.0, "ahead0": None, "t_first_s": None, "t_full_s": None}
    return {"filled": r.filled, "ahead0": ahead0,
            "t_first_s": None if first is None else (first - t0) / 1e9,
            "t_full_s": None if full is None else (full - t0) / 1e9}


def scaling_table(runs: Sequence[dict], sizes: Sequence[float] = SIZES) -> List[dict]:
    """runs: [{size, filled, t_full_s}] -> per size mean fill fraction,
    full-fill rate, median time-to-full, normalised to the smallest size."""
    out = []
    for s in sizes:
        rs = [x for x in runs if abs(x["size"] - s) < 1e-9]
        if not rs:
            continue
        frac = statistics.fmean(x["filled"] / s for x in rs)
        ts = [x["t_full_s"] for x in rs if x["t_full_s"] is not None]
        out.append({"size": s, "n": len(rs), "mean_fill_frac": round(frac, 4),
                    "full_fill_rate": round(len(ts) / len(rs), 4),
                    "median_t_full_s": round(statistics.median(ts), 2) if ts else None})
    if out and out[0]["mean_fill_frac"] > 0:
        base = out[0]["mean_fill_frac"]
        for row in out:
            row["vs_smallest"] = round(row["mean_fill_frac"] / base, 4)
    return out


def market_events(root: Path, market: str) -> List[dict]:
    from src import md_capture as mc
    return [e.record | {"b": e.bids, "a": e.asks} if e.kind == "book" else e.record
            for e in mc.replay(root, markets=[market])
            if e.kind in ("book", "trade") and e.market == market]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--market", action="append", required=True)
    ap.add_argument("--tick", type=float, default=0.01)
    ap.add_argument("--offsets", default="0,-1,-2", help="ticks vs best bid")
    ap.add_argument("--every-s", type=float, default=15.0)
    ap.add_argument("--horizon-s", type=float, default=60.0)
    a = ap.parse_args(argv)
    offs = [int(x) for x in a.offsets.split(",")]
    runs: Dict[str, list] = {}
    for m in a.market:
        ev = market_events(a.root, m)
        books = [e for e in ev if e.get("k") == "book" and e.get("b") and e.get("a")]
        if not books:
            continue
        nxt = int(books[0]["rw"])
        for bk in books:
            if int(bk["rw"]) < nxt:
                continue
            nxt = int(bk["rw"]) + int(a.every_s * 1e9)
            bb, ba = _f(bk["b"][0][0]), _f(bk["a"][0][0])
            if bb is None or ba is None:
                continue
            for side, best in (("UP", bb), ("DOWN", round(1 - ba, 6))):
                for o in offs:
                    q = round(best + o * a.tick, 6)
                    for model in ("pess", "opt"):
                        for s in SIZES:
                            res = simulate(ev, side, q, s, int(bk["rw"]),
                                           a.horizon_s, model)
                            runs.setdefault(f"{side}|{o}|{model}", []).append(
                                {"size": s, **res})
    print(json.dumps({"label": LABEL, "horizon_s": a.horizon_s,
                      "tables": {k: scaling_table(v) for k, v in sorted(runs.items())}},
                     indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
