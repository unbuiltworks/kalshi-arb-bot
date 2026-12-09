#!/usr/bin/env python3
"""BTC5m post-campaign MEASUREMENT REPORT (offline, read-only).

Reads Railway deploy-log dumps as returned by the get-logs tool
({"deploy": [{"timestamp", "message"}, ...]}) and writes, per window and in
aggregate:

  1. acquisitions classified FIRST / SUBSEQUENT / COMPLETION
  2. sizing: intended vs submitted vs filled qty
  3. every rejected opportunity, counted by reason, with time-in-window/book
  4. missed fills / queue: unfilled orders, resting time, rung vs touch,
     cancel context, requotes; adverse selection (mid move +5/+30/+60 s)
  5. inventory trajectory and marginal worst-case / expected payoff per fill
  6. settlement: matched-pair vs residual P&L per window and per arm
  7. "where we lose money / miss" ranking

It touches no network, no credentials, and no runtime code. Order ids are
replaced by a short one-way hash in every output.

LABELS (CLAUDE.md lifecycle): fills are venue-confirmed ("filled"). A
window is "settled" only when the lane's own settlement record is in the
logs; its net is settlement ARITHMETIC and becomes "realized" only when the
venue credits the redemption, which these logs do not show. Without a
settlement record the window is "UNSETTLED" and only MODELED figures exist.
An operator-supplied outcome (--outcome) is labelled OPERATOR_OUTCOME and
is never settled.

Usage:
  python scripts/l5_btc5m_measurement_report.py --logs a.json [b.json ...] \
      --out outdir [--outcome cpc-btc-updown-5m-...-1415z=UP ...]
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

KINDS = ("L5_BTC5M_STEP", "L5_BTC5M_START", "L5_BTC5M_SESSION_REPORT",
         "L5_BTC5M_PERSISTENT_WINDOW", "L5_BTC5M_OWN_FILL_SHADOW",
         "L5_BTC5M_PLAN", "L5_BTC5M_EFFECTIVE_CONFIG",
         "L5_BTC5M_AUTH_BOOK_HEALTH", "AUTH_BOOK_HEALTH")
ACCUM_REASON = "ACCUMULATE_EXTEND"
TICK = 0.01
HORIZONS = (5, 30, 60)
EPS = 1e-9
INT_KEYS = ("windows", "fills", "unfilled_orders", "settled_windows",
            "unsettled_windows")

#: what the STEP line cannot tell us (see README "capture gaps")
GAPS = [
    "STEP `hybrid_exec` is absent at b12a9c56 (added by a later "
    "observability commit). When present, its orders[] reason/rung are "
    "used; when absent (flagged per window as STEP_NO_HYBRID_EXEC) the "
    "reason is inferred and hybrid refusals cannot be counted.",
    "STEP `placed` tuples carry (side, price, qty, order id) but not the "
    "order `reason` (STRADDLE_LEG / STRADDLE_COMPLETION / ACCUMULATE_EXTEND "
    "/ taker); the reason is reconstructed from accumulation_eval and the "
    "inventory state.",
    "SESSION_REPORT `orders` rows carry no reason/strategy and no "
    "placed-at time; time resting is measured between STEP lines (step "
    "granularity).",
    "STEP `cancelled` lists ids only; the controller's cancel reason "
    "(age-out, requote, accumulation housekeeping) is not logged per order; "
    "the step action/why is used as context.",
    "STEP `refused` is the bare reason; the refused order (side/price/qty) "
    "is only in `refused_detail` for some guards.",
    "Fills carry no venue fill timestamp in STEP lines; fill time = the "
    "STEP line that first reported it (poll latency included).",
    "Outcome (UP/DOWN) is only in the session-report `settlement.up_won`; "
    "PERSISTENT_WINDOW settled rows carry settlement_pnl but no outcome.",
    "No queue position / size ahead at placement; `depth_at_decision` is "
    "top-of-book size only.",
]


# ----------------------------------------------------------------- parsing

def _ts(s: Any) -> Optional[float]:
    if s is None:
        return None
    s = str(s).replace("Z", "+00:00")
    if "." in s:
        h, r = s.split(".", 1)
        idx = [r.find(c) for c in "+-" if r.find(c) >= 0]
        i = min(idx) if idx else len(r)
        s = h + "." + r[:i][:6] + r[i:]
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def _f(v: Any) -> Optional[float]:
    if isinstance(v, dict):
        v = v.get("value")
    try:
        return None if v is None or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None


def oid_hash(oid: Any) -> str:
    return "o-" + hashlib.sha256(str(oid).encode()).hexdigest()[:10]


def load_events(paths: Iterable[str]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    seen = set()
    for p in paths:
        with open(p) as fh:
            doc = json.load(fh)
        rows = doc.get("deploy", []) if isinstance(doc, dict) else doc
        for e in rows:
            msg = str(e.get("message") or "")
            kind = msg.split(" ", 1)[0]
            if kind not in KINDS or " " not in msg:
                continue
            key = (e.get("timestamp"), msg)
            if key in seen:
                continue
            seen.add(key)
            try:
                body = json.loads(msg.split(" ", 1)[1])
            except ValueError:
                continue
            if not isinstance(body, dict):
                continue
            body["_log_ts"] = e.get("timestamp")
            body["_t"] = _ts(body.get("utc")) or _ts(e.get("timestamp"))
            out[kind].append(body)
    for v in out.values():
        v.sort(key=lambda b: b.get("_t") or 0)
    return out


# ---------------------------------------------------------------- helpers

def mid_of(step: Dict[str, Any]) -> Optional[float]:
    b, a = _f(step.get("bid")), _f(step.get("ask"))
    return None if b is None or a is None else (b + a) / 2


def own_touch(side: str, step: Dict[str, Any]) -> Optional[float]:
    """The best bid on OUR side (DOWN bid = 1 - UP ask)."""
    b, a = _f(step.get("bid")), _f(step.get("ask"))
    if side == "UP":
        return b
    return None if a is None else 1 - a


def payoff(inv: Dict[str, Dict[str, float]]) -> Dict[str, float]:
    cost = inv["UP"]["cost"] + inv["DOWN"]["cost"]
    return {"if_UP": inv["UP"]["qty"] - cost,
            "if_DOWN": inv["DOWN"]["qty"] - cost}


def expected(vec: Dict[str, float], p_up: Optional[float]) -> Optional[float]:
    if p_up is None:
        return None
    return p_up * vec["if_UP"] + (1 - p_up) * vec["if_DOWN"]


def r6(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 6)


def step_reasons(s: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Every refusal/no-action reason on one STEP line, as (source, reason)."""
    out: List[Tuple[str, str]] = []
    if s.get("action") not in ("PLACE", "PLACE_AND_CANCEL") and s.get("why"):
        out.append(("why", str(s["why"])))
    for r in s.get("refused") or ():
        out.append(("refused", str(r)))
    for d in s.get("refused_detail") or ():
        if isinstance(d, dict):
            out.append(("refused_detail",
                        str(d.get("reason") or d.get("guard") or d)))
    if s.get("arming_refusal"):
        ar = s["arming_refusal"]
        out.append(("arming_refusal",
                    str(ar.get("reason") if isinstance(ar, dict) else ar)))
    hx = s.get("hybrid_exec")
    if isinstance(hx, dict) and hx.get("why"):
        out.append(("hybrid", str(hx["why"])))
    ae = s.get("accumulation_eval")
    if isinstance(ae, dict) and ae.get("why") and ae.get("why") != ACCUM_REASON:
        out.append(("accumulation", str(ae["why"])))
        for c in ae.get("candidates") or ():
            if isinstance(c, dict) and c.get("why") not in (
                    None, "ACCUM_CANDIDATE", ACCUM_REASON, "ACCUM_NOT_HELD",
                    "ACCUM_RESTING"):
                out.append(("accumulation_candidate",
                            "%s:%s" % (c.get("side"), c["why"])))
    bp = s.get("behaviour_probe")
    if isinstance(bp, dict) and bp.get("ok") is False:
        out.append(("behaviour_probe", str(bp.get("reason"))))
    if s.get("halted_reason"):
        out.append(("halted", str(s["halted_reason"])))
    return out


