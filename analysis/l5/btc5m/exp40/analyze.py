#!/usr/bin/env python3
"""BTC5m exp40 analyzer: offline join of lane logs, recorder tape and settlement.

OFFLINE AND READ-ONLY. It reads saved Railway log dumps (the JSON that
`get-logs` returns: {"deploy": [{"timestamp", "message"}, ...]}) and writes
per-order feature rows plus aggregates. It places nothing, reads no
credential and opens no socket.

Inputs
  --lane      lane log dumps (service "lane"): L5_BTC5M_STEP,
              L5_BTC5M_SESSION_REPORT, L5_BTC5M_MIDWINDOW_SETTLEMENT lines.
  --recorder  recorder log dumps: PMUS_LADDER_ROWS (4-rung book, the
              PMUS_WS_BOOK_LOG family) and PMUS_TRADE_ROWS.
  --campaign  LABEL=HHMM,HHMM,... market windows that belong to a campaign
              (repeatable). Markets not listed are ignored.
  --rows-out  per-order rows (JSONL). These carry venue order ids and our
              fills: account data. Write them to a scratch directory, never
              into the repository.
  --agg-out   aggregate JSON. Aggregates only: safe to commit.

  --check-recorder SLUG[,SLUG...]  with --recorder only: the pre-arm check
              that the recorder is capturing these markets (see README).

Conventions
  * Polymarket US BTC5m markets have ONE book, quoted in UP terms. A DOWN buy
    at p rests as an UP sell at 1-p. Every side-specific feature below is
    transformed into the order's own side: bid_D = 1-ask_U, ask_D = 1-bid_U,
    mid_D = 1-mid_U, DOWN bid rungs = UP ask rungs at 1-p.
  * Signed taker flow is in the order's own side: + means takers bought our
    side (UP: taker buy of UP; DOWN: taker sell of UP).
  * QUEUE POSITION IS AN ESTIMATE. It is the displayed size on our side's bid
    at our price at placement, decremented by prints at our price. The venue
    does not publish queue position; pro-rata, hidden size, cancels ahead of
    us and tape truncation all make the true value differ. Never report it as
    actual.
  * Labels follow the validation standard: shadow placements are
    COUNTERFACTUAL, never trades; settlement values are SETTLEMENT ARITHMETIC
    on venue-confirmed fills; the outcome is read from the lane's settlement
    P&L where it is identified, otherwise inferred from the terminal tape and
    labelled so.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import hashlib
import json
import math
import random
import statistics
import sys
from datetime import datetime, timezone

TICK = 0.01
MARKOUTS_S = (1, 5, 15, 30, 60)
FLOW_S = (5, 15, 30)
PAIR_THRESHOLDS = (0.96, 0.98, 1.00)
NEAREST_AFTER_S = 2.0        # README metric 3: nearest snapshot at/after, <= 2 s
COVERAGE_GAP_S = 15.0        # a tape gap longer than this breaks coverage
WINDOW_S = 300


# ----------------------------------------------------------------- parsing
def ts(s):
    """ISO time with up to nanoseconds -> epoch seconds (float)."""
    if s is None:
        return None
    s = str(s).replace("Z", "+00:00")
    if "." in s:
        head, rest = s.split(".", 1)
        frac, tz = rest, ""
        for sep in ("+", "-"):
            if sep in rest:
                frac, tz = rest.split(sep, 1)
                tz = sep + tz
                break
        s = head + "." + frac[:6] + tz
    return datetime.fromisoformat(s).timestamp()


def f(x):
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def entries(paths):
    seen = set()
    for p in paths:
        try:
            doc = json.load(open(p))
        except Exception as e:                            # noqa: BLE001
            print(f"WARN unreadable {p}: {e}", file=sys.stderr)
            continue
        for e in doc.get("deploy", []):
            m = e.get("message", "")
            k = (e.get("timestamp"), hashlib.sha1(m.encode()).hexdigest())
            if k in seen:
                continue
            seen.add(k)
            yield e["timestamp"], m


def body(m):
    try:
        return json.loads(m[m.index("{"):])
    except Exception:                                     # noqa: BLE001
        return None


def window_start(slug):
    # cpc-btc-updown-5m-2026-12-08-1850z
    parts = slug.split("-")
    hhmm = parts[-1].rstrip("z")
    day = "-".join(parts[-4:-1])
    return datetime.fromisoformat(f"{day}T{hhmm[:2]}:{hhmm[2:]}:00+00:00").timestamp()


# ----------------------------------------------------------------- tape
class Tape:
    def __init__(self):
        self.book = collections.defaultdict(list)    # slug -> [(t, bid, ask, bids, asks)]
        self.trades = collections.defaultdict(list)  # slug -> [(t, px, qty, dir)]
        self.emissions = collections.Counter()
        self.truncated = collections.Counter()       # emissions that hit the cap
        self.status = []                             # (t, forced_window_subscribe)

    def load(self, paths, want=lambda s: "updown-5m" in s):
        tkeys = collections.defaultdict(set)
        bkeys = collections.defaultdict(set)
        for stamp, m in entries(paths):
            if m.startswith("PMUS_WS_STATUS"):
                b = body(m) or {}
                if b.get("forced_window_subscribe"):
                    self.status.append((ts(stamp), b["forced_window_subscribe"]))
                continue
            kind = ("L" if m.startswith("PMUS_LADDER_ROWS") else
                    "T" if m.startswith("PMUS_TRADE_ROWS") else None)
            if not kind:
                continue
            b = body(m)
            if not b:
                continue
            cap = b.get("cap_per_market") or 10 ** 9
            for slug, rows in (b.get("markets") or {}).items():
                if not want(slug):
                    continue
                self.emissions[(kind, slug)] += 1
                if len(rows) >= cap:
                    self.truncated[(kind, slug)] += 1
                for r in rows:
                    if kind == "L":
                        k = r.get("t")
                        if k in bkeys[slug]:
                            continue
                        bkeys[slug].add(k)
                        self.book[slug].append((
                            float(r["t"]), f(r.get("bid")), f(r.get("ask")),
                            [(f(p), f(q)) for p, q in r.get("bids") or []],
                            [(f(p), f(q)) for p, q in r.get("asks") or []]))
                    else:
                        k = (r.get("trade_time"), r.get("px"), r.get("qty"),
                             r.get("dir"), r.get("t"))
                        if k in tkeys[slug]:
                            continue
                        tkeys[slug].add(k)
                        t = ts(r.get("trade_time")) or f(r.get("t"))
                        self.trades[slug].append((t, f(r.get("px")), f(r.get("qty")),
                                                  r.get("dir")))
        for d in (self.book, self.trades):
            for v in d.values():
                v.sort(key=lambda x: x[0])
        self._bt = {s: [x[0] for x in v] for s, v in self.book.items()}
        self._tt = {s: [x[0] for x in v] for s, v in self.trades.items()}

    # side transform -------------------------------------------------
    @staticmethod
    def side_view(row, side):
        t, b, a, bids, asks = row
        if side == "UP":
            return dict(t=t, bid=b, ask=a, bids=bids, asks=asks)
        return dict(t=t, bid=None if a is None else round(1 - a, 4),
                    ask=None if b is None else round(1 - b, 4),
                    bids=[(round(1 - p, 4), q) for p, q in asks],
                    asks=[(round(1 - p, 4), q) for p, q in bids])

    def asof(self, slug, t, side):
        ts_ = self._bt.get(slug) or []
        i = bisect.bisect_right(ts_, t) - 1
        if i < 0:
            return None
        v = self.side_view(self.book[slug][i], side)
        v["age_s"] = round(t - v["t"], 3)
        return v

    def nearest_after(self, slug, t, side, within=NEAREST_AFTER_S):
        ts_ = self._bt.get(slug) or []
        i = bisect.bisect_left(ts_, t)
        if i >= len(ts_) or ts_[i] - t > within:
            return None
        return self.side_view(self.book[slug][i], side)

    def max_gap(self, slug, t0, t1):
        ts_ = self._bt.get(slug) or []
        i = bisect.bisect_right(ts_, t0) - 1
        j = bisect.bisect_right(ts_, t1)
        pts = [t0] + [x for x in ts_[max(i + 1, 0):j]] + [t1]
        if i < 0:
            return float("inf")
        return max(b - a for a, b in zip(pts, pts[1:]))

    def trades_between(self, slug, t0, t1):
        ts_ = self._tt.get(slug) or []
        return self.trades[slug][bisect.bisect_left(ts_, t0):bisect.bisect_right(ts_, t1)]


def mid(v):
    if not v or v.get("bid") is None or v.get("ask") is None:
        return None
    return round((v["bid"] + v["ask"]) / 2, 4)


def signed_flow(trades, side):
    s = 0.0
    for _, _, q, d in trades:
        if d not in ("buy", "sell") or q is None:
            continue
        up = q if d == "buy" else -q
        s += up if side == "UP" else -up
    return round(s, 4)


def imbalance(v, levels):
    if not v:
        return None
    bq = sum(q or 0 for _, q in (v["bids"] or [])[:levels])
    aq = sum(q or 0 for _, q in (v["asks"] or [])[:levels])
    return None if bq + aq == 0 else round((bq - aq) / (bq + aq), 4)


def book_features(tape, slug, t, side):
    v = tape.asof(slug, t, side)
    if not v:
        return {"book": None}
    return {"book": {
        "bid": v["bid"], "ask": v["ask"], "mid": mid(v),
        "spread": None if v["bid"] is None or v["ask"] is None else round(v["ask"] - v["bid"], 4),
        "bids": v["bids"], "asks": v["asks"],
        "tape_age_s": v["age_s"],
        "imbalance_l1": imbalance(v, 1), "imbalance_l4": imbalance(v, 4),
    }}


def flow_features(tape, slug, t, side):
    return {f"flow_{w}s": signed_flow(tape.trades_between(slug, t - w, t), side) for w in FLOW_S}


def markouts(tape, slug, t, side, ref_px):
    out = {}
    for h in MARKOUTS_S:
        v = tape.nearest_after(slug, t + h, side)
        m = mid(v)
        out[f"mo_{h}s"] = None if m is None or ref_px is None else round(m - ref_px, 4)
    return out


def prints_at(tape, slug, t0, t1, side, px):
    """Prints that could have traded a resting BUY of `side` at `px`:
    UP: taker SELL of UP at px. DOWN: taker BUY of UP at 1-px. Also counts
    trade-throughs (prices strictly better for a seller)."""
    at = through = 0.0
    n_at = 0
    for _, p, q, d in tape.trades_between(slug, t0, t1):
        if p is None or q is None:
            continue
        if side == "UP":
            if d == "sell" and abs(p - px) < 1e-9:
                at += q; n_at += 1
            elif p < px - 1e-9:
                through += q
        else:
            if d == "buy" and abs(p - (1 - px)) < 1e-9:
                at += q; n_at += 1
            elif p > (1 - px) + 1e-9:
                through += q
    return {"prints_at_px_qty": round(at, 4), "prints_at_px_n": n_at,
            "trade_through_qty": round(through, 4)}


def queue_estimate(tape, slug, t_place, t_end, side, px):
    v = tape.asof(slug, t_place, side)
    ahead = None
    if v:
        for p, q in v["bids"] or []:
            if p is not None and abs(p - px) < 1e-9:
                ahead = q
                break
        if ahead is None and v.get("bid") is not None and px > v["bid"] + 1e-9:
            ahead = 0.0            # we would be the new best bid
    pr = prints_at(tape, slug, t_place, t_end, side, px)
    rem = None if ahead is None else round(max(0.0, ahead - pr["prints_at_px_qty"]), 4)
    return {"queue_ahead_at_place_ESTIMATE": ahead,
            "queue_ahead_at_end_ESTIMATE": rem, **pr,
            "queue_label": "ESTIMATE: displayed size at our price at placement minus prints at our price; not actual queue position"}


def completion_opportunity(tape, slug, t_fill, t_close, side, fill_px):
    opp = "DOWN" if side == "UP" else "UP"
    best = None
    first = {th: None for th in PAIR_THRESHOLDS}
    for row in tape.book.get(slug, []):
        if row[0] < t_fill or row[0] > t_close:
            continue
        v = tape.side_view(row, opp)
        a = v["ask"]
        if a is None:
            continue
        cost = round(fill_px + a, 4)
        if best is None or cost < best[0]:
            best = (cost, round(row[0] - t_fill, 2), "ask")
        for th in PAIR_THRESHOLDS:
            if first[th] is None and cost <= th + 1e-9:
                first[th] = round(row[0] - t_fill, 2)
    # prints: a maker bid on the opposite side at px could have traded
    best_print = None
    for t, p, q, d in tape.trades_between(slug, t_fill, t_close):
        if p is None:
            continue
        opp_px = p if opp == "UP" else round(1 - p, 4)
        cost = round(fill_px + opp_px, 4)
        if best_print is None or cost < best_print[0]:
            best_print = (cost, round(t - t_fill, 2))
    return {"min_pair_cost_via_ask": best and best[0],
            "t_min_via_ask_s": best and best[1],
            "min_pair_cost_via_print": best_print and best_print[0],
            "t_min_via_print_s": best_print and best_print[1],
            **{f"first_le_{th:.2f}_s": first[th] for th in PAIR_THRESHOLDS}}


# ----------------------------------------------------------------- lane
def load_lane(paths, markets):
    steps = collections.defaultdict(list)
    reports = {}
    mid_settle = {}
    for stamp, m in entries(paths):
        if m.startswith("L5_BTC5M_STEP"):
            s = body(m)
            if s and s.get("market") in markets:
                steps[s["market"]].append(s)
        elif "SESSION_REPORT" in m:
            r = body(m)
            if r and r.get("market") in markets:
                prev = reports.get(r["market"])
                if prev is None or (len(r.get("orders") or []), r.get("utc") or "") >= \
                        (len(prev.get("orders") or []), prev.get("utc") or ""):
                    reports[r["market"]] = r
        elif "MIDWINDOW_SETTLEMENT" in m:
            r = body(m) or {}
            for x in (r.get("settlement") or {}).get("settled") or []:
                mid_settle[x["market"]] = f(x.get("settlement_pnl"))
    for v in steps.values():
        v.sort(key=lambda s: s["utc"])
    return steps, reports, mid_settle


def infer_outcome(tape, slug):
    """1.0 if UP won, 0.0 if DOWN, else None, from the last book state at or
    after the window close (or the last state seen)."""
    rows = tape.book.get(slug) or []
    if not rows:
        return None, "NO_TAPE"
    close = window_start(slug) + WINDOW_S
    late = [r for r in rows if r[0] >= close - 10] or rows[-1:]
    r = late[-1]
    b, a = r[1], r[2]
    if (b is not None and b >= 0.95) or (a is None and b is not None and b >= 0.9):
        return 1.0, "TAPE_TERMINAL_BOOK"
    if (a is not None and a <= 0.05) or (b is None and a is not None and a <= 0.1):
        return 0.0, "TAPE_TERMINAL_BOOK"
    return None, "TAPE_AMBIGUOUS"


def settled_check(fills, outcome, lane_pnl):
    """Settlement arithmetic on confirmed fills vs the lane's settlement_pnl."""
    if outcome is None:
        return None
    pnl = 0.0
    for side, px, q, fee in fills:
        pay = outcome if side == "UP" else 1 - outcome
        pnl += q * (pay - px) - fee
    pnl = round(pnl, 6)
    return {"ours": pnl, "lane": lane_pnl,
            "agrees": None if lane_pnl is None else abs(pnl - lane_pnl) < 1e-4}


