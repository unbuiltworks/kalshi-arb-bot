#!/usr/bin/env python3
"""Reward-aware tape evaluation of esports vs tennis and table tennis on PMUS (6 Dec 2026).
MODELLED / PAPER ONLY. Expected reward is not credited reward; markouts are not P&L; simulated
maker fills are hypothetical; nothing here is realized.

    python3 -I esports_reward_eval.py settle BOOKS_JSONL[.gz][,...] OUT_SETTLE_JSON   # keyless /bbo
    python3 -I esports_reward_eval.py eval OUT_DIR BOOKS[,...] SETTLE_JSON TRADE_DUMP...

Inputs
  BOOKS        esports_reward_sampler.py output: keyless /book every ~60 s for every market with a
               liquidity period paying now (depth to Target Size; the reward walk needs it), plus the
               slate (event, start, live) and /v1/incentives terms.
  TRADE_DUMP   Railway get-logs JSON dumps (read-only) of the recorder `pmus-ws-evidence-recorder`,
               filter "PMUS_TRADE_ROWS": every print with px, qty, taker dir, bid/ask at trade.
  SETTLE_JSON  {"markets": {slug: {"state", "settlementPx"}}} from the `settle` mode.

Per market and quote size q (one hypothetical maker lane per market, one order per side):
  * at each book snapshot, if the side has no resting order, or the order is off the touch, (re)place
    q at the touch: YES bid at the best bid; NO bid = YES offer at the best ask. Queue ahead =
    displayed touch size (BACK, pessimistic) or 0 (FRONT, upper bound). Later snapshots cap the
    queue ahead at the level's displayed size (cancels ahead); a vanished level puts us first.
  * fills: taker volume AT our price beyond the queue ahead (partial fills allowed), or any taker
    print THROUGH our price (full). Taker direction from the row's `dir`, else from px vs bid/ask.
  * per-market caps: a side is not quoted while its inventory exceeds the other side's by
    IMB_CAP_Q x q shares, nor once the market's total fill cost reaches CAP_USD.
  * reward: src/pmus_reward_allocation.snapshot_allocation with our resting orders (own_in_public
    False) at each snapshot, held up to 120 s (the rest unmeasured); per-side budget = pool /
    actual period seconds / markets of the event in the programme. Period length: event start ->
    first non-OPEN snapshot when observed, else the family's median live length from our own venue
    rows (rows_116); day_of = 6 h.
  * competition = others' qualified score in each side's walk; qualifying liquidity = size inside
    the walk; forfeits (Max Spread) and unqualified sides are counted.
  * adverse selection: markout at +30/+60/+300 s (mid of the last quote at or before t+h, from
    snapshots and trade rows; censored past the last quote) and at settlement. AS = -markout.
  * executable exit: displayed depth within 1 tick of the touch on the exit side (YES inventory ->
    YES bids; NO inventory -> YES offers) vs our residual, at each snapshot; and the taker-walk
    exit cost of the final residual.
  * net $/h = reward x factor (only if the market's whole period at that factor clears $1 alone)
    - filled shares x AS (+60 s). Capital = resting collateral q*(bid + 1 - ask) + max inventory cost.

Pre-registered pass rule (reports/pmus_reward_allocation_model_20261205.md, unchanged):
  conservative net > 0 using reward x 0.28 (esports' own lower bound) and the adverse-selection 90%
  upper bound; at least 8 markets; both halves positive. Applied to every family on the same harness
  (tennis and table tennis also shown at their general lower bound, x0.56).
"""
import collections
import gzip
import json
import math
import os
import random
import statistics
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, REPO)
from src import pmus_reward_allocation as RA  # noqa: E402

E = 1e-9
HOLD_S = 120.0
HORIZONS = (30, 60, 300)
IMB_CAP_Q = 5
CAP_USD = 10.0
F_ESPORTS, F_GENERAL = 0.28, 0.56
MIN_MARKETS = 8
ESPORTS = {"cs2", "valorant", "cod", "dota2"}
LIVE_MED_MIN = {"cs2": 145, "dota2": 126, "valorant": 158, "cod": 145, "atp": 142, "wta": 145,
                "atpdb": 96, "wtadb": 111, "utr": 149, "itfwo": 153, "itfme": 196, "wtt": 95,
                "setkameua": 21, "setkamecz": 30, "setkamemd": 17, "setkawoua": 21, "atpcq": 142}
