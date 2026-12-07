"""Kalshi hourly-crypto strike-ladder "Win-Win" scan.  RESEARCH ONLY.

Read-only: unauthenticated public GETs through the repo's existing public
client (`src.kalshi_l5_collector._get`).  No orders, no signed calls, no
credentials anywhere in this module.  Every number it emits is a
SNAPSHOT / THEORETICAL figure -- nothing is executed.

Structure scanned ("Win-Win" by full settlement payoff vector):
    BUY q YES on the lower strike K1  +  BUY q NO on the higher strike K2
    (same reference index, same expiry, K1 <= K2)
    settlement payoff:  below K1 -> q | between -> 2q | above K2 -> q
    net floor = q - all-in cost(q) - fees(q)
K1 == K2 is the degenerate same-strike YES+NO pair (pays q everywhere).
Unequal quantities can never raise the floor (floor = min(a, b) - cost, and
every extra contract costs > 0), so the integer optimum is a == b == q and
the optimisation is over q against displayed depth.

Triples: a 3-strike structure's per-contract floor is a convex combination
of 2-strike structures, so it cannot be positive when no pair is; its only
use is extra depth.  `best_triple` therefore splits one side over two
strikes (merged ask book) and is only evaluated where a pair is positive.

Fees: Kalshi quadratic taker fee, ceil to the cent of
    0.07 * fee_multiplier * C * P * (1 - P)
as coded in `src/fee_calc.py` (which cites the official fee schedule,
effective 2026-02-05) and confirmed per series from the public
`/series/{ticker}` fields `fee_type == "quadratic"`, `fee_multiplier`.
Applied per price level swept (each level is a distinct P), which is >= the
single-ceil figure and so conservative.

Books: Kalshi lists BIDS only.  YES ask = 1 - best NO bid; NO ask = 1 - best
YES bid; ask depth is the opposing bid's size.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from fractions import Fraction as F
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# KXDOGED exists but its listing carries no numeric floor_strike, so it
# yields no ladder group here; it is deliberately not scanned.
SERIES = ("KXBTCD", "KXETHD", "KXSOLD", "KXXRPD")
TAKER_RATE = F(7, 100)       # src/fee_calc.py / config.settings.TAKER_FEE_RATE
MAKER_RATE = F(175, 10000)   # src/fee_calc.py / config.settings.MAKER_FEE_RATE
MAX_LEG_GAP_S = 3.0          # max time between the two legs' book reads
MIN_REQ_INTERVAL_S = 1.00    # well under 2 req/s (0.55-0.70 s drew HTTP 429)
MAX_BOOKS_PER_GROUP = 12
ONE = F(1)
Level = Tuple[F, int]        # (ask price in dollars, integer contracts)

TAKER_BOTH = "IMMEDIATE_TAKER_BOTH_LEGS_AT_DISPLAYED_DEPTH"
LEG_RISK = "REQUIRES_MAKER_FILL_OR_SEQUENTIAL_LEGGING"


# ---------------------------------------------------------------- pure maths
def ceil_cent(x: F) -> F:
    c = x * 100
    return F(-((-c.numerator) // c.denominator), 100)


def fee(qty: int, price: F, rate: F = TAKER_RATE, mult: F = ONE) -> F:
    """ceil-to-cent of rate*mult*C*P*(1-P); mirrors src/fee_calc.py."""
    if qty <= 0 or price <= 0 or price >= 1:
        return F(0)
    return ceil_cent(rate * mult * qty * price * (1 - price))


def asks_from_bids(opposing_bids: Sequence[Sequence[Any]]) -> List[Level]:
    """Opposing-side bid ladder -> this side's ask ladder, cheapest first.
    Fractional displayed size is floored to whole contracts."""
    out = []
    for px, sz in opposing_bids or []:
        p, q = ONE - F(str(px)), int(float(sz))
        if q > 0 and 0 < p < 1:
            out.append((p, q))
    return sorted(out)


def bids(side_bids: Sequence[Sequence[Any]]) -> List[Level]:
    out = [(F(str(px)), int(float(sz))) for px, sz in side_bids or []]
    return sorted([x for x in out if x[1] > 0], reverse=True)


def sweep(asks: Sequence[Level], qty: int, mult: F = ONE) -> Optional[Tuple[F, F]]:
    """(cost, taker fee) of lifting `qty` from `asks`; None if depth short."""
    cost = f = F(0)
    left = qty
    for p, q in asks:
        take = min(q, left)
        if take:
            cost += take * p
            f += fee(take, p, TAKER_RATE, mult)
            left -= take
        if not left:
            return cost, f
    return None


def payoff_vector(legs: Sequence[Tuple[str, float, int]],
                  strikes: Sequence[float]) -> List[int]:
    """Gross settlement payoff per interval for legs (side, strike, qty) of
    'above K' contracts.  Intervals: below strikes[0], between consecutive
    strikes, above strikes[-1]  (len(strikes)+1 entries)."""
    ks = sorted(set(strikes))
    out = []
    for i in range(len(ks) + 1):
        # representative settlement value inside interval i
        above = set(ks[:i])            # strikes the settle value exceeds
        out.append(sum(q for side, k, q in legs
                       if (side == "yes") == (k in above)))
    return out


def best_pair(yes_asks: Sequence[Level], no_asks: Sequence[Level],
              mult: F = ONE, cap: int = 100000) -> Dict[str, Any]:
    """Integer q maximising  q - cost - fees  for q YES(K1) + q NO(K2).
    Enumerates every q while the marginal pair is < $1 (beyond that the
    floor can only fall)."""
    res = {"top_cost": None, "depth_q": 0, "prefee_q": 0, "prefee_floor": F(0),
           "q": 0, "floor": F(0), "cost": F(0), "fees": F(0),
           "fee_at_1": None, "net_at_1": None, "net_at_100": None}
    if not yes_asks or not no_asks:
        return res
    res["top_cost"] = yes_asks[0][0] + no_asks[0][0]
    res["depth_q"] = min(sum(q for _, q in yes_asks), sum(q for _, q in no_asks))
    for n in (1, 100):
        a, b = sweep(yes_asks, n, mult), sweep(no_asks, n, mult)
        if a and b:
            res["net_at_%d" % n] = n - a[0] - b[0] - a[1] - b[1]
            if n == 1:
                res["fee_at_1"] = a[1] + b[1]
    ya = [[p, q] for p, q in yes_asks]
    na = [[p, q] for p, q in no_asks]
    yi = ni = 0
    cost = F(0)
    ytak: Dict[F, int] = {}
    ntak: Dict[F, int] = {}
    q = 0
    while yi < len(ya) and ni < len(na) and q < cap:
        py, pn = ya[yi][0], na[ni][0]
        if py + pn >= 1:
            break
        # step to the next q; fee is re-evaluated at every integer q because
        # the ceil makes it non-monotone per contract
        q += 1
        cost += py + pn
        ytak[py] = ytak.get(py, 0) + 1
        ntak[pn] = ntak.get(pn, 0) + 1
        ya[yi][1] -= 1
        na[ni][1] -= 1
        if not ya[yi][1]:
            yi += 1
        if not na[ni][1]:
            ni += 1
        fees = (sum(fee(c, p, TAKER_RATE, mult) for p, c in ytak.items())
                + sum(fee(c, p, TAKER_RATE, mult) for p, c in ntak.items()))
        if q - cost > res["prefee_floor"]:
            res["prefee_floor"], res["prefee_q"] = q - cost, q
        # ties -> larger q (same floor, more gross payout)
        if q - cost - fees >= res["floor"] and q - cost - fees > 0:
            res.update(q=q, floor=q - cost - fees, cost=cost, fees=fees)
    return res


def merge(a: Sequence[Level], b: Sequence[Level]) -> List[Level]:
    return sorted(list(a) + list(b))


def best_triple(yes_lo: Sequence[Level], no_mid: Sequence[Level],
                no_hi: Sequence[Level], mult: F = ONE) -> Dict[str, Any]:
    """q YES(K1) + NO split across K2 and K3 (K1 <= K2 <= K3): payoff
    q / 2q / q+b3 / q, floor q - cost - fees.  Merged NO ask book.  The
    mirror (YES split, single NO) is the same call with sides swapped."""
    return best_pair(yes_lo, merge(no_mid, no_hi), mult)


def classify(yes_ask: Optional[F], yes_bid: Optional[F], no_ask: Optional[F],
             no_bid: Optional[F], mult: F = ONE, tick: F = F(1, 100)
             ) -> Dict[str, Optional[F]]:
    """Per-contract net at reference size 100 under each execution mode.
    Maker leg = JOIN the current best bid on that side (unfilled, queue
    behind displayed size -> leg risk), charged the maker formula from
    src/fee_calc.py as a conservative assumption."""
    def leg(px, rate):
        return None if px is None or not 0 < px < 1 else px + fee(100, px, rate, mult) / 100
    modes = {"taker_taker": (leg(yes_ask, TAKER_RATE), leg(no_ask, TAKER_RATE)),
             "taker_yes_maker_no": (leg(yes_ask, TAKER_RATE), leg(no_bid, MAKER_RATE)),
             "maker_yes_taker_no": (leg(yes_bid, MAKER_RATE), leg(no_ask, TAKER_RATE)),
             "maker_maker": (leg(yes_bid, MAKER_RATE), leg(no_bid, MAKER_RATE))}
    return {k: (None if a is None or b is None else ONE - a - b)
            for k, (a, b) in modes.items()}


# ------------------------------------------------------------ market grouping
def settlement_reference(m: Dict[str, Any]) -> str:
    """Rules text with every number removed -> identical for strikes that
    share index, averaging rule and clock time."""
    txt = (m.get("rules_primary") or "")
    txt = re.sub(r"(above|below|between)\s+\$?[\d,.\-]*\d", r"\1 <K>", txt)
    return re.sub(r"\s+", " ", txt).strip()


def group_key(m: Dict[str, Any]) -> Tuple:
    return (m.get("event_ticker"), m.get("close_time"),
            m.get("expected_expiration_time"), m.get("strike_type"),
            settlement_reference(m))


def group_markets(markets: Sequence[Dict[str, Any]]) -> Dict[Tuple, List[Dict[str, Any]]]:
    """Only 'greater' (above-K) binaries with a numeric strike; legs that
    differ in expiry or settlement reference land in different groups and
    are therefore never paired."""
    out: Dict[Tuple, List[Dict[str, Any]]] = {}
    for m in markets:
        if m.get("strike_type") != "greater" or m.get("floor_strike") is None:
            continue
        if m.get("status") not in ("active", "open", None):
            continue
        out.setdefault(group_key(m), []).append(m)
    for v in out.values():
        v.sort(key=lambda x: float(x["floor_strike"]))
    return out


def _px(v: Any) -> Optional[F]:
    try:
        p = F(str(v))
    except (ValueError, TypeError, ZeroDivisionError):
        return None
    return p if 0 < p < 1 else None


def bbo_scan(group: Sequence[Dict[str, Any]], mult: F = ONE) -> Dict[str, Any]:
    """All strike pairs of one group at top-of-book from the listing
    response (one HTTP response => one coherent-ish snapshot), plus the
    monotonicity diagnostics."""
    rows = [{"t": m["ticker"], "k": float(m["floor_strike"]),
             "ya": _px(m.get("yes_ask_dollars")), "yb": _px(m.get("yes_bid_dollars")),
             "na": _px(m.get("no_ask_dollars")), "nb": _px(m.get("no_bid_dollars"))}
            for m in group]
    st = {"strikes": len(rows), "pairs": 0, "pairs_quotable": 0,
          "prefee_pos": 0, "postfee_pos_at_100": 0, "leg_risk_pos": 0,
          "leg_risk_one_maker_pos": 0,
          "same_strike_prefee_pos": 0,
          "viol_bid_gt_ask": 0, "viol_bid_gt_bid": 0, "viol_ask_gt_ask": 0,
          "near": [], "cands": []}
    for i, lo in enumerate(rows):
        for hi in rows[i:]:
            same = hi is lo
            st["pairs"] += 1
            if not same:
                # YES(lower) must be worth >= YES(higher)
                if lo["ya"] is not None and hi["yb"] is not None and hi["yb"] > lo["ya"]:
                    st["viol_bid_gt_ask"] += 1      # executable both sides
                if lo["yb"] is not None and hi["yb"] is not None and hi["yb"] > lo["yb"]:
                    st["viol_bid_gt_bid"] += 1      # non-executable
                if lo["ya"] is not None and hi["ya"] is not None and hi["ya"] > lo["ya"]:
                    st["viol_ask_gt_ask"] += 1      # non-executable
            if lo["ya"] is None or hi["na"] is None:
                modes = classify(lo["ya"], lo["yb"], hi["na"], hi["nb"], mult)
                if any(v is not None and v > 0 for v in modes.values()):
                    st["leg_risk_pos"] += 1
                continue
            st["pairs_quotable"] += 1
            cost = lo["ya"] + hi["na"]
            modes = classify(lo["ya"], lo["yb"], hi["na"], hi["nb"], mult)
            rec = {"yes": lo["t"], "no": hi["t"], "k1": lo["k"], "k2": hi["k"],
                   "cost": cost, "net100": modes["taker_taker"], "modes": modes}
            st["near"].append(rec)
            if cost < 1:
                st["prefee_pos"] += 1
                st["same_strike_prefee_pos"] += same
                st["cands"].append(rec)
                if modes["taker_taker"] is not None and modes["taker_taker"] > 0:
                    st["postfee_pos_at_100"] += 1
            elif any(v is not None and v > 0 for k, v in modes.items()
                     if k != "taker_taker"):
                st["leg_risk_pos"] += 1
                st["leg_risk_one_maker_pos"] += any(
                    modes[k] is not None and modes[k] > 0
                    for k in ("taker_yes_maker_no", "maker_yes_taker_no"))
    st["near"].sort(key=lambda r: r["cost"])
    st["near"] = st["near"][:5]
    return st


def active_strikes(group: Sequence[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """Strikes with a real two-sided quote, nearest the money first."""
    act = []
    for m in group:
        ya, na = _px(m.get("yes_ask_dollars")), _px(m.get("no_ask_dollars"))
        if ya is not None and na is not None:
            act.append((abs(ya - F(1, 2)), m))
    act.sort(key=lambda x: x[0])
    return sorted([m for _, m in act[:limit]], key=lambda x: float(x["floor_strike"]))


# ------------------------------------------------------------------ I/O layer
class Client:
    def __init__(self, get: Optional[Callable] = None,
                 min_interval: float = MIN_REQ_INTERVAL_S):
        if get is None:
            from src import kalshi_l5_collector as kc   # existing public client
            kc.UA = "ladder-scan-research/1.0 (read-only; public endpoints only)"
            get = kc._get
        self._get, self._min, self._last, self.n = get, min_interval, 0.0, 0
        self.n429 = 0

    def get(self, path: str, params: Optional[dict] = None) -> dict:
        wait = self._min - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(3):
            self._last = time.time()
            self.n += 1
            try:
                return self._get(path, params)
            except Exception as e:                  # noqa: BLE001
                if getattr(e, "code", None) != 429 or attempt == 2:
                    raise
                self.n429 += 1
                time.sleep(3.0 * (attempt + 1))     # back off, stay polite
        raise RuntimeError("unreachable")

    def markets(self, series: str) -> List[dict]:
        out, cursor = [], None
        while True:
            r = self.get("/markets", {"series_ticker": series, "status": "open",
                                      "limit": 1000, "cursor": cursor})
            out += r.get("markets") or []
            cursor = r.get("cursor")
            if not cursor or not r.get("markets"):
                return out

    def book(self, ticker: str) -> Dict[str, Any]:
        t0 = time.time()
        r = self.get("/markets/%s/orderbook" % ticker, {"depth": 0})
        t1 = time.time()
        ob = r.get("orderbook_fp") or r.get("orderbook") or {}
        yb = ob.get("yes_dollars") or []
        nb = ob.get("no_dollars") or []
        return {"t": (t0 + t1) / 2, "rtt": t1 - t0,
                "yes_asks": asks_from_bids(nb), "no_asks": asks_from_bids(yb),
                "yes_bids": bids(yb), "no_bids": bids(nb)}


def eval_depth(yes_t: str, no_t: str, by: Dict[str, dict], bn: Dict[str, dict],
               mult: F, max_gap: float) -> Dict[str, Any]:
    gap = abs(by["t"] - bn["t"])
    r = best_pair(by["yes_asks"], bn["no_asks"], mult)
    r.update(yes=yes_t, no=no_t, gap_s=round(gap, 3), fresh=gap <= max_gap)
    return r


def scan_once(cl: Client, series: Sequence[str] = SERIES,
              max_gap: float = MAX_LEG_GAP_S,
              max_books: int = MAX_BOOKS_PER_GROUP) -> Dict[str, Any]:
    out = {"ts": time.time(), "label": "SNAPSHOT/THEORETICAL - nothing executed",
           "groups": [], "depth_structures": [], "errors": []}
    for s in series:
        try:
            ser = cl.get("/series/%s" % s).get("series") or {}
            if ser.get("fee_type") != "quadratic":
                out["errors"].append("%s fee_type=%r not quadratic; skipped"
                                     % (s, ser.get("fee_type")))
                continue
            mult = F(str(ser.get("fee_multiplier", 1)))
            groups = group_markets(cl.markets(s))
        except Exception as e:                      # noqa: BLE001
            out["errors"].append("%s: %r" % (s, e))
            continue
        for key, grp in groups.items():
            st = bbo_scan(grp, mult)
            act = active_strikes(grp, max_books)
            g = {"series": s, "event": key[0], "close_time": key[1],
                 "expiration": key[2], "reference": key[4], "fee_mult": mult,
                 "active_strikes": len(act),
                 **{k: v for k, v in st.items() if k != "cands"}}
            books: Dict[str, dict] = {}
            for m in act:
                try:
                    books[m["ticker"]] = cl.book(m["ticker"])
                except Exception as e:              # noqa: BLE001
                    out["errors"].append("%s: %r" % (m["ticker"], e))
            tk = [m["ticker"] for m in act if m["ticker"] in books]
            dp = {"pairs": 0, "stale_gap": 0, "prefee_pos": 0, "postfee_pos": 0,
                  "max_gap_s": 0.0}
            best_near = None
            for i, a in enumerate(tk):
                for b in tk[i:]:
                    r = eval_depth(a, b, books[a], books[b], mult, max_gap)
                    dp["pairs"] += 1
                    dp["max_gap_s"] = max(dp["max_gap_s"], r["gap_s"])
                    if r["top_cost"] is not None and (
                            best_near is None or r["top_cost"] < best_near["top_cost"]):
                        best_near = {k: r[k] for k in
                                     ("yes", "no", "top_cost", "net_at_1",
                                      "net_at_100", "gap_s")}
                    if r["prefee_q"] <= 0:
                        continue
                    if not r["fresh"]:
                        # too far apart: re-read both legs back-to-back
                        dp["stale_gap"] += 1
                        try:
                            ba, bb = cl.book(a), (cl.book(b) if b != a else None)
                            r = eval_depth(a, b, ba, bb or ba, mult, max_gap)
                            r["confirm_reread"] = True
                        except Exception as e:      # noqa: BLE001
                            out["errors"].append("confirm %s/%s: %r" % (a, b, e))
                            continue
                        if not r["fresh"] or r["prefee_q"] <= 0:
                            continue
                    dp["prefee_pos"] += 1
                    r.update(series=s, event=key[0],
                             mode=TAKER_BOTH if r["q"] > 0 else None)
                    if r["q"] > 0:
                        dp["postfee_pos"] += 1
                        # depth extension with a third strike (higher NO)
                        for c in tk[tk.index(b) + 1:]:
                            t3 = best_triple(books[a]["yes_asks"], books[b]["no_asks"],
                                             books[c]["no_asks"], mult)
                            if t3["floor"] > r["floor"] and max(
                                    abs(books[c]["t"] - books[x]["t"]) for x in (a, b)) <= max_gap:
                                r.setdefault("triples", []).append(
                                    {"no2": c, "q": t3["q"], "floor": t3["floor"]})
                    out["depth_structures"].append(r)
            g["depth"] = dp
            g["depth_near"] = best_near
            out["groups"].append(g)
    out["requests"] = cl.n
    out["http_429"] = cl.n429
    out["elapsed_s"] = round(time.time() - out["ts"], 1)
    return out


def _json(o: Any) -> Any:
    if isinstance(o, F):
        return float(round(o, 6))
    raise TypeError(type(o))


def summarize(sc: Dict[str, Any]) -> Dict[str, Any]:
    g = sc["groups"]
    tot = lambda k: sum(x[k] for x in g)            # noqa: E731
    dtot = lambda k: sum(x["depth"][k] for x in g)  # noqa: E731
    return {"events": len(g), "strikes": tot("strikes"), "bbo_pairs": tot("pairs"),
            "bbo_pairs_quotable": tot("pairs_quotable"),
            "bbo_prefee_pos": tot("prefee_pos"),
            "bbo_postfee_pos_at_100": tot("postfee_pos_at_100"),
            "bbo_leg_risk_pos": tot("leg_risk_pos"),
            "bbo_leg_risk_one_maker_pos": sum(x.get("leg_risk_one_maker_pos", 0) for x in g),
            "viol_bid_gt_ask": tot("viol_bid_gt_ask"),
            "viol_bid_gt_bid": tot("viol_bid_gt_bid"),
            "viol_ask_gt_ask": tot("viol_ask_gt_ask"),
            "depth_pairs": dtot("pairs"), "depth_stale_gap": dtot("stale_gap"),
            "depth_prefee_pos": dtot("prefee_pos"),
            "depth_postfee_pos": dtot("postfee_pos"),
            "max_leg_gap_s": max([x["depth"]["max_gap_s"] for x in g] or [0]),
            "requests": sc.get("requests"), "http_429": sc.get("http_429"), "elapsed_s": sc.get("elapsed_s"),
            "errors": len(sc["errors"])}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scans", type=int, default=1)
    ap.add_argument("--interval", type=float, default=120.0,
                    help="seconds between scan starts")
    ap.add_argument("--series", default=",".join(SERIES))
    ap.add_argument("--max-gap", type=float, default=MAX_LEG_GAP_S)
    ap.add_argument("--max-books", type=int, default=MAX_BOOKS_PER_GROUP)
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    cl = Client()
    fh = open(a.out, "a") if a.out else None
    for i in range(a.scans):
        t0 = time.time()
        sc = scan_once(cl, a.series.split(","), a.max_gap, a.max_books)
        if fh:
            fh.write(json.dumps(sc, default=_json) + "\n")
            fh.flush()
        print(json.dumps({"scan": i, "utc": time.strftime(
            "%H:%M:%S", time.gmtime(sc["ts"])), **summarize(sc)}, default=_json),
            flush=True)
        if i + 1 < a.scans:
            time.sleep(max(0.0, a.interval - (time.time() - t0)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