# ----------------------------------------------------------------- build
def analyze(lane_paths, rec_paths, campaigns):
    market_camp = {}
    for label, hhmms in campaigns.items():
        for h in hhmms:
            market_camp[h] = label
    tape = Tape()
    tape.load(rec_paths)
    all_markets = set(tape.book) | set(tape.trades)
    steps, reports, mid_settle = load_lane(lane_paths, None or _AnySlug())
    markets = sorted(m for m in set(steps) | set(reports)
                     if m.split("-")[-1].rstrip("z") in market_camp)
    rows, windows = [], []
    for slug in markets:
        hhmm = slug.split("-")[-1].rstrip("z")
        camp = market_camp[hhmm]
        w0 = window_start(slug)
        close = w0 + WINDOW_S
        rep = reports.get(slug) or {}
        S = steps.get(slug, [])
        placed = {}
        fills_seq = []
        for s in S:
            t = ts(s["utc"])
            for p in s.get("placed") or []:
                side, px, q, oid = p[0], f(p[1]), f(p[2]), p[3]
                placed[oid] = {"t_decision": t, "step": s, "side": side, "px": px, "qty": q}
            for fl in s.get("fills") or []:
                fills_seq.append((t, fl[0], f(fl[1]), fl[3]))
        lane_pnl = mid_settle.get(slug)
        if lane_pnl is None:
            lane_pnl = f(rep.get("settled_net_usd"))
        outcome, osrc = infer_outcome(tape, slug)
        orders = rep.get("orders") or []
        conf_fills = []
        held = {"UP": 0.0, "DOWN": 0.0}
        cover_ok = slug in all_markets
        for o in sorted(orders, key=lambda o: o["venue"].get("createTime") or ""):
            v = o.get("venue") or {}
            side, px, qty = o["side"], f(o["price"]), f(o["qty"])
            filled = f(o.get("filled_qty")) or 0.0
            t_create = ts(v.get("createTime"))
            t_last = ts(v.get("lastTransactTime")) or t_create
            vs = o.get("venue_state") or v.get("state") or ""
            rejected = "REJECT" in vs
            dec = placed.get(o["venue_order_id"]) or {}
            t_dec = dec.get("t_decision") or t_create
            # inventory at placement: venue-confirmed fills completed before create
            # (venue lastTransactTime of filled orders; STEP fill lines are
            # logged after the lane notices, which can postdate the next order)
            held_now = {"UP": 0.0, "DOWN": 0.0}
            for o2 in orders:
                q2 = f(o2.get("filled_qty")) or 0.0
                t2 = ts((o2.get("venue") or {}).get("lastTransactTime"))
                if q2 > 0 and t2 is not None and t2 <= (t_create or t_dec) and o2 is not o:
                    held_now[o2["side"]] += q2
            opp = "DOWN" if side == "UP" else "UP"
            role = "COMPLETION" if held_now[opp] > held_now[side] + 1e-9 else "OPENING"
            at_place = book_features(tape, slug, t_create or t_dec, side)
            at_dec = book_features(tape, slug, t_dec, side)
            bk = at_place["book"]
            dist_ticks = None if not bk or bk["bid"] is None else round((bk["bid"] - px) / TICK, 2)
            at_bid = dist_ticks is not None and dist_ticks >= -1e-9
            gap = tape.max_gap(slug, t_create, t_last) if t_create else float("inf")
            row = {
                "campaign": camp, "market": slug, "window_start": hhmm,
                "order_ref": hashlib.sha1(o["venue_order_id"].encode()).hexdigest()[:10],
                "venue_order_id": o["venue_order_id"],
                "role": role, "side": side, "price": px, "qty": qty,
                "filled_qty": filled, "state": vs, "rejected": rejected,
                "t_in_window_at_create_s": None if t_create is None else round(t_create - w0, 2),
                "step_log_minus_create_s": None if t_create is None else round(t_dec - t_create, 3),
                "lifetime_s": None if t_create is None else round(t_last - t_create, 3),
                "lane_quote_age_s": f(((dec.get("step") or {}).get("depth") or {}).get("stream_age_s")),
                "lane_step_bid": f((dec.get("step") or {}).get("bid")),
                "lane_step_ask": f((dec.get("step") or {}).get("ask")),
                "dist_from_tape_bid_ticks": dist_ticks, "at_or_below_bid": at_bid,
                "at_decision": at_dec, "at_placement": at_place,
                "flow_at_placement": flow_features(tape, slug, t_create or t_dec, side),
                "markout_after_placement": markouts(tape, slug, t_create or t_dec, side, px),
                "tape_max_gap_s": None if math.isinf(gap) else round(gap, 2),
                "tape_covered": cover_ok and gap <= COVERAGE_GAP_S,
                "fee": f(o.get("venue_fees")) or 0.0,
            }
            if not rejected and t_create:
                row.update(queue_estimate(tape, slug, t_create, t_last, side, px))
            if filled > 0:
                tf = t_last
                row["fill"] = {
                    "t_in_window_s": round(tf - w0, 2),
                    "time_to_fill_s": round(tf - t_create, 3),
                    **book_features(tape, slug, tf, side),
                    "flow": flow_features(tape, slug, tf, side),
                    "markout": markouts(tape, slug, tf, side, px),
                }
                if role == "OPENING":
                    row["completion_opportunity"] = completion_opportunity(
                        tape, slug, tf, close, side, px)
                conf_fills.append((side, px, filled, row["fee"]))
            if outcome is not None:
                pay = outcome if side == "UP" else 1 - outcome
                row["value_at_settlement_per_share"] = round(pay - px - (row["fee"] / filled if filled else 0), 4)
                row["value_label"] = ("SETTLED_ARITHMETIC" if filled else
                                      "COUNTERFACTUAL_IF_FILLED (non-fill; not a trade)")
            rows.append(row)
            if role == "OPENING" and not rejected and t_create:
                # shadow: at-bid buy on the other side at the same moment
                sb = book_features(tape, slug, t_create, opp)["book"]
                if sb and sb["bid"] is not None:
                    spx = sb["bid"]
                    srow = {
                        "campaign": camp, "market": slug, "window_start": hhmm,
                        "role": "SHADOW_OTHER_SIDE_AT_BID", "label": "COUNTERFACTUAL: never placed",
                        "anchor_ref": row["order_ref"], "side": opp, "price": spx,
                        "at_placement": {"book": sb},
                        "flow_at_placement": flow_features(tape, slug, t_create, opp),
                        "markout_after_placement": markouts(tape, slug, t_create, opp, spx),
                        **queue_estimate(tape, slug, t_create, t_last, opp, spx),
                    }
                    q_end = srow["queue_ahead_at_end_ESTIMATE"]
                    srow["would_fill_ESTIMATE"] = bool(
                        srow["trade_through_qty"] > 0 or (q_end is not None and q_end <= 0 and srow["prints_at_px_qty"] > 0))
                    if outcome is not None:
                        pay = outcome if opp == "UP" else 1 - outcome
                        srow["value_at_settlement_per_share"] = round(pay - spx, 4)
                    rows.append(srow)
        up = sum(q for s, _, q, _ in conf_fills if s == "UP")
        dn = sum(q for s, _, q, _ in conf_fills if s == "DOWN")
        cu = sum(p * q for s, p, q, _ in conf_fills if s == "UP")
        cd = sum(p * q for s, p, q, _ in conf_fills if s == "DOWN")
        fees = sum(fe for *_, fe in conf_fills)
        m = min(up, dn)
        avg_u = cu / up if up else 0.0
        avg_d = cd / dn if dn else 0.0
        matched = round(m * (1 - avg_u - avg_d), 6) if m else 0.0
        resid = None
        if outcome is not None:
            ru, rd = up - m, dn - m
            resid = round(ru * (outcome - avg_u) + rd * ((1 - outcome) - avg_d), 6)
        windows.append({
            "campaign": camp, "market": slug, "window_start": hhmm,
            "steps": len(S), "orders": len(orders),
            "tape_book_rows": len(tape.book.get(slug, [])),
            "tape_trade_rows": len(tape.trades.get(slug, [])),
            "ladder_emissions_truncated": f"{tape.truncated.get(('L', slug), 0)}/{tape.emissions.get(('L', slug), 0)}",
            "trade_emissions_truncated": f"{tape.truncated.get(('T', slug), 0)}/{tape.emissions.get(('T', slug), 0)}",
            "outcome_up": outcome, "outcome_source": osrc,
            "up_qty": round(up, 4), "down_qty": round(dn, 4),
            "matched_pnl": matched, "residual_pnl": resid, "fees": round(fees, 6),
            "settled_check": settled_check(conf_fills, outcome, lane_pnl),
        })
    return rows, windows, tape


