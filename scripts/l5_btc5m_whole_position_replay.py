#!/usr/bin/env python3
"""Replay recorded BTC5m live windows: legacy actual (A) vs whole-position
variants B (STRICT) and C (TRAJECTORY), counterfactual.

INPUT: one or more JSONL files whose rows are Railway log entries
({"timestamp","message"}); messages starting L5_BTC5M_STEP,
L5_BTC5M_SESSION_REPORT and L5_BTC5M_MIDWINDOW_SETTLEMENT are used.

USES ONLY RECORDED EXECUTABLE DATA: `depth_at_decision` top of book (YES
bid/ask and their displayed shares) at each ~5 s step, recorded placements,
cancels and fills, venue order records and venue settlement P&L.

FILL RULES (stated, not assumed):
  * actual order retained by a variant: fills exactly as it did live
    (same qty, price, step) -- it is the same order at the same time.
  * counterfactual TAKER completion decided at step i: fills only at step
    i+1 if the RECORDED own ask there is <= its limit and the recorded
    displayed size * 0.25 haircut >= qty; fill price = that recorded ask,
    plus taker fee coef*p*(1-p). Otherwise it is void (not carried).
  * counterfactual MAKER order at own price p, placed at step i, three ways:
      optimistic:  fills at the first later step whose own ask <= p;
      queue-aware: fills only if a later own ask < p (whole level traded
                   through), or own ask == p and it joined with zero queue
                   ahead (improved the bid); queue ahead = recorded own-bid
                   shares at p when placed, joined at the back;
      pessimistic: never fills.
Settlement winner: from venue settlement_pnl matched to the actual final
payoffs; if no venue figure, the last usable recorded mid (labelled).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import l5_whole_position as WP  # noqa: E402

UP, DN = "UP", "DOWN"
ZERO, ONE = D("0"), D("1")
COEF = D("0.095")
HAIRCUT = D("0.25")
KW = dict(fee_coef=COEF, tick=D("0.01"), min_qty=D("0.01"), step=D("0.01"),
          slippage_ticks=0, max_usd=D("0.10"), margin=WP.DEFAULT_MIN_MARGIN)
DIP = D("0.02")
WINDOW_S = 300.0


def load(paths):
    steps, reports, settle = defaultdict(list), {}, {}
    resolution = {}
    seen = set()
    for p in paths:
        for line in open(p):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            msg = row.get("message", "")
            key = (row.get("timestamp"), msg[:200])
            if key in seen:
                continue
            seen.add(key)
            k, _, body = msg.partition(" ")
            try:
                o = json.loads(body)
            except ValueError:
                continue
            if k == "L5_BTC5M_STEP":
                steps[o["market"]].append(o)
            elif k == "L5_BTC5M_SESSION_REPORT":
                reports[o["market"]] = o
            elif k == "L5_LIVE_SETTLED" and o.get("resolution_source") == \
                    "VENUE_SETTLEMENT_PX" and o.get("yes_value") is not None:
                #: the venue's own settlement price for the market, as
                #: read by a sibling lane (same market, same venue)
                resolution[o["market"]] = D(o["yes_value"])
            elif k == "L5_BTC5M_MIDWINDOW_SETTLEMENT":
                for s in (o.get("settlement") or {}).get("settled") or []:
                    settle[s["market"]] = D(s["settlement_pnl"])
    for m in steps:
        steps[m].sort(key=lambda s: s["utc"])
    return steps, reports, settle, resolution


def book_of(s):
    d = s.get("depth_at_decision") or {}
    try:
        b, a = D(d["bid"]), D(d["ask"])
        bs, as_ = D(d["bid_shares"]), D(d["ask_shares"])
    except (KeyError, TypeError, ArithmeticError):
        return None
    if not (ZERO < b < a < ONE):
        return None
    return {"bid": b, "ask": a, "bid_shares": bs, "ask_shares": as_,
            "age_s": 0.0}


def own_ask(side, bk):
    return WP.own_offer(side, bk)


def own_bid_shares(side, bk):
    return bk["bid_shares"] if side == UP else bk["ask_shares"]


def pay(inv):
    return WP.payoffs(inv)


def inv0():
    return {UP: (ZERO, ZERO), DN: (ZERO, ZERO)}


def add(inv, side, px, q):
    qq, cc = inv[side]
    out = dict(inv)
    out[side] = (qq + q, cc + px * q)
    return out


def winner_of(market, final_inv, settle, steps, resolution=None):
    """SCORING ONLY. The winning outcome is derived from the venue's own
    settlement_pnl matched to the actual position's payoff_if_up/down.
    When the actual position paid the same either way (or held nothing),
    the venue figure cannot identify the winner: None ("indeterminate"),
    and every variant is then scored under BOTH outcomes."""
    yv = (resolution or {}).get(market)
    if yv in (ONE, ZERO):
        w = UP if yv == ONE else DN
        if market in settle and (final_inv[UP][0] + final_inv[DN][0]) > 0:
            pu, pd = pay(final_inv)
            exp = pu if w == UP else pd
            if abs(exp - settle[market]) > D("0.0001"):
                return w, "venue_settlement_px(MISMATCH vs pnl %s)" % settle[market]
            return w, "venue_settlement_px+pnl_consistent"
        return w, "venue_settlement_px"
    if market in settle and (final_inv[UP][0] + final_inv[DN][0]) > 0:
        pu, pd = pay(final_inv)
        s = settle[market]
        if pu != pd:
            return (UP if abs(s - pu) <= abs(s - pd) else DN), "venue_settlement_pnl"
        return None, "indeterminate(equal payoffs; venue pnl %s)" % s
    return None, "indeterminate(no venue figure)"

def lifetimes(report_orders):
    """venue order id -> ISO time its life ended (fill/cancel/reject), from
    the venue's own order record; a post-only reject is dead at birth."""
    out = {}
    for r in report_orders or []:
        v = r.get("venue") or {}
        if r.get("venue_state") == "ORDER_STATE_REJECTED":
            out[r.get("venue_order_id")] = ""
        else:
            out[r.get("venue_order_id")] = (v.get("lastTransactTime") or "")[:26]
    return out