# --------------------------------------------------------- one window

def analyse_window(market: str, steps: List[Dict[str, Any]],
                   report: Optional[Dict[str, Any]],
                   start: Optional[Dict[str, Any]],
                   persistent: List[Dict[str, Any]],
                   outcome_override: Optional[str]) -> Dict[str, Any]:
    arm = None
    for s in steps:
        a = (s.get("accumulation_arm") or {})
        if isinstance(a, dict) and a.get("arm"):
            arm = a["arm"]
            break
    if arm is None and start:
        arm = (start.get("accumulation_arm") or {}).get("arm") \
            if isinstance(start.get("accumulation_arm"), dict) else None

    orders: Dict[str, Dict[str, Any]] = {}
    fills: List[Dict[str, Any]] = []
    rejections: List[Dict[str, Any]] = []
    inv = {"UP": {"qty": 0.0, "cost": 0.0}, "DOWN": {"qty": 0.0, "cost": 0.0}}
    mids = [(s["_t"], mid_of(s), s.get("t_in_window_s")) for s in steps
            if s.get("_t") is not None and mid_of(s) is not None]
    gaps_seen = set()

    for s in steps:
        t, tw = s.get("_t"), s.get("t_in_window_s")
        if "hybrid_exec" not in s:
            gaps_seen.add("STEP_NO_HYBRID_EXEC")
        for src, why in step_reasons(s):
            rejections.append({"source": src, "reason": why, "t_in_window_s": tw,
                               "bid": s.get("bid"), "ask": s.get("ask"),
                               "p_up": s.get("p_up"),
                               "depth_at_decision": s.get("depth_at_decision")})
        # cancels first: a requote step cancels then places
        cancelled_sides = []
        for oid in s.get("cancelled") or ():
            o = orders.get(str(oid))
            if o is not None and o.get("cancel_t") is None:
                o["cancel_t"], o["cancel_tw"] = t, tw
                o["cancel_context"] = "%s/%s" % (s.get("action"), s.get("why"))
                cancelled_sides.append(o["side"])
        ae = s.get("accumulation_eval") if isinstance(
            s.get("accumulation_eval"), dict) else {}
        flat = inv["UP"]["qty"] <= EPS and inv["DOWN"]["qty"] <= EPS
        for p in s.get("placed") or ():
            if not isinstance(p, (list, tuple)) or len(p) < 4:
                continue
            side, px, qty, oid = p[0], _f(p[1]), _f(p[2]), str(p[3])
            accum = (ae.get("why") == ACCUM_REASON and ae.get("side") == side
                     and _f(ae.get("price")) is not None and px is not None
                     and abs(_f(ae.get("price")) - px) < EPS)
            hx = s.get("hybrid_exec") if isinstance(s.get("hybrid_exec"),
                                                    dict) else {}
            if accum:
                reason, intended, ints = ACCUM_REASON, _f(ae.get("qty")), \
                    "accumulation_eval.qty"
            else:
                other = "DOWN" if side == "UP" else "UP"
                completing = inv[other]["qty"] - inv[side]["qty"] > EPS
                reason = ("STRADDLE_COMPLETION(inferred)" if completing
                          else "STRADDLE_LEG(inferred)")
                ent, hed = s.get("entry") or {}, s.get("hedge") or {}
                if completing and _f(hed.get("qty")) is not None:
                    intended, ints = _f(hed.get("qty")), "hedge.qty"
                elif _f(ent.get("qty")) is not None:
                    intended, ints = _f(ent.get("qty")), "entry.qty"
                else:
                    intended, ints = None, None
            hrow = next((h for h in (hx.get("orders") or ())
                         if isinstance(h, dict) and h.get("side") == side
                         and _f(h.get("price")) is not None and px is not None
                         and abs(_f(h.get("price")) - px) < EPS), None)
            if hrow and hrow.get("reason") and not accum:
                reason = str(hrow["reason"])
            touch = own_touch(side, s)
            dist = None if touch is None or px is None else px - touch
            orders[oid] = {
                "order": oid_hash(oid), "side": side, "price": px,
                "submitted_qty": qty, "intended_qty": intended,
                "intended_source": ints, "reason": reason,
                "hybrid": hx.get("mode") or hx.get("why"),
                "sizing": s.get("sizing"),
                "placed_t": t, "placed_tw": tw, "flat_at_place": flat,
                "touch_at_place": touch,
                "dist_from_touch": r6(dist),
                "rung_ticks": None if dist is None else round(dist / TICK),
                "hybrid_rung": (hrow or {}).get("rung"),
                "hybrid_queue_kept": (hrow or {}).get("queue_kept"),
                "p_up": _f(s.get("p_up")), "mid_at_place": mid_of(s),
                "requote": side in cancelled_sides,
                "filled_qty": 0.0, "cancel_t": None}
        for fl in s.get("fills") or ():
            if not isinstance(fl, (list, tuple)) or len(fl) < 4:
                continue
            side, q, px, oid = fl[0], _f(fl[1]), _f(fl[2]), str(fl[3])
            if not q:
                continue
            fills.append(_fill_row(market, side, q, px, oid, t, tw,
                                   orders, inv, s, mids))

    # fallback: fills present only in the session report
    if report:
        for row in report.get("orders") or ():
            oid = str(row.get("venue_order_id"))
            fq = _f(row.get("filled_qty")) or 0.0
            seen_q = sum(f["qty"] for f in fills if f["_oid"] == oid)
            if fq - seen_q > EPS:
                gaps_seen.add("FILL_ONLY_IN_SESSION_REPORT")
                t = _ts(((row.get("venue") or {}).get("lastTransactTime")))
                fills.append(_fill_row(market, row.get("side"), fq - seen_q,
                                       _f(row.get("price")), oid, t, None,
                                       orders, inv, None, mids))
            o = orders.get(oid)
            if o is not None:
                o["final_state"] = row.get("state")
                o["venue_state"] = row.get("venue_state")
                o["cancel_requested"] = row.get("cancel_requested")

    # orders: missed fills
    unfilled = []
    for o in orders.values():
        o["filled_qty"] = round(sum(f["qty"] for f in fills
                                    if f["order"] == o["order"]), 6)
        end = o.get("cancel_t")
        o["resting_s"] = (None if end is None or o["placed_t"] is None
                          else round(end - o["placed_t"], 2))
        if o["filled_qty"] <= EPS:
            unfilled.append(o)

    settle = _settlement(market, report, persistent, inv, fills,
                         outcome_override)
    pub_orders = [{k: v for k, v in o.items() if not k.startswith("_")
                   and k not in ("placed_t", "cancel_t")}
                  for o in orders.values()]
    for f in fills:
        f.pop("_oid", None)
    rej = collections.Counter("%s:%s" % (r["source"], r["reason"])
                              for r in rejections)
    return {
        "market": market, "arm": arm or "UNKNOWN",
        "steps": len(steps),
        "acquisitions": fills,
        "acquisition_counts": dict(collections.Counter(f["class"]
                                                       for f in fills)),
        "orders": pub_orders,
        "sizing": [{"order": o["order"], "reason": o["reason"],
                    "intended_qty": o["intended_qty"],
                    "intended_source": o["intended_source"],
                    "submitted_qty": o["submitted_qty"],
                    "filled_qty": o["filled_qty"]} for o in orders.values()],
        "rejections": {"counts": dict(rej.most_common()),
                       "examples": _examples(rejections)},
        "missed": {
            "unfilled_orders": len(unfilled),
            "requotes": sum(1 for o in orders.values() if o["requote"]),
            "by_cancel_context": dict(collections.Counter(
                o.get("cancel_context") or "NOT_CANCELLED_IN_STEPS"
                for o in unfilled)),
            "mean_rung_ticks_unfilled": _mean(o["rung_ticks"] for o in unfilled),
            "mean_rung_ticks_filled": _mean(
                o["rung_ticks"] for o in orders.values() if o["filled_qty"] > 0),
            "mean_resting_s_unfilled": _mean(o["resting_s"] for o in unfilled),
        },
        "inventory_final": {k: {kk: r6(vv) for kk, vv in v.items()}
                            for k, v in inv.items()},
        "settlement": settle,
        "capture_gaps_seen": sorted(gaps_seen),
    }