class _AnySlug:
    def __contains__(self, x):
        return isinstance(x, str) and "updown-5m" in x


# ----------------------------------------------------------------- aggregates
def wilson(k, n, z=1.96):
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 3), round(c + h, 3)]


def cluster_boot(pairs, B=10000, seed=7):
    """pairs: [(cluster, value)] -> mean, median, 95% CI by cluster bootstrap."""
    pairs = [(c, v) for c, v in pairs if v is not None]
    if not pairs:
        return None
    by = collections.defaultdict(list)
    for c, v in pairs:
        by[c].append(v)
    keys = list(by)
    rnd = random.Random(seed)
    means = []
    for _ in range(B):
        vals = []
        for _ in keys:
            vals.extend(by[rnd.choice(keys)])
        means.append(sum(vals) / len(vals))
    means.sort()
    vals = [v for _, v in pairs]
    return {"n": len(vals), "clusters": len(keys), "mean": round(sum(vals) / len(vals), 4),
            "median": round(statistics.median(vals), 4),
            "ci95": [round(means[int(0.025 * B)], 4), round(means[int(0.975 * B) - 1], 4)]}


def aggregate(rows, windows, B=10000):
    out = {}
    real = [r for r in rows if r["role"] in ("OPENING", "COMPLETION")]
    for camp in sorted({r["campaign"] for r in rows}) + ["ALL"]:
        R = [r for r in real if camp == "ALL" or r["campaign"] == camp]
        W = [w for w in windows if camp == "ALL" or w["campaign"] == camp]
        sh = [r for r in rows if r["role"].startswith("SHADOW") and (camp == "ALL" or r["campaign"] == camp)]
        a = {"windows": len(W), "orders": len(R),
             "windows_with_tape": sum(1 for w in W if w["tape_book_rows"] > 0),
             "ladder_truncation": _sum_frac(w["ladder_emissions_truncated"] for w in W),
             "trade_truncation": _sum_frac(w["trade_emissions_truncated"] for w in W),
             "settlement_check": collections.Counter(
                 "agree" if (w["settled_check"] or {}).get("agrees") else
                 "disagree" if (w["settled_check"] or {}).get("agrees") is False else "unchecked"
                 for w in W),
             "matched_pnl": round(sum(w["matched_pnl"] for w in W), 6),
             "residual_pnl": round(sum(w["residual_pnl"] or 0 for w in W), 6),
             "fees": round(sum(w["fees"] for w in W), 6)}
        for role in ("OPENING", "COMPLETION"):
            X = [r for r in R if r["role"] == role]
            rej = [r for r in X if r["rejected"]]
            q = [r for r in X if not r["rejected"]]
            prim = [r for r in q if r["at_or_below_bid"] and r["tape_covered"]]
            filled = [r for r in prim if r["filled_qty"] > 0]
            nonf = [r for r in prim if r["filled_qty"] == 0]
            atp = [r for r in prim if r.get("prints_at_px_n", 0) > 0 and r.get("trade_through_qty", 0) == 0]
            a[role] = {
                "placed": len(X), "rejected": len(rej),
                "reject_rate": round(len(rej) / len(X), 3) if X else None,
                "acked": len(q),
                "acked_at_or_below_bid": sum(1 for r in q if r["at_or_below_bid"]),
                "coverage_gap_excluded": sum(1 for r in q if r["at_or_below_bid"] and not r["tape_covered"]),
                "qualifying": len(prim), "filled": len(filled),
                "p_fill": round(len(filled) / len(prim), 3) if prim else None,
                "p_fill_wilson95": wilson(len(filled), len(prim)),
                "p_fill_given_at_price_print_no_through": (
                    f"{sum(1 for r in atp if r['filled_qty'] > 0)}/{len(atp)}"),
                "value_at_settlement_filled": cluster_boot([(r["market"], r.get("value_at_settlement_per_share")) for r in filled], B),
                "value_at_settlement_nonfilled_COUNTERFACTUAL": cluster_boot([(r["market"], r.get("value_at_settlement_per_share")) for r in nonf], B),
                "markout_fill_5s": cluster_boot([(r["market"], r["fill"]["markout"]["mo_5s"]) for r in filled], B),
                "markout_fill_60s": cluster_boot([(r["market"], r["fill"]["markout"]["mo_60s"]) for r in filled], B),
                "markout_place_5s_nonfilled": cluster_boot([(r["market"], r["markout_after_placement"]["mo_5s"]) for r in nonf], B),
                "time_to_fill_s_median": _med([r["fill"]["time_to_fill_s"] for r in filled]),
                "lane_quote_age_s_median": _med([r["lane_quote_age_s"] for r in q]),
                "step_log_minus_create_s_median": _med([r["step_log_minus_create_s"] for r in q]),
            }
            if role == "OPENING":
                co = [r.get("completion_opportunity") or {} for r in filled]
                a[role]["completion_opportunity"] = {
                    f"share_le_{th:.2f}": (f"{sum(1 for c in co if c.get(f'first_le_{th:.2f}_s') is not None)}/{len(co)}")
                    for th in PAIR_THRESHOLDS}
                a[role]["completion_opportunity"]["median_first_le_0.96_s"] = _med(
                    [c.get("first_le_0.96_s") for c in co])
                a[role]["flow_strata"] = strata(filled)
        a["SHADOW_OTHER_SIDE_AT_BID"] = {
            "n": len(sh), "label": "COUNTERFACTUAL",
            "would_fill_ESTIMATE": sum(1 for r in sh if r.get("would_fill_ESTIMATE")),
            "value_if_filled": cluster_boot([(r["market"], r.get("value_at_settlement_per_share")) for r in sh if r.get("would_fill_ESTIMATE")], B),
            "markout_place_5s": cluster_boot([(r["market"], r["markout_after_placement"]["mo_5s"]) for r in sh], B),
        }
        out[camp] = a
    return out