def prune(rest, life, utc):
    """drop actual orders whose venue life ended before this step (a
    fill is applied from the step log first, so only cancels/rejects and
    unlogged ends are removed here)."""
    for oid in [k for k, o in rest.items() if not o["cf"] and k in life
                and life[k] < utc[:26] and not o.get("_fill_pending")]:
        del rest[oid]


def s_px(step, oid, px_with_fee):
    """the raw recorded fill price of `oid` in this step"""
    for f in step.get("fills") or []:
        if f[3] == oid:
            return f[2]
    return px_with_fee


def maker_fill(regime, o, bk):
    """Does counterfactual maker order o fill at this later book?"""
    if regime == "pessimistic" or bk is None:
        return False
    a, _ = own_ask(o["side"], bk)
    if regime == "optimistic":
        return a <= o["price"]
    return a < o["price"] or (a == o["price"] and o["queue_ahead"] == 0)


#: D' (COMPLETION_REPLAN) plans at the executor's fee floor and slippage;
#: the fill itself is still charged at the scoring coefficient
REPLAN_FLOOR = D("0.11")
REPLAN_SLIP = 1
#: steps from sending the replan CANCEL until the venue confirms it (the
#: step log is ~5 s per step; recorded cancel confirmations took 5-42 s)
REPLAN_CONFIRM_STEPS = 1


def kw_for(variant):
    if variant == "Dp":
        return dict(KW, fee_coef=max(KW["fee_coef"], REPLAN_FLOOR),
                    slippage_ticks=max(KW["slippage_ticks"], REPLAN_SLIP))
    return KW