def _fill_row(market, side, q, px, oid, t, tw, orders, inv, step, mids):
    o = orders.get(oid)
    other = "DOWN" if side == "UP" else "UP"
    before = {k: dict(v) for k, v in inv.items()}
    if before["UP"]["qty"] <= EPS and before["DOWN"]["qty"] <= EPS:
        cls = "FIRST"
    elif before[other]["qty"] - before[side]["qty"] > EPS:
        cls = "COMPLETION"
    else:
        cls = "SUBSEQUENT"
    inv[side]["qty"] += q
    inv[side]["cost"] += q * (px or 0.0)
    vb, va = payoff(before), payoff(inv)
    p_up = _f((step or {}).get("p_up")) if step else (o or {}).get("p_up")
    m0 = mid_at(mids, t)
    adverse = {}
    for h in HORIZONS:
        m1 = mid_at(mids, None if t is None else t + h, after=True)
        if m0 is None or m1 is None:
            adverse["+%ds" % h] = None
        else:
            mv = m1 - m0
            adverse["+%ds" % h] = r6(mv if side == "UP" else -mv)
    ev_b, ev_a = expected(vb, p_up), expected(va, p_up)
    em_b, em_a = expected(vb, m0), expected(va, m0)
    return {
        "_oid": oid, "order": oid_hash(oid), "side": side, "qty": q,
        "price": px, "t_in_window_s": tw,
        "class": cls, "reason": (o or {}).get("reason", "UNMAPPED_ORDER"),
        "accumulation": (o or {}).get("reason") == ACCUM_REASON,
        "inventory_after": {k: {"qty": r6(v["qty"]), "cost": r6(v["cost"])}
                            for k, v in inv.items()},
        "payoff_after": {k: r6(v) for k, v in va.items()},
        "marginal_worst_case": r6(min(va.values()) - min(vb.values())),
        "marginal_expected_p_up": r6(None if ev_a is None
                                     else ev_a - ev_b),
        "marginal_expected_mid": r6(None if em_a is None else em_a - em_b),
        "p_up": p_up, "mid_at_fill": r6(m0),
        "adverse_mid_move_own_side": adverse,
        "label": "filled (venue-confirmed); payoff figures MODELED",
    }


