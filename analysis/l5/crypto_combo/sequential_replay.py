"""Inventory-aware SEQUENTIAL replay: maker first leg, then maker or selective-taker
completion via the same-market complement or a logically equivalent contract.
RESEARCH ONLY: offline, on recorded data, with a fixed pre-declared policy.

Data: recorder PMUS_LADDER_ROWS (books) and PMUS_TRADE_ROWS (prints) from service
71b6ea99 (read-only get-logs), reduced to `store.json`; the published references and
settlement values come from `GET /v1/market/slug/{slug}` (`ptb_all.txt`).

No hindsight. At every decision instant the policy sees only:
  * the latest recorded book snapshot at or before that instant;
  * prints with trade_time at or before that instant;
  * references published by then (an up/down `priceToBeat` counts as known
    REF_DELAY_S after windowStart).
Settlement values are read only at the end, to mark inventory.

Conservative execution:
  * Every order goes live LATENCY_S after the decision.
  * A maker BUY YES at p fills only from prints with px < p (trade THROUGH),
    timestamped at or after go-live, and only up to the printed size.
    A maker BUY NO at c is a YES offer at 1-c and fills only from prints with
    px > 1-c. A requote resets the order and loses queue position.
  * A taker sweeps the first book snapshot at or after go-live, never the book
    it decided on. A taker pays fee 0.11*C*p*(1-p), rounded up to the cent per
    level. Makers pay 0 and no rebate is counted.
  * Unfilled first legs are cancelled. EVERY filled contract, matched or not,
    is marked to its settlement value.
"""
from __future__ import annotations

import bisect
import json
import random
import sys
from datetime import datetime
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from src import pmus_crypto_combo as cc  # noqa: E402

TICK = F(1, 100)
THETA = F(11, 100)
LATENCY_S = 1.0
REF_DELAY_S = 5.0
DESC = "60 BRTI prices simple average, rounded to the nearest 2 decimal places."


def ts(s):
    s = s.rstrip("Z")
    if "." in s:
        a, b = s.split(".")
        s = a + "." + b[:6]
    return datetime.fromisoformat(s + "+00:00").timestamp()


class Market:
    def __init__(self, slug, books, trades, ref, settle, start, end):
        self.slug, self.ref, self.settle = slug, F(ref), F(settle)
        self.start, self.end = ts(start), ts(end)
        self.bt = [b[0] for b in books]
        self.books = books
        self.trades = sorted((ts(t[1]), F(t[2]), F(t[3])) for t in trades)
        self.tt = [t[0] for t in self.trades]
        self.contract = cc.contract_from_market({
            "slug": slug, "description": DESC, "feeCoefficient": 0.11,
            "assetPriceTerms": {"marketType": "ASSET_PRICE_MARKET_TYPE_UP_DOWN", "indexSymbol": "BRTI",
                                "windowStart": start, "windowEnd": end, "priceToBeat": {"value": ref}}})

    def book_at(self, t, after=False):
        if after:
            i = bisect.bisect_left(self.bt, t)
            return None if i >= len(self.bt) else self._b(i)
        i = bisect.bisect_right(self.bt, t) - 1
        return None if i < 0 else self._b(i)

    def _b(self, i):
        _, bids, asks = self.books[i]
        return cc.book_from_payload({"bids": bids, "asks": asks}, self.bt[i])

    def through_volume(self, side, price, t0, t1):
        """Size printed THROUGH a resting maker bid on `side` at `price` in (t0, t1]."""
        i, j = bisect.bisect_left(self.tt, t0), bisect.bisect_right(self.tt, t1)
        v = F(0)
        for _, px, q in self.trades[i:j]:
            if (side == "YES" and px < price) or (side == "NO" and px > 1 - price):
                v += q
        return v

    def pays(self, side):
        up = self.settle >= self.ref
        return int(up) if side == "YES" else int(not up)


def floor_tick(x):
    return F(int(x / TICK)) * TICK


class Policy:
    def __init__(self, qty=F(5), open_delay=20.0, open_cancel_before_end=60.0, maker_pair_cap=F(96, 100),
                 taker_pair_cap=F(98, 100), stop_before_end=10.0, step=5.0, cross=False):
        self.__dict__.update(locals())
        del self.__dict__["self"]


