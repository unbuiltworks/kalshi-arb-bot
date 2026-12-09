#!/usr/bin/env python3
"""REPLAY FILL-MODEL FIDELITY on the live Friday campaign. OFFLINE, read-only.

Input: the Friday reference ledger dir (dev/l5-btc5m-friday-reference,
analysis/l5/btc5m/friday_reference/data): orders.csv (379 live orders with
limit, side, qty, venue insert / last-transact time, post_only), fills.csv
(194 venue fills, 175 MAKER + 19 TAKER), steps.csv (the lane's own ~5 s book
reads with top-of-book size), window_states.csv, settlement.csv.

The replay's fill model (fill_lifecycle/hybrid_heldout.py) is applied
OPEN-LOOP to the orders the live lane actually placed:
  maker  fills, whole qty at its limit, when a later book TRADES THROUGH it
         (UP at b: ask <= b - tick; DOWN at d: UP bid >= 1 - d + tick),
         no fill at the touch, no queue; a cancel whose price is traded
         through within 2 s after it is counted filled (cancel lost race).
  taker  fills the unmatched qty at the side's ask + 1 tick, fee 0.11 p(1-p).
The tape is the lane's own STEP books (the only Friday book record; the
recorder was not run). Steps without a readable book are skipped.

Horizons for a maker order:
  LIFE   live lifetime [insert, last transact] (cancel time, or fill time
         for a live-filled order: "would the replay have filled it by then")
  EXT    for live-FILLED orders the life is extended to the next same-side
         order the lane placed (or window end): the replay never sees the
         live fill, so the order would have kept resting until repriced.
         Cancelled orders keep their real cancel time.
Placement at insert, from the placing step's book in the side's own space:
  BEHIND  limit < best bid;  JOIN  = best bid;  IMPROVE  bid < limit < ask;
  TAKER   post_only = 0.
Open-loop caveat: the replay is not allowed to change later decisions.
No raw order ids are printed. Labels: live = venue-confirmed fills and
venue settlement; replay = MODELED.
"""
import csv, json, sys
from bisect import bisect_right
from collections import defaultdict

TICK = 0.01
LAT = 2.0