LBL = "MODELLED/PAPER: expected reward is not credited; markouts are not P&L; not realized"


def op(fn):
    return gzip.open(fn, "rt") if fn.endswith(".gz") else open(fn)


def tsv(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    x = str(s).strip().replace(" ", "T").replace("Z", "+00:00")
    if x.endswith("+00"):
        x += ":00"
    if "." in x:
        a, b = x.split(".", 1)
        tz = ""
        for sep in ("+", "-"):
            if sep in b:
                b, tz = b.split(sep, 1)
                tz = sep + tz
                break
        x = a + "." + b[:6] + tz
    try:
        d = datetime.fromisoformat(x)
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def league(slug):
    p = slug.split("-")
    return p[1] if len(p) > 1 else ""


def family(slug):
    pre, lg = slug.split("-")[0], league(slug)
    if lg in ESPORTS:
        return "esports" if pre == "aec" else "esports props"
    if lg.startswith("setka") or lg == "wtt":
        return "table tennis" if pre == "aec" else "TT props"
    return "tennis" if pre == "aec" else "tennis props"


# ------------------------------------------------------------------ load

def load_books(fns):
    snaps = collections.defaultdict(list)
    progs, slate = {}, {"event_of": {}, "start_of": {}, "live_of": {}}
    for fn in fns:
        for ln in op(fn):
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            k = d.get("kind")
            if k == "incentives":
                progs.update(d["programs"])
            elif k == "slate":
                for f in ("event_of", "start_of", "live_of"):
                    slate[f].update(d.get(f) or {})
            elif k == "book":
                t = tsv(d.get("tt")) or d["t"]
                bids = sorted(((p, q) for p, q in d["bids"] if q > 0), key=lambda x: -x[0])
                asks = sorted(((p, q) for p, q in d["offers"] if q > 0), key=lambda x: x[0])
                snaps[d["slug"]].append({"t": t, "state": d.get("state"), "bids": bids,
                                         "asks": asks})
    for s in snaps:
        snaps[s].sort(key=lambda x: x["t"])
    return snaps, progs, slate


def load_trades(fns):
    rows = {}
    for fn in fns:
        for x in json.load(op(fn))["deploy"]:
            m = x["message"]
            if not m.startswith("PMUS_TRADE_ROWS"):
                continue
            try:
                j = json.loads(m.split(" ", 1)[1])
            except ValueError:
                continue
            for s, rr in j["markets"].items():
                for r in rr:
                    rows[(s, r["trade_time"], r["px"], r["qty"], r["dir"])] = r
    T = collections.defaultdict(list)
    for (s, tt, px, q, d), r in rows.items():
        try:
            b, a = float(r["bid_at_trade"]), float(r["ask_at_trade"])
        except (TypeError, ValueError, KeyError):
            b = a = None
        px, q = float(px), float(q)
        if d not in ("buy", "sell"):
            d = "sell" if (b is not None and px <= b + E) else \
                "buy" if (a is not None and px >= a - E) else None
        t = tsv(tt)
        if t is None:
            continue
        T[s].append((t, px, q, d, b, a))
    for s in T:
        T[s].sort(key=lambda x: (x[0], x[1], x[2]))
    return T


def paying_terms(slug, t, progs, slate):
    """The liquidity period paying at t (live for a started event, else day_of within 6 h)."""
    p = progs.get(slug) or {}
    st = tsv(slate["start_of"].get(slug))
    best = None
    for tp in p.get("timePeriods") or []:
        if tp.get("programType") not in (None, "liquidityProgram") or \
                tp.get("status", "active") != "active":
            continue
        per = tp.get("period")
        ok = (per == "live" and st is not None and t >= st) or \
             (per == "day_of" and st is not None and st - 6 * 3600 <= t < st)
        if ok and (best is None or float(tp.get("rewardPool") or 0) > best[0]):
            best = (float(tp.get("rewardPool") or 0), tp)
    return best[1] if best else None


# ------------------------------------------------------------- simulate

class Order:
    __slots__ = ("px", "ahead", "rem", "t")

    def __init__(self, px, ahead, q, t):
        self.px, self.ahead, self.rem, self.t = px, ahead, q, t


def level_qty(levels, px):
    for p, q in levels:
        if abs(p - px) < E:
            return q
    return 0.0


def mid_at(path, t):
    """last (bid, ask) at or before t; None if t is past the path's end."""
    if not path or t > path[-1][0] + E:
        return None
    lo, hi = 0, len(path) - 1
    if path[0][0] > t:
        return None
    while lo < hi:
        m = (lo + hi + 1) // 2
        if path[m][0] <= t:
            lo = m
        else:
            hi = m - 1
    _, b, a = path[lo]
    return (b + a) / 2.0


def simulate(slug, snaps, trades, progs, slate, settle, q, queue, t_lo=None, t_hi=None):
    """One hypothetical two-sided maker lane on one market (optionally only snapshots in
    (t_lo, t_hi], for the time-halves test). Returns the per-market record."""
    S = [s for s in snaps if s["state"] in (None, "MARKET_STATE_OPEN") and s["bids"] and s["asks"]
         and s["bids"][0][0] < s["asks"][0][0]
         and (t_lo is None or s["t"] > t_lo) and (t_hi is None or s["t"] <= t_hi)]
    if len(S) < 2:
        return None
    TR = trades.get(slug, [])
    path = sorted([(s["t"], s["bids"][0][0], s["asks"][0][0]) for s in S] +
                  [(t, b, a) for t, _, _, _, b, a in TR if b is not None and a is not None
                   and 0 < b < a < 1])
    lg = league(slug)
    st = tsv(slate["start_of"].get(slug))
    closed = [s["t"] for s in snaps if s["state"] not in (None, "MARKET_STATE_OPEN")]
    sx = settle.get(slug) or {}
    spx = sx.get("settlementPx")
    spx = float(spx) if spx not in (None, "") else None
    yes, no = [], []          # fills: (t, px_of_our_side, qty, side)
    orders = {"Y": None, "N": None}
    rew_c = rew_l = 0.0
    sec = collections.Counter()
    comp = {"Y": [], "N": []}
    walk = {"Y": [], "N": []}
    share = {"Y": [], "N": []}
    exit_ratio = []
    collateral = []
    ti = 0
    cost = 0.0
    period_s_used = None
    for i, s in enumerate(S):
        t = s["t"]
        nxt = S[i + 1]["t"] if i + 1 < len(S) else t + HOLD_S
        # 1) advance resting orders with prints in (prev snapshot, t]
        while ti < len(TR) and TR[ti][0] <= t:
            tt, px, qq, d, _, _ = TR[ti]
            ti += 1
            for side in ("Y", "N"):
                o = orders[side]
                if o is None or tt <= o.t:
                    continue
                hit = (side == "Y" and d == "sell") or (side == "N" and d == "buy")
                if not hit:
                    continue
                thru = (side == "Y" and px < o.px - E) or (side == "N" and px > o.px + E)
                at = abs(px - o.px) < E
                f = 0.0
                if thru:
                    f = o.rem
                elif at:
                    v = qq - o.ahead
                    o.ahead = max(0.0, o.ahead - qq)
                    if v > E:
                        f = min(o.rem, v)
                if f > E:
                    ourpx = o.px if side == "Y" else 1.0 - o.px
                    (yes if side == "Y" else no).append((tt, ourpx, f))
                    cost += ourpx * f
                    o.rem -= f
                    if o.rem <= E:
                        orders[side] = None
        # 2) snapshot: queue update, requote
        bb, ba = s["bids"][0][0], s["asks"][0][0]
        ny, nn = sum(f for _, _, f in yes), sum(f for _, _, f in no)
        for side, touch, lvls in (("Y", bb, s["bids"]), ("N", ba, s["asks"])):
            o = orders[side]
            if o is not None:
                lq = level_qty(lvls, o.px)
                o.ahead = min(o.ahead, lq)
                if abs(o.px - touch) > E:
                    orders[side] = None
                    o = None
            heavy = (ny - nn >= IMB_CAP_Q * q - E) if side == "Y" else (nn - ny >= IMB_CAP_Q * q - E)
            if o is None and not heavy and cost < CAP_USD - E:
                orders[side] = Order(touch, level_qty(lvls, touch) if queue == "BACK" else 0.0,
                                     float(q), t)
        # 3) reward over [t, next)
        tp = paying_terms(slug, t, progs, slate)
        d_meas = min(HOLD_S, max(0.0, nxt - t))
        d_un = max(0.0, nxt - t) - d_meas
        if tp is not None:
            per = tp.get("period")
            if per == "live":
                end = closed[0] if closed and st else None
                T_ = (end - st) if (end and end > st) else LIVE_MED_MIN.get(lg, 140) * 60.0
                basis = "actual" if (end and end > st) else "family median (rows_116)"
            else:
                T_, basis = RA.PERIOD_FIXED_S.get(per, 6 * 3600.0), "fixed"
            period_s_used = (T_, basis, per)
            ms = tp.get("maxSpread")
            terms = RA.ProgramTerms(tp.get("programId") or "", float(tp.get("rewardPool") or 0),
                                    T_, float(tp.get("discountFactor")),
                                    float(tp.get("targetSize")), float(ms) if ms else None,
                                    0.01, per)
            ev = slate["event_of"].get(slug)
            n_ev = sum(1 for m, pp in progs.items() if slate["event_of"].get(m) == ev and any(
                x.get("programId") == tp.get("programId") for x in pp.get("timePeriods") or [])) or 1
            ob = [(orders["Y"].px, orders["Y"].rem)] if orders["Y"] else []
            oa = [(orders["N"].px, orders["N"].rem)] if orders["N"] else []
            al = RA.snapshot_allocation(s["bids"], s["asks"], ob, oa, terms, own_in_public=False)
            bud = RA.budget_per_side_second(terms, n_ev)
            r = bud * (al["bid_share"] + al["ask_share"])
            rew_l += d_meas * r
            rew_c += (d_meas + d_un) * r
            sec["paying"] += d_meas
            sec["forfeit"] += d_meas if al["forfeited"] else 0.0
            sec["both_qual"] += d_meas if (al["bid"]["qualifies"] and al["ask"]["qualifies"]) else 0
            for side, k in (("Y", "bid"), ("N", "ask")):
                w = al[k]
                comp[side].append(max(0.0, w["total_score"] - w["own_score"]))
                walk[side].append(w["in_walk_size"])
                share[side].append(al[k + "_share"])
        sec["op"] += d_meas
        # exits and collateral
        res = ny - nn
        if abs(res) > E:
            ex = s["bids"] if res > 0 else s["asks"]
            tch = ex[0][0]
            dep = sum(qq for p, qq in ex if abs(p - tch) <= 0.01 + E)
            exit_ratio.append(dep / abs(res))
        coll = (orders["Y"].px * orders["Y"].rem if orders["Y"] else 0.0) + \
               ((1 - orders["N"].px) * orders["N"].rem if orders["N"] else 0.0)
        collateral.append(coll)
    # markouts
    fills = [(t, px, f, "Y") for t, px, f in yes] + [(t, px, f, "N") for t, px, f in no]
    mo = {h: [] for h in HORIZONS}
    mo_set = []
    for t, px, f, side in fills:
        for h in HORIZONS:
            m = mid_at(path, t + h)
            if m is not None:
                val = m if side == "Y" else 1.0 - m
                mo[h].append((val - px, f))
        if spx is not None:
            val = spx if side == "Y" else 1.0 - spx
            mo_set.append((val - px, f))
    ny, nn = sum(f for _, _, f in yes), sum(f for _, _, f in no)
    matched = min(ny, nn)
    avg_y = sum(p * f for _, p, f in yes) / ny if ny else None
    avg_n = sum(p * f for _, p, f in no) / nn if nn else None
    pair_usd = matched * (1.0 - avg_y - avg_n) if matched > E else 0.0
    res = ny - nn
    last = S[-1]
    if res > E:
        lv, side_px = last["bids"], None
    else:
        lv = last["asks"]
    need, exit_cost = abs(res), 0.0
    for p, qq in lv:
        if need <= E:
            break
        take = min(need, qq)
        exit_cost += take * (p if res > 0 else 1.0 - p)
        need -= take
    max_inv = 0.0
    run_y = run_n = 0.0
    for t, px, f, side in sorted(fills):
        if side == "Y":
            run_y += px * f
        else:
            run_n += px * f
        max_inv = max(max_inv, run_y + run_n)
    op_h = sec["op"] / 3600.0
    wmean = lambda xs: (sum(v * f for v, f in xs) / sum(f for _, f in xs)) if xs else None  # noqa
    med = lambda xs: statistics.median(xs) if xs else None  # noqa
    return {
        "slug": slug, "family": family(slug), "q": q, "queue": queue,
        "t0": S[0]["t"], "t1": S[-1]["t"], "snapshots": len(S), "op_h": op_h,
        "paying_h": sec["paying"] / 3600.0,
        "forfeit_frac": sec["forfeit"] / sec["paying"] if sec["paying"] else None,
        "both_qualify_frac": sec["both_qual"] / sec["paying"] if sec["paying"] else None,
        "period": period_s_used,
        "reward_central_usd": rew_c, "reward_lower_usd": rew_l,
        "reward_usd_h": rew_l / op_h if op_h else 0.0,
        "share_bid_med": med(share["Y"]), "share_ask_med": med(share["N"]),
        "others_score_bid_med": med(comp["Y"]), "others_score_ask_med": med(comp["N"]),
        "walk_size_bid_med": med(walk["Y"]), "walk_size_ask_med": med(walk["N"]),
        "fills_yes": ny, "fills_no": nn, "fill_shares": ny + nn,
        "fill_shares_h": (ny + nn) / op_h if op_h else 0.0,
        "matched": matched, "residual": res, "pair_cost": (avg_y + avg_n) if matched > E else None,
        "matched_pair_usd": pair_usd,
        "mo": {h: wmean(mo[h]) for h in HORIZONS},
        "mo_n": {h: sum(f for _, f in mo[h]) for h in HORIZONS},
        "mo_sum": {h: sum(v * f for v, f in mo[h]) for h in HORIZONS},
        "settled": wmean(mo_set), "settled_n": sum(f for _, f in mo_set),
        "settled_sum": sum(v * f for v, f in mo_set), "settlement_px": spx,
        "exit_depth_over_residual_med": med(exit_ratio),
        "exit_cost_final_usd": exit_cost, "exit_unfilled_final": need,
        "capital_usd": (statistics.mean(collateral) if collateral else 0.0) + max_inv,
        "label": LBL,
    }


# ------------------------------------------------------------ aggregate

def floor_ok(r, f):
    """the market's whole period at reward x f clears $1 on its own (one market at a time)."""
    if not r["period"] or not r["op_h"]:
        return False
    return r["reward_usd_h"] * f * r["period"][0] / 3600.0 >= 1.0


def fam_net(R, f, as_per_share=None, h=60):
    """family net $/h = sum(reward x f, floor-gated) / op_h - fill shares x AS / op_h."""
    oh = sum(r["op_h"] for r in R)
    if oh <= 0:
        return None
    rew = sum(r["reward_lower_usd"] * f for r in R if floor_ok(r, f))
    if as_per_share is None:
        trade = sum(r["mo_sum"][h] for r in R)       # +markout $ (negative = adverse)
        # censored fills carry the family's mean markout
        n_c = sum(r["fill_shares"] - r["mo_n"][h] for r in R)
        n_o = sum(r["mo_n"][h] for r in R)
        if n_o > 0:
            trade += n_c * trade / n_o
    else:
        trade = -as_per_share * sum(r["fill_shares"] for r in R)
    cap = sum(r["capital_usd"] * r["op_h"] for r in R) / oh
    net = (rew + trade) / oh
    return {"net_usd_h": net, "reward_usd_h": rew / oh, "trading_usd_h": trade / oh,
            "capital_usd": cap, "net_per_capital_h": net / cap if cap > 0 else None, "op_h": oh}


def as_per_share(R, h=60):
    n = sum(r["mo_n"][h] for r in R)
    return (-sum(r["mo_sum"][h] for r in R) / n) if n > 0 else None


def boot(R, fn, n=2000, seed=11):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        smp = [rng.choice(R) for _ in R]
        v = fn(smp)
        if v is not None:
            out.append(v)
    out.sort()
    if not out:
        return None, None
    return out[int(0.05 * (len(out) - 1))], out[int(0.95 * (len(out) - 1))]


def evaluate(recs, f, half_recs=None):
    """the pre-registered rule for one family's market records at reward factor f. ``half_recs``
    = (records simulated on the first half of the tape, on the second half), split at the
    median book-snapshot time over all markets."""
    R = [r for r in recs if r["op_h"] > 0]
    if not R:
        return None
    asv = as_per_share(R)
    as_lo, as_hi = boot(R, as_per_share)
    central = fam_net(R, f)
    cons = fam_net(R, f, as_per_share=as_hi) if as_hi is not None else None
    lo, hi = boot(R, lambda X: (fam_net(X, f) or {}).get("net_usd_h"))
    clo, chi = boot(R, lambda X: (fam_net(X, f) or {}).get("net_per_capital_h"))
    halves = []
    for part in (half_recs or ([], [])):
        part = [r for r in part if r["op_h"] > 0]
        x = fam_net(part, f) if part else None
        halves.append({"markets": len(part), "net_usd_h": x and x["net_usd_h"]})
    markets_with_fills = sum(1 for r in R if r["mo_n"][60] > 0)
    passed = bool(cons and cons["net_usd_h"] > 0 and len(R) >= MIN_MARKETS and
                  all(h["net_usd_h"] is not None and h["net_usd_h"] > 0 for h in halves))
    return {
        "markets": len(R), "markets_with_markout": markets_with_fills,
        "op_h": sum(r["op_h"] for r in R), "fill_shares": sum(r["fill_shares"] for r in R),
        "fill_shares_h": sum(r["fill_shares"] for r in R) / sum(r["op_h"] for r in R),
        "reward_expected_usd_h": sum(r["reward_lower_usd"] for r in R) / sum(r["op_h"] for r in R),
        "floor_cleared_markets": sum(1 for r in R if floor_ok(r, f)),
        "as_c_per_share": {h: (lambda v: v and 100 * v)(as_per_share(R, h)) for h in HORIZONS},
        "as60_ci_c": [x and 100 * x for x in (as_lo, as_hi)],
        "settled_c_per_share": (lambda n: 100 * sum(r["settled_sum"] for r in R) / n if n else None)(
            sum(r["settled_n"] for r in R)),
        "settled_n": sum(r["settled_n"] for r in R),
        "matched_pair_usd": sum(r["matched_pair_usd"] for r in R),
        "residual_abs_shares": sum(abs(r["residual"]) for r in R),
        "central": central, "central_ci_usd_h": [lo, hi], "central_per_cap_ci": [clo, chi],
        "conservative": cons, "halves": halves,
        "break_even_as_c": (100 * sum(r["reward_lower_usd"] * f for r in R if floor_ok(r, f)) /
                            max(E, sum(r["fill_shares"] for r in R))),
        "sufficiency": sufficiency(R, f, asv, as_lo, as_hi),
        "pass": passed,
        "fail_reasons": [x for x, ok in (
            ("conservative net <= 0", bool(cons and cons["net_usd_h"] > 0)),
            ("markets < %d" % MIN_MARKETS, len(R) >= MIN_MARKETS),
            ("a half <= 0 or empty", all(h["net_usd_h"] is not None and h["net_usd_h"] > 0
                                         for h in halves))) if not ok],
    }


def sufficiency(R, f, asv, as_lo, as_hi):
    """How much more tape the rule needs. Break-even AS = floor-gated reward x f per filled share.
    If the AS point estimate is at or above break-even, no sample size passes unless AS falls;
    otherwise the markets needed for the 90% upper bound to clear break-even, scaling the
    bootstrap half-width as 1/sqrt(markets)."""
    fs = sum(r["fill_shares"] for r in R)
    if not fs or asv is None or as_hi is None:
        return {"verdict": "no fills with markouts yet"}
    be = sum(r["reward_lower_usd"] * f for r in R if floor_ok(r, f)) / fs
    half = as_hi - asv
    out = {"break_even_as_c": 100 * be, "as60_c": 100 * asv, "as60_hi_c": 100 * as_hi,
           "markets": len(R)}
    if asv >= be:
        out["verdict"] = ("AS point estimate >= break-even: more tape cannot pass the rule "
                          "unless adverse selection falls or reward rises")
        out["markets_needed"] = None
    elif as_hi < be:
        out["verdict"] = "AS upper bound already below break-even"
        out["markets_needed"] = len(R)
    else:
        n = math.ceil(len(R) * (half / (be - asv)) ** 2)
        out["verdict"] = "needs about %d markets at the current point estimate" % max(n, MIN_MARKETS)
        out["markets_needed"] = max(n, MIN_MARKETS)
    return out


# ------------------------------------------------ hourly single-slot plan

def hourly_plan(recs, fam_eval, capital_usd, cap_usd):
    """Which market would hold the ONE live slot each UTC hour under the default-off allocator
    (src/pmus_sports_opportunity_rank.allocate_single_slot). IN-SAMPLE demonstration, not a
    forecast: the family's pre-registered verdict and AS 90% upper bound, and the market's reward
    rate over its whole sampled span (only markets already sampled before the hour starts)."""
    from src import pmus_sports_opportunity_rank as RK
    hours = sorted({int(r["t0"] // 3600) for r in recs} | {int(r["t1"] // 3600) for r in recs})
    plan = []
    for hh in hours[1:]:
        cands = []
        for r in recs:
            if not (r["t0"] < hh * 3600 + 3600 and r["t1"] >= hh * 3600):
                continue
            fe = fam_eval.get(r["family"]) or {}
            asc = (fe.get("as60_ci_c") or [None, None])[1]
            f = F_ESPORTS if r["family"].startswith("esports") else F_GENERAL
            cands.append({
                "slug": r["slug"], "family": r["family"], "q": r["q"],
                "reward_expected_usd_h": r["reward_usd_h"] if r["t0"] < hh * 3600 else None,
                "reward_lower_factor": f, "reward_floor_cleared": floor_ok(r, f),
                "matched_pair_usd_h": 0.0,
                "adverse_selection_usd_h": None if asc is None else asc / 100 * r["fill_shares_h"],
                "fees_usd_h": 0.0, "capital_usd": r["capital_usd"],
                "family_pass": bool(fe.get("pass")), "residual_shares": 0.0})
        pick = RK.allocate_single_slot(cands, capital_usd=capital_usd, per_market_cap_usd=cap_usd)
        # counterfactual only: the same hour if every family had passed (shows what the gate holds back)
        cf = RK.allocate_single_slot([dict(c, family_pass=True) for c in cands],
                                     capital_usd=capital_usd, per_market_cap_usd=cap_usd)
        plan.append({"hour_utc": datetime.fromtimestamp(hh * 3600, timezone.utc).strftime(
            "%Y-%m-%d %H:00"), "candidates": len(cands), "decision": pick["decision"],
            "slot": pick.get("slug"), "reason": pick["reason"],
            "best_blocked": pick.get("best_blocked"),
            "counterfactual_if_all_families_passed": {
                "decision": cf["decision"], "slot": cf.get("slug"), "net_usd_h": cf.get("net_usd_h"),
                "net_per_capital_h": cf.get("net_per_capital_h"),
                "runner_up": (cf.get("ranked") or [None, None])[1] if len(cf.get("ranked") or []) > 1
                else None}})
    return plan


# ----------------------------------------------------------------- main

def settle_mode(book_fns, out_fn):
    slugs = set()
    for fn in book_fns:
        for ln in op(fn):
            d = json.loads(ln)
            if d.get("kind") == "book":
                slugs.add(d["slug"])
    out = {"fetched_utc": datetime.now(timezone.utc).isoformat(), "markets": {}}
    for s in sorted(slugs):
        try:
            md = json.loads(urllib.request.urlopen(
                "https://gateway.polymarket.us/v1/markets/%s/bbo" % urllib.parse.quote(s),
                timeout=20).read()).get("marketData") or {}
        except Exception as e:  # noqa: BLE001
            md = {"_err": str(e)[:80]}
        px = md.get("settlementPx")
        out["markets"][s] = {"state": md.get("state"),
                             "settlementPx": px.get("value") if isinstance(px, dict) else px}
        time.sleep(1.0)
    json.dump(out, open(out_fn, "w"), indent=0)
    print("settle", len(slugs), sum(1 for v in out["markets"].values()
                                    if v["settlementPx"] is not None))


def eval_mode(out_dir, book_fns, settle_fn, trade_fns, capital_usd=25.0, cap_usd=CAP_USD + 2.0):
    # per-market cap for the slot = the lane's $10 fill-cost cap + resting collateral headroom
    os.makedirs(out_dir, exist_ok=True)
    snaps, progs, slate = load_books(book_fns)
    trades = load_trades(trade_fns)
    st = json.load(open(settle_fn))["markets"] if settle_fn not in ("-", "") else {}
    settle = {}
    for k, v in st.items():
        if v.get("state") == "MARKET_STATE_EXPIRED" and v.get("settlementPx") not in (None, ""):
            settle[k] = v
    tape = {"books_markets": len(snaps), "trade_markets": len(trades),
            "trade_prints": sum(len(v) for v in trades.values()),
            "trade_span_utc": None}
    allt = [t for v in trades.values() for t, *_ in v]
    if allt:
        tape["trade_span_utc"] = [datetime.fromtimestamp(min(allt), timezone.utc).isoformat(),
                                  datetime.fromtimestamp(max(allt), timezone.utc).isoformat()]
    out = {"label": LBL, "tape": tape, "cells": {}}
    tmid = statistics.median([x["t"] for v in snaps.values() for x in v])
    tape["halves_split_utc"] = datetime.fromtimestamp(tmid, timezone.utc).isoformat()
    all_recs = []
    for q in (1, 5):
        for queue in ("BACK", "FRONT"):
            recs, h1, h2 = [], [], []
            for s, sn in snaps.items():
                r = simulate(s, sn, trades, progs, slate, settle, q, queue)
                # the recorder subscribes only part of the slate: a market with no print in the
                # trade tape over its sampled span is unrecorded (or wholly quiet) and is
                # excluded, so zero fills are never read as zero adverse selection
                if r and r["op_h"] > 0 and r["paying_h"] > 0 and any(
                        r["t0"] - 60 <= x[0] <= r["t1"] + 60 for x in trades.get(s, ())):
                    recs.append(r)
                    for lst, lo, hi in ((h1, None, tmid), (h2, tmid, None)):
                        rh = simulate(s, sn, trades, progs, slate, settle, q, queue, lo, hi)
                        if rh and rh["paying_h"] > 0:
                            rh["_key"] = r["family"] + (" (live period)" if r["period"] and
                                                        r["period"][2] == "live" else "")
                            lst.append(rh)
            all_recs += recs
            fams = collections.defaultdict(list)
            for r in recs:
                fams[r["family"]].append(r)
                if r["period"] and r["period"][2] == "live":
                    fams[r["family"] + " (live period)"].append(r)
            cell = {}
            for fm, R in sorted(fams.items()):
                hr = tuple([x for x in lst if x["family"] == fm or x["_key"] == fm]
                           for lst in (h1, h2))
                cell[fm] = {"f_0.28": evaluate(R, F_ESPORTS, hr),
                            "f_0.56": evaluate(R, F_GENERAL, hr)}
            out["cells"]["q%d_%s" % (q, queue)] = cell
    prim = [r for r in all_recs if r["q"] == 1 and r["queue"] == "BACK"]
    fe = {fm: v["f_0.28"] if fm.startswith("esports") else v["f_0.56"]
          for fm, v in out["cells"]["q1_BACK"].items()}
    out["hourly_plan_q1_BACK"] = hourly_plan(prim, fe, capital_usd, cap_usd)
    tape["market_hours_by_family_q1_BACK"] = {
        fm: round(sum(r["op_h"] for r in prim if r["family"] == fm), 3)
        for fm in sorted({r["family"] for r in prim})}
    tape["markets_by_family_q1_BACK"] = dict(collections.Counter(r["family"] for r in prim))
    json.dump(out, open(os.path.join(out_dir, "esports_reward_eval.json"), "w"), indent=1,
              default=str)
    with gzip.open(os.path.join(out_dir, "per_market.jsonl.gz"), "wt") as g:
        for r in all_recs:
            g.write(json.dumps(r, default=str) + "\n")
    print(json.dumps(tape, indent=1))
    for cn, cell in out["cells"].items():
        for fm, v in cell.items():
            x = v["f_0.28"] if fm.startswith("esports") else v["f_0.56"]
            if not x:
                continue
            c = x["central"] or {}
            k = x["conservative"] or {}
            print("%-10s %-14s mk=%2d oh=%6.2f fills/h=%6.2f rew/h=%.3f AS60=%s CI%s cen=%s "
                  "CI%s cons=%s halves=%s pass=%s" % (
                      cn, fm, x["markets"], x["op_h"], x["fill_shares_h"],
                      x["reward_expected_usd_h"],
                      None if x["as_c_per_share"][60] is None else round(x["as_c_per_share"][60], 2),
                      [None if y is None else round(y, 2) for y in x["as60_ci_c"]],
                      None if c.get("net_usd_h") is None else round(c["net_usd_h"], 3),
                      [None if y is None else round(y, 3) for y in x["central_ci_usd_h"]],
                      None if k.get("net_usd_h") is None else round(k["net_usd_h"], 3),
                      [None if h["net_usd_h"] is None else round(h["net_usd_h"], 3)
                       for h in x["halves"]], x["pass"]))
    return out


if __name__ == "__main__":
    if sys.argv[1] == "settle":
        settle_mode(sys.argv[2].split(","), sys.argv[3])
    else:
        eval_mode(sys.argv[2], sys.argv[3].split(","), sys.argv[4], sys.argv[5:])