def simulate(market, steps, variant, regime, report_orders):
    """Returns per-window metrics for one variant / maker-fill regime."""
    kw = kw_for(variant)
    replan = None        # D': {"ids": [...], "confirm_at": step index}
    inv = inv0()
    inv_actual_only = inv0()
    rest = {}            # id -> order dict (side, price, qty, cf)
    pending_taker = None
    admitted, seen_q = set(), defaultdict(lambda: ZERO)
    life = lifetimes(report_orders)
    filled_ids = {r.get("venue_order_id") for r in report_orders or []
                  if D(r.get("filled_qty") or "0") > 0}
    #: crossing live orders pay the taker fee at the modelled coefficient
    #: (the venue printed 0.0000 at this size; no rounding benefit assumed)
    taker_ids = {r.get("venue_order_id") for r in report_orders or []
                 if r.get("sent_post_only") is False}

    def fpx(oid, px):
        return px + (COEF * px * (ONE - px) if oid in taker_ids else ZERO)
    m = {"fills": 0, "cf_fills": 0, "cf_taker": 0, "cf_maker": 0,
         "bought_qty": ZERO, "dropped": defaultdict(int),
         "ww_established": False, "min_worst": ZERO, "events": [],
         "ww_by_270": False, "refused_ids": {},
         "live_taker_fills": 0, "live_taker_fee": ZERO, "taker_depth": []}
    for i, s in enumerate(steps):
        bk = book_of(s)
        t = float(s.get("t_in_window_s") or 0)
        # 1. fills
        if pending_taker is not None:
            o = pending_taker
            pending_taker = None
            if bk is not None:
                a, sh = own_ask(o["side"], bk)
                if a is not None and a <= o["limit"] and sh * HAIRCUT >= o["qty"]:
                    #: charged at its LIMIT (the decision-step ask), never
                    #: at a cheaper later print
                    a = o["limit"]
                    k = a + COEF * a * (ONE - a)
                    m["cf_taker_fee"] = m.get("cf_taker_fee", ZERO) + (k - a) * o["qty"]
                    m["taker_depth"].append((str(o["qty"]), str(sh)))
                    inv = add(inv, o["side"], k, o["qty"])
                    m["fills"] += 1; m["cf_fills"] += 1; m["cf_taker"] += 1
                    m["bought_qty"] += o["qty"]
                    m["events"].append((s["utc"][11:19], "CF_TAKER_FILL",
                                        o["side"], str(a), str(o["qty"])))
                else:
                    m["events"].append((s["utc"][11:19], "CF_TAKER_VOID",
                                        o["side"], str(a), str(o["qty"])))
        for side, q, px, oid in s.get("fills") or []:
            if oid in rest and not rest[oid]["cf"]:
                q, px = D(q), fpx(oid, D(px))
                if oid in taker_ids:
                    m["live_taker_fills"] += 1
                    m["taker_depth"].append((str(q), str(own_ask(side, bk)[1])
                                             if bk else "0"))
                    m["live_taker_fee"] += (px - D(s_px(s, oid, px))) * q
                inv = add(inv, side, px, q)
                inv_actual_only = add(inv_actual_only, side, px, q)
                m["fills"] += 1
                m["bought_qty"] += q
                seen_q[oid] += q
                rest[oid]["qty"] -= q
                if rest[oid]["qty"] <= 0:
                    del rest[oid]
        for oid, o in list(rest.items()):
            if o["cf"] and maker_fill(regime, o, bk) and o["t_step"] < i:
                inv = add(inv, o["side"], o["price"], o["qty"])
                m["fills"] += 1; m["cf_fills"] += 1; m["cf_maker"] += 1
                m["bought_qty"] += o["qty"]
                m["events"].append((s["utc"][11:19], "CF_MAKER_FILL",
                                    o["side"], str(o["price"]), str(o["qty"])))
                del rest[oid]
        for oid in s.get("cancelled") or []:
            rest.pop(oid, None)
        prune(rest, {k: v for k, v in life.items() if k not in filled_ids},
              s["utc"])
        if replan is not None and i >= replan["confirm_at"]:
            #: venue-confirmed: the order is gone; any fill it took while
            #: the cancel was pending is already in `inv` (recorded fills)
            for oid in replan["ids"]:
                if oid in rest:
                    del rest[oid]
                admitted.discard(oid)
                m["dropped"]["CANCELLED_FOR_REPLAN"] += 1
            m["events"].append((s["utc"][11:19], "REPLAN_CANCEL_CONFIRMED",
                                ",".join(replan["ids"])))
            replan = None
        # 2. actual placements, admitted per variant
        if t >= WINDOW_S:
            continue
        lag = None
        pu, pd = pay(inv)
        if inv[UP][0] + inv[DN][0] > 0:
            lag = DN if pd < pu else UP
        cf_working = {o["side"] for o in rest.values() if o["cf"]}
        if variant == "Dp" and bk is not None and lag is not None \
                and replan is None and pending_taker is None \
                and min(pay(inv)) < kw["margin"] and len(rest) <= WP.MAX_RESTING:
            rl = list(rest.values())
            if not WP.taker_completion(inv, rl, bk, **kw).get("ok"):
                blk = [k for k, x in rest.items() if x["side"] == lag]
                if blk and WP.taker_completion(
                        inv, [x for x in rl if x["side"] != lag], bk,
                        **kw).get("ok"):
                    replan = {"ids": blk, "confirm_at": i + REPLAN_CONFIRM_STEPS}
                    m["replans"] = m.get("replans", 0) + 1
                    m["events"].append((s["utc"][11:19], "REPLAN_CANCEL_SENT",
                                        ",".join(blk)))
        hold = variant == "Dp" and replan is not None
        for side, px, q, oid in s.get("placed") or []:
            o = {"side": side, "price": D(px), "qty": D(q), "cf": False,
                 "id": oid, "t_step": i}
            if life.get(oid) == "":
                continue                     # post-only reject: never rested
            if variant == "A":
                rest[oid] = o
                admitted.add(oid)
                continue
            if hold:
                #: D': nothing is placed while a replan cancel is unconfirmed
                m["dropped"]["REPLAN_HOLD"] += 1
                m["refused_ids"][oid] = "REPLAN_HOLD"
                continue
            if side in cf_working:
                m["dropped"]["REPLACED_BY_CF_COMPLETION"] += 1
                m["refused_ids"][oid] = "REPLACED_BY_CF_COMPLETION"
                continue
            if bk is not None and variant == "E":
                rl = list(rest.values())
                v = WP.recovery_verdict(inv, rl, dict(o, post_only=True), bk,
                                        t, WINDOW_S,
                                        fee_coef=KW["fee_coef"],
                                        tick=KW["tick"],
                                        slippage_ticks=KW["slippage_ticks"],
                                        max_usd=KW["max_usd"])
                if v["ok"]:
                    rest[oid] = o
                    admitted.add(oid)
                else:
                    m["dropped"][v["why"]] += 1
                    m["refused_ids"][oid] = v["why"]
                continue
            if bk is None or variant in ("D", "Dp", "E"):
                #: D keeps production accumulation exactly
                rest[oid] = o
                admitted.add(oid)
                continue
            rl = [dict(x, price=x["price"]) for x in rest.values()]
            v = WP.extend_verdict(WP.STRICT if variant == "B" else WP.TRAJECTORY,
                                  inv, rl, o, bk, t, WINDOW_S, dip=DIP, **KW)
            if v["ok"]:
                rest[oid] = o
                admitted.add(oid)
            else:
                m["dropped"][v["why"].split(":")[0]] += 1
                m["refused_ids"][oid] = v["why"].split(":")[0]
        # 3. counterfactual completion
        if variant != "A" and bk is not None and lag is not None \
                and not hold \
                and min(pay(inv)) < kw["margin"] \
                and pending_taker is None and len(rest) <= WP.MAX_RESTING:
            rl = list(rest.values())
            tc = WP.taker_completion(inv, rl, bk, **kw)
            if tc.get("ok"):
                pending_taker = {"side": tc["side"], "limit": tc["limit"],
                                 "qty": tc["qty"]}
                # it replaces resting cf maker orders on that side, and
                # this step's live placements on that side (the controller
                # would not have sent them)
                for oid in [k for k, x in rest.items()
                            if x["side"] == tc["side"] and (
                                x["cf"] or x.get("t_step") == i)]:
                    if not rest[oid]["cf"]:
                        admitted.discard(oid)
                        m["dropped"]["REPLACED_BY_CF_COMPLETION"] += 1
                        m["refused_ids"][oid] = "REPLACED_BY_CF_COMPLETION"
                    del rest[oid]
                m["events"].append((s["utc"][11:19], "CF_TAKER_DECIDE",
                                    tc["side"], str(tc["limit"]), str(tc["qty"]),
                                    "worst %s->%s" % (tc["worst_before"],
                                                      tc["worst_after"])))
            elif not any(x["cf"] and x["side"] == lag for x in rl):
                mc = WP.maker_completion(inv, rl, bk, **{k: v for k, v in KW.items()
                                                         if k not in ("fee_coef", "slippage_ticks")})
                if mc.get("ok"):
                    oid = "cf-%d" % i
                    rest[oid] = {"side": mc["side"], "price": mc["price"],
                                 "qty": mc["qty"], "cf": True, "id": oid,
                                 "t_step": i,
                                 "queue_ahead": (own_bid_shares(mc["side"], bk)
                                                 if mc["price"] == WP.own_bid(mc["side"], bk)
                                                 else ZERO)}
        w = min(pay(inv))
        if t <= 270:
            m["ww_by_270"] = inv[UP][0] + inv[DN][0] > 0 and w > 0
        m["min_worst"] = min(m["min_worst"], w)
        if inv[UP][0] + inv[DN][0] > 0 and w > 0:
            m["ww_established"] = True
    #: TAIL FILLS: venue-recorded fills of admitted orders that no logged
    #: step observed (the step log stops before the window closes)
    m["tail_fills"] = 0
    for r in report_orders or []:
        oid = r.get("venue_order_id")
        fq = D(r.get("filled_qty") or "0")
        if oid in admitted and fq > seen_q[oid]:
            q = fq - seen_q[oid]
            px = fpx(oid, D(r["price"]))
            inv = add(inv, r["side"], px, q)
            inv_actual_only = add(inv_actual_only, r["side"], px, q)
            m["fills"] += 1
            m["tail_fills"] += 1
            m["bought_qty"] += q
    m["inv"] = inv
    m["inv_actual_only"] = inv_actual_only
    return m


