"""Initial-pair ceiling x placement study for BTC5m (offline, SIMULATED).

READ-ONLY, OFFLINE. Places nothing, signs nothing, opens no socket.

Replays MEASURED order-book and trade prints of BTC5m up/down windows and runs
a simplified pair-first maker policy for each arm (initial-pair ceiling C x
placement mode):

* ``join``  : bid at the best bid of the leg.
* ``below`` : bid one tick below the best bid (current behaviour).

DOWN is not a separate book: a DOWN bid at q is an UP offer at 1-q.

Policy (one window, one lot per leg, maker only, fee 0 bp):
1. From ``open_delay_s`` until ``seed_cutoff_s`` before close, if no leg is
   open, rest both legs; if bid_up + bid_down > C, the dearer leg is shaded
   down tick by tick until the sum <= C.
2. Unfilled bids are re-priced every ``reprice_s``; a re-price to a new price
   loses queue position (rejoin at the back).
3. Once one leg has filled, the other leg rests at min(mode price, cap - avg)
   where cap = C for the initial pair and ``sub_ceiling`` for later pairs; the
   filled side's resting order is cancelled.
4. After a pair completes, a new pair cycle starts (up to ``max_pairs``).
5. At close, unmatched legs settle at the outcome (last print > 0.5 => UP).

Fill model (ASSUMPTIONS, reported in output):
* Our order joins behind the displayed size at our price x ``queue_mult``.
  Displayed size comes from full depth (md_capture) when available; with
  touch-only data a level away from the touch uses ``off_touch_ahead``
  (default: the touch size of that leg) -- ASSUMED.
* Queue ahead only shrinks through prints at our price whose aggressor hits
  our side (cancels ahead never help: pessimistic). A print strictly through
  our price fills us up to its size. We never fill on quotes alone.
* Orders become live ``latency_s`` after the decision.
* Adverse selection: for every fill, drift of the filled leg's value
  (mid) at +30 s and at settlement is recorded.
"""
from __future__ import annotations

import argparse
import bisect
import json
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

TICK = 0.01
LOT = 0.5
CEILINGS = (0.94, 0.96, 0.97, 0.98, 0.99)
MODES = ("join", "below")
LABEL = "SIMULATED orders over MEASURED prints/books. Not fills, not P&L."


def _f(x) -> Optional[float]:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


@dataclass
class Window:
    """Normalised market data for one window. Times are seconds from open."""
    name: str
    length_s: float
    trades: List[dict]  # {t, px, qty, agg: 'buy'|'sell'|None, b, a}
    books: List[dict]   # {t, b: [[px,qty],..], a: [[px,qty],..], full: bool}
    _bt: List[float] = field(default_factory=list, repr=False)

    def __post_init__(self):
        self.trades.sort(key=lambda r: r["t"])
        self.books.sort(key=lambda r: r["t"])
        self._bt = [b["t"] for b in self.books]

    def book_at(self, t: float) -> Optional[dict]:
        i = bisect.bisect_right(self._bt, t) - 1
        if i < 0:
            return self.books[0] if self.books else None
        return self.books[i]

    def outcome_up(self) -> Optional[bool]:
        tail = [r for r in self.trades if r["t"] >= self.length_s - 30]
        if not tail:
            return None
        return tail[-1]["px"] > 0.5


def level_qty(levels, px) -> Optional[float]:
    for p, q in levels or ():
        if abs(p - px) < 1e-9:
            return q
    return None


@dataclass
class Order:
    side: str        # UP | DOWN (leg bought)
    q: float         # our bid on that leg
    size: float
    live_t: float
    ahead: float
    filled: float = 0.0

    @property
    def up_px(self) -> float:
        return round(self.q if self.side == "UP" else 1.0 - self.q, 6)


@dataclass
class Params:
    ceiling: float
    mode: str
    sub_ceiling: float = 0.96
    queue_mult: float = 1.0
    off_touch_ahead: Optional[float] = None  # None => touch size of that leg
    latency_s: float = 0.1
    reprice_s: float = 5.0
    open_delay_s: float = 5.0
    seed_cutoff_s: float = 60.0
    complete_cutoff_s: float = 5.0
    max_pairs: int = 3
    lot: float = LOT


