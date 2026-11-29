"""Window report: what one live sports window did, from production log slices.

READ-ONLY, OFFLINE. Input: JSON files shaped {"deploy": [{"timestamp",
"message"}, ...]} whose messages are `PMUS_TWO_SIDED {json}`. Any line that
contains L5_LIVE_HB is skipped before it is parsed and is never printed.
Rows repeated across overlapping slices are counted once.

    python3 analysis/l5/sports/throughput/window_report.py winB/*.json
    python3 analysis/l5/sports/throughput/window_report.py winB/*.json \
        --since 2026-11-30T00:00:00Z --until 2026-11-30T06:00:00Z \
        --json winB_report.json

LABELS. Fills are venue-reported fills, NOT realized profit. Markouts are
where the book was after a fill, not an expected value. "Settled net" is
whatever the bot's own PILOT_PNL / CAMPAIGN_ECONOMICS lines state; rewards
only as those lines state them (paid / pending kept apart).

ORDER END IS INFERRED. The bot logs no line when it cancels one order. An
order's end is the earliest of: a FILL for its id that completes its
quantity; the next ORDER on the same market and side (unless it follows
inside 3 s at another price: a ladder level); a reactive_pull /
VOL_PAUSE / intl_guard_pull / extend_pulled on its market (opening legs);
an RN1_QUOTE for its market that no longer wants that side at that price;
released_flat_market / SETTLEMENT_RECORDED / cancelled_all_own; the end of
the window. Resting times are therefore upper bounds to within one loop
pass (about 5 s) and are marked "inferred".
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Optional, Tuple

PREFIX = "PMUS_TWO_SIDED "
FORBIDDEN = "L5_LIVE_HB"
HORIZONS = ("5", "30", "120", "300")
OPENING_PULLS = ("reactive_pull", "VOL_PAUSE", "intl_guard_pull",
                 "extend_pulled")
MARKET_ENDS = ("released_flat_market", "SETTLEMENT_RECORDED")
COMPLETION_STAGES = ("two_sided_complete", "rn1_complete", "complete")


def ts(x: Any) -> Optional[float]:
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace("Z", "+00:00")
    if "." in s:                       # trim nanoseconds to microseconds
        head, _, rest = s.partition(".")
        frac = "".join(c for c in rest if c.isdigit())
        tz = rest[len(frac):]
        s = "%s.%s%s" % (head, frac[:6], tz)
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def iso(t: Optional[float]) -> str:
    return "-" if t is None else datetime.fromtimestamp(
        t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def num(x: Any) -> Optional[float]:
    try:
        if x is None or x == "" or x == "None":
            return None
        return float(x)
    except (TypeError, ValueError):
        return None


def sport(slug: Any) -> str:
    p = str(slug or "").split("-")
    return p[1] if len(p) > 1 else "?"


def load(paths: Iterable[str], since: Optional[float] = None,
         until: Optional[float] = None) -> Tuple[List[dict], Dict[str, int]]:
    """Parsed events sorted by time: {"T": epoch, "kind", ...}."""
    seen, out = set(), []
    stat = Counter()
    for p in paths:
        with open(p) as f:
            doc = json.load(f)
        rows = doc.get("deploy") if isinstance(doc, dict) else doc
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            m = r.get("message")
            if not isinstance(m, str):
                continue
            if FORBIDDEN in m:
                stat["skipped_forbidden"] += 1
                continue
            if not m.startswith(PREFIX):
                stat["other_lines"] += 1
                continue
            key = (r.get("timestamp"), m)
            if key in seen:
                stat["duplicates"] += 1
                continue
            seen.add(key)
            try:
                j = json.loads(m[len(PREFIX):])
            except ValueError:
                stat["unparseable"] += 1
                continue
            if not isinstance(j, dict) or not j.get("kind"):
                continue
            t = ts(j.get("t")) or ts(r.get("timestamp"))
            if t is None:
                continue
            if (since is not None and t < since) or \
                    (until is not None and t > until):
                stat["outside_window"] += 1
                continue
            j["T"] = t
            out.append(j)
            stat["events"] += 1
    out.sort(key=lambda e: e["T"])
    return out, dict(stat)


def pct(v: List[float], q: float) -> Optional[float]:
    if not v:
        return None
    s = sorted(v)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def tw_mean(series: List[Tuple[float, float]], t_end: float
            ) -> Optional[float]:
    """Time-weighted mean of a step series [(t, value)] up to t_end."""
    if not series:
        return None
    tot = dur = 0.0
    for (t, v), (t2, _v) in zip(series, series[1:] + [(t_end, 0.0)]):
        d = max(0.0, t2 - t)
        tot += v * d
        dur += d
    return tot / dur if dur > 0 else series[-1][1]


def counter_delta(series: List[Tuple[float, Optional[float]]]) -> float:
    """Increase of a since-boot counter over the window; a drop is a
    restart and the counter starts again from zero."""
    tot, prev = 0.0, None
    for _t, v in series:
        if v is None:
            continue
        if prev is not None:
            tot += (v - prev) if v >= prev else v
        prev = v
    return tot


# ------------------------------------------------------------ order lives
def order_lives(ev: List[dict], t_end: float) -> List[dict]:
    """One record per ORDER with its inferred end."""
    by_slug: Dict[str, List[dict]] = defaultdict(list)
    for e in ev:
        if e.get("slug"):
            by_slug[str(e["slug"])].append(e)
    global_ends = [e["T"] for e in ev if e["kind"] in (
        "cancelled_all_own", "SAFETY_LATCH")]
    fills: Dict[str, List[dict]] = defaultdict(list)
    for e in ev:
        if e["kind"] == "FILL" and e.get("order_id"):
            fills[str(e["order_id"])].append(e)
    out = []
    for e in ev:
        if e["kind"] != "ORDER" or not e.get("order_id"):
            continue
        slug, side, t0 = str(e["slug"]), str(e.get("side")), e["T"]
        px, qty = num(e.get("px")), num(e.get("qty")) or 0.0
        comp = str(e.get("stage")) in COMPLETION_STAGES or \
            "complete" in str(e.get("stage"))
        end, why = t_end, "window_end"
        fl = fills.get(str(e["order_id"])) or []
        got = sum(num(f.get("qty")) or 0.0 for f in fl)
        full = bool(fl) and got >= qty - 1e-9
        if full:
            # the fill is logged when it is SEEN; seen_late_s puts it back
            end = max(f["T"] - (num(f.get("seen_late_s")) or 0.0)
                      for f in fl)
            end, why = max(t0, end), "filled"
        for x in ([] if full else by_slug[slug]):
            if x["T"] <= t0 or x["T"] >= end:
                continue
            k = x["kind"]
            hit = None
            if k == "ORDER" and str(x.get("side")) == side:
                # a second price on the same side inside 3 s is a ladder
                # level beside this order, not its replacement
                if not (x["T"] - t0 < 3.0 and
                        num(x.get("px")) != px):
                    hit = "replaced"
            elif k in OPENING_PULLS and not comp:
                hit = k
            elif k == "reactive_pull" and comp and \
                    "all" in str(x.get("reason", "")):
                hit = k
            elif k in MARKET_ENDS:
                hit = k
            elif k == "RN1_QUOTE":
                w = (x.get("want") or {}).get(side)
                wp = num((w or {}).get("px")) if isinstance(w, dict) \
                    else None
                if w is None or (px is not None and wp is not None and
                                 abs(wp - px) > 1e-9):
                    hit = "quote_changed"
            if hit:
                end, why = x["T"], hit
                break
        for g in global_ends:
            if t0 < g < end:
                end, why = g, "cancelled_all_own"
        out.append({"order_id": e["order_id"], "slug": slug, "side": side,
                    "px": px, "qty": qty, "stage": e.get("stage"),
                    "completion": comp, "t0": t0, "t1": end, "end": why,
                    "filled_qty": got, "rest_s": max(0.0, end - t0)})
    return out


def touch_at(quotes: List[dict], t: float, side: str, max_age: float = 60.0
             ) -> Tuple[Optional[float], Optional[dict]]:
    """Own-side best bid (in that side's terms) from the latest RN1_QUOTE
    of the market at or before t."""
    best = None
    for q in quotes:
        if q["T"] <= t + 0.5:
            best = q
        else:
            break
    if best is None or t - best["T"] > max_age:
        return None, None
    b, a = num(best.get("bid")), num(best.get("ask"))
    if b is None or a is None:
        return None, best
    return (b if side == "YES" else 1.0 - a), best


# ----------------------------------------------------------------- report
def build(ev: List[dict]) -> Dict[str, Any]:
    if not ev:
        return {"error": "no PMUS_TWO_SIDED events in the input"}
    t0, t1 = ev[0]["T"], ev[-1]["T"]
    hours = max(1e-9, (t1 - t0) / 3600.0)
    kinds = Counter(e["kind"] for e in ev)
    hb = [e for e in ev if e["kind"] == "heartbeat"]
    rep: Dict[str, Any] = {
        "window": {"from": iso(t0), "to": iso(t1), "hours": round(hours, 3),
                   "events": len(ev), "heartbeats": len(hb)},
        "kinds": dict(kinds.most_common())}

    # ---- capital
    cap_series = {k: [] for k in ("resting", "unpaired", "paired",
                                  "committed")}
    for h in hb:
        c = h.get("capital") or {}
        r = num(c.get("resting_orders_usd"))
        u = num(c.get("unpaired_inventory_usd"))
        p = num(c.get("paired_awaiting_settlement_usd"))
        if r is None and u is None and p is None:
            continue
        r, u, p = r or 0.0, u or 0.0, p or 0.0
        for k, v in (("resting", r), ("unpaired", u), ("paired", p),
                     ("committed", r + u + p)):
            cap_series[k].append((h["T"], v))
    pilot = [e for e in ev if e["kind"] == "PILOT_PNL"]
    cash = None
    stop = None
    for p in pilot:
        c = num(((p.get("cash") or {}).get("cash_usd")))
        cash = c if c is not None else cash
        s = num(p.get("loss_stop_usd"))
        stop = s if s is not None else stop
    capital = {}
    for k, s in cap_series.items():
        tw = tw_mean(s, t1)
        pk = max((v for _t, v in s), default=None)
        capital[k] = {"time_weighted_usd": None if tw is None
                      else round(tw, 4),
                      "peak_usd": None if pk is None else round(pk, 4)}
    cm = capital["committed"]
    at_risk = [(t, cap_series["resting"][i][1] + cap_series["unpaired"][i][1])
               for i, (t, _v) in enumerate(cap_series["resting"])]
    capital["at_risk_resting_plus_unpaired"] = {
        "time_weighted_usd": None if not at_risk else round(
            tw_mean(at_risk, t1), 4),
        "peak_usd": None if not at_risk else round(
            max(v for _t, v in at_risk), 4)}
    capital["cash_usd"] = cash
    capital["loss_stop_usd"] = stop
    if cash and cm["time_weighted_usd"] is not None:
        capital["committed_vs_cash_pct"] = {
            "time_weighted": round(100 * cm["time_weighted_usd"] / cash, 2),
            "peak": round(100 * cm["peak_usd"] / cash, 2)}
    if stop and at_risk:
        ar = capital["at_risk_resting_plus_unpaired"]
        capital["at_risk_vs_stop_pct"] = {
            "time_weighted": round(100 * ar["time_weighted_usd"] / stop, 1),
            "peak": round(100 * ar["peak_usd"] / stop, 1)}
    acct = [num((h.get("account_limit") or {}).get("own_resting_worst_usd"))
            for h in hb]
    acct = [x for x in acct if x is not None]
    if acct:
        capital["own_resting_worst_usd_peak"] = max(acct)
    rep["capital"] = capital

    # ---- scale block
    sc_rows = [(h["T"], h.get("scale")) for h in hb
               if isinstance(h.get("scale"), dict)]
    if sc_rows:
        def col(k):
            return [(t, num(s.get(k))) for t, s in sc_rows
                    if num(s.get(k)) is not None]
        room, used, allowed = col("rest_room_usd"), col("rest_used_usd"), \
            col("rest_allowed")
        last = sc_rows[-1][1]
        over = sum(1 for (t, s) in sc_rows
                   if num(s.get("rest_used_usd")) is not None and
                   num(s.get("rest_room_usd")) is not None and
                   num(s["rest_used_usd"]) > num(s["rest_room_usd"]) + 1e-9)
        rep["scale"] = {
            "heartbeats_with_block": len(sc_rows),
            "room_null_heartbeats": sum(
                1 for _t, s in sc_rows if s.get("rest_room_usd") is None),
            "rest_room_usd": {"time_weighted": tw_mean(room, t1),
                              "min": min((v for _t, v in room),
                                         default=None)},
            "rest_used_usd": {"time_weighted": tw_mean(used, t1),
                              "peak": max((v for _t, v in used),
                                          default=None)},
            "rest_allowed": {"time_weighted": tw_mean(allowed, t1),
                             "peak": max((v for _t, v in allowed),
                                         default=None)},
            "used_above_room_heartbeats": over,
            "denied_total": counter_delta(
                [(t, num(s.get("denied_total"))) for t, s in sc_rows]),
            "armed_released": counter_delta(
                [(t, num(s.get("armed_released"))) for t, s in sc_rows]),
            "error_heartbeats": sum(1 for _t, s in sc_rows
                                    if s.get("error")),
            "last": {k: last.get(k) for k in (
                "on", "rest_room_usd", "rest_used_usd", "rest_allowed",
                "rest_denied_now", "denied_total", "armed_released",
                "error")}}

    # ---- orders and their inferred lives
    lives = order_lives(ev, t1)
    quotes: Dict[str, List[dict]] = defaultdict(list)
    for e in ev:
        if e["kind"] == "RN1_QUOTE" and e.get("slug"):
            quotes[str(e["slug"])].append(e)
    dist, edges = [], []
    for o in lives:
        tb, q = touch_at(quotes.get(o["slug"], []), o["t0"], o["side"])
        o["touch_bid"] = tb
        o["behind_touch"] = None if tb is None or o["px"] is None \
            else round(tb - o["px"], 4)
        ed = None
        if q is not None:
            pe = ((q.get("trading_first") or {}).get("pre_reward_edge")
                  or {})
            d_ = pe.get(o["side"])
            if isinstance(d_, dict):
                fc = num(d_.get("fair_conservative"))
                # against the price actually sent (a pause can back the
                # bid off the price the edge line was computed for)
                ed = num(d_.get("trading_edge")) if fc is None or \
                    o["px"] is None else round(fc - o["px"], 4)
        o["edge_at_placement"] = ed
        if o["behind_touch"] is not None:
            dist.append((o["behind_touch"], o["completion"]))
        if ed is not None and not o["completion"]:
            edges.append(ed)

    def rest_stats(sel):
        v = [o["rest_s"] for o in sel]
        return {"n": len(v),
                "median_s": None if not v else round(
                    statistics.median(v), 1),
                "p90_s": None if not v else round(pct(v, 0.9), 1),
                "mean_s": None if not v else round(
                    sum(v) / len(v), 1),
                "contract_hours": round(sum(
                    o["rest_s"] * o["qty"] for o in sel) / 3600.0, 3)}

    def dist_stats(v):
        return {"n": len(v),
                "median": None if not v else round(statistics.median(v), 4),
                "mean": None if not v else round(sum(v) / len(v), 4),
                "at_touch_or_inside_pct": None if not v else round(
                    100 * sum(1 for x in v if x <= 1e-9) / len(v), 1),
                "one_tick_behind_pct": None if not v else round(
                    100 * sum(1 for x in v if 1e-9 < x <= 0.0101)
                    / len(v), 1),
                "deeper_pct": None if not v else round(
                    100 * sum(1 for x in v if x > 0.0101) / len(v), 1)}
    opens = [o for o in lives if not o["completion"]]
    comps = [o for o in lives if o["completion"]]
    rep["orders"] = {
        "placed": len(lives), "opening": len(opens),
        "completion": len(comps),
        "per_hour": round(len(lives) / hours, 1),
        "by_stage": dict(Counter(str(o["stage"]) for o in lives)),
        "end_inferred": dict(Counter(o["end"] for o in lives)),
        "resting_time_inferred": {
            "all": rest_stats(lives), "opening": rest_stats(opens),
            "completion": rest_stats(comps),
            "filled": rest_stats([o for o in lives if o["end"] == "filled"]),
            "not_filled": rest_stats([o for o in lives
                                      if o["end"] != "filled"])},
        "behind_touch_at_placement_usd": {
            "note": "own-side best bid in the latest RN1_QUOTE (<= 60 s "
                    "old) minus the order price; 0 = at the touch, "
                    "negative = inside the spread",
            "opening": dist_stats([d for d, c in dist if not c]),
            "completion": dist_stats([d for d, c in dist if c])},
        "edge_at_placement_usd_opening": {
            "n": len(edges),
            "median": None if not edges else round(
                statistics.median(edges), 4),
            "min": None if not edges else round(min(edges), 4)}}

    # ---- eligible / active / resting over time
    sel = [e for e in ev if e["kind"] == "RN1_TF_SELECT"]
    elig = [(e["T"], num(e.get("candidates")) or 0.0) for e in sel]
    fair = [(e["T"], num(e.get("with_independent_fair")) or 0.0)
            for e in sel]
    active = [(h["T"], float(len(h.get("active") or [])))
              for h in hb if isinstance(h.get("active"), list)]

    def resting_markets(t):
        return len({o["slug"] for o in lives if o["t0"] <= t < o["t1"]})

    def resting_orders(t):
        return sum(1 for o in lives if o["t0"] <= t < o["t1"])
    grid = [t0 + i * 60.0 for i in range(int((t1 - t0) // 60) + 1)]
    rest_m = [(t, float(resting_markets(t))) for t in grid]
    rest_o = [(t, float(resting_orders(t))) for t in grid]
    slot_hours = (tw_mean(active, t1) or 0.0) * (
        (t1 - active[0][0]) / 3600.0 if active else 0.0)
    rep["markets"] = {
        "eligible_candidates": {
            "selections_logged": len(elig),
            "time_weighted": tw_mean(elig, t1),
            "max": max((v for _t, v in elig), default=None),
            "with_independent_fair_time_weighted": tw_mean(fair, t1)},
        "active": {"time_weighted": tw_mean(active, t1),
                   "peak": max((v for _t, v in active), default=None),
                   "slot_hours": round(slot_hours, 3)},
        "resting_inferred": {
            "markets_time_weighted": tw_mean(rest_m, t1),
            "markets_peak": max((v for _t, v in rest_m), default=None),
            "orders_time_weighted": tw_mean(rest_o, t1),
            "orders_peak": max((v for _t, v in rest_o), default=None)},
        "distinct_markets_with_an_order": len({o["slug"] for o in lives}),
        "selected": kinds.get("SELECTED", 0),
        "reselected": kinds.get("RESELECTED", 0),
        "released_flat": kinds.get("released_flat_market", 0),
        "rotated": kinds.get("ROTATED", 0)}
    # 10-minute timeline
    tl = []
    step = 600.0
    b = t0
    while b < t1:
        e_ = b + step

        def last_before(series, t):
            v = None
            for tt, x in series:
                if tt <= t:
                    v = x
                else:
                    break
            return v
        mid = min(t1, b + step / 2)
        tl.append({
            "from": iso(b)[11:16],
            "eligible": last_before(elig, mid),
            "with_fair": last_before(fair, mid),
            "active": last_before(active, mid),
            "resting_markets": resting_markets(mid),
            "resting_orders": resting_orders(mid),
            "committed_usd": last_before(cap_series["committed"], mid),
            "orders": sum(1 for o in lives if b <= o["t0"] < e_),
            "fills": sum(1 for x in ev if x["kind"] == "FILL"
                         and b <= x["T"] < e_)})
        b = e_
    rep["timeline_10min"] = tl

    # ---- fills
    fl = [e for e in ev if e["kind"] == "FILL"]
    stage_of = {str(o["order_id"]): o for o in lives}
    by_sport = defaultdict(lambda: {"fills": 0, "contracts": 0.0,
                                    "orders": 0, "slot_hours": 0.0})
    for f in fl:
        s = by_sport[sport(f.get("slug"))]
        s["fills"] += 1
        s["contracts"] += num(f.get("qty")) or 0.0
    for o in lives:
        by_sport[sport(o["slug"])]["orders"] += 1
    # slot-hours per sport from the heartbeat's active list
    for (h, nxt) in zip(hb, hb[1:] + [None]):
        if not isinstance(h.get("active"), list):
            continue
        d = ((nxt["T"] if nxt else t1) - h["T"]) / 3600.0
        if d <= 0 or d > 0.25:           # a gap in the slices is not time
            continue
        for s_ in h["active"]:
            by_sport[sport(s_)]["slot_hours"] += d
    for s in by_sport.values():
        s["fills_per_slot_hour"] = None if s["slot_hours"] <= 0 else round(
            s["fills"] / s["slot_hours"], 3)
        s["fills_per_order"] = None if not s["orders"] else round(
            s["fills"] / s["orders"], 4)
        s["slot_hours"] = round(s["slot_hours"], 3)
    n_open = sum(1 for f in fl if not (stage_of.get(
        str(f.get("order_id"))) or {}).get("completion", False))
    late = [num(f.get("seen_late_s")) for f in fl]
    late = [x for x in late if x is not None]
    rep["fills"] = {
        "label": "venue-reported fills; not realized until settlement",
        "fills": len(fl),
        "contracts": sum(num(f.get("qty")) or 0.0 for f in fl),
        "per_hour": round(len(fl) / hours, 3),
        "per_slot_hour": None if slot_hours <= 0 else round(
            len(fl) / slot_hours, 3),
        "per_order": None if not lives else round(len(fl) / len(lives), 4),
        "opening_fills": n_open, "completion_fills": len(fl) - n_open,
        "pairs_locked_events": kinds.get("PAIR_LOCKED", 0),
        "seen_late_s_median": None if not late else statistics.median(late),
        "by_sport": {k: v for k, v in sorted(by_sport.items())}}
    pl = [e for e in ev if e["kind"] == "PAIR_LOCKED"]
    if pl:
        rep["fills"]["last_pair_locked"] = {
            k: pl[-1].get(k) for k in ("slug", "pairs", "avg_pair_cost",
                                       "locked_edge_per_pair")}

    # ---- markouts (the LAST FILL_MARKOUT line per order is the fullest)
    mk: Dict[str, dict] = {}
    for e in ev:
        if e["kind"] == "FILL_MARKOUT":
            mk[str(e.get("order_id")) + "|" + str(e.get("px")) + "|" +
               str(e.get("qty"))] = e

    def mk_stats(rows):
        out = {"fills": len(rows)}
        for h in HORIZONS:
            v, w = [], []
            for r in rows:
                x = num(((r.get("h") or {}).get(h) or {}).get("markout"))
                if x is not None:
                    v.append(x)
                    w.append(num(r.get("qty")) or 1.0)
            out[h + "s"] = {
                "n": len(v),
                "mean": None if not v else round(sum(v) / len(v), 5),
                "contract_weighted": None if not v else round(
                    sum(a * b for a, b in zip(v, w)) / sum(w), 5),
                "negative_pct": None if not v else round(
                    100 * sum(1 for x in v if x < 0) / len(v), 1)}
        ev_mid = [num((r.get("book_before") or {}).get("entry_vs_mid"))
                  for r in rows]
        ev_mid = [x for x in ev_mid if x is not None]
        out["entry_vs_mid_mean"] = None if not ev_mid else round(
            sum(ev_mid) / len(ev_mid), 5)
        return out
    rows = list(mk.values())
    rep["markouts"] = {
        "label": "where the book was after the fill, in dollars a contract, "
                 "+ = in our favour. NOT realized, NOT an expected value",
        "all": mk_stats(rows),
        "by_role": {r: mk_stats([x for x in rows if x.get("role") == r])
                    for r in sorted({str(x.get("role")) for x in rows})},
        "by_sport": {s: mk_stats([x for x in rows
                                  if sport(x.get("slug")) == s])
                     for s in sorted({sport(x.get("slug")) for x in rows})}}

    # ---- by fair_source (PMUS_RN1_LOG_FAIR_SOURCE=1 lines; absent -> none)
    rep["by_fair_source"] = by_fair_source(ev, lives, rows, mk_stats,
                                           hours)

    # ---- requests
    def route_delta(block):
        routes = set()
        for h in hb:
            routes |= set(((h.get(block) or {}).get("by_route") or {}))
        return {r: counter_delta([(h["T"], num(((h.get(block) or {}).get(
            "by_route") or {}).get(r))) for h in hb]) for r in sorted(routes)}
    span_h = max(1e-9, (hb[-1]["T"] - hb[0]["T"]) / 3600.0) if hb else None
    if hb:
        vr, gr = route_delta("venue_requests"), route_delta(
            "gateway_requests")
        last_v = hb[-1].get("venue_requests") or {}
        rep["requests"] = {
            "note": "increase of the bot's own since-boot counters between "
                    "the first and last heartbeat in the input",
            "signed_per_s": round(sum(vr.values()) / span_h / 3600.0, 3),
            "signed_by_route_per_hour": {k: round(v / span_h, 1)
                                         for k, v in vr.items() if v},
            "public_per_s": round(sum(gr.values()) / span_h / 3600.0, 3),
            "public_by_route_per_hour": {k: round(v / span_h, 1)
                                         for k, v in gr.items() if v},
            "signed_http_429": counter_delta(
                [(h["T"], num((h.get("venue_requests") or {}).get(
                    "http_429"))) for h in hb]),
            "public_http_429": sum(route_delta_429(hb).values()),
            "signed_deferred_last": last_v.get("deferred"),
            "signed_requests_per_fill": None if not fl else round(
                sum(vr.values()) / len(fl), 1),
            "cancel_posts": vr.get("POST /v1/order/:id/cancel"),
            "loop_max_gap_s_peak": max(
                (num((h.get("loop") or {}).get("max_gap_s")) or 0.0
                 for h in hb), default=None),
            "order_service_max_gap_s_peak": max(
                (num((h.get("loop") or {}).get("order_service_max_gap_s"))
                 or 0.0 for h in hb), default=None)}

    # ---- what held orders back
    why = Counter()
    for q in (e for e in ev if e["kind"] == "RN1_QUOTE"):
        for sd, w in ((q.get("why") or {}).items()):
            if w:
                why[str(w)] += 1
        if q.get("block") not in (None, "None"):
            why["block:" + str(q["block"])] += 1
    rep["held_back"] = {
        "open_paced_events": kinds.get("OPEN_PACED", 0),
        "open_paced_deferred_total": max(
            (num(e.get("deferred_total")) or 0.0 for e in ev
             if e["kind"] == "OPEN_PACED"), default=0),
        "order_not_sent_by_why": dict(Counter(
            str(e.get("why")) for e in ev if e["kind"] == "ORDER_NOT_SENT")),
        "reactive_pull_by_reason": dict(Counter(
            str(e.get("reason")) for e in ev
            if e["kind"] == "reactive_pull")),
        "reactive_pull_latency_ms_median": (lambda v: None if not v else
                                            statistics.median(v))(
            [num(e.get("latency_ms")) for e in ev
             if e["kind"] == "reactive_pull"
             and num(e.get("latency_ms")) is not None]),
        "vol_pause": kinds.get("VOL_PAUSE", 0),
        "jump_pause": kinds.get("jump_pause", 0),
        "quote_decisions": kinds.get("RN1_QUOTE", 0),
        "quote_side_not_wanted_by_why": dict(why.most_common(15)),
        "market_error": kinds.get("market_error", 0),
        "scale_events": {k: kinds[k] for k in kinds
                         if k.upper().startswith("SCALE")}}

    # ---- economics as the bot states them
    eco: Dict[str, Any] = {"label": "as stated by the bot's own PILOT_PNL "
                           "and CAMPAIGN_ECONOMICS lines (last in the "
                           "input); settled and rewards kept apart"}
    if pilot:
        p = pilot[-1]
        eco["pilot_pnl"] = {k: p.get(k) for k in (
            "t", "ok", "loss_stop_usd", "new_openings_block",
            "pilot_markets", "realized_net_usd", "outstanding_contracts",
            "outstanding_cost_usd", "open_residual_worst_usd",
            "unrealized_pair_edge_usd", "fees_charged_usd",
            "rebates_credited_usd", "settled_markets", "settled_net_usd",
            "settled_pair_edge_usd", "settled_residual_usd",
            "open_worst_case_usd", "execution")}
    ce = [e for e in ev if e["kind"] == "CAMPAIGN_ECONOMICS"]
    if ce:
        c = ce[-1]
        eco["campaign_economics"] = {
            "t": c.get("t"), "ok": c.get("ok"),
            "campaign": c.get("campaign"), "by_sport": c.get("by_sport")}
    eco["settlements_recorded"] = [
        {"slug": e.get("slug"), "px": e.get("px"), "t": e.get("t")}
        for e in ev if e["kind"] == "SETTLEMENT_RECORDED"]
    rep["economics"] = eco
    return rep


def src_key(v: Any) -> str:
    """A market whose source changed carries a list: keyed by its opening
    source, the change counted separately."""
    if isinstance(v, (list, tuple)):
        return str(v[0]) if v else "none"
    return str(v or "none")


def _ce():
    import os
    root = os.path.abspath(os.path.join(os.path.dirname(__file__),
                                        "..", "..", "..", ".."))
    if root not in sys.path:
        sys.path.insert(0, root)
    from src import pmus_campaign_economics as CE
    return CE


def by_fair_source(ev: List[dict], lives: List[dict], mrows: List[dict],
                   mk_stats: Any, hours: float) -> Dict[str, Any]:
    """Every trade-level metric split by the pricing source of the
    decision (intl | kalshi | sportsbook | none). FILL / FILL_MARKOUT
    without their own field take their ORDER's."""
    o_src = {str(e.get("order_id")): src_key(e.get("fair_source"))
             for e in ev if e["kind"] == "ORDER" and e.get("order_id")}
    mkt_src: Dict[str, Any] = {}
    for e in ev:
        if e["kind"] == "ORDER" and e.get("slug"):
            xs = mkt_src.setdefault(str(e["slug"]), [])
            k = src_key(e.get("fair_source"))
            if not xs or xs[-1] != k:
                xs.append(k)

    def of(e):
        if "fair_source" in e:
            return src_key(e.get("fair_source"))
        return o_src.get(str(e.get("order_id")), "none")
    out: Dict[str, Any] = {}

    def b(k):
        return out.setdefault(k, {
            "orders": 0, "opening_orders": 0, "completion_orders": 0,
            "orders_filled": 0, "fills": 0, "contracts": 0.0,
            "opening_fills": 0, "completion_fills": 0, "spend_usd": 0.0,
            "pairs_locked_events": 0, "locked_pair_edge_usd": 0.0,
            "markets": 0, "markets_source_changed": 0})
    comp = {str(o["order_id"]): o.get("completion", False) for o in lives}
    mfills: Dict[str, List[dict]] = {}
    locked: Dict[str, list] = {}
    for o in lives:
        x = b(o_src.get(str(o["order_id"]), "none"))
        x["orders"] += 1
        x["completion_orders" if o.get("completion") else
          "opening_orders"] += 1
        x["orders_filled"] += int(o.get("end") == "filled")
    for e in ev:
        if e["kind"] == "FILL":
            x = b(of(e))
            q, px = num(e.get("qty")) or 0.0, num(e.get("px")) or 0.0
            x["fills"] += 1
            x["contracts"] += q
            x["spend_usd"] += q * px
            x["completion_fills" if comp.get(str(e.get("order_id")))
              else "opening_fills"] += 1
            mfills.setdefault(str(e.get("slug")), []).append({
                "side": e.get("side"), "qty": str(e.get("qty") or 0),
                "cost": str(D(str(e.get("qty") or 0)) *
                            D(str(e.get("px") or 0))), "source": of(e)})
        elif e["kind"] == "PAIR_LOCKED":
            fs = e["fair_source"] if "fair_source" in e else \
                (mkt_src.get(str(e.get("slug"))) or ["none"])
            x = b(src_key(fs))
            x["pairs_locked_events"] += 1
            lk = locked.setdefault(str(e.get("slug")), [D(0), D(0), fs])
            lk[0] += D(str(e.get("pairs") or 0))
            lk[1] += D(str(e.get("locked_edge_per_pair") or 0)) * \
                D(str(e.get("pairs") or 0))
    # Review 30 Nov: money is split by the fills that made it, once
    # (pmus_campaign_economics.ATTRIBUTION_RULE): locked pair edge pro rata
    # by matched-leg contracts (FIFO), settled net = pair edge as such +
    # the rest to the residual legs' sources.
    CE = _ce()
    for slug, (pairs, edge, fs) in locked.items():
        lg = CE.legs(mfills.get(slug), pairs)
        for k, v in CE.apportion(edge, {k: x["mq"] for k, x in lg.items()},
                                 src_key(fs)).items():
            x = b(k)
            x["locked_pair_edge_usd"] = float(
                D(str(x["locked_pair_edge_usd"])) + v)
    for slug, xs in mkt_src.items():
        x = b(xs[0])
        x["markets"] += 1
        x["markets_source_changed"] += int(len(set(xs)) > 1)
    for k, x in out.items():
        x["contracts"] = round(x["contracts"], 4)
        x["spend_usd"] = round(x["spend_usd"], 4)
        x["fills_per_hour"] = round(x["fills"] / hours, 3)
        x["fills_per_order"] = None if not x["orders"] else round(
            x["fills"] / x["orders"], 4)
        x["markouts"] = mk_stats([r for r in mrows if of(r) == k])
    for k in sorted({of(r) for r in mrows} - set(out)):
        b(k)["markouts"] = mk_stats([r for r in mrows if of(r) == k])
    # settled economics as the bot states them (last lines in the input)
    pil = [e for e in ev if e["kind"] == "PILOT_PNL" and
           isinstance(e.get("by_market"), dict)]
    if pil:
        agg: Dict[str, Dict[str, float]] = {}
        for slug, m in pil[-1]["by_market"].items():
            if not isinstance(m, dict):
                continue
            fs = m["fair_source"] if "fair_source" in m else \
                (mkt_src.get(slug) or ["none"])

            def a_(k):
                return agg.setdefault(k, {"markets": 0, "net_usd": 0.0,
                                          "settled_markets": 0})
            a = a_(src_key(fs))
            a["markets"] += 1
            if m.get("status") == "settled":
                a["settled_markets"] += 1
                net = D(str(m.get("net") or 0))
                pe = D(str(m.get("pair_edge") or 0))
                lg = CE.legs(mfills.get(slug),
                             D(str(m.get("completed_pairs") or 0)))
                mq = {k: x["mq"] for k, x in lg.items()}
                rq = {k: x["rq"] for k, x in lg.items()}
                rest = rq if any(v > 0 for v in rq.values()) else mq
                for part in (CE.apportion(pe, mq, src_key(fs)),
                             CE.apportion(net - pe, rest, src_key(fs))):
                    for k, v in part.items():
                        a_(k)["net_usd"] = float(
                            D(str(a_(k)["net_usd"])) + v)
        for k, a in agg.items():
            b(k)["pilot_pnl"] = a
    ce = [e for e in ev if e["kind"] == "CAMPAIGN_ECONOMICS" and
          isinstance(e.get("by_source"), dict)]
    if ce:
        for k, v in ce[-1]["by_source"].items():
            b(src_key(k))["campaign_economics"] = v
    return {k: out[k] for k in sorted(out)}


def route_delta_429(hb: List[dict]) -> Dict[str, float]:
    routes = set()
    for h in hb:
        routes |= set(((h.get("gateway_requests") or {}).get(
            "http_429_by_route") or {}))
    return {r: counter_delta([(h["T"], num(((h.get("gateway_requests") or
                                             {}).get("http_429_by_route")
                                            or {}).get(r))) for h in hb])
            for r in routes}


# ------------------------------------------------------------------ print
def f(x: Any, nd: int = 2) -> str:
    if x is None:
        return "-"
    if isinstance(x, float):
        return ("%." + str(nd) + "f") % x
    return str(x)


def render(rep: Dict[str, Any], stat: Dict[str, int]) -> str:
    if rep.get("error"):
        return rep["error"]
    L: List[str] = []
    w = rep["window"]
    L.append("# Window report  %s -> %s  (%.2f h, %d events, %d "
             "heartbeats)" % (w["from"], w["to"], w["hours"], w["events"],
                              w["heartbeats"]))
    L.append("input: %s" % json.dumps(stat, sort_keys=True))
    c = rep["capital"]
    L.append("\n## Capital (heartbeat `capital`, campaign markets only)")
    L.append("| | time-weighted $ | peak $ |")
    L.append("|---|---|---|")
    for k in ("resting", "unpaired", "paired", "committed",
              "at_risk_resting_plus_unpaired"):
        L.append("| %s | %s | %s |" % (k, f(c[k]["time_weighted_usd"]),
                                       f(c[k]["peak_usd"])))
    L.append("cash $%s; committed vs cash: %s; loss stop $%s; at-risk "
             "(resting + unpaired) vs stop: %s; own_resting_worst peak %s"
             % (f(c.get("cash_usd")), json.dumps(
                 c.get("committed_vs_cash_pct")), f(c.get("loss_stop_usd")),
                json.dumps(c.get("at_risk_vs_stop_pct")),
                f(c.get("own_resting_worst_usd_peak"))))
    if rep.get("scale"):
        s = rep["scale"]
        L.append("\n## Allocator (heartbeat `scale`)")
        L.append("room $ time-weighted %s (min %s); used $ time-weighted %s "
                 "(peak %s); markets allowed to rest time-weighted %s (peak "
                 "%s); denied %s; armed released %s; heartbeats with used > "
                 "room: %s; with room null: %s of %s; with error: %s" % (
                     f(s["rest_room_usd"]["time_weighted"]),
                     f(s["rest_room_usd"]["min"]),
                     f(s["rest_used_usd"]["time_weighted"]),
                     f(s["rest_used_usd"]["peak"]),
                     f(s["rest_allowed"]["time_weighted"]),
                     f(s["rest_allowed"]["peak"]), f(s["denied_total"], 0),
                     f(s["armed_released"], 0),
                     s["used_above_room_heartbeats"],
                     s["room_null_heartbeats"], s["heartbeats_with_block"],
                     s["error_heartbeats"]))
        L.append("last: %s" % json.dumps(s["last"]))
    m = rep["markets"]
    L.append("\n## Markets: eligible / active / resting")
    L.append("eligible candidates time-weighted %s (max %s; with "
             "independent fair %s; %d selections logged); active "
             "time-weighted %s (peak %s; %s slot-hours); resting (inferred) "
             "markets %s (peak %s), orders %s (peak %s); selected %d, "
             "reselected %d, released flat %d, rotated %d" % (
                 f(m["eligible_candidates"]["time_weighted"]),
                 f(m["eligible_candidates"]["max"], 0),
                 f(m["eligible_candidates"][
                     "with_independent_fair_time_weighted"]),
                 m["eligible_candidates"]["selections_logged"],
                 f(m["active"]["time_weighted"]),
                 f(m["active"]["peak"], 0), f(m["active"]["slot_hours"]),
                 f(m["resting_inferred"]["markets_time_weighted"]),
                 f(m["resting_inferred"]["markets_peak"], 0),
                 f(m["resting_inferred"]["orders_time_weighted"]),
                 f(m["resting_inferred"]["orders_peak"], 0),
                 m["selected"], m["reselected"], m["released_flat"],
                 m["rotated"]))
    L.append("\n| from (UTC) | eligible | with fair | active | resting "
             "markets | resting orders | committed $ | orders | fills |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for r in rep["timeline_10min"]:
        L.append("| %s | %s | %s | %s | %d | %d | %s | %d | %d |" % (
            r["from"], f(r["eligible"], 0), f(r["with_fair"], 0),
            f(r["active"], 0), r["resting_markets"], r["resting_orders"],
            f(r["committed_usd"]), r["orders"], r["fills"]))
    o = rep["orders"]
    L.append("\n## Orders (end of each order is INFERRED, see module text)")
    L.append("placed %d (%s an hour): opening %d, completion %d; by stage "
             "%s" % (o["placed"], f(o["per_hour"], 1), o["opening"],
                     o["completion"], json.dumps(o["by_stage"])))
    L.append("ended by: %s" % json.dumps(o["end_inferred"]))
    L.append("| resting time | n | median s | p90 s | mean s | "
             "contract-hours |")
    L.append("|---|---|---|---|---|---|")
    for k, v in o["resting_time_inferred"].items():
        L.append("| %s | %d | %s | %s | %s | %s |" % (
            k, v["n"], f(v["median_s"], 1), f(v["p90_s"], 1),
            f(v["mean_s"], 1), f(v["contract_hours"], 3)))
    L.append("| price behind own-side touch at placement | n | median $ | "
             "mean $ | at touch or inside | one tick behind | deeper |")
    L.append("|---|---|---|---|---|---|---|")
    for k in ("opening", "completion"):
        v = o["behind_touch_at_placement_usd"][k]
        L.append("| %s | %d | %s | %s | %s%% | %s%% | %s%% |" % (
            k, v["n"], f(v["median"], 4), f(v["mean"], 4),
            f(v["at_touch_or_inside_pct"], 1),
            f(v["one_tick_behind_pct"], 1), f(v["deeper_pct"], 1)))
    e = o["edge_at_placement_usd_opening"]
    L.append("opening edge vs conservative fair at placement: n %d, median "
             "%s, min %s" % (e["n"], f(e["median"], 4), f(e["min"], 4)))
    fl = rep["fills"]
    L.append("\n## Fills (venue-reported; not realized until settlement)")
    L.append("fills %d (%s contracts): %s an hour, %s a slot-hour, %s per "
             "order; opening %d, completion %d; PAIR_LOCKED events %d; "
             "seen-late median %s s" % (
                 fl["fills"], f(fl["contracts"], 0), f(fl["per_hour"], 2),
                 f(fl["per_slot_hour"], 3), f(fl["per_order"], 4),
                 fl["opening_fills"], fl["completion_fills"],
                 fl["pairs_locked_events"], f(fl["seen_late_s_median"], 1)))
    L.append("| sport | orders | fills | contracts | slot-hours | fills a "
             "slot-hour | fills per order |")
    L.append("|---|---|---|---|---|---|---|")
    for k, v in fl["by_sport"].items():
        L.append("| %s | %d | %d | %s | %s | %s | %s |" % (
            k, v["orders"], v["fills"], f(v["contracts"], 0),
            f(v["slot_hours"]), f(v["fills_per_slot_hour"], 3),
            f(v["fills_per_order"], 4)))
    mk = rep["markouts"]
    L.append("\n## Adverse selection: markouts, $ a contract, + = in our "
             "favour (NOT realized, NOT an expected value)")
    L.append("| group | fills | 5 s mean (n; %% negative) | 30 s | 120 s | "
             "300 s | entry vs mid |")
    L.append("|---|---|---|---|---|---|---|")

    def mrow(name, s):
        cells = []
        for h in HORIZONS:
            x = s[h + "s"]
            cells.append("%s (%d; %s%%)" % (f(x["mean"], 4), x["n"],
                                            f(x["negative_pct"], 0)))
        L.append("| %s | %d | %s | %s |" % (
            name, s["fills"], " | ".join(cells),
            f(s["entry_vs_mid_mean"], 4)))
    mrow("all", mk["all"])
    for k, v in mk["by_role"].items():
        mrow("role " + k, v)
    for k, v in mk["by_sport"].items():
        mrow("sport " + k, v)
    if rep.get("requests"):
        r = rep["requests"]
        L.append("\n## Requests (increase of the bot's counters across the "
                 "input)")
        L.append("signed %s/s (%s per fill; 429: %s); public %s/s (429: "
                 "%s); cancel POSTs %s; loop max gap peak %s s; order "
                 "service max gap peak %s s" % (
                     f(r["signed_per_s"], 3),
                     f(r["signed_requests_per_fill"], 1),
                     f(r["signed_http_429"], 0), f(r["public_per_s"], 3),
                     f(r["public_http_429"], 0), f(r["cancel_posts"], 0),
                     f(r["loop_max_gap_s_peak"], 1),
                     f(r["order_service_max_gap_s_peak"], 1)))
        L.append("signed by route, per hour: %s" % json.dumps(
            r["signed_by_route_per_hour"]))
        L.append("public by route, per hour: %s" % json.dumps(
            r["public_by_route_per_hour"]))
        L.append("signed deferred (last heartbeat): %s" % json.dumps(
            r["signed_deferred_last"]))
    hbk = rep["held_back"]
    L.append("\n## What held orders back")
    L.append("OPEN_PACED %d (deferred_total %s); ORDER_NOT_SENT %s; "
             "reactive_pull %s (latency median %s ms); VOL_PAUSE %d; "
             "jump_pause %d; market_error %d; scale events %s" % (
                 hbk["open_paced_events"],
                 f(hbk["open_paced_deferred_total"], 0),
                 json.dumps(hbk["order_not_sent_by_why"]),
                 json.dumps(hbk["reactive_pull_by_reason"]),
                 f(hbk["reactive_pull_latency_ms_median"], 0),
                 hbk["vol_pause"], hbk["jump_pause"], hbk["market_error"],
                 json.dumps(hbk["scale_events"])))
    L.append("quote decisions %d; side not wanted, by reason: %s" % (
        hbk["quote_decisions"], json.dumps(
            hbk["quote_side_not_wanted_by_why"])))
    ec = rep["economics"]
    L.append("\n## Economics as the bot states them (settled and rewards "
             "apart; nothing here is computed by this tool)")
    if ec.get("pilot_pnl"):
        p = ec["pilot_pnl"]
        L.append("PILOT_PNL %s: realized_net %s; settled_net %s over %s "
                 "settled markets (pair edge %s, residual %s); open worst "
                 "case %s; outstanding %s contracts / $%s; fees %s; "
                 "rebates credited %s; openings block: %s" % (
                     p.get("t"), p.get("realized_net_usd"),
                     p.get("settled_net_usd"), p.get("settled_markets"),
                     p.get("settled_pair_edge_usd"),
                     p.get("settled_residual_usd"),
                     p.get("open_worst_case_usd"),
                     p.get("outstanding_contracts"),
                     p.get("outstanding_cost_usd"),
                     p.get("fees_charged_usd"),
                     p.get("rebates_credited_usd"),
                     p.get("new_openings_block")))
        L.append("execution: %s" % json.dumps(p.get("execution")))
    if ec.get("campaign_economics"):
        cc = ec["campaign_economics"]
        L.append("CAMPAIGN_ECONOMICS %s: %s" % (cc.get("t"), json.dumps(
            cc.get("campaign"))))
        L.append("by sport: %s" % json.dumps(cc.get("by_sport")))
    L.append("settlements recorded: %s" % json.dumps(
        ec["settlements_recorded"]))
    bs = rep.get("by_fair_source") or {}
    if bs:
        L.append("\n## By fair_source (pricing source of the decision; "
                 "not realized unless settled)")
        L.append("| source | markets (changed) | orders open/compl | fills "
                 "open/compl | contracts | spend $ | pairs locked | "
                 "locked edge $ | markout 30s/300s | settled net $ |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for k, x in bs.items():
            mo = x.get("markouts") or {}
            L.append("| %s | %d (%d) | %d/%d | %d/%d | %s | %s | %d | %s | "
                     "%s/%s | %s |" % (
                         k, x["markets"], x["markets_source_changed"],
                         x["opening_orders"], x["completion_orders"],
                         x["opening_fills"], x["completion_fills"],
                         f(x["contracts"]), f(x["spend_usd"]),
                         x["pairs_locked_events"],
                         f(x["locked_pair_edge_usd"], 4),
                         f((mo.get("30s") or {}).get("contract_weighted"), 4),
                         f((mo.get("300s") or {}).get("contract_weighted"),
                           4),
                         f(((x.get("campaign_economics") or {}).get(
                             "settled_net_usd")) or
                           (x.get("pilot_pnl") or {}).get("net_usd"))))
    return "\n".join(L)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--json", help="also write the full report here")
    a = ap.parse_args(argv)
    ev, stat = load(a.files, ts(a.since), ts(a.until))
    rep = build(ev)
    text = render(rep, stat)
    assert FORBIDDEN not in text
    print(text)
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(rep, fh, indent=1, sort_keys=True, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