def mid_at(mids, t, after=False):
    if t is None or not mids:
        return None
    if after:
        for tt, m, _ in mids:
            if tt >= t:
                return m
        return None
    best = None
    for tt, m, _ in mids:
        if tt <= t + EPS:
            best = m
        else:
            break
    return best if best is not None else mids[0][1]


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return None if not xs else round(sum(xs) / len(xs), 4)


def _examples(rows, n=3):
    ex: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for r in rows:
        k = "%s:%s" % (r["source"], r["reason"])
        if len(ex[k]) < n:
            ex[k].append({kk: r[kk] for kk in ("t_in_window_s", "bid", "ask",
                                               "p_up", "depth_at_decision")})
    return dict(ex)


def _settlement(market, report, persistent, inv, fills, override):
    st = (report or {}).get("settlement") or {}
    up_won = st.get("up_won") if st.get("settled") or "up_won" in st else None
    pnl_logged = _f(st.get("settlement_pnl"))
    status = "UNSETTLED"
    if isinstance(up_won, bool):
        status = "SETTLED_ARITHMETIC"
    for p in persistent:
        for row in ((p.get("settlement") or {}).get("settled") or ()):
            if row.get("market") == market:
                pnl_logged = _f(row.get("settlement_pnl"))
                if status == "UNSETTLED":
                    status = "SETTLED_PNL_ONLY_NO_OUTCOME"
    outcome = None if not isinstance(up_won, bool) else ("UP" if up_won
                                                         else "DOWN")
    osrc = "VENUE_SETTLEMENT_RECORD" if outcome else None
    if outcome is None and pnl_logged is not None:
        #: the lane's settled pnl equals exactly one payoff branch when the
        #: branches differ: that branch names the outcome
        vec = payoff(inv)
        hits = [k[3:] for k, v in vec.items() if abs(v - pnl_logged) < 1e-6]
        if len(hits) == 1 and abs(vec["if_UP"] - vec["if_DOWN"]) > 1e-6:
            outcome, osrc = hits[0], "INFERRED_FROM_LANE_SETTLEMENT_PNL"
    if outcome is None and override:
        osrc = "OPERATOR"
        outcome, status = override, ("OPERATOR_OUTCOME_UNSETTLED"
                                     if status == "UNSETTLED" else status)
    fees = _f(((report or {}).get("venue_fees") or {}).get("total_usd")) or 0.0
    uq, dq = inv["UP"]["qty"], inv["DOWN"]["qty"]
    m = min(uq, dq)
    au = inv["UP"]["cost"] / uq if uq > EPS else 0.0
    ad = inv["DOWN"]["cost"] / dq if dq > EPS else 0.0
    matched_pnl = m * (1 - au - ad)
    res_side = "UP" if uq - m > EPS else "DOWN" if dq - m > EPS else None
    res_qty = abs(uq - dq)
    res_cost = res_qty * (au if res_side == "UP" else ad)
    res_pnl = None
    if outcome is not None:
        res_pnl = (res_qty if res_side == outcome else 0.0) - res_cost
    out = {
        "status": status, "outcome": outcome, "outcome_source": osrc,
        "matched_qty": r6(m), "pair_cost": r6(au + ad if m > EPS else None),
        "matched_pnl": r6(matched_pnl),
        "residual_side": res_side, "residual_qty": r6(res_qty),
        "residual_cost": r6(res_cost), "residual_pnl": r6(res_pnl),
        "venue_fees_usd": r6(fees),
        "net_arithmetic": r6(None if res_pnl is None
                             else matched_pnl + res_pnl - fees),
        "lane_settlement_pnl": r6(pnl_logged),
        "label": {
            "SETTLED_ARITHMETIC": "settled: arithmetic on venue-confirmed "
                                  "fills; realized only once the venue "
                                  "credits redemption",
            "SETTLED_PNL_ONLY_NO_OUTCOME": "settled pnl logged without "
                                           "outcome; matched/residual split "
                                           "needs the outcome",
            "OPERATOR_OUTCOME_UNSETTLED": "UNSETTLED; outcome supplied by "
                                          "operator; MODELED only",
            "UNSETTLED": "UNSETTLED; no settlement in logs; no P&L claimed",
        }[status]}
    # per-fill settled net, when the outcome is known
    for f in fills:
        f["net_if_outcome"] = (None if outcome is None else r6(
            f["qty"] * ((1.0 if f["side"] == outcome else 0.0)
                        - (f["price"] or 0.0))))
    return out