def best_quotes(bk: dict) -> Tuple[Optional[float], Optional[float]]:
    """Best UP bid and best DOWN bid (= 1 - best UP ask)."""
    bb = bk["b"][0][0] if bk and bk.get("b") else None
    ba = bk["a"][0][0] if bk and bk.get("a") else None
    return bb, (None if ba is None else round(1.0 - ba, 6))


def queue_ahead(bk: dict, side: str, q: float, p: Params) -> float:
    levels = bk["b"] if side == "UP" else bk["a"]
    upx = q if side == "UP" else round(1.0 - q, 6)
    qty = level_qty(levels, upx)
    if qty is None:
        if bk.get("full"):
            qty = 0.0  # full depth and nothing displayed there
        elif p.off_touch_ahead is not None:
            qty = p.off_touch_ahead
        else:
            qty = levels[0][1] if levels else 0.0
    return qty * p.queue_mult


def mode_price(best: Optional[float], mode: str) -> Optional[float]:
    if best is None:
        return None
    px = best if mode == "join" else best - TICK
    px = round(px, 2)
    return px if px >= TICK else None


def seed_prices(bu, bd, ceiling) -> Tuple[Optional[float], Optional[float]]:
    if bu is None or bd is None:
        return None, None
    while bu + bd > ceiling + 1e-9:
        if bu >= bd:
            bu = round(bu - TICK, 2)
        else:
            bd = round(bd - TICK, 2)
        if bu < TICK or bd < TICK:
            return None, None
    return bu, bd


def hits(o: Order, tr: dict) -> Optional[str]:
    """'at' / 'through' / None for a print vs our resting bid."""
    px, agg = tr["px"], tr.get("agg")
    u = o.up_px
    if o.side == "UP":
        if px < u - 1e-9:
            return "through"
        if abs(px - u) < 1e-9 and agg in (None, "sell"):
            return "at"
    else:
        if px > u + 1e-9:
            return "through"
        if abs(px - u) < 1e-9 and agg in (None, "buy"):
            return "at"
    return None


def mid_at(w: Window, t: float) -> Optional[float]:
    bk = w.book_at(t)
    if not bk or not bk.get("b") or not bk.get("a"):
        return None
    return (bk["b"][0][0] + bk["a"][0][0]) / 2