def strata(filled):
    """Candidate-rule diagnostics (README section 'Engineering decisions')."""
    def split(key):
        g = {"adverse": [], "neutral_or_favourable": [], "missing": []}
        for r in filled:
            k = key(r)
            g["missing" if k is None else "adverse" if k else "neutral_or_favourable"].append(r)
        return {n: {"n": len(v),
                    "mo_60s_mean": _mean([r["fill"]["markout"]["mo_60s"] for r in v]),
                    "value_mean": _mean([r.get("value_at_settlement_per_share") for r in v])}
                for n, v in g.items()}
    fl = lambda r: (r["flow_at_placement"]["flow_15s"] < 0) if r.get("flow_at_placement") else None
    im = lambda r: (None if not r["at_placement"]["book"] or r["at_placement"]["book"]["imbalance_l1"] is None
                    else r["at_placement"]["book"]["imbalance_l1"] < -0.5)
    st = lambda r: None if r.get("lane_quote_age_s") is None else r["lane_quote_age_s"] > 1.0
    return {"R1_adverse_flow_15s": split(fl), "R2_bid_imbalance_lt_-0.5": split(im),
            "R3_quote_age_gt_1s": split(st)}


def _sum_frac(it):
    a = b = 0
    for s in it:
        x, y = s.split("/")
        a += int(x); b += int(y)
    return f"{a}/{b}"