# --------------------------------------------------------- aggregate

def aggregate(windows: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_arm: Dict[str, Dict[str, Any]] = collections.defaultdict(
        lambda: collections.defaultdict(float))
    rej = collections.Counter()
    cls_net = collections.defaultdict(float)
    cls_n = collections.Counter()
    adverse = collections.defaultdict(list)
    missed_ctx = collections.Counter()
    sizing_gap = collections.defaultdict(float)
    for w in windows:
        a, s = by_arm[w["arm"]], w["settlement"]
        a["windows"] += 1
        a["fills"] += len(w["acquisitions"])
        a["unfilled_orders"] += w["missed"]["unfilled_orders"]
        for k in ("matched_pnl", "residual_pnl", "venue_fees_usd",
                  "net_arithmetic"):
            if s.get(k) is not None:
                a[k] += s[k]
        a["settled_windows" if s["status"].startswith("SETTLED") else
          "unsettled_windows"] += 1
        rej.update(w["rejections"]["counts"])
        missed_ctx.update(w["missed"]["by_cancel_context"])
        for f in w["acquisitions"]:
            key = "%s/%s%s" % (w["arm"], f["class"],
                               "/ACCUM" if f["accumulation"] else "")
            cls_n[key] += 1
            if f.get("net_if_outcome") is not None:
                cls_net[key] += f["net_if_outcome"]
            for h, v in f["adverse_mid_move_own_side"].items():
                if v is not None:
                    adverse[h].append(v * f["qty"])
        for z in w["sizing"]:
            if z["intended_qty"] is not None and z["submitted_qty"] is not None:
                sizing_gap["intended_minus_submitted"] += (
                    z["intended_qty"] - z["submitted_qty"])
            if z["submitted_qty"] is not None:
                sizing_gap["submitted_minus_filled"] += (
                    z["submitted_qty"] - z["filled_qty"])
    loss_sources = []
    for w in windows:
        s = w["settlement"]
        if s.get("residual_pnl") is not None and s["residual_pnl"] < 0:
            loss_sources.append({"source": "residual", "window": w["market"],
                                 "arm": w["arm"], "usd": s["residual_pnl"]})
        if s.get("matched_pnl") is not None and s["matched_pnl"] < -EPS:
            loss_sources.append({"source": "matched_pair_cost_above_1",
                                 "window": w["market"], "arm": w["arm"],
                                 "usd": s["matched_pnl"]})
        if s.get("venue_fees_usd"):
            loss_sources.append({"source": "fees", "window": w["market"],
                                 "arm": w["arm"], "usd": -s["venue_fees_usd"]})
    for k, v in cls_net.items():
        if v < 0:
            loss_sources.append({"source": "fill_class:" + k, "usd": r6(v)})
    for h, vs in adverse.items():
        tot = sum(vs)
        if tot < 0:
            loss_sources.append({"source": "adverse_selection_mid" + h,
                                 "usd": r6(tot), "note": "MODELED mark move"})
    loss_sources.sort(key=lambda r: r["usd"])
    return {
        "by_arm": {k: {kk: (int(vv) if kk in INT_KEYS else r6(vv))
                       for kk, vv in v.items()} for k, v in by_arm.items()},
        "fill_class_counts": dict(cls_n),
        "fill_class_net_if_outcome": {k: r6(v) for k, v in cls_net.items()},
        "adverse_selection_qty_weighted": {h: r6(sum(v)) for h, v in
                                           adverse.items()},
        "sizing_totals": {k: r6(v) for k, v in sizing_gap.items()},
        "rejections_total": dict(rej.most_common()),
        "where_we_lose": loss_sources[:15],
        "where_we_miss": {
            "top_rejection_reasons": rej.most_common(10),
            "unfilled_by_cancel_context": missed_ctx.most_common(10)},
    }


def build(paths: List[str], overrides: Dict[str, str]) -> Dict[str, Any]:
    ev = load_events(paths)
    steps = collections.defaultdict(list)
    for s in ev.get("L5_BTC5M_STEP", []):
        steps[s.get("market")].append(s)
    reports = {r.get("market"): r for r in ev.get("L5_BTC5M_SESSION_REPORT", [])}
    starts = {r.get("market"): r for r in ev.get("L5_BTC5M_START", [])}
    persistent = ev.get("L5_BTC5M_PERSISTENT_WINDOW", [])
    markets = sorted(m for m in set(steps) | set(reports) if m)
    windows = [analyse_window(m, steps.get(m, []), reports.get(m),
                              starts.get(m), persistent, overrides.get(m))
               for m in markets]
    cfg = ev.get("L5_BTC5M_EFFECTIVE_CONFIG", [])
    return {
        "inputs": {"files": len(paths),
                   "line_counts": {k: len(v) for k, v in ev.items()}},
        "effective_config_seen": bool(cfg),
        "labels": "fills venue-confirmed; payoff/expected/adverse figures "
                  "MODELED; net is settlement arithmetic only where status "
                  "starts SETTLED; nothing here is realized profit",
        "windows": windows,
        "aggregate": aggregate(windows),
        "capture_gaps": GAPS,
    }


def markdown(rep: Dict[str, Any]) -> str:
    L = ["# BTC5m measurement report", "", "_%s_" % rep["labels"], ""]
    L += ["## Windows", "",
          "| window | arm | fills F/S/C | unfilled | status | outcome | "
          "matched | residual | net (arith.) |", "|---|---|---|---|---|---|---|---|---|"]
    for w in rep["windows"]:
        c, s = w["acquisition_counts"], w["settlement"]
        L.append("| %s | %s | %d/%d/%d | %d | %s | %s | %s | %s | %s |" % (
            w["market"][-5:], w["arm"], c.get("FIRST", 0),
            c.get("SUBSEQUENT", 0), c.get("COMPLETION", 0),
            w["missed"]["unfilled_orders"], s["status"], s["outcome"],
            s["matched_pnl"], s["residual_pnl"], s["net_arithmetic"]))
    ag = rep["aggregate"]
    L += ["", "## By arm", "", "```", json.dumps(ag["by_arm"], indent=1), "```",
          "", "## Fill classes", "", "```",
          json.dumps({"counts": ag["fill_class_counts"],
                      "net_if_outcome": ag["fill_class_net_if_outcome"]},
                     indent=1), "```", "",
          "## Adverse selection (qty-weighted own-side mid move, MODELED)", "",
          "```", json.dumps(ag["adverse_selection_qty_weighted"]), "```", "",
          "## Sizing totals", "", "```", json.dumps(ag["sizing_totals"]), "```",
          "", "## Where we lose money", ""]
    for r in ag["where_we_lose"]:
        L.append("- %s %s: %s" % (r["source"], r.get("window", ""), r["usd"]))
    L += ["", "## Where we miss", ""]
    for k, n in ag["where_we_miss"]["top_rejection_reasons"]:
        L.append("- %s: %d" % (k, n))
    L += ["", "Unfilled orders by cancel context:", ""]
    for k, n in ag["where_we_miss"]["unfilled_by_cancel_context"]:
        L.append("- %s: %d" % (k, n))
    L += ["", "## Capture gaps", ""] + ["- " + g for g in rep["capture_gaps"]]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--logs", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--outcome", action="append", default=[],
                    help="MARKET=UP|DOWN, operator-supplied, never settled")
    a = ap.parse_args(argv)
    ov = {}
    for x in a.outcome:
        k, _, v = x.partition("=")
        if v not in ("UP", "DOWN"):
            ap.error("--outcome needs MARKET=UP|DOWN")
        ov[k] = v
    rep = build(a.logs, ov)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "measurement_report.json"), "w") as fh:
        json.dump(rep, fh, indent=1, sort_keys=True, default=str)
    with open(os.path.join(a.out, "measurement_report.md"), "w") as fh:
        fh.write(markdown(rep))
    print("windows=%d -> %s" % (len(rep["windows"]), a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