def simulate_window(w: Window, p: Params) -> dict:
    up_wins = w.outcome_up()
    pairs: List[dict] = []      # completed pairs
    fills: List[dict] = []
    held = {"UP": [], "DOWN": []}  # open (unpaired) lots: (px, qty, t, phase)
    orders: Dict[str, Order] = {}
    next_reprice = p.open_delay_s
    first_fill_t = None
    end = w.length_s
    cyc = [0]  # completed pair cycles

    def phase():
        return "initial" if cyc[0] == 0 else "subsequent"

    def cap():
        return p.ceiling if cyc[0] == 0 else p.sub_ceiling

    def open_qty(s):
        return sum(x[1] for x in held[s])

    def avg(s):
        q = open_qty(s)
        return sum(x[0] * x[1] for x in held[s]) / q if q else None

    def place(side, q, t):
        bk = w.book_at(t)
        old = orders.get(side)
        if old and abs(old.q - q) < 1e-9:
            return  # keep queue position
        size = p.lot
        if open_qty(_other(side)) > 0:
            size = round(open_qty(_other(side)) - open_qty(side), 6)
        if size <= 1e-9:
            orders.pop(side, None)
            return
        orders[side] = Order(side, q, size, t + p.latency_s,
                             queue_ahead(bk, side, q, p))

    def decide(t):
        bk = w.book_at(t)
        if not bk:
            return
        bu, bd = best_quotes(bk)
        mu, md = mode_price(bu, p.mode), mode_price(bd, p.mode)
        nu, nd = open_qty("UP"), open_qty("DOWN")
        if nu < 1e-9 and nd < 1e-9:
            if cyc[0] >= p.max_pairs or t > end - p.seed_cutoff_s:
                orders.clear()
                return
            su, sd = seed_prices(mu, md, cap())
            if su is None:
                orders.clear()
                return
            place("UP", su, t)
            place("DOWN", sd, t)
            return
        if t > end - p.complete_cutoff_s:
            orders.clear()
            return
        heavy = "UP" if nu > nd else "DOWN"
        light = _other(heavy)
        orders.pop(heavy, None)
        lim = round(cap() - avg(heavy), 2)
        best = mu if light == "UP" else md
        if best is None:
            orders.pop(light, None)
            return
        q = min(best, lim)
        if q < TICK:
            orders.pop(light, None)
            return
        place(light, q, t)

    def on_fill(o: Order, qty: float, t: float, how: str = "at"):
        nonlocal first_fill_t
        if first_fill_t is None:
            first_fill_t = t
        m0 = mid_at(w, t)
        m30 = mid_at(w, t + 30)
        val = (lambda m: None if m is None else (m if o.side == "UP" else 1 - m))
        settle = None if up_wins is None else float(up_wins == (o.side == "UP"))
        fills.append({"t": t, "side": o.side, "px": o.q, "qty": qty, "how": how,
                      "phase": phase(),
                      "drift30": None if m0 is None or m30 is None else val(m30) - val(m0),
                      "drift_settle": None if settle is None else settle - o.q})
        other = _other(o.side)
        rem = qty
        while rem > 1e-9 and held[other]:
            px2, q2, t2, ph2 = held[other][0]
            use = min(rem, q2)
            pairs.append({"t": t, "qty": use, "cost": o.q + px2,
                          "phase": ph2, "idx": cyc[0] + 1})
            rem -= use
            if q2 - use > 1e-9:
                held[other][0] = (px2, q2 - use, t2, ph2)
            else:
                held[other].pop(0)
        if rem > 1e-9:
            held[o.side].append((o.q, rem, t, phase()))
        elif not held["UP"] and not held["DOWN"]:
            cyc[0] += 1

    for tr in w.trades:
        t = tr["t"]
        while next_reprice <= t and next_reprice < end:
            decide(next_reprice)
            next_reprice += p.reprice_s
        if t >= end:
            break
        for side, o in list(orders.items()):
            if t < o.live_t or o.filled >= o.size - 1e-9:
                continue
            how = hits(o, tr)
            if how is None:
                continue
            qty = tr["qty"]
            if how == "at":
                use = min(o.ahead, qty)
                o.ahead -= use
                qty -= use
            if qty > 1e-9:
                f = min(o.size - o.filled, qty)
                o.filled += f
                on_fill(o, f, t, how)
                if o.filled >= o.size - 1e-9:
                    orders.pop(side, None)
                    decide(t)

    # settlement
    def leg_pnl(side, px, qty):
        if up_wins is None:
            return 0.0
        return ((1.0 if up_wins == (side == "UP") else 0.0) - px) * qty

    matched = {"initial": 0.0, "subsequent": 0.0}
    for pr in pairs:
        ph = pr["phase"]
        matched[ph] += (1.0 - pr["cost"]) * pr["qty"]
    resid = {"initial": 0.0, "subsequent": 0.0}
    unmatched_qty = 0.0
    for s in ("UP", "DOWN"):
        for px, q, _t, ph in held[s]:
            resid[ph] += leg_pnl(s, px, q)
            unmatched_qty += q
    return {"window": w.name, "outcome_up": up_wins, "pairs": pairs,
            "fills": fills, "first_fill_t": first_fill_t,
            "cycles": cyc[0],
            "first_pair_t": next((x["t"] for x in pairs if x["idx"] == 1 and cyc[0] >= 1), None),
            "matched": matched, "resid": resid, "unmatched_qty": unmatched_qty,
            "net": sum(matched.values()) + sum(resid.values())}


def _other(s):
    return "DOWN" if s == "UP" else "UP"


def _med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 4) if xs else None