def equivalents(held_mkt, held_side, pool, t):
    """Contracts+sides that, together with held_side on held_mkt, give a
    guaranteed floor >= 1 per unit, using only references known at t."""
    out = [(held_mkt, "NO" if held_side == "YES" else "YES")]
    for m in pool:
        if m is held_mkt or m.end != held_mkt.end or t < m.start + REF_DELAY_S:
            continue
        for side in ("YES", "NO"):
            ev = cc.evaluate({held_mkt.slug: held_mkt.contract, m.slug: m.contract},
                             [cc.Leg(held_mkt.slug, held_side, F(1), [], F(0), F(0)),
                              cc.Leg(m.slug, side, F(1), [], F(0), F(0))])
            if ev.floor_payoff >= 1:
                out.append((m, side))
    return out


def run_window(first, pool, pol: Policy):
    """One window: return a dict with fills, matched/residual split and settled P&L."""
    t0 = first.start + pol.open_delay
    b = first.book_at(t0)
    rec = {"window": first.slug, "opened": False}
    if b is None:
        return rec
    yb, nb = b.bid_for("YES"), b.bid_for("NO")
    if yb is None or nb is None:
        return rec
    side, price = ("YES", yb) if yb <= nb else ("NO", nb)
    rec.update(opened=True, side=side, open_px=float(price))
    # ---- first leg: maker at best bid, trade-through fills only
    live, deadline = t0 + LATENCY_S, first.end - pol.open_cancel_before_end
    filled, t, tfill = F(0), live, None
    while t < deadline and filled < pol.qty:
        t1 = min(t + pol.step, deadline)
        v = first.through_volume(side, price, t, t1)
        if v > 0:
            filled = min(pol.qty, filled + v)
            tfill = t1
        t = t1
    filled = floor_tick(filled)
    rec["first_filled"] = float(filled)
    if filled <= 0:
        rec["pnl"] = 0.0
        return rec
    cost = price * filled
    held = [(first, side, filled, cost)]
    remaining = filled
    # ---- completion loop
    t = tfill
    comp_t = None
    resting = None  # (mkt, side, px, live_at)
    stop = first.end - pol.stop_before_end
    while t < stop and remaining > 0:
        cands = equivalents(first, side, pool if pol.cross else [], t)
        # maker fill on the resting order over (t-step, t]
        if resting is not None:
            m, s, px, la = resting
            v = m.through_volume(s, px, max(la, t - pol.step), t)
            if v > 0:
                q = floor_tick(min(remaining, v))
                if q > 0:
                    held.append((m, s, q, px * q))
                    remaining -= q
                    comp_t = comp_t or t
                    if remaining <= 0:
                        break
        # selective taker: the best equivalent ask, seen now, executed on the next book
        best = None
        for m, s in cands:
            bk = m.book_at(t)
            if bk is None:
                continue
            asks = bk.asks_for(s)
            if asks:
                a = asks[0][0]
                if price + a + cc.fee_raw(THETA, F(1), a) <= pol.taker_pair_cap and (best is None or a < best[2]):
                    best = (m, s, a)
        if best is not None:
            m, s, a = best
            bk = m.book_at(t + LATENCY_S, after=True)
            if bk is not None:
                got, notional, fee = F(0), F(0), F(0)
                for p, q in bk.asks_for(s):
                    if price + p + cc.fee_raw(THETA, F(1), p) > pol.taker_pair_cap or got >= remaining:
                        break
                    take = floor_tick(min(q, remaining - got))
                    got += take
                    notional += p * take
                    fee += cc.fee_conservative(THETA, take, p)
                if got > 0:
                    held.append((m, s, got, notional + fee))
                    remaining -= got
                    comp_t = comp_t or t
                    rec["taker_used"] = True
                    resting = None
                    if remaining <= 0:
                        break
        # (re)quote the maker complement: the best equivalent bid, capped by the pair cap
        best = None
        for m, s in cands:
            bk = m.book_at(t)
            if bk is None:
                continue
            bid = bk.bid_for(s)
            if bid is None:
                continue
            px = min(bid, floor_tick(pol.maker_pair_cap - price))
            if px > 0 and (best is None or px > best[2]):
                best = (m, s, px)
        if best is not None and (resting is None or resting[:3] != best):
            resting = (best[0], best[1], best[2], t + LATENCY_S)
        t += pol.step
    # ---- settle: mark EVERYTHING held to its settlement value
    payoff = sum((m.pays(s) * q for m, s, q, _ in held), F(0))
    spent = sum((c for *_, c in held), F(0))
    matched = filled - remaining
    rec.update(completed=remaining <= 0, matched=float(matched), residual=float(remaining),
               time_to_complete_s=None if comp_t is None else round(comp_t - tfill, 1),
               pnl=float(payoff - spent), cross_used=any(m is not first for m, *_ in held[1:]))
    # residual P&L: the unmatched part of the first leg
    rec["residual_pnl"] = float(remaining * (first.pays(side) - price))
    return rec