def time_accounting(st, rej):
    """Seconds of each window not available to trade, by cause, from the
    step log alone: late first step (start-up / account block), gaps > 15 s
    between steps (blocked or unlogged), BOOK_UNUSABLE steps, and steps
    where a side waited on a cancel (REQUOTE_CANCEL_PENDING). Each step
    stands for the ~5.2 s until the next."""
    ts = [float(x.get("t_in_window_s") or 0) for x in st]
    if not ts:
        return {"late_start_s": 300.0}
    gaps = sum(b - a for a, b in zip(ts, ts[1:]) if b - a > 15)
    bu = sum(1 for x in st if x.get("why") == "BOOK_UNUSABLE")
    cp = sum(1 for x in st if "REQUOTE_CANCEL_PENDING" in json.dumps(
        (x.get("sizing") or {}).get("side_refusals")) or x.get("why") == "REQUOTE_CANCEL_PENDING")
    tail = max(0.0, 300.0 - ts[-1] - 5.2)
    return {"late_start_s": round(max(ts[0] - 5.2, 0), 1),
            "gaps_over_15s_s": round(gaps, 1),
            "after_last_step_s": round(tail, 1),
            "book_unusable_steps": bu, "book_unusable_s": round(bu * 5.2, 1),
            "cancel_pending_steps": cp, "cancel_pending_s": round(cp * 5.2, 1),
            "recoveries_at_cancel_pending": sum(
                1 for e in rej if e["legacy_why"] == "REQUOTE_CANCEL_PENDING"
                or "REQUOTE_CANCEL_PENDING" in json.dumps(e["side_refusals"])),
            "recoveries_at_cancel_pending_executable": sum(
                1 for e in rej if (e["legacy_why"] == "REQUOTE_CANCEL_PENDING"
                or "REQUOTE_CANCEL_PENDING" in json.dumps(e["side_refusals"]))
                and e["executable_next_step"])}