def summarise(results: Sequence[dict]) -> dict:
    n = len(results)
    initial = [r for r in results if r["cycles"] >= 1]
    p2 = [pr for r in results for pr in r["pairs"] if pr["idx"] == 2]
    p3 = [pr for r in results for pr in r["pairs"] if pr["idx"] == 3]
    c2 = sum(1 for r in results if r["cycles"] >= 2)
    c3 = sum(1 for r in results if r["cycles"] >= 3)
    fills = [f for r in results for f in r["fills"]]
    traded = [r for r in results if r["fills"]]
    one_leg = [r for r in results if r["fills"] and r["cycles"] == 0]
    return {
        "windows": n,
        "windows_with_fill": len(traded),
        "initial_pair_rate": round(len(initial) / n, 3) if n else None,
        "median_t_first_pair_s": _med([r["first_pair_t"] for r in results]),
        "pair1_med_cost": _med([pr["cost"] for r in initial for pr in r["pairs"] if pr["idx"] == 1]),
        "pair2_windows": c2, "pair2_med_cost": _med([x["cost"] for x in p2]),
        "pair3_windows": c3, "pair3_med_cost": _med([x["cost"] for x in p3]),
        "one_leg_windows": len(one_leg),
        "unmatched_qty": round(sum(r["unmatched_qty"] for r in results), 3),
        "matched_initial": round(sum(r["matched"]["initial"] for r in results), 4),
        "resid_initial": round(sum(r["resid"]["initial"] for r in results), 4),
        "matched_subsequent": round(sum(r["matched"]["subsequent"] for r in results), 4),
        "resid_subsequent": round(sum(r["resid"]["subsequent"] for r in results), 4),
        "net": round(sum(r["net"] for r in results), 4),
        "drift30_med": _med([f["drift30"] for f in fills]),
        "drift_settle_mean": (round(statistics.fmean(
            [f["drift_settle"] for f in fills if f["drift_settle"] is not None]), 4)
            if any(f["drift_settle"] is not None for f in fills) else None),
        "fills": len(fills),
        "through_share": (round(sum(f["how"] == "through" for f in fills) / len(fills), 3)
                          if fills else None),
    }


def run_grid(windows: Sequence[Window], ceilings=CEILINGS, modes=MODES,
             queue_mults=(1.0, 2.0), **kw) -> List[dict]:
    rows = []
    for qm in queue_mults:
        for c in ceilings:
            for m in modes:
                p = Params(ceiling=c, mode=m, queue_mult=qm, **kw)
                res = [simulate_window(w, p) for w in windows]
                rows.append({"ceiling": c, "mode": m, "queue_mult": qm,
                             **summarise(res),
                             "per_window": [{"w": r["window"], "net": round(r["net"], 4),
                                             "cycles": r["cycles"]} for r in res]})
    return rows


# ---------------------------------------------------------------- loaders