def load(store_path, ptb_path):
    st = json.load(open(store_path))
    meta = {l.split()[0]: l.split() for l in open(ptb_path) if l.strip()}
    mk = {}
    for slug, row in meta.items():
        books = st["books"].get(slug, [])
        trades = st["trades"].get(slug, [])
        if not books or not trades:
            continue
        mk[slug] = Market(slug, books, trades, row[1], row[2], row[3], row[4])
    return mk


LAST_RECORDED = 1796834400.0 + 1800  # 16:30Z on 2026-12-09 (recorder pull end 16:32Z)


def covered(m):
    # full window inside the recorded span; books may stop early (empty book near
    # expiry) -- the policy then has no fresh book and takes no taker action
    return (m.bt[0] <= m.start + 10 and m.tt and m.tt[0] <= m.start + 30
            and m.end <= LAST_RECORDED)


def summarize(rows, n_boot=5000, seed=7):
    opened = [r for r in rows if r.get("opened")]
    filled = [r for r in rows if r.get("first_filled", 0) > 0]
    comp = [r for r in filled if r.get("completed")]
    pnl = [r["pnl"] for r in rows if "pnl" in r]
    rnd = random.Random(seed)
    boots = sorted(sum(rnd.choice(pnl) for _ in pnl) / len(pnl) for _ in range(n_boot)) if pnl else []
    ttc = sorted(r["time_to_complete_s"] for r in comp if r.get("time_to_complete_s") is not None)
    return {"windows": len(rows), "opened": len(opened), "first_leg_filled": len(filled),
            "completed": len(comp),
            "completion_prob": round(len(comp) / len(filled), 3) if filled else None,
            "median_time_to_complete_s": ttc[len(ttc) // 2] if ttc else None,
            "taker_completions": sum(1 for r in comp if r.get("taker_used")),
            "cross_completions": sum(1 for r in comp if r.get("cross_used")),
            "net_pnl_usd": round(sum(pnl), 4),
            "mean_pnl_per_window": round(sum(pnl) / len(pnl), 4) if pnl else None,
            "boot95_mean_per_window": [round(boots[int(.025 * n_boot)], 4), round(boots[int(.975 * n_boot)], 4)] if boots else None,
            "matched_pnl_usd": round(sum(r["pnl"] - r.get("residual_pnl", 0) for r in filled), 4),
            "residual_pnl_usd": round(sum(r.get("residual_pnl", 0) for r in filled), 4),
            "worst_window_usd": round(min(pnl), 4) if pnl else None}


def main(store, ptb, out):
    mk = load(store, ptb)
    m5 = sorted((m for s, m in mk.items() if "-5m-" in s and covered(m)), key=lambda m: m.start)
    m15 = sorted((m for s, m in mk.items() if "-15m-" in s and covered(m)), key=lambda m: m.start)
    pool = list(mk.values())
    hours = (max(m.end for m in m5) - min(m.start for m in m5)) / 3600
    res = {"data_hours_5m": round(hours, 2), "policy": None, "variants": {}}
    for cap_name, cap in (("taker_cap_0.98", F(98, 100)), ("taker_cap_0.99", F(99, 100)), ("taker_off", F(0))):
        base = dict(taker_pair_cap=cap)
        pol = {
            "A_btc5m_standalone_same_market": (m5, Policy(**base)),
            "B_btc15m_same_market": (m15, Policy(open_cancel_before_end=120, **base)),
            "C_btc15m_cross_complete": (m15, Policy(open_cancel_before_end=120, cross=True, **base)),
            "D_btc5m_last_window_cross_complete": ([m for m in m5 if any(x.end == m.end for x in m15)],
                                                   Policy(cross=True, **base)),
            "D0_btc5m_last_window_same_market": ([m for m in m5 if any(x.end == m.end for x in m15)],
                                                 Policy(**base)),
        }
        for name, (ws, p) in pol.items():
            rows = [run_window(w, pool, p) for w in ws]
            s = summarize(rows)
            s["capacity_note"] = "qty %s per window; %s windows/day at this cadence" % (
                float(p.qty), round(len(ws) / hours * 24))
            res["variants"]["%s|%s" % (name, cap_name)] = s
    res["policy"] = {k: str(v) for k, v in Policy().__dict__.items()}
    Path(out).write_text(json.dumps(res, indent=1))
    for k, v in res["variants"].items():
        print(k, json.dumps(v))


if __name__ == "__main__":
    main(*sys.argv[1:4])
