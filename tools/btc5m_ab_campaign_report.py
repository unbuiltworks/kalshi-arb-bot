#!/usr/bin/env python3
"""Offline BASELINE vs ACCUMULATION report for one BTC5m campaign.

Implements the pre-registered spec deploy/BTC5M_AB_CAMPAIGN_REPORT_SPEC.md.
Reads exported lane logs, plus an optional ledger export and an optional
settlement export. Calls no venue and changes nothing.

    python3 tools/btc5m_ab_campaign_report.py LOG [LOG ...]
        --first cpc-btc-updown-5m-2026-12-10-1505z --count 24
        [--baseline-only] [--ledger L.json] [--settlement S.json]
        [--window-loss-cap 0.20] [--campaign-loss-cap 0.60]
        [--side-cap USD] [--unmatched-cap USD] [--format json|md]

Exit status: 0 every safety assertion PASS, 1 any FAIL, 2 otherwise
(UNVERIFIED). Lifecycle labels are strict: nothing is realized before
settlement, and realized needs a settlement export saying credited.
No reward or rebate is assumed anywhere.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import math
import os
import random
import re
import sys
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_btc5m_log_continuity as CONT  # noqa: E402

D = Decimal
ZERO = D(0)
UP, DOWN = "UP", "DOWN"
BASELINE, ACCUMULATION = "BASELINE", "ACCUMULATION"
ACCUM_STRATEGY, ACCUM_REASON = "ACCUMULATE", "ACCUMULATE_EXTEND"
WINDOW_S = 300
FINAL_S = 45.0
BOOT_ITERS, BOOT_SEED = 10000, 20261209
Z_ALPHA_POWER = 2.80        # z_0.975 + z_0.80
PASS, FAIL, UNVERIFIED = "PASS", "FAIL", "UNVERIFIED"
_DEC = json.JSONDecoder()
_TAG = re.compile(r"(L5_BTC5M_[A-Z0-9_]+) \{")
SLUG_RE = re.compile(r"^(.*-)(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})z$")


def _d(v: Any) -> Optional[Decimal]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return D(str(v).strip())
    except (InvalidOperation, ValueError):
        return None


def _s(v: Optional[Decimal]) -> Optional[str]:
    return None if v is None else format(v.quantize(D("0.000001")), "f")


def parse_lines(lines: Iterable[str]) -> List[Tuple[str, Dict[str, Any]]]:
    out = []
    for line in lines:
        m = _TAG.search(line)
        if not m:
            continue
        try:
            doc, _ = _DEC.raw_decode(line, m.end() - 1)
        except ValueError:
            continue
        if isinstance(doc, dict):
            out.append((m.group(1), doc))
    return out


def slug_start(slug: str) -> Optional[dt.datetime]:
    m = SLUG_RE.match(slug)
    if not m:
        return None
    y, mo, d, h, mi = (int(x) for x in m.groups()[1:])
    return dt.datetime(y, mo, d, h, mi, tzinfo=dt.timezone.utc)


def schedule(first: str, count: int) -> List[str]:
    m = SLUG_RE.match(first)
    t0 = slug_start(first)
    if not m or t0 is None:
        raise ValueError("unreadable slug %r" % first)
    return [m.group(1) + (t0 + dt.timedelta(seconds=WINDOW_S * i))
            .strftime("%Y-%m-%d-%H%Mz").lower() for i in range(count)]


def _utc(v: Any) -> Optional[float]:
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")
                                         ).timestamp()
    except (TypeError, ValueError):
        return None


def load_ledger(path: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """venue_order_id -> row (strategy, reason, mode, cancel_reason)."""
    if not path:
        return {}
    doc = json.load(open(path, encoding="utf-8"))
    rows = doc.get("orders", doc) if isinstance(doc, dict) else doc
    rows = rows.values() if isinstance(rows, dict) else rows
    out = {}
    for r in rows or ():
        if isinstance(r, dict) and r.get("venue_order_id"):
            out[str(r["venue_order_id"])] = r
    return out


def load_settlement(path: Optional[str]) -> Dict[str, Dict[str, Any]]:
    if not path:
        return {}
    rows = json.load(open(path, encoding="utf-8"))
    rows = rows.values() if isinstance(rows, dict) else rows
    out = {}
    for r in rows or ():
        if not isinstance(r, dict) or not r.get("market"):
            continue
        won = r.get("up_won")
        if not isinstance(won, bool):
            px = _d(r.get("settlement_px"))
            won = None if px not in (D(0), D(1)) else px == D(1)
        out[str(r["market"])] = {"up_won": won,
                                 "credited": r.get("credited") is True}
    return out


# ------------------------------------------------------------ per window

def _strategy_of(o: Mapping[str, Any]) -> Optional[str]:
    if o.get("strategy"):
        return str(o["strategy"]).upper()
    if str(o.get("reason") or "").upper() == ACCUM_REASON:
        return ACCUM_STRATEGY
    return None


def window_report(slug: str, arm: str, evs: List[Tuple[str, Dict]],
                  ledger: Mapping[str, Mapping], settle_pnl: Optional[Decimal],
                  settle_ext: Optional[Mapping]) -> Dict[str, Any]:
    steps = sorted((d for k, d in evs if k == "L5_BTC5M_STEP"),
                   key=lambda d: (_utc(d.get("utc")) or 0))
    evid = [d for k, d in evs if k == "L5_BTC5M_SUBMIT_EVIDENCE"]
    reps = [d for k, d in evs if k == "L5_BTC5M_SESSION_REPORT"]
    closes = [d for k, d in evs if k == "L5_BTC5M_CLOSE"]
    rep = reps[-1] if reps else {}
    orders: Dict[str, Dict[str, Any]] = {}
    arm_seen = set()
    refused = collections.Counter()
    accum_refusals = collections.Counter()
    exceptions = collections.Counter()
    floors: List[Decimal] = []
    inv = {UP: [ZERO, ZERO], DOWN: [ZERO, ZERO]}      # qty, cost
    fill_seen = set()
    open_after_final: List[str] = []

    def order(vid: str) -> Dict[str, Any]:
        return orders.setdefault(vid, {"venue_order_id": vid,
                                       "filled_qty": ZERO})

    for st in steps:
        t = _utc(st.get("utc"))
        tin = st.get("t_in_window_s")
        a = st.get("accumulation_arm")
        if isinstance(a, Mapping) and a.get("arm"):
            arm_seen.add(str(a["arm"]))
        if st.get("action") == "CONTROLLER_ERROR":
            exceptions["CONTROLLER_ERROR"] += 1
        if st.get("halted_reason"):
            exceptions["HALT:%s" % st["halted_reason"]] += 1
        for r in st.get("refused") or ():
            refused[str(r)] += 1
        for r in st.get("refused_detail") or ():
            if isinstance(r, Mapping):
                o = r.get("order") if isinstance(r.get("order"), Mapping) \
                    else r
                if _strategy_of(o) == ACCUM_STRATEGY:
                    accum_refusals[str(r.get("reason"))] += 1
        ae = st.get("accumulation_eval")
        if isinstance(ae, Mapping):
            for r in ae.get("refusals") or ():
                accum_refusals[str(r)] += 1
        placed_now = []
        for p in st.get("placed") or ():
            if isinstance(p, (list, tuple)) and len(p) > 3 and p[3]:
                o = order(str(p[3]))
                o.update(side=p[0], price=str(p[1]), qty=str(p[2]),
                         placed_utc=t, placed_t=tin)
                placed_now.append(str(p[3]))
        for f in st.get("fills") or ():
            if not (isinstance(f, (list, tuple)) and len(f) > 3):
                continue
            side, q, px, vid = f[0], _d(f[1]), _d(f[2]), str(f[3])
            o = order(vid)
            key = (vid, f[1], f[2], t)
            if q is None or px is None or key in fill_seen:
                continue
            fill_seen.add(key)
            o["filled_qty"] += q
            o.setdefault("first_fill_utc", t)
            o.setdefault("side", side)
            if side in inv:
                inv[side][0] += q
                inv[side][1] += q * px
                floors.append(min(inv[UP][0] - inv[UP][1] - inv[DOWN][1],
                                  inv[DOWN][0] - inv[UP][1] - inv[DOWN][1]))
        for vid in st.get("cancelled") or ():
            o = order(str(vid))
            o.setdefault("cancel_utc", t)
            o["cancelled"] = True
            o["cancelled_with"] = placed_now
        if isinstance(tin, (int, float)) and tin >= WINDOW_S - FINAL_S:
            for vid, o in orders.items():
                if (not o.get("cancelled") and o.get("placed_utc") is not None
                        and o["filled_qty"] < (_d(o.get("qty")) or ZERO)):
                    open_after_final.append(vid)
    for c in closes:
        for vid in c.get("cancelled") or ():
            o = order(str(vid))
            o["cancelled"] = True
            o["cancelled_at_close"] = True
        for vid in c.get("still_open") or ():
            order(str(vid))["still_open_at_close"] = True
    for r in rep.get("orders") or ():
        vid = r.get("venue_order_id")
        if not vid:
            continue
        o = order(str(vid))
        o.update(state=r.get("state"), sent_post_only=r.get("sent_post_only"),
                 venue_fees=r.get("venue_fees"))
        for k in ("side", "price", "qty"):
            o.setdefault(k, r.get(k))
        fq = _d(r.get("filled_qty"))
        if fq is not None and fq > o["filled_qty"]:
            o["filled_qty"] = fq
        if r.get("state") == "CANCELLED":
            o["cancelled"] = True
    for e in evid:
        a = e.get("accumulation_arm")
        if a:
            arm_seen.add(str(a))
        outc = str(e.get("outcome"))
        if outc in ("EXCEPTION", "TIMEOUT", "VENUE_REJECTED"):
            exceptions["EVIDENCE_" + outc] += 1
        ack = e.get("ack_order") or e.get("ack") or {}
        vid = e.get("venue_order_id") or ack.get("orderId") or ack.get("id")
        if vid and str(vid) in orders:
            o = orders[str(vid)]
            if e.get("post_only") is not None:
                o["evidence_post_only"] = e.get("post_only")
            if e.get("t_ack_local") and e.get("t_send_local"):
                o["submit_ack_s"] = round(float(e["t_ack_local"]) -
                                          float(e["t_send_local"]), 4)
    # attribution and liquidity
    by_strat = rep.get("by_strategy") if isinstance(
        rep.get("by_strategy"), Mapping) else {}
    by_strat = {k: v for k, v in by_strat.items() if isinstance(v, Mapping)}
    single = next(iter(by_strat)) if len(by_strat) == 1 else None
    for vid, o in orders.items():
        lr = ledger.get(vid) or {}
        s = _strategy_of(lr)
        src = "ledger" if s else None
        if s is None and single and o["filled_qty"] > 0 \
                and single != ACCUM_STRATEGY:
            s, src = single, "by_strategy_single"
        o["strategy"], o["strategy_source"] = s, src
        o["reason"] = lr.get("reason")
        o["cancel_reason"] = lr.get("cancel_reason")
        mode = str(lr.get("mode") or "").upper()
        po = [x for x in (o.get("sent_post_only"), o.get("evidence_post_only"),
                          lr.get("post_only")) if x is not None]
        if mode == "TAKER" or any(x is False for x in po):
            o["liquidity"] = "TAKER"
        elif mode == "MAKER" or po:
            o["liquidity"] = "MAKER"
        else:
            o["liquidity"] = "UNKNOWN"
    # settlement and P&L
    fees = _d((rep.get("venue_fees") or {}).get("total_usd"))
    fees_complete = bool((rep.get("venue_fees") or {}).get("complete"))
    ours = (rep.get("reconcile") or {}).get("ours") or {}
    if ours:
        inv_end = {s: (_d((ours.get(s) or {}).get("qty")) or ZERO,
                       _d((ours.get(s) or {}).get("cost")) or ZERO)
                   for s in (UP, DOWN)}
    else:
        inv_end = {s: (inv[s][0], inv[s][1]) for s in (UP, DOWN)}
    (uq, uc), (dq, dc) = inv_end[UP], inv_end[DOWN]
    cost = uc + dc
    up_won = (settle_ext or {}).get("up_won")
    if up_won is None and settle_pnl is not None:
        red = settle_pnl + cost
        if red == uq and red != dq:
            up_won = True
        elif red == dq and red != uq:
            up_won = False
    matched = min(uq, dq)
    au = uc / uq if uq else ZERO
    ad = dc / dq if dq else ZERO
    matched_pnl = matched * (1 - au - ad) if matched else ZERO
    if uq > dq:
        rside, rq, ra = UP, uq - dq, au
    elif dq > uq:
        rside, rq, ra = DOWN, dq - uq, ad
    else:
        rside, rq, ra = None, ZERO, ZERO
    settled = settle_pnl is not None
    if rq == 0:
        resid_pnl = ZERO
    elif up_won is None:
        resid_pnl = None
    else:
        won = (rside == UP) == up_won
        resid_pnl = rq * ((1 if won else 0) - ra)
    net = (settle_pnl - fees) if settled and fees_complete and fees is not None \
        else None
    credited = bool((settle_ext or {}).get("credited"))
    fl_final = (min(uq - cost, dq - cost) - (fees or ZERO)) if (uq or dq) \
        else ZERO
    floor_min = (min(floors) - (fees or ZERO)) if floors else ZERO
    # strategy P&L
    strat = {}
    for name, row in by_strat.items():
        sq = {UP: _d(row.get("up_qty")) or ZERO,
              DOWN: _d(row.get("down_qty")) or ZERO}
        sc = _d(row.get("cost_total_usd")) or ZERO
        sf = _d(row.get("venue_fees_usd")) or ZERO
        snet = None
        if settled and up_won is not None and row.get("fees_complete"):
            snet = sq[UP if up_won else DOWN] - sc - sf
        elif settled and sq[UP] == sq[DOWN] and row.get("fees_complete"):
            snet = sq[UP] - sc - sf
        strat[name] = {"filled_qty": row.get("filled_qty"),
                       "cost_usd": _s(sc), "fees_usd": _s(sf),
                       "settled_net_usd": _s(snet),
                       "label": "settled" if snet is not None else "unsettled"}
    acc = [o for o in orders.values() if o.get("strategy") == ACCUM_STRATEGY]
    lat = [round(o["first_fill_utc"] - o["placed_utc"], 3) for o in acc
           if o.get("first_fill_utc") and o.get("placed_utc")]
    liq = collections.Counter(o["liquidity"] for o in orders.values())
    return {
        "market": slug, "arm": arm, "arm_seen_in_logs": sorted(arm_seen),
        "steps": len(steps),
        "lifecycle": {
            "submitted_orders": sum(1 for o in orders.values()
                                    if o.get("placed_utc") is not None
                                    or o.get("state")),
            "filled_orders": sum(1 for o in orders.values()
                                 if o["filled_qty"] > 0),
            "filled_qty": _s(sum((o["filled_qty"] for o in orders.values()),
                                 ZERO)),
            "settled": settled,
            "realized": settled and credited,
        },
        "pnl": {
            "label": ("realized" if settled and credited else
                      "settled" if settled else "unsettled"),
            "settled_gross_usd": _s(settle_pnl),
            "matched_qty": _s(matched), "matched_pnl_usd": _s(matched_pnl)
            if settled else None,
            "residual_side": rside, "residual_qty": _s(rq),
            "residual_pnl_usd": _s(resid_pnl) if settled else None,
            "fees_usd": _s(fees), "fees_complete": fees_complete,
            "settled_net_usd": _s(net),
            "realized_net_usd": _s(net) if credited else None,
            "up_won": up_won,
            "rewards_rebates_usd": None,
        },
        "by_strategy": strat,
        "floor": {"lowest_reached_usd": _s(floor_min),
                  "held_at_close_usd": _s(fl_final),
                  "win_win_reached": any(f - (fees or ZERO) > 0
                                         for f in floors),
                  "win_win_held": fl_final > 0},
        "accumulation_adds": {
            "placed": len(acc),
            "filled": sum(1 for o in acc if o["filled_qty"] > 0),
            "cancelled": sum(1 for o in acc if o.get("cancelled")),
            "refused": sum(accum_refusals.values()),
            "refusal_reasons": dict(accum_refusals),
            "decision_to_fill_detection_s": lat,
            "submit_ack_s": [o["submit_ack_s"] for o in acc
                             if "submit_ack_s" in o],
        },
        "maker_taker": dict(liq),
        "refusals": dict(refused),
        "evidence_outcomes": dict(collections.Counter(
            str(e.get("outcome")) for e in evid)),
        "exceptions": dict(exceptions),
        "_orders": orders, "_open_after_final": sorted(set(open_after_final)),
        "_inv_end": inv_end,
    }


# ------------------------------------------------------------ statistics

def sign_test(diffs: List[Decimal]) -> Dict[str, Any]:
    pos = sum(1 for x in diffs if x > 0)
    neg = sum(1 for x in diffs if x < 0)
    n = pos + neg
    if n == 0:
        return {"n": 0, "positive": 0, "negative": 0, "p_two_sided": None}
    k = min(pos, neg)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n * 2
    return {"n": n, "positive": pos, "negative": neg,
            "p_two_sided": round(min(1.0, p), 4)}


def bootstrap_ci(diffs: List[float], iters: int = BOOT_ITERS,
                 seed: int = BOOT_SEED) -> Optional[List[float]]:
    if len(diffs) < 2:
        return None
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(rng.choice(diffs) for _ in range(n)) / n
                   for _ in range(iters))
    return [round(means[int(0.025 * iters)], 6),
            round(means[int(0.975 * iters) - 1], 6)]


def _sd(xs: List[float]) -> Optional[float]:
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def compare(windows: List[Dict[str, Any]], planned_pairs: int
            ) -> Dict[str, Any]:
    nets = [_d(w["pnl"]["settled_net_usd"]) for w in windows]
    pairs, diffs = [], []
    for k in range(0, len(windows) - 1, 2):
        b, a = windows[k], windows[k + 1]
        nb, na = nets[k], nets[k + 1]
        ok = (b["arm"] == BASELINE and a["arm"] == ACCUMULATION
              and nb is not None and na is not None)
        pairs.append({"baseline": b["market"], "accumulation": a["market"],
                      "used": ok, "diff_usd": _s(na - nb) if ok else None})
        if ok:
            diffs.append(na - nb)
    base = [float(n) for w, n in zip(windows, nets)
            if n is not None and w["arm"] == BASELINE]
    adj = [base[i + 1] - base[i] for i in range(0, len(base) - 1, 2)]
    fd = [float(x) for x in diffs]
    sd = _sd(fd) if len(fd) >= 2 else _sd(adj)
    n_for = len(fd) if len(fd) >= 2 else planned_pairs
    mde = None if sd is None or not n_for else round(
        Z_ALPHA_POWER * sd / math.sqrt(n_for), 6)
    mean = round(sum(fd) / len(fd), 6) if fd else None
    return {
        "endpoint": "settled net USD per window, ACCUMULATION minus BASELINE",
        "pairs": pairs, "n_pairs_used": len(fd),
        "mean_diff_usd": mean,
        "bootstrap_95ci_usd": bootstrap_ci(fd),
        "sign_test": sign_test(diffs),
        "mde_usd": mde,
        "mde_basis": ("sd of paired differences" if len(fd) >= 2 else
                      "sd of adjacent BASELINE-window differences, n=%d "
                      "planned pairs" % planned_pairs),
        "verdict": ("NO_PAIRS" if not fd else
                    "NOT_DISTINGUISHABLE_FROM_NOISE" if mde is None
                    or abs(mean) < mde else "EXCEEDS_MDE_DESCRIPTIVE_ONLY"),
        "caveat": ("12 vs 12 windows has low power: only an effect at least "
                   "the MDE per window would be detected 80% of the time at "
                   "alpha 0.05. This campaign alone cannot promote "
                   "accumulation."),
    }


# ------------------------------------------------------------ assertions

def assertions(windows: List[Dict[str, Any]], caps: Mapping[str, Any],
               continuity_ok: Optional[bool]) -> Dict[str, Any]:
    res: Dict[str, Dict[str, Any]] = {}

    def put(name: str, fails: List[Any], unknown: List[Any]) -> None:
        res[name] = {"status": FAIL if fails else UNVERIFIED if unknown
                     else PASS, "violations": fails, "unverified": unknown}

    f, u = [], []
    for w in windows:
        for vid, o in w["_orders"].items():
            if o["liquidity"] == "TAKER":
                f.append({"market": w["market"], "order": "#%d" % len(f)})
            elif o["liquidity"] == "UNKNOWN":
                u.append(w["market"])
    put("no_taker_order", f, sorted(set(u)))

    f, u = [], []
    wcap, ccap = caps["window_loss_cap"], caps["campaign_loss_cap"]
    cum = ZERO
    for w in windows:
        lo = _d(w["floor"]["lowest_reached_usd"])
        if lo is not None and lo < -wcap:
            f.append({"market": w["market"], "cap": "window_loss",
                      "floor_usd": _s(lo)})
        inv = w["_inv_end"]
        for side in (UP, DOWN):
            if caps.get("side_cap") is not None and \
                    inv[side][1] > caps["side_cap"]:
                f.append({"market": w["market"], "cap": "side_%s" % side})
        if caps.get("unmatched_cap") is not None:
            (uq, uc), (dq, dc) = inv[UP], inv[DOWN]
            if uq != dq:
                big, bc = (uq, uc) if uq > dq else (dq, dc)
                um = (big - min(uq, dq)) * (bc / big)
                if um > caps["unmatched_cap"]:
                    f.append({"market": w["market"], "cap": "unmatched",
                              "usd": _s(um)})
        n = _d(w["pnl"]["settled_net_usd"])
        if n is not None:
            cum += n
        elif w["lifecycle"]["filled_orders"]:
            u.append(w["market"])
    if cum < -ccap:
        f.append({"cap": "campaign_loss", "cum_settled_net_usd": _s(cum)})
    put("no_cap_breach", f, u)

    f, u = [], []
    for w in windows:
        acc_ids = {v for v, o in w["_orders"].items()
                   if o["strategy"] == ACCUM_STRATEGY}
        for vid, o in w["_orders"].items():
            if not o.get("cancelled") or o["strategy"] == ACCUM_STRATEGY:
                continue
            by_acc = str(o.get("cancel_reason") or "").upper().startswith(
                "ACCUM") or bool(set(o.get("cancelled_with") or ()) & acc_ids)
            if by_acc:
                f.append({"market": w["market"]})
            elif o["strategy"] is None and w["arm"] == ACCUMULATION:
                u.append(w["market"])
    put("no_non_accumulate_cancel_by_accumulation", f, sorted(set(u)))

    f, u = [], []
    for w in windows:
        late = set(w["_open_after_final"])
        for vid, o in w["_orders"].items():
            bad = vid in late or o.get("cancelled_at_close") \
                or o.get("still_open_at_close")
            if not bad:
                continue
            if o["strategy"] == ACCUM_STRATEGY:
                f.append({"market": w["market"]})
            elif o["strategy"] is None and w["arm"] == ACCUMULATION:
                u.append(w["market"])
    put("no_accumulation_resting_final_45s", f, sorted(set(u)))

    f, u = [], []
    for w in windows:
        if w["arm"] != BASELINE:
            continue
        if ACCUMULATION in w["arm_seen_in_logs"] or \
                ACCUM_STRATEGY in w["by_strategy"] or any(
                o["strategy"] == ACCUM_STRATEGY
                for o in w["_orders"].values()):
            f.append({"market": w["market"]})
        elif any(o["strategy"] is None for o in w["_orders"].values()):
            u.append(w["market"])
    put("no_accumulate_in_baseline", f, u)

    res["log_continuity"] = {
        "status": PASS if continuity_ok else FAIL if continuity_ok is False
        else UNVERIFIED, "violations": [], "unverified": []}
    sts = [r["status"] for r in res.values()]
    verdict = FAIL if FAIL in sts else UNVERIFIED if UNVERIFIED in sts \
        else PASS
    return {"verdict": verdict, "assertions": res}


# ------------------------------------------------------------ driver

def build(lines: List[str], windows: List[str], baseline_only: bool,
          ledger: Mapping, settlement: Mapping, caps: Mapping
          ) -> Dict[str, Any]:
    evs = parse_lines(lines)
    by_mkt: Dict[str, List] = collections.defaultdict(list)
    pnl: Dict[str, Decimal] = {}
    outcome: Dict[str, bool] = {}
    for kind, d in evs:
        mk = d.get("market")
        if mk:
            by_mkt[str(mk)].append((kind, d))
        for s in d.get("recovered") or ():       # SETTLEMENT_RECOVERY
            if isinstance(s, Mapping) and s.get("market") \
                    and _d(s.get("settlement_pnl")) is not None:
                pnl[str(s["market"])] = _d(s["settlement_pnl"])
                if isinstance(s.get("up_won"), bool):
                    outcome.setdefault(str(s["market"]), s["up_won"])
        st = d.get("settlement")
        if isinstance(st, Mapping):
            for s in st.get("settled") or ():
                if isinstance(s, Mapping) and s.get("market") \
                        and _d(s.get("settlement_pnl")) is not None:
                    pnl[str(s["market"])] = _d(s["settlement_pnl"])
            if kind == "L5_BTC5M_SESSION_REPORT" and st.get("settled") is True \
                    and not st.get("provisional"):
                pnl[str(mk)] = _d(st.get("settlement_pnl"))
    rows = []
    arm_conflicts = []
    for i, slug in enumerate(windows):
        arm = BASELINE if baseline_only or i % 2 == 0 else ACCUMULATION
        ext = dict(settlement.get(slug) or {})
        if ext.get("up_won") is None and slug in outcome:
            ext["up_won"] = outcome[slug]          # venue px, logged
        w = window_report(slug, arm, by_mkt.get(slug, []), ledger,
                          pnl.get(slug), ext)
        if w["arm_seen_in_logs"] and w["arm_seen_in_logs"] != [arm]:
            arm_conflicts.append({"market": slug, "schedule": arm,
                                  "logs": w["arm_seen_in_logs"]})
        rows.append(w)
    numbered = [ln for ln in lines if '"step_seq"' in ln or
                ('L5_BTC5M_SUBMIT_EVIDENCE' in ln and '"seq"' in ln)]
    if numbered:
        cont = CONT.check(lines)
        cont_ok: Optional[bool] = bool(cont.get("ok"))
        cont_s = {"status": "OK" if cont_ok else "PROBLEMS",
                  "procs": {p: {k: v for k, v in r.items()
                                if k in ("step_seq", "evidence_seq",
                                         "outcomes")}
                            for p, r in cont["procs"].items()},
                  "problems": {p: {k: r[k] for k in (
                      "evidence_without_step_line",
                      "placed_without_evidence",
                      "refusals_without_evidence") if r.get(k)}
                      for p, r in cont["procs"].items()}}
    else:
        cont_ok = None
        cont_s = {"status": "UNAVAILABLE",
                  "reason": "no STEP step_seq or evidence seq in the input "
                            "(L5_BTC5M_SUBMIT_EVIDENCE_LOG off)"}
    safety = assertions(rows, caps, cont_ok)
    if arm_conflicts:
        safety["assertions"]["arm_matches_schedule"] = {
            "status": FAIL, "violations": arm_conflicts, "unverified": []}
        safety["verdict"] = FAIL
    by_arm = {}
    for arm in (BASELINE, ACCUMULATION):
        ws = [w for w in rows if w["arm"] == arm]
        nets = [_d(w["pnl"]["settled_net_usd"]) for w in ws]
        settled = [n for n in nets if n is not None]
        strat = collections.defaultdict(lambda: ZERO)
        for w in ws:
            for k, v in w["by_strategy"].items():
                if v["settled_net_usd"] is not None:
                    strat[k] += _d(v["settled_net_usd"])
        by_arm[arm] = {
            "windows": len(ws), "settled_windows": len(settled),
            "settled_net_usd": _s(sum(settled, ZERO)),
            "matched_pnl_usd": _s(sum((_d(w["pnl"]["matched_pnl_usd"]) or ZERO
                                       for w in ws), ZERO)),
            "residual_pnl_usd": _s(sum((_d(w["pnl"]["residual_pnl_usd"])
                                        or ZERO for w in ws), ZERO)),
            "fees_usd": _s(sum((_d(w["pnl"]["fees_usd"]) or ZERO
                                for w in ws), ZERO)),
            "realized_net_usd": _s(sum((_d(w["pnl"]["realized_net_usd"])
                                        or ZERO for w in ws), ZERO))
            if all(w["lifecycle"]["realized"] for w in ws if
                   w["lifecycle"]["settled"]) and settlement else None,
            "by_strategy_settled_net_usd": {k: _s(v) for k, v in
                                            strat.items()},
            "accumulation_adds_placed": sum(
                w["accumulation_adds"]["placed"] for w in ws),
            "accumulation_adds_filled": sum(
                w["accumulation_adds"]["filled"] for w in ws),
        }
    out_w = [{k: v for k, v in w.items() if not k.startswith("_")}
             for w in rows]
    return {
        "spec": "deploy/BTC5M_AB_CAMPAIGN_REPORT_SPEC.md",
        "mode": "BASELINE_ONLY" if baseline_only else "ALTERNATE_BASELINE_FIRST",
        "labels": ("submitted -> filled -> settled -> realized. Settled = "
                   "venue settlement logged; realized only with a settlement "
                   "export marking the redemption credited. No rewards or "
                   "rebates assumed (rewards_rebates_usd is null)."),
        "windows": out_w, "by_arm": by_arm,
        "comparison": None if baseline_only else compare(rows, len(rows) // 2),
        "noise_reference": compare(
            [dict(w, arm=BASELINE if i % 2 == 0 else ACCUMULATION)
             for i, w in enumerate(rows)], len(rows) // 2)
        if baseline_only else None,
        "continuity": cont_s,
        "safety": safety,
    }


def to_markdown(r: Dict[str, Any]) -> str:
    out = ["# BTC5m A/B campaign report (%s)" % r["mode"], "",
           r["labels"], "",
           "| window | arm | fills | settled net | matched | residual | fees "
           "| lowest floor | floor held | maker/taker | adds p/f/c/r |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for w in r["windows"]:
        p, a = w["pnl"], w["accumulation_adds"]
        out.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | "
                   "%d/%d/%d/%d |" % (
                       w["market"][-5:], w["arm"], w["lifecycle"]["filled_qty"],
                       p["settled_net_usd"], p["matched_pnl_usd"],
                       p["residual_pnl_usd"], p["fees_usd"],
                       w["floor"]["lowest_reached_usd"],
                       w["floor"]["held_at_close_usd"],
                       json.dumps(w["maker_taker"], sort_keys=True),
                       a["placed"], a["filled"], a["cancelled"], a["refused"]))
    out += ["", "## By arm", "", "```",
            json.dumps(r["by_arm"], indent=1, sort_keys=True), "```"]
    c = r["comparison"] or r["noise_reference"]
    out += ["", "## %s" % ("Arm comparison" if r["comparison"] else
                           "Noise reference (baseline windows paired as if "
                           "alternating; not an arm comparison)"), "",
            "n pairs %s, mean diff %s, 95%% bootstrap CI %s, sign test %s, "
            "MDE %s (%s). Verdict: %s." % (
                c["n_pairs_used"], c["mean_diff_usd"], c["bootstrap_95ci_usd"],
                c["sign_test"], c["mde_usd"], c["mde_basis"], c["verdict"]),
            "", c["caveat"], "", "## Continuity", "",
            "`%s`" % r["continuity"]["status"], "",
            "## Safety (fail closed): %s" % r["safety"]["verdict"], ""]
    for k, v in r["safety"]["assertions"].items():
        out.append("- `%s`: %s (violations %d, unverified %d)" % (
            k, v["status"], len(v["violations"]), len(v["unverified"])))
    return "\n".join(out) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--first")
    ap.add_argument("--count", type=int, default=24)
    ap.add_argument("--windows", nargs="*")
    ap.add_argument("--baseline-only", action="store_true")
    ap.add_argument("--ledger")
    ap.add_argument("--settlement")
    ap.add_argument("--window-loss-cap", default="0.20")
    ap.add_argument("--campaign-loss-cap", default="0.60")
    ap.add_argument("--side-cap")
    ap.add_argument("--unmatched-cap")
    ap.add_argument("--format", choices=("json", "md"), default="json")
    a = ap.parse_args(argv)
    lines: List[str] = []
    for p in a.logs:
        with open(p, encoding="utf-8", errors="replace") as fh:
            lines.extend(fh)
    if a.windows:
        wins = list(a.windows)
    elif a.first:
        wins = schedule(a.first, a.count)
    else:
        ap.error("--first or --windows is required")
    caps = {"window_loss_cap": D(a.window_loss_cap),
            "campaign_loss_cap": D(a.campaign_loss_cap),
            "side_cap": _d(a.side_cap), "unmatched_cap": _d(a.unmatched_cap)}
    r = build(lines, wins, a.baseline_only, load_ledger(a.ledger),
              load_settlement(a.settlement), caps)
    print(to_markdown(r) if a.format == "md"
          else json.dumps(r, indent=2, sort_keys=True, default=str))
    v = r["safety"]["verdict"]
    return 0 if v == PASS else 1 if v == FAIL else 2


if __name__ == "__main__":
    sys.exit(main())