def load_md_root(root: Path, markets: Optional[Sequence[str]] = None,
                 length_s: float = 300.0) -> List[Window]:
    """Full-depth md_capture parts (src.md_capture). Window open is parsed
    from the slug suffix ``...-YYYY-MM-DD-HHMMz``."""
    from datetime import datetime, timezone
    from src import md_capture as mc
    per: Dict[str, dict] = {}
    for e in mc.replay(root, markets=markets):
        if e.kind not in ("book", "trade") or "btc-updown-5m" not in (e.market or ""):
            continue
        d = per.setdefault(e.market, {"books": [], "trades": []})
        t = e.recv_ns / 1e9
        if e.kind == "book":
            b = [[_f(x[0]), _f(x[1])] for x in (e.bids or [])]
            a = [[_f(x[0]), _f(x[1])] for x in (e.asks or [])]
            b = sorted([x for x in b if None not in x], key=lambda x: -x[0])
            a = sorted([x for x in a if None not in x], key=lambda x: x[0])
            d["books"].append({"t": t, "b": b, "a": a, "full": True})
        else:
            r = e.record
            px, qty = _f(r.get("px")), _f(r.get("qty"))
            if px is None or not qty:
                continue
            s = str(r.get("side") or "").lower()
            agg = "buy" if s in ("buy", "b", "bid", "yes") else (
                "sell" if s in ("sell", "s", "ask", "no") else None)
            d["trades"].append({"t": t, "px": px, "qty": qty, "agg": agg})
    out = []
    for m, d in sorted(per.items()):
        try:
            t0 = datetime.strptime(m[-16:], "%Y-%m-%d-%H%Mz").replace(
                tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
        sh = lambda xs: [dict(x, t=x["t"] - t0) for x in xs if 0 <= x["t"] - t0 <= length_s]
        tr, bk = sh(d["trades"]), sh(d["books"])
        pre = [dict(x, t=0.0) for x in d["books"] if x["t"] < t0][-1:]
        if tr and (bk or pre):
            out.append(Window(m, length_s, tr, pre + bk))
    return out


def load_prints_and_steps(trades_path: Path, step_paths: Sequence[Path],
                          min_trades: int = 1000, length_s: float = 300.0) -> List[Window]:
    """Touch-only data: PMUS_TRADE_ROWS prints (px, qty, aggressor, BBO) plus
    L5_BTC5M_STEP depth_at_decision (touch sizes, every ~5 s)."""
    from datetime import datetime, timezone
    steps: Dict[str, list] = {}
    for sp in step_paths:
        for s in json.loads(Path(sp).read_text()):
            d = s.get("depth_at_decision") or {}
            m = s.get("market") or ""
            bb, ba = _f(d.get("bid")), _f(d.get("ask"))
            bs, as_ = _f(d.get("bid_shares")), _f(d.get("ask_shares"))
            if None in (bb, ba, bs, as_) or not s.get("utc"):
                continue
            ts = datetime.fromisoformat(s["utc"]).timestamp()
            steps.setdefault(m, []).append((ts, bb, bs, ba, as_))
    by: Dict[str, list] = {}
    for line in Path(trades_path).read_text().splitlines():
        r = json.loads(line)
        by.setdefault(f"cpc-btc-updown-5m-{r['d']}-{r['m']}z", []).append(r)
    out = []
    for m, rows in sorted(by.items()):
        if len(rows) < min_trades or m not in steps:
            continue
        t0 = datetime.strptime(m[-16:], "%Y-%m-%d-%H%Mz").replace(tzinfo=timezone.utc).timestamp()
        day = m[-16:-6]
        trades, books = [], []
        st = sorted(steps[m])
        for r in rows:
            ts = datetime.fromisoformat(f"{day}T{r['tt']}+00:00").timestamp() - t0
            px, q, b, a = _f(r["px"]), _f(r["q"]), _f(r.get("b")), _f(r.get("a"))
            if px is None or not q:
                continue
            trades.append({"t": ts, "px": px, "qty": q, "agg": r.get("dir")})
            if b is not None and a is not None and b < a:
                # touch size: latest STEP sample if same price, else STEP size
                # at the nearest sample (ASSUMED stable between samples)
                j = max(0, bisect.bisect_right([x[0] for x in st], ts + t0) - 1)
                s = st[j]
                bs = s[2] if abs(s[1] - b) < 1e-9 else s[2]
                as_ = s[4] if abs(s[3] - a) < 1e-9 else s[4]
                books.append({"t": ts, "b": [[b, bs]], "a": [[a, as_]], "full": False})
        out.append(Window(m, length_s, trades, books))
    return out


def fmt_table(rows: Sequence[dict]) -> str:
    cols = ["ceiling", "mode", "queue_mult", "initial_pair_rate", "median_t_first_pair_s",
            "pair1_med_cost", "pair2_windows", "pair2_med_cost", "pair3_windows", "pair3_med_cost",
            "one_leg_windows", "unmatched_qty", "matched_initial", "resid_initial",
            "matched_subsequent", "resid_subsequent", "net", "drift30_med",
            "drift_settle_mean", "fills", "through_share"]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(c)) for c in cols) + " |")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--root", type=Path, help="md_capture parts dir (full depth)")
    src.add_argument("--prints", type=Path, help="PMUS trade-rows jsonl (touch-only mode)")
    ap.add_argument("--steps", type=Path, action="append", default=[],
                    help="STEP json lists (touch-only mode)")
    ap.add_argument("--market", action="append")
    ap.add_argument("--sub-ceiling", type=float, default=0.96)
    ap.add_argument("--max-pairs", type=int, default=3)
    ap.add_argument("--min-trades", type=int, default=1000)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    if a.root:
        ws = load_md_root(a.root, a.market)
    else:
        ws = load_prints_and_steps(a.prints, a.steps, a.min_trades)
        if a.market:
            ws = [w for w in ws if w.name in a.market]
    rows = run_grid(ws, sub_ceiling=a.sub_ceiling, max_pairs=a.max_pairs)
    meta = {"label": LABEL, "windows": [w.name for w in ws],
            "outcomes_up": {w.name: w.outcome_up() for w in ws},
            "full_depth": all(b.get("full") for w in ws for b in w.books)}
    if a.json:
        a.json.write_text(json.dumps({"meta": meta, "rows": rows}, indent=1))
    print(json.dumps(meta))
    print(fmt_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