def refused_fills(refused, report_orders, win):
    """Live FILLED orders this variant would have refused, with each one's
    settled contribution (qty if its side won, minus its cost)."""
    out = []
    for r in report_orders or []:
        oid = r.get("venue_order_id")
        fq = D(r.get("filled_qty") or "0")
        if oid in refused and fq > 0:
            px = D(r["price"])
            c = ((fq if r["side"] == win else ZERO) - px * fq) if win else None
            out.append({"oid": oid, "side": r["side"], "px": str(px),
                        "qty": str(fq), "why": refused[oid],
                        "t": (r.get("venue") or {}).get("createTime", "")[11:19],
                        "settled_contribution": None if c is None else str(c)})
    return out


def legacy_rejections(market, steps, report_orders=None):
    """Steps where the ACTUAL position had an executable whole-position
    taker completion (decided on step i, supported by recorded book at
    step i+1) that legacy did not take."""
    inv = inv0()
    rest = {}
    out = []
    life = lifetimes(report_orders)
    filled_ids = {r.get("venue_order_id") for r in report_orders or []
                  if D(r.get("filled_qty") or "0") > 0}
    for i, s in enumerate(steps):
        for side, q, px, oid in s.get("fills") or []:
            inv = add(inv, side, D(px), D(q))
            if oid in rest:
                rest[oid]["qty"] -= D(q)
                if rest[oid]["qty"] <= 0:
                    del rest[oid]
        for oid in s.get("cancelled") or []:
            rest.pop(oid, None)
        for oid in [k for k in rest if life.get(k) is not None
                    and k not in filled_ids and life[k] < s["utc"][:26]]:
            del rest[oid]
        for side, px, q, oid in s.get("placed") or []:
            if life.get(oid) == "":
                continue                     # post-only reject: never rested
            rest[oid] = {"side": side, "price": D(px), "qty": D(q), "id": oid}
        bk = book_of(s)
        if bk is None or inv[UP][0] + inv[DN][0] == 0 or i + 1 >= len(steps):
            continue
        if len(rest) > WP.MAX_RESTING or min(pay(inv)) >= KW["margin"]:
            continue
        tc = WP.taker_completion(inv, list(rest.values()), bk, **KW)
        if not tc.get("ok"):
            continue
        nb = book_of(steps[i + 1])
        a, sh = (own_ask(tc["side"], nb) if nb else (None, None))
        ok_next = nb is not None and a <= tc["limit"] and sh * HAIRCUT >= tc["qty"]
        out.append({"utc": s["utc"][11:19], "t": s.get("t_in_window_s"),
                    "side": tc["side"], "ask": str(tc["ask"]),
                    "depth": str(own_ask(tc["side"], bk)[1]),
                    "qty": str(tc["qty"]), "fee_ps": "%.4f" % tc["fee_per_share"],
                    "before": "%s/%s" % tuple(str(x) for x in pay(inv)),
                    "after": "/".join(tc["after"]),
                    "legacy_why": s.get("why"),
                    "legacy_working_on_side": sorted(
                        str(o["price"]) for o in rest.values()
                        if o["side"] == tc["side"]),
                    "legacy_cross_this_step": any(
                        p_[0] == tc["side"] and own_ask(p_[0], bk)[0] is not None
                        and D(p_[1]) >= own_ask(p_[0], bk)[0]
                        for p_ in s.get("placed") or []),
                    "side_refusals": (s.get("sizing") or {}).get("side_refusals"),
                    "executable_next_step": ok_next})
    return out