def fl(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def sbook(side, b, a):
    return (b, a) if side == "UP" else (round(1 - a, 4), round(1 - b, 4))


def through(side, px, b, a):
    return a <= px - TICK + 1e-9 if side == "UP" else b >= (1 - px) + TICK - 1e-9


def touch(side, px, b, a):
    return a <= px + 1e-9 if side == "UP" else b >= (1 - px) - 1e-9


def load(d):
    rd = lambda n: list(csv.DictReader(open(f"{d}/{n}")))  # noqa: E731
    orders, fills, steps = rd("orders.csv"), rd("fills.csv"), rd("steps.csv")
    win = {r["window"]: r["winner"] for r in rd("settlement.csv")}
    venue = {r["window"]: fl(r["settled_net_usd"]) for r in rd("settlement.csv")}
    ws = rd("window_states.csv")
    book = defaultdict(list)          # window -> [(t, bid, ask, p_up, bid_sh, ask_sh)]
    placed_at = {}
    for r in steps:
        for oid in filter(None, r["placed_ids"].split(";")):
            placed_at[oid] = r
        b, a = fl(r["yes_bid"]), fl(r["yes_ask"])
        if b is None or a is None:
            continue
        book[r["window"]].append((fl(r["t_s"]), b, a, fl(r["p_up"]),
                                  fl(r["yes_bid_shares"]), fl(r["yes_ask_shares"])))
    for w in book:
        book[w].sort()
    fill_of = {r["order_id"]: r for r in fills}
    return orders, fills, book, placed_at, fill_of, win, venue, ws


def classify(o, st):
    if o["post_only"] == "0":
        return "TAKER"
    b, a = fl(st["yes_bid"]), fl(st["yes_ask"])
    if b is None or a is None:
        return "NO_BOOK"
    sb, sa = sbook(o["side"], b, a)
    px = fl(o["limit_own"])
    if px < sb - 1e-9:
        return "BEHIND"
    if abs(px - sb) < 1e-9:
        return "JOIN"
    return "IMPROVE" if px < sa - 1e-9 else "AT_ASK"


def replay_fill(o, bk, t0, t1, rule, race):
    for (t, b, a, *_r) in bk:
        if t0 < t <= t1 and rule(o["side"], fl(o["limit_own"]), b, a):
            return t
    if race:
        for (t, b, a, *_r) in bk:
            if t1 < t <= t1 + LAT and rule(o["side"], fl(o["limit_own"]), b, a):
                return t
    return None


def main(d):
    orders, fills, book, placed_at, fill_of, win, venue, ws = load(d)
    orders.sort(key=lambda r: (r["window"], fl(r["t_insert_s"])))
    nxt = {}
    by_ws = defaultdict(list)
    for o in orders:
        by_ws[(o["window"], o["side"])].append(o)
    for k, lst in by_ws.items():
        for i, o in enumerate(lst):
            nxt[o["order_id"]] = fl(lst[i + 1]["t_insert_s"]) if i + 1 < len(lst) else 300.0
    rows = []
    for o in orders:
        w, side = o["window"], o["side"]
        st = placed_at.get(o["order_id"])
        cls = classify(o, st) if st else "NO_BOOK"
        ti, tl = fl(o["t_insert_s"]), fl(o["t_last_s"])
        px, q = fl(o["limit_own"]), fl(o["qty"])
        live = o["order_id"] in fill_of
        lf = fill_of.get(o["order_id"])
        won = 1.0 if win[w] == side else 0.0
        rec = {"w": w, "side": side, "cls": cls, "px": px, "q": q, "ti": ti,
               "live": live, "won": won,
               "live_px": fl(lf["own_price"]) if lf else None,
               "live_t": fl(lf["t_fill_s"]) if lf else None,
               "venue_fee": fl(lf["venue_fee"]) if lf else 0.0}
        bk = book[w]
        if cls == "TAKER":
            i = bisect_right([x[0] for x in bk], ti) - 1
            if i >= 0:
                _, b, a, *_x = bk[i]
                sb, sa = sbook(side, b, a)
                fpx = round(sa + TICK, 4)
                rec.update(rp_px=fpx, rp_fee=0.11 * fpx * (1 - fpx), book_ask=sa)
            rows.append(rec)
            continue
        t_ext = max(tl, nxt[o["order_id"]]) if live else tl
        for tag, rule in (("tt", through), ("touch", touch)):
            rec[f"{tag}_life"] = replay_fill(o, bk, ti, tl, rule, not live)
            rec[f"{tag}_ext"] = replay_fill(o, bk, ti, t_ext, rule, not live)
        rows.append(rec)
    return rows, win, venue, ws, fills, book


def pnl(q, px, won, fee=0.0):
    return q * (won - px) - fee


def report(rows, win, venue, ws, fills, book):
    out = []
    P = out.append
    mk = [r for r in rows if r["cls"] != "TAKER"]
    P("A. ORDER-LEVEL FILL FIDELITY, maker orders (open loop, live order flow)")
    P(f"maker orders {len(mk)}, live filled {sum(r['live'] for r in mk)}; "
      f"taker orders {sum(r['cls']=='TAKER' for r in rows)}, live filled "
      f"{sum(r['live'] for r in rows if r['cls']=='TAKER')}")
    for hz in ("tt_life", "tt_ext", "touch_life", "touch_ext"):
        P(f"\n  rule/horizon = {hz}")
        P("  class    n  live_fill rp_fill  both live_only rp_only  live_qty rp_qty  "
          "live_settle$ rp_settle$  live$/ct rp$/ct")
        for cls in ("BEHIND", "JOIN", "IMPROVE", "AT_ASK", "NO_BOOK", "ALL"):
            rs = [r for r in mk if cls == "ALL" or r["cls"] == cls]
            if not rs:
                continue
            lf = [r for r in rs if r["live"]]
            rf = [r for r in rs if r[hz] is not None]
            both = sum(1 for r in rs if r["live"] and r[hz] is not None)
            lq, rq = sum(r["q"] for r in lf), sum(r["q"] for r in rf)
            ls = sum(pnl(r["q"], r["live_px"], r["won"], r["venue_fee"]) for r in lf)
            rsx = sum(pnl(r["q"], r["px"], r["won"]) for r in rf)
            P(f"  {cls:8}{len(rs):4} {len(lf):6} {len(rf):8} {both:6} {len(lf)-both:6} "
              f"{len(rf)-both:7} {lq:9.2f} {rq:6.2f} {ls:+11.4f} {rsx:+10.4f} "
              f"{ls/lq if lq else 0:+8.4f} {rsx/rq if rq else 0:+7.4f}")
    # fill timing for co-filled orders
    dt = sorted(r["tt_ext"] - r["live_t"] for r in mk if r["live"] and r["tt_ext"] is not None)
    if dt:
        P(f"\n  replay fill time - live fill time (tt_ext, co-filled, n={len(dt)}): "
          f"p10 {dt[len(dt)//10]:+.1f}s p50 {dt[len(dt)//2]:+.1f}s p90 {dt[9*len(dt)//10]:+.1f}s")
    pi = [r["live_px"] - r["px"] for r in mk if r["live"]]
    P(f"  maker price improvement live vs limit: max {max(pi):+.4f} (fills at limit)")

    P("\nB. WINDOW SETTLEMENT P&L, live vs replay fill model on the same orders "
      "(maker: tt_ext; taker: replay price+fee, unmatched qty not re-derived)")
    P("window winner venue$   live_fills$ rp_tt_ext$ rp_tt_life$ rp_touch_ext$ live_qty rp_qty")
    T = defaultdict(float)
    for w in sorted(win):
        rs = [r for r in rows if r["w"] == w]
        lv = sum(pnl(r["q"], r["live_px"], r["won"], r["venue_fee"]) for r in rs if r["live"])
        tk = [r for r in rs if r["cls"] == "TAKER" and r["live"] and "rp_px" in r]
        tkp = sum(pnl(r["q"], r["rp_px"], r["won"], r["q"] * r["rp_fee"]) for r in tk)
        vals = {}
        for hz in ("tt_ext", "tt_life", "touch_ext"):
            vals[hz] = sum(pnl(r["q"], r["px"], r["won"]) for r in rs
                           if r["cls"] != "TAKER" and r[hz] is not None) + tkp
        lq = sum(r["q"] for r in rs if r["live"])
        rq = sum(r["q"] for r in rs if r["cls"] != "TAKER" and r["tt_ext"] is not None) + \
            sum(r["q"] for r in tk)
        for k, v in (("venue", venue[w]), ("live", lv), ("lq", lq), ("rq", rq), *vals.items()):
            T[k] += v
        P(f"{w}  {win[w]:5} {venue[w]:+8.4f} {lv:+10.4f} {vals['tt_ext']:+10.4f} "
          f"{vals['tt_life']:+10.4f} {vals['touch_ext']:+12.4f} {lq:7.2f} {rq:6.2f}")
    P(f"TOTAL        {T['venue']:+8.4f} {T['live']:+10.4f} {T['tt_ext']:+10.4f} "
      f"{T['tt_life']:+10.4f} {T['touch_ext']:+12.4f} {T['lq']:7.2f} {T['rq']:6.2f}")

    P("\nC. THE 19 LIVE TAKER FILLS vs the replay's taker model at the same moment")
    P("window side qty  limit live_px book_ask+1t rp_fee/ct venue_fee modeled_fee(live_px) won  pair_vs_basis")
    pv = {r["order_id"]: r["taker_pair_cost_vs_avg_basis"] for r in ws}
    fid = {(f["window"], f["side"], f["t_fill_s"]): f["order_id"] for f in fills}
    tk = [r for r in rows if r["cls"] == "TAKER"]
    S = defaultdict(float)
    for r in tk:
        if not r["live"]:
            P(f"{r['w']}  {r['side']:4} {r['q']:.2f} {r['px']:.2f}  NOT FILLED (cancelled)")
            continue
        oid = fid.get((r["w"], r["side"], f"{r['live_t']:.3f}"))
        mf = 0.11 * r["live_px"] * (1 - r["live_px"])
        S["n"] += 1; S["q"] += r["q"]; S["notional"] += r["q"] * r["live_px"]
        S["venue_fee"] += r["venue_fee"]; S["mod_fee"] += r["q"] * mf
        S["rp_cost"] += r["q"] * (r.get("rp_px", 0) + r.get("rp_fee", 0))
        S["live_settle"] += pnl(r["q"], r["live_px"], r["won"], r["venue_fee"])
        S["rp_settle"] += pnl(r["q"], r["rp_px"], r["won"], r["q"] * r["rp_fee"])
        S["px_gap"] += r["q"] * (r["rp_px"] - r["live_px"])
        P(f"{r['w']}  {r['side']:4} {r['q']:.2f} {r['px']:.2f}  {r['live_px']:.2f}   "
          f"{r.get('rp_px', float('nan')):.2f}        {r.get('rp_fee', 0):.4f}    "
          f"{r['venue_fee']:.4f}    {mf:.4f}             {int(r['won'])}    {pv.get(oid, '')}")
    P(f"TOTAL n={int(S['n'])} qty {S['q']:.2f} notional ${S['notional']:.4f}; venue fees "
      f"${S['venue_fee']:.4f}; modeled 0.11p(1-p) fee ${S['mod_fee']:.4f}; live cost "
      f"${S['notional']+S['venue_fee']:.4f} vs replay cost ${S['rp_cost']:.4f} "
      f"(replay price gap ${S['px_gap']:+.4f}, fee gap ${S['mod_fee']-S['venue_fee']:+.4f})")
    P(f"      settlement of the taker shares alone: live ${S['live_settle']:+.4f}, "
      f"replay-priced ${S['rp_settle']:+.4f}. Rebates: none recorded on any fill.")
    return "\n".join(out)


if __name__ == "__main__":
    rows, *rest = main(sys.argv[1])
    print(report(rows, *rest))
    if len(sys.argv) > 2:
        json.dump([{k: v for k, v in r.items()} for r in rows], open(sys.argv[2], "w"), indent=0)
