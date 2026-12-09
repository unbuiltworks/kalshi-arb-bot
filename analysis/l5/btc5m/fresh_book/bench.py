"""BTC5m fresh-book recheck: rejection forensics and offline benchmark
(2026-12-08 campaigns 1630z, 1845z, 2105z). OFFLINE ONLY.

Inputs (raw, NOT committed: they carry venue order ids):
  --rows      exp40 per-order rows (rows.jsonl)
  --lane      lane deploy-log exports for the 2105z campaign (JSON)
  --fetched   the 1630z/1845z rejected orders' STEP book fields
  --rec       recorder exports (PMUS_LADDER_ROWS / PMUS_TRADE_ROWS)
  --analyzer  analysis/l5/btc5m/exp40/analyze.py (branch dev/l5-btc5m-exp40)
Output: aggregates only (no ids), --out JSON.

Book conventions: the lane's authenticated book is UP's (bid, ask). A
post-only BUY of UP at p crosses iff p >= UP ask; of DOWN at p iff
p >= 1 - UP bid. "after" is the lane's own re-read of the same socket at
the end of the step (~50 ms after venue create).

Fill model for counterfactual (repriced) orders: a resting BUY fills only
if, within its lifetime, a print trades THROUGH its price, or prints AT
its price exceed the displayed size ahead of it plus our size. A touch
(the book reaching our price) is NOT a fill.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import statistics as st
import sys
import time
from datetime import datetime, timezone

TICK = 0.01
LIFETIME_S = 5.3            # median lifetime of the lane's cancelled openings


def ts(s):
    s = s.replace("Z", "+00:00")
    if "." in s:
        a, b = s.split(".")
        frac, tz = b[:-6], b[-6:]
        s = a + "." + frac[:6] + tz
    return datetime.fromisoformat(s).timestamp()


def win_start(slug):
    hhmm = slug[-5:-1]
    return datetime(2026, 12, 8, int(hhmm[:2]), int(hhmm[2:]),
                    tzinfo=timezone.utc).timestamp()


def crosses(side, px, bid, ask):
    lim = ask if side == "UP" else 1 - bid
    return px >= lim - 1e-9


def limit(side, bid, ask):
    return ask if side == "UP" else round(1 - bid, 4)


def lane_orders(paths):
    steps, venue = {}, {}
    for f in paths:
        for e in json.load(open(f))["deploy"]:
            tag, _, body = e["message"].partition(" ")
            try:
                j = json.loads(body)
            except Exception:
                continue
            if tag == "L5_BTC5M_STEP":
                for p in j.get("placed") or []:
                    d, a = j["depth_at_decision"], j["depth"]
                    steps[p[3]] = dict(
                        side=p[0], price=float(p[1]), market=j["market"],
                        t_dec=win_start(j["market"]) + j["t_in_window_s"],
                        utc=ts(j["utc"]), n_placed=len(j["placed"]),
                        dec=[float(d["bid"]), float(d["ask"]),
                             float(d["stream_age_s"]), d["book_updates"]],
                        after=[float(a["bid"]), float(a["ask"]),
                               a["book_updates"]],
                        public_agrees=j["pricing"].get("public_agrees"))
            elif tag == "L5_BTC5M_SESSION_REPORT":
                for o in j.get("orders", []):
                    v = o.get("venue") or {}
                    venue[o["venue_order_id"]] = dict(
                        state=v.get("state"), create=ts(v["createTime"]),
                        insert=ts(v["insertTime"]),
                        last=ts(v["lastTransactTime"]))
    out = {}
    for k, s in steps.items():
        if k in venue:
            s.update(venue[k])
            out[k] = s
    return out


def q(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    i = min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))
    return xs[i]


def summ(xs, nd=4):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "mean": round(st.mean(xs), nd),
            "median": round(st.median(xs), nd),
            "p10": round(q(xs, .1), nd), "p90": round(q(xs, .9), nd)}


def microbench(n=200000):
    sys.path.insert(0, ".")
    from src import l5_btc5m_execution as X
    from src import l5_pmus_auth_book as AB
    from decimal import Decimal as D
    b = AB.AuthBook(clock=time.time, window_s=300)
    slug = "cpc-btc-updown-5m-2026-12-08-2105z"
    b.connected = True
    b.last_frame_t = time.time()
    b.state[slug] = {"bid": D("0.66"), "ask": D("0.67"), "bid_qty": D("10"),
                     "ask_qty": D("10"), "book_updates": 5,
                     "market_state": "MARKET_STATE_OPEN",
                     "bbo_history": [{"t": time.time()}]}
    order = {"post_only": True, "side": "DOWN", "price": D("0.32")}
    lat = []
    for _ in range(n):
        t0 = time.perf_counter_ns()
        X.fresh_book_fault(order, b.snapshot(slug), 0.25)
        lat.append(time.perf_counter_ns() - t0)
    lat.sort()
    return {"n": n, "unit": "microseconds, snapshot()+fresh_book_fault",
            "median": round(lat[n // 2] / 1e3, 2),
            "p99": round(lat[int(n * .99)] / 1e3, 2),
            "max": round(lat[-1] / 1e3, 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True)
    ap.add_argument("--lane", nargs="+", required=True)
    ap.add_argument("--fetched", required=True)
    ap.add_argument("--rec", nargs="+", required=True)
    ap.add_argument("--analyzer", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    spec = importlib.util.spec_from_file_location("exp40", a.analyzer)
    A = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(A)

    rows = [json.loads(l) for l in open(a.rows)]
    rows = [r for r in rows if r.get("role") in ("OPENING", "COMPLETION")]
    lane = lane_orders(a.lane)
    fetched = {x["id"]: x for x in json.load(open(a.fetched))}

    # ---------------------------------------------------- 1. rejections
    rej = [r for r in rows if r["rejected"]]
    causes, per = {}, []
    for r in rej:
        vid = r["venue_order_id"]
        L = lane.get(vid) or fetched.get(vid)
        db, da = L["dec"][0], L["dec"][1]
        ab, aa = L["after"][0], L["after"][1]
        side, px = r["side"], r["price"]
        assert abs(px - L["price"]) < 1e-9 and side == L["side"]
        if crosses(side, px, db, da):
            c = "CROSS_AT_DECISION"
        elif crosses(side, px, ab, aa):
            c = ("POST_ONLY_CROSS: UP ask fell onto our bid" if side == "UP"
                 else "POST_ONLY_CROSS: UP bid rose onto 1-our bid")
        else:
            c = "NO_CROSS_VISIBLE_IN_LANE_BOOK (unexplained)"
        causes[c] = causes.get(c, 0) + 1
        moved = abs(limit(side, ab, aa) - limit(side, db, da))
        per.append(dict(campaign=r["campaign"], role=r["role"], side=side,
                        cause=c, ticks_limit_moved=round(moved / TICK),
                        price_vs_limit_at_decision_ticks=round(
                            (limit(side, db, da) - px) / TICK),
                        dec_stream_age_s=L["dec"][2],
                        book_updates_between=int(L["after"][-1]) - int(
                            L["dec"][-1]),
                        public_agrees=L.get("public_agrees"),
                        lifetime_s=r["lifetime_s"]))
    by_role = {}
    for r in rows:
        k = r["role"]
        by_role.setdefault(k, [0, 0])
        by_role[k][0] += 1
        by_role[k][1] += int(bool(r["rejected"]))
    by_camp = {}
    for r in rows:
        if r["role"] != "OPENING":
            continue
        by_camp.setdefault(r["campaign"], [0, 0])
        by_camp[r["campaign"]][0] += 1
        by_camp[r["campaign"]][1] += int(bool(r["rejected"]))

    # recorder tape view (independent service; sub-second alignment weak)
    tape_x = {"rejected": [0, 0], "accepted": [0, 0]}
    for r in rows:
        if r["role"] != "OPENING":
            continue
        b = (r.get("at_decision") or {}).get("book")
        k = "rejected" if r["rejected"] else "accepted"
        tape_x[k][0] += 1
        if b and b.get("ask") is not None and r["price"] >= b["ask"] - 1e-9:
            tape_x[k][1] += 1

    # ---------------------------------------------------- 2. latency
    lat = {"REJECTED": [], "ACCEPTED": []}
    ack = {"REJECTED": [], "ACCEPTED": []}
    age = {"REJECTED": [], "ACCEPTED": []}
    for vid, o in lane.items():
        k = "REJECTED" if "REJECTED" in o["state"] else "ACCEPTED"
        if o["n_placed"] == 1:
            lat[k].append((o["create"] - o["t_dec"]) * 1e3)
        ack[k].append((o["insert"] - o["create"]) * 1e3)
        age[k].append(o["dec"][2] * 1e3)
    for vid, o in fetched.items():
        age["REJECTED"].append(o["dec"][2] * 1e3)

    # ---------------------------------------------------- 3. projection
    # The check reads the in-memory book at T_check, between decision and
    # submit. Bracket: LOWER = book at decision (the existing auth guard
    # already passes there, so it catches nothing); UPPER = the post-step
    # re-read (~50 ms AFTER venue create, so later than any T_check).
    n_open = sum(1 for r in rows if r["role"] == "OPENING")
    n_rej_open = sum(1 for r in rej if r["role"] == "OPENING")
    caught_upper = sum(1 for p in per if p["role"] == "OPENING"
                       and p["cause"].startswith("POST_ONLY_CROSS"))
    fp, fp_n = 0, 0      # accepted 2105z orders the UPPER proxy would skip
    for vid, o in lane.items():
        if "REJECTED" in o["state"]:
            continue
        fp_n += 1
        fp += int(crosses(o["side"], o["price"], o["after"][0],
                          o["after"][1]))
    acc = n_open - n_rej_open
    proj = {
        "baseline": {"submitted": n_open, "accepted": acc,
                     "rejected": n_rej_open,
                     "acceptance_rate": round(acc / n_open, 4)},
        "lower_bound_check_sees_decision_book": {
            "skipped_locally": 0, "venue_rejects": n_rej_open,
            "acceptance_rate_of_submitted": round(acc / n_open, 4)},
        "upper_bound_check_sees_venue_time_book": {
            "skipped_locally": caught_upper,
            "venue_rejects": n_rej_open - caught_upper,
            "submitted": n_open - caught_upper,
            "acceptance_rate_of_submitted": round(
                acc / (n_open - caught_upper), 4),
            "accepted_orders_also_skipped_2105z": [fp, fp_n]},
        "note": ("SKIP-ONLY: the check turns a venue reject into a local "
                 "skip. It creates no fills; accepted orders per decision "
                 "are unchanged except for false skips.")}

    # ------------------------------------- 4. reprice counterfactual
    tape = A.Tape()
    tape.load(a.rec)
    base_fill = [r for r in rows if r["role"] == "OPENING"
                 and r["filled_qty"] > 0]
    rep = []
    for r in rej:
        if r["role"] != "OPENING":
            continue
        vid = r["venue_order_id"]
        L = lane.get(vid) or fetched.get(vid)
        side, slug = r["side"], r["market"]
        new_px = round(limit(side, L["after"][0], L["after"][1]) - TICK, 2)
        t0 = win_start(slug) + r["t_in_window_at_create_s"]
        qe = A.queue_estimate(tape, slug, t0, t0 + LIFETIME_S, side, new_px)
        ahead = qe["queue_ahead_at_place_ESTIMATE"]
        filled = (qe["trade_through_qty"] > 0 or (
            ahead is not None
            and qe["prints_at_px_qty"] >= ahead + r["qty"]))
        payoff = r["value_at_settlement_per_share"] + r["price"]
        mo = A.markouts(tape, slug, t0, side, new_px)
        rep.append(dict(side=side, reprice_ticks=round(
            (r["price"] - new_px) / TICK), filled=filled,
            covered=tape.max_gap(slug, t0, t0 + LIFETIME_S) < 2.0,
            value=round(payoff - new_px, 4), mo_5s=mo.get("mo_5s"),
            mo_60s=mo.get("mo_60s")))
    rf = [x for x in rep if x["filled"]]
    reprice = {
        "orders": len(rep), "modelled_fills": len(rf),
        "covered": sum(x["covered"] for x in rep),
        "reprice_ticks": summ([x["reprice_ticks"] for x in rep], 1),
        "repriced_fill_value_per_share": summ([x["value"] for x in rf]),
        "repriced_fill_mo_5s": summ([x["mo_5s"] for x in rf]),
        "repriced_fill_mo_60s": summ([x["mo_60s"] for x in rf]),
        "baseline_opening_fills_value_per_share": summ(
            [r["value_at_settlement_per_share"] for r in base_fill]),
        "baseline_opening_fills_mo_5s": summ(
            [r["markout_after_placement"].get("mo_5s") for r in base_fill]),
        "baseline_opening_fills_mo_60s": summ(
            [r["markout_after_placement"].get("mo_60s") for r in base_fill]),
        "labels": ("COUNTERFACTUAL: repriced orders were never placed; fills "
                   "are a tape model (through-print or at-price prints > "
                   "displayed queue + our size). Baseline values are the "
                   "exp40 per-order settlement arithmetic on real fills."),
    }

    out = {
        "scope": "2026-12-08 BTC5m campaigns 1630z/1845z/2105z; aggregates "
                 "only, no order ids",
        "venue_reason_text": ("none: the venue's order row has no reason or "
                              "text field; state REJECTED with insert == "
                              "lastTransact, 1-4 ms after create"),
        "rows_by_role_n_rejected": by_role,
        "openings_by_campaign_n_rejected": by_camp,
        "rejection_causes": causes,
        "rejections": per,
        "recorder_tape_cross_at_decision": {
            k: {"n": v[0], "would_cross": v[1]} for k, v in tape_x.items()},
        "latency_ms_2105z": {
            "decision_to_venue_create_single_order_steps": {
                k: summ(v, 1) for k, v in lat.items()},
            "venue_create_to_insert": {k: summ(v, 2) for k, v in ack.items()},
            "ws_book_stream_age_at_decision": {
                k: summ(v, 1) for k, v in age.items()},
            "book_source": "authenticated_ws (in-memory) on every order; "
                           "no REST book in the pricing path"},
        "projection": proj,
        "reprice_counterfactual": reprice,
        "microbench": microbench(),
    }
    json.dump(out, open(a.out, "w"), indent=1, sort_keys=True)
    print(json.dumps({k: out[k] for k in (
        "rejection_causes", "projection", "reprice_counterfactual",
        "microbench", "latency_ms_2105z", "recorder_tape_cross_at_decision",
        "openings_by_campaign_n_rejected", "rows_by_role_n_rejected")},
        indent=1))


if __name__ == "__main__":
    main()