def fidelity(market, steps, rep):
    """Variant A fill-model fidelity: every placed live order, predicted
    fill (optimistic / queue-aware) vs the venue's own record."""
    orders = {}
    for r in (rep or {}).get("orders") or []:
        orders[r.get("venue_order_id")] = r
    rows = []
    for i, s in enumerate(steps):
        bk0 = book_of(s)
        for side, px, q, oid in s.get("placed") or []:
            r = orders.get(oid)
            actual = None if r is None else D(r.get("filled_qty") or "0") > 0
            rejected = r is not None and r.get("venue_state") == "ORDER_STATE_REJECTED"
            end = None
            if r is not None:
                end = (r.get("venue") or {}).get("lastTransactTime")
            p = D(px)
            qa = ZERO
            if bk0 is not None:
                ob = WP.own_bid(side, bk0)
                qa = own_bid_shares(side, bk0) if ob == p else (
                    ZERO if ob is not None and p > ob else D("1e9"))
            o = {"side": side, "price": p, "queue_ahead": qa}
            pred = {"optimistic": False, "queue": False}
            for s2 in steps[i + 1:]:
                if end and s2["utc"] > end[:26].replace("Z", "") and \
                        s2["utc"][:19] > end[:19]:
                    # life over: include the first step after the venue's
                    # last transaction (fills are observed one step late)
                    pred_last = True
                else:
                    pred_last = False
                bk = book_of(s2)
                for reg in ("optimistic", "queue"):
                    if not pred[reg] and maker_fill(reg, o, bk):
                        pred[reg] = True
                if pred_last:
                    break
            # crossing orders at placement fill immediately
            if bk0 is not None:
                a, _ = own_ask(side, bk0)
                if a is not None and a <= p:
                    pred = {"optimistic": True, "queue": True}
            rows.append({"oid": oid, "utc": s["utc"][11:19], "side": side,
                         "px": px, "qty": q, "actual": actual,
                         "rejected": rejected, **pred})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--json", default=None)
    ap.add_argument("--market-prefix", default="cpc-btc-updown-5m-2026-12-04-")
    ap.add_argument("--from-hhmm", default="1405")
    ap.add_argument("--fee-coef", default="0.095")
    a = ap.parse_args(argv)
    global COEF
    COEF = D(a.fee_coef)
    KW["fee_coef"] = COEF
    steps, reports, settle, resolution = load(a.logs)
    res = {}
    for mkt in sorted(steps):
        if not mkt.startswith(a.market_prefix) or \
                mkt[len(a.market_prefix):][:4] < a.from_hhmm:
            continue
        st = steps[mkt]
        ro = (reports.get(mkt) or {}).get("orders")
        A = simulate(mkt, st, "A", "pessimistic", ro)
        win, src = winner_of(mkt, A["inv"], settle, st, resolution)
        ts = [float(x.get("t_in_window_s") or 0) for x in st]
        gaps = [b - a_ for a_, b in zip(ts, ts[1:]) if b > a_]
        blocked = (ts[0] if ts else 300.0) - 10 + sum(g - 7 for g in gaps if g > 15)
        row = {"market": mkt, "winner": win, "winner_source": src,
               "steps": len(st), "first_t": ts[0] if ts else None,
               "last_t": ts[-1] if ts else None,
               "unlogged_or_blocked_s": round(max(blocked, 0.0), 1),
               "venue_settlement_pnl": str(settle.get(mkt)) if mkt in settle else None,
               "report_inventory": (reports.get(mkt) or {}).get("reconcile", {}).get("ours"),
               "variants": {}}
        for var in ("A", "B", "C", "D", "Dp", "E"):
            for reg in (("pessimistic",) if var == "A" else
                        ("optimistic", "queue", "pessimistic")):
                m = simulate(mkt, st, var, reg, ro)
                pu, pd = pay(m["inv"])
                pnl = min(pu, pd) if win is None else (pu if win == UP else pd)
                pnl_hi = max(pu, pd) if win is None else pnl
                pa_u, pa_d = pay(m["inv_actual_only"])
                pnl_a = (pa_u if pu <= pd else pa_d) if win is None else (
                    pa_u if win == UP else pa_d)
                row["variants"]["%s/%s" % (var, reg)] = {
                    "inv": {k: [str(x) for x in v] for k, v in m["inv"].items()},
                    "payoffs": [str(pu), str(pd)], "pnl": str(pnl),
                    "pnl_hi": str(pnl_hi),
                    "pnl_from_cf_fills": (None if pnl is None else str(pnl - pnl_a)),
                    "fills": m["fills"], "cf_fills": m["cf_fills"],
                    "cf_taker": m["cf_taker"], "cf_maker": m["cf_maker"],
                    "bought_qty": str(m["bought_qty"]),
                    "cost": str(m["inv"][UP][1] + m["inv"][DN][1]),
                    "ww_established": m["ww_established"],
                    "ww_final": min(pu, pd) > 0,
                    "ww_by_270": m["ww_by_270"],
                    "min_worst": str(m["min_worst"]),
                    "dropped": dict(m["dropped"]),
                    "tail_fills": m["tail_fills"],
                    "live_taker_fills": m["live_taker_fills"],
                    "taker_depth": m["taker_depth"],
                    "live_taker_fee": str(m["live_taker_fee"]),
                    "cf_taker_fee": str(m.get("cf_taker_fee", ZERO)),
                    "refused_fills": refused_fills(m["refused_ids"], ro, win),
                    "replans": m.get("replans", 0),
                    "events": m["events"]}
        row["legacy_rejections"] = legacy_rejections(mkt, st, ro)
        row["time_accounting"] = time_accounting(st, row["legacy_rejections"])
        row["fidelity"] = fidelity(mkt, st, reports.get(mkt))
        res[mkt] = row
    out = json.dumps(res, indent=1, default=str)
    if a.json:
        Path(a.json).write_text(out)
    else:
        print(out)


if __name__ == "__main__":
    main()