def _med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 3) if xs else None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


# ----------------------------------------------------------------- recorder check
def check_recorder(rec_paths, slugs, horizon_s=120.0):
    """Pre-arm check: each slug must appear in PMUS_WS_STATUS
    forced_window_subscribe or in ladder/trade rows, and the tape must be
    current. Run on a dump of the last few minutes of recorder logs."""
    tape = Tape()
    tape.load(rec_paths, want=lambda s: True)
    now = max([r[0] for v in tape.book.values() for r in v] + [0])
    forced = set(x for _, fs in tape.status for x in fs)
    res = {}
    for s in slugs:
        rows = tape.book.get(s) or []
        res[s] = {"forced_subscribe_seen": s in forced,
                  "ladder_rows": len(rows),
                  "ladder_last_age_s": round(now - rows[-1][0], 1) if rows else None,
                  "trade_rows": len(tape.trades.get(s) or [])}
    live = [r for r in res.values() if r["ladder_rows"]]
    ok = all(r["forced_subscribe_seen"] or r["ladder_rows"] for r in res.values()) and \
        all(r["ladder_last_age_s"] is not None and r["ladder_last_age_s"] <= horizon_s for r in live) and \
        bool(live or forced)
    return {"verdict": "PASS" if ok else "FAIL", "markets": res,
            "note": "PASS needs every named market subscribed (forced or ladder rows) and any market already trading to have ladder rows newer than horizon_s"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lane", nargs="*", default=[])
    ap.add_argument("--recorder", nargs="*", default=[])
    ap.add_argument("--campaign", action="append", default=[])
    ap.add_argument("--rows-out")
    ap.add_argument("--agg-out")
    ap.add_argument("--bootstrap", type=int, default=10000)
    ap.add_argument("--check-recorder")
    a = ap.parse_args()
    if a.check_recorder:
        r = check_recorder(a.recorder, a.check_recorder.split(","))
        print(json.dumps(r, indent=1))
        sys.exit(0 if r["verdict"] == "PASS" else 2)
    camps = {}
    for c in a.campaign:
        k, v = c.split("=", 1)
        camps[k] = v.split(",")
    rows, windows, _ = analyze(a.lane, a.recorder, camps)
    agg = {"labels": "Aggregates only. Values are settlement arithmetic on venue-confirmed fills (filled) or COUNTERFACTUAL (non-fills, shadow). Queue figures are ESTIMATES. Not realized P&L unless the venue credited redemption.",
           "campaigns": aggregate(rows, windows, a.bootstrap),
           "windows": [{k: v for k, v in w.items()} for w in windows]}
    if a.rows_out:
        with open(a.rows_out, "w") as fh:
            for r in rows:
                fh.write(json.dumps(r, default=str) + "\n")
    js = json.dumps(agg, indent=1, default=str)
    if a.agg_out:
        open(a.agg_out, "w").write(js)
    else:
        print(js)


if __name__ == "__main__":
    main()
