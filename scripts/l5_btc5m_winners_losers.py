#!/usr/bin/env python3
"""Read-only WINNERS vs LOSERS study of live BTC5m windows.

For every window of the given campaigns it measures, from our own STEP
records, the venue-confirmed SESSION_REPORT orders and the campaign metrics:

  entry         first fill: side, price, qty, favourite/underdog, latency,
                spread, own/opposite depth, book imbalance, pre-entry vol
  markout       own-side mid minus fill price at +5/+10/+15/+30 s
                (+1 s is NOT measurable: books are logged per ~5.2 s step)
  completion    time to the first opposite-side fill
  quoting       share of quoted time with BOTH sides resting (venue times)
  accumulation  fills after the first, replenishments, avg costs, final
                imbalance, unmatched $
  payoff path   share of in-position time with worst-case >= 0 (locked)
                and with mark (EV at mid) > 0; peak worst / peak mark;
                LOCK_DESTROYED = locked at some step, settled < 0
  sizing        payoff-sizing decisions and refusals; unused cap room
  interruption  BLOCKED seconds (account/reconcile) while in position
  market        mid volatility, spread, depth, book-update rate

Losing windows are classified, in this priority order:
  D  execution / reconciliation interruption while holding a position
  B  locked (worst >= 0) at some step, settled < 0
  C  a fee-safe lock was executable inside depth and the live caps
     (taker <= $0.10, side/aggregate room) and was not taken
  A  single-leg runaway: never two-sided (or matched < 50% of heavy) and
     no executable lock ever appeared
  E  no economically viable recovery (two-sided, no lock ever executable)

Then it tests entry- and accumulation-sizing rules that use ONLY features
known at decision time, on WINNERS AND LOSERS, with the coupled role
replay of l5_btc5m_sizing_audit (caps enforced, k>1 only for fully filled
orders, <= 0.75 x displayed depth). Thresholds are chosen on one campaign
and evaluated on the other (and vice versa).

LABELS: counterfactual on recorded fills/books; nothing here is realized.

Usage: l5_btc5m_winners_losers.py LOGS... --date 2026-12-04
          --windows 1505-1700 --windows 1800-1955
          --settled base1505.json --settled full1800.json [--json out]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import statistics
import sys
from datetime import datetime
from decimal import Decimal as D
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l5_btc5m_opportunity_audit as A  # noqa: E402
import l5_btc5m_sizing_audit as S  # noqa: E402

ZERO, ONE = D(0), D(1)
HORIZONS = (5, 10, 15, 30)
TAKER_COEF = D("0.11")


def _vt(x: Optional[str]) -> Optional[float]:
    if not x:
        return None
    x = str(x).replace("Z", "")
    if "." in x:
        a, b = x.split(".", 1)
        x = a + "." + b[:6]
    try:
        return datetime.fromisoformat(x + "+00:00").timestamp()
    except ValueError:
        return None


def _f(x) -> Optional[float]:
    return None if x is None else float(x)


def book(b) -> Dict[str, Optional[D]]:
    dd = b.get("depth_at_decision") or {}
    return {"bid": A._d(b.get("bid")), "ask": A._d(b.get("ask")),
            "bid_shares": A._d(dd.get("bid_shares")),
            "ask_shares": A._d(dd.get("ask_shares"))}


def side_mid(b, side) -> Optional[D]:
    bk = book(b)
    if bk["bid"] is None or bk["ask"] is None:
        return None
    m = (bk["bid"] + bk["ask"]) / 2
    return m if side == "UP" else ONE - m


def at_or_after(st, t):
    for b in st:
        if float(b.get("t_in_window_s") or 0) >= t:
            return b
    return None


def at_or_before(st, t):
    best = None
    for b in st:
        if float(b.get("t_in_window_s") or 0) <= t:
            best = b
    return best


def order_intervals(mk, rep):
    """[(side, start, end, filled_qty)] of orders that rested, window time."""
    t0 = S._win_start(mk)
    out = []
    for o in (rep or {}).get("orders") or []:
        v = o.get("venue") or {}
        if (o.get("venue_state") or v.get("state")) == "ORDER_STATE_REJECTED":
            continue
        a, e = _vt(v.get("insertTime") or v.get("createTime")), \
            _vt(v.get("lastTransactTime"))
        if a is None or e is None or o.get("side") not in ("UP", "DOWN"):
            continue
        out.append((o["side"], a - t0, max(e, a) - t0,
                    A._d(o.get("filled_qty")) or ZERO))
    return out


def quoting(iv, t_lo=0.0, t_hi=300.0):
    """(any-side seconds, both-sides seconds) between t_lo and t_hi."""
    ev = []
    for s, a, e, _ in iv:
        a, e = max(a, t_lo), min(e, t_hi)
        if e > a:
            ev += [(a, s, 1), (e, s, -1)]
    ev.sort(key=lambda x: (x[0], -x[2]))
    live = {"UP": 0, "DOWN": 0}
    anys = both = 0.0
    last = None
    for t, s, d in ev:
        if last is not None:
            if live["UP"] or live["DOWN"]:
                anys += t - last
            if live["UP"] and live["DOWN"]:
                both += t - last
        live[s] += d
        last = t
    return anys, both


def blocked_times(lines_by_mkt, mk):
    t0 = S._win_start(mk)
    return sorted(_vt(u.replace("+00:00", "")) - t0
                  for u in lines_by_mkt.get(mk, []) if _vt(u.replace(
                      "+00:00", "")) is not None)


def load_blocked(paths):
    out = collections.defaultdict(list)
    for p in paths:
        for line in open(p):
            try:
                m = json.loads(line).get("message") or ""
            except ValueError:
                continue
            if not m.startswith("L5_BTC5M_BLOCKED"):
                continue
            try:
                b = json.loads(m[m.find("{"):])
            except ValueError:
                continue
            if str(b.get("reason") or "").startswith("CAMPAIGN_WINDOW_SAT"):
                continue
            out[b.get("market")].append(b.get("utc") or "")
    return out


def window_study(w, st, rep, met, blk) -> Dict[str, Any]:
    mk = w["market"]
    fills = w["fills"]
    r: Dict[str, Any] = {"window": w["window"], "campaign": w["campaign"],
                         "settled": _f(w["pnl"]), "reproduced": w["ok"]}
    # -- market conditions over the whole window ---------------------------
    mids = [side_mid(b, "UP") for b in st]
    ts = [float(b.get("t_in_window_s") or 0) for b in st]
    dm = [float(b - a) for a, b in zip(mids, mids[1:])
          if a is not None and b is not None]
    spreads = [float(book(b)["ask"] - book(b)["bid"]) for b in st
               if book(b)["ask"] is not None and book(b)["bid"] is not None]
    depths = [float(min(book(b)["bid_shares"], book(b)["ask_shares"]))
              for b in st if book(b)["bid_shares"] is not None
              and book(b)["ask_shares"] is not None]
    r.update(vol_step=statistics.pstdev(dm) if len(dm) > 1 else None,
             mid_range=(float(max(m for m in mids if m is not None)
                              - min(m for m in mids if m is not None))
                        if any(m is not None for m in mids) else None),
             spread_med=statistics.median(spreads) if spreads else None,
             depth_med=statistics.median(depths) if depths else None,
             steps=len(st))
    upd = [(float(b.get("t_in_window_s") or 0),
            A._d((b.get("depth_at_decision") or {}).get("book_updates")))
           for b in st]
    upd = [(t, u) for t, u in upd if u is not None]
    r["book_upd_per_s"] = (float(upd[-1][1] - upd[0][1]) /
                           (upd[-1][0] - upd[0][0])
                           if len(upd) > 1 and upd[-1][0] > upd[0][0]
                           else None)
    # -- metrics (all 48) ---------------------------------------------------
    for k in ("boundary_latency_s", "first_working_order_s",
              "active_quoting_s", "post_only_rejects", "blocked_total_s",
              "matched_profit_usd", "residual_pnl_usd", "capital_usd"):
        r[k] = _f(A._d(met.get(k))) if met.get(k) is not None else None
    if not fills:
        r["entered"] = False
        return r
    r["entered"] = True
    f0 = fills[0]
    # venue time of the first fill when the order filled at once
    t_f = f0["t"]
    iv = order_intervals(mk, rep)
    for o in (rep or {}).get("orders") or []:
        if o.get("venue_order_id") == f0["oid"] and \
                (o.get("venue_state") or "") == "ORDER_STATE_FILLED":
            vt = _vt((o.get("venue") or {}).get("lastTransactTime"))
            if vt is not None and vt - S._win_start(mk) <= t_f:
                t_f = vt - S._win_start(mk)
    s0 = f0["side"]
    b0 = at_or_before(st, t_f) or st[0]
    bk0 = book(b0)
    own_depth = bk0["ask_shares"] if s0 == "UP" else bk0["bid_shares"]
    opp_depth = bk0["bid_shares"] if s0 == "UP" else bk0["ask_shares"]
    pre = [m for m, t in zip(mids, ts) if t <= t_f and m is not None]
    pre_dm = [float(b - a) for a, b in zip(pre, pre[1:])]
    m0 = side_mid(b0, s0)
    p_up = b0.get("p_up")
    r.update(
        first_t=t_f, first_side=s0, first_px=float(f0["px"]),
        first_qty=float(f0["qty"]),
        first_fav=f0["px"] > D("0.5"),
        first_path=(f0["pl"] or {}).get("path"),
        first_taker=bool(f0["taker"]),
        first_spread=(float(bk0["ask"] - bk0["bid"])
                      if bk0["ask"] is not None and bk0["bid"] is not None
                      else None),
        first_own_depth=_f(own_depth), first_opp_depth=_f(opp_depth),
        first_depth_imb=(float(own_depth / (own_depth + opp_depth))
                         if own_depth and opp_depth else None),
        first_edge_mid=float(m0 - f0["px"]) if m0 is not None else None,
        first_model_gap=(float((D(str(p_up)) if s0 == "UP" else
                                ONE - D(str(p_up))) - m0)
                         if p_up is not None and m0 is not None else None),
        pre_vol=statistics.pstdev(pre_dm) if len(pre_dm) > 1 else None,
        pre_move=(float(pre[-1] - pre[0]) * (1 if s0 == "UP" else -1)
                  if len(pre) > 1 else None))
    for h in HORIZONS:
        b = at_or_after(st, t_f + h)
        m = side_mid(b, s0) if b is not None else None
        r["mo_%d" % h] = float(m - f0["px"]) if m is not None else None
    opp = [f for f in fills if f["side"] != s0]
    r["t_to_opp"] = (opp[0]["t"] - f0["t"]) if opp else None
    # quoting: whole window, and the other side resting at the first fill
    anys, both = quoting(iv)
    r["quoted_s"], r["both_quoted_s"] = anys, both
    r["both_share"] = both / anys if anys else None
    r["opp_resting_at_first"] = any(s != s0 and a <= t_f <= e
                                    for s, a, e, _ in iv)
    nxt_opp = [a for s, a, e, _ in iv if s != s0 and a >= t_f - 0.5]
    r["opp_quote_delay"] = (min(nxt_opp) - t_f) if nxt_opp else None
    r["n_orders"] = len(iv)
    r["n_adds"] = len(fills) - 1
    r["n_replenish"] = sum(1 for f in fills if (f["pl"] or {}).get(
        "replenish"))
    # -- inventory path over steps -----------------------------------------
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    fi = 0
    path = []
    lock_ok = []
    t_bl = [t for t in blk]
    for b in st:
        t = float(b.get("t_in_window_s") or 0)
        while fi < len(fills) and fills[fi]["t"] <= t:
            f = fills[fi]
            inv[f["side"]][0] += f["qty"]
            inv[f["side"]][1] += f["qty"] * f["px"]
            fi += 1
        if inv["UP"][0] + inv["DOWN"][0] == 0:
            continue
        pu, pd = A.payoffs(inv)
        mu = side_mid(b, "UP")
        mark = None if mu is None else mu * pu + (ONE - mu) * pd
        path.append((t, min(pu, pd), mark))
        bk = book(b)
        if min(pu, pd) < 0 and None not in bk.values():
            room = min(S.CAPS["side"] * 2 - inv["UP"][1] - inv["DOWN"][1],
                       S.CAPS["aggregate"] - inv["UP"][1] - inv["DOWN"][1])
            bl = A.best_lock(inv, bk, TAKER_COEF, room)
            if bl.get("lock") and t < 290:
                lock_ok.append((t, bl))
    while fi < len(fills):
        f = fills[fi]
        inv[f["side"]][0] += f["qty"]
        inv[f["side"]][1] += f["qty"] * f["px"]
        fi += 1
    if path:
        span = [(path[i + 1][0] - path[i][0]) if i + 1 < len(path)
                else max(300 - path[i][0], 0) for i in range(len(path))]
        tot = sum(span) or 1
        r["locked_share"] = sum(s for s, p in zip(span, path)
                                if p[1] >= 0) / tot
        r["mark_pos_share"] = sum(s for s, p in zip(span, path)
                                  if p[2] is not None and p[2] > 0) / tot
        r["peak_worst"] = float(max(p[1] for p in path))
        marks = [p[2] for p in path if p[2] is not None]
        r["peak_mark"] = float(max(marks)) if marks else None
        r["t_first_lock"] = next((p[0] for p in path if p[1] >= 0), None)
        r["pos_from"] = path[0][0]
    hu, hd = inv["UP"], inv["DOWN"]
    heavy = max(hu[0], hd[0])
    r.update(
        up_qty=float(hu[0]), down_qty=float(hd[0]),
        up_avg=float(hu[1] / hu[0]) if hu[0] else None,
        down_avg=float(hd[1] / hd[0]) if hd[0] else None,
        imbalance=float(abs(hu[0] - hd[0])),
        matched_ratio=float(min(hu[0], hd[0]) / heavy) if heavy else None,
        final_worst=float(min(A.payoffs(inv))))
    r["pair_avg"] = (r["up_avg"] + r["down_avg"]) if r["up_avg"] and \
        r["down_avg"] else None
    r["lock_destroyed"] = bool(path) and r["peak_worst"] >= 0 and \
        (r["settled"] or 0) < 0
    r["mark_destroyed"] = bool(path) and (r.get("peak_mark") or 0) >= 0.01 \
        and (r["settled"] or 0) < 0
    r["lock_available"] = len(lock_ok)
    r["lock_first_t"] = lock_ok[0][0] if lock_ok else None
    if lock_ok:
        r["lock_example"] = lock_ok[0][1]
    # -- sizing decisions / unused room ---------------------------------------
    why = collections.Counter()
    ref = collections.Counter()
    for b in st:
        sz = b.get("sizing") or {}
        for s, p in (sz.get("payoff_sizing") or {}).items():
            if isinstance(p, dict) and p.get("qty") not in (None, "None"):
                why[p.get("why")] += 1
        for s, x in (sz.get("side_refusals") or {}).items():
            if x:
                ref[x.split(":")[0] if not x.startswith("PAYOFF_NO") else
                    ":".join(x.split(":")[:3])] += 1
    r["sized"] = dict(why)
    r["refusals"] = dict(ref.most_common(4))
    inv2 = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    mx_side = mx_un = ZERO
    mn_w = ZERO
    for f in fills:
        inv2[f["side"]][0] += f["qty"]
        inv2[f["side"]][1] += f["qty"] * f["px"]
        mx_side = max(mx_side, inv2[f["side"]][1])
        h = "UP" if inv2["UP"][0] >= inv2["DOWN"][0] else "DOWN"
        un = inv2[h][0] - inv2[S._other(h)][0]
        if inv2[h][0]:
            mx_un = max(mx_un, un * inv2[h][1] / inv2[h][0])
        mn_w = min(mn_w, min(A.payoffs(inv2)))
    r.update(side_room_used=float(mx_side / S.CAPS["side"]),
             unmatched_room_used=float(mx_un / S.CAPS["unmatched"]),
             loss_room_used=float(-mn_w / S.CAPS["window_loss"]))
    # -- interruptions while in position --------------------------------------
    pf = r.get("pos_from", 1e9)
    r["blocked_in_pos"] = sum(1 for t in t_bl if t >= pf)
    r["blocked_any"] = len(t_bl)
    return r


def classify(r) -> Optional[str]:
    if (r.get("settled") or 0) >= 0 or not r.get("entered"):
        return None
    if r.get("blocked_in_pos", 0) >= 2 or (r.get("blocked_total_s") or 0) \
            >= 10 or not r.get("reproduced"):
        return "D"
    if r.get("lock_destroyed"):
        return "B"
    if r.get("lock_available"):
        return "C"
    if r.get("t_to_opp") is None or (r.get("matched_ratio") or 0) < 0.5:
        return "A"
    return "E"


# --------------------------------------------------------------- comparison
FEATURES = [
    ("first_t", "entry latency s"), ("first_px", "first fill px"),
    ("first_qty", "first fill qty"), ("first_fav", "first = favourite"),
    ("first_spread", "spread at entry"),
    ("first_own_depth", "own-side depth at entry"),
    ("first_opp_depth", "opp-side depth at entry"),
    ("first_depth_imb", "own/(own+opp) depth"),
    ("first_edge_mid", "entry edge vs mid"),
    ("first_model_gap", "model p - mid (own side)"),
    ("pre_vol", "pre-entry step vol"), ("pre_move", "pre-entry own move"),
    ("opp_resting_at_first", "opp side resting at 1st fill"),
    ("mo_5", "markout +5s"), ("mo_10", "markout +10s"),
    ("mo_15", "markout +15s"), ("mo_30", "markout +30s"),
    ("t_to_opp", "s to 1st opposite fill"),
    ("both_share", "both-sides-quoted share"),
    ("opp_quote_delay", "s to 1st opposite order"),
    ("quoted_s", "seconds with an order resting"),
    ("n_adds", "additions"), ("n_replenish", "replenishments"),
    ("pair_avg", "final pair avg cost"), ("imbalance", "final imbalance qty"),
    ("matched_ratio", "matched / heavy"),
    ("locked_share", "time locked (worst>=0)"),
    ("mark_pos_share", "time mark>0"), ("peak_worst", "peak worst-case"),
    ("lock_destroyed", "lock then loss"),
    ("side_room_used", "side cap used"),
    ("unmatched_room_used", "unmatched cap used"),
    ("loss_room_used", "loss cap used"),
    ("blocked_any", "BLOCKED events"), ("post_only_rejects", "PO rejects"),
    ("vol_step", "window step vol"), ("mid_range", "window mid range"),
    ("spread_med", "median spread"), ("depth_med", "median min depth"),
    ("book_upd_per_s", "book updates/s"),
]
PRE = {"first_t", "first_px", "first_qty", "first_fav", "first_spread",
       "first_own_depth", "first_opp_depth", "first_depth_imb",
       "first_edge_mid", "first_model_gap", "pre_vol", "pre_move",
       "opp_resting_at_first"}
EARLY = {"mo_5", "mo_10", "mo_15", "mo_30"}


def _num(x):
    if isinstance(x, bool):
        return 1.0 if x else 0.0
    return x


def perm_p(a, b, n=4000, seed=11):
    """Two-sided permutation p for a difference in medians."""
    a, b = [x for x in a if x is not None], [x for x in b if x is not None]
    if len(a) < 3 or len(b) < 3:
        return None
    obs = abs(statistics.median(a) - statistics.median(b))
    pool = a + b
    rnd = random.Random(seed)
    hit = 0
    for _ in range(n):
        rnd.shuffle(pool)
        if abs(statistics.median(pool[:len(a)]) -
               statistics.median(pool[len(a):])) >= obs - 1e-12:
            hit += 1
    return hit / n


def auc(win, lose):
    """P(feature of a random winner > that of a random loser)."""
    w = [x for x in win if x is not None]
    l_ = [x for x in lose if x is not None]
    if not w or not l_:
        return None
    s = sum((1.0 if x > y else 0.5 if x == y else 0.0) for x in w for y in l_)
    return s / (len(w) * len(l_))


def compare(rows):
    win = [r for r in rows if r.get("entered") and (r["settled"] or 0) > 0]
    lose = [r for r in rows if r.get("entered") and (r["settled"] or 0) < 0]
    out = []
    for k, label in FEATURES:
        a = [_num(r.get(k)) for r in win]
        b = [_num(r.get(k)) for r in lose]
        aa = [x for x in a if x is not None]
        bb = [x for x in b if x is not None]
        out.append({
            "feature": k, "label": label,
            "when": "PRE" if k in PRE else "EARLY" if k in EARLY else "POST",
            "win_med": statistics.median(aa) if aa else None,
            "lose_med": statistics.median(bb) if bb else None,
            "win_n": len(aa), "lose_n": len(bb),
            "auc": auc(a, b), "p": perm_p(a, b)})
    return win, lose, out


# ------------------------------------------------------------- sizing rules
def rule_eval(ws, rule):
    """Σ settled / Σ worst / per-window deltas for a rule mapping a window
    study row -> role scale dict."""
    d_set, d_w, d_ev, pos, neg = ZERO, ZERO, ZERO, 0, 0
    rows = []
    for w in ws:
        base = S.replay(w["fills"], w["yes"], {})
        sc = rule(w["row"])
        if not sc:
            continue
        alt = S.replay(w["fills"], w["yes"], sc)
        ds, dw = alt["settled"] - base["settled"], alt["worst"] - base["worst"]
        d_set += ds
        d_w += dw
        d_ev += alt["ev_mid"] - base["ev_mid"]
        pos += ds > 0
        neg += ds < 0
        rows.append((w["window"], float(ds), float(dw)))
    return {"d_settled": float(d_set), "d_sum_worst": float(d_w),
            "d_ev_mid": float(d_ev), "win_better": pos, "win_worse": neg, "n": len(rows),
            "win_rows": rows}


# ------------------------------------------------------------ lock episodes
def lock_episodes(w):
    """Walk the fills in time order. A LOCK is worst-case >= 0 with both
    sides held; a BREAK is a fill that takes a locked position below 0.
    Returns per-break records (time, role, lock value, re-locked later?)."""
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    eps, cur = [], None
    for f in w["fills"]:
        before = min(A.payoffs(inv)) if inv["UP"][0] and inv["DOWN"][0] \
            else None
        roles = S.split_roles(inv, f)
        inv[f["side"]][0] += f["qty"]
        inv[f["side"]][1] += f["qty"] * f["px"]
        after = min(A.payoffs(inv))
        if before is not None and before >= 0 and after < 0:
            cur = {"t": f["t"], "role": roles[-1][0], "lock": float(before),
                   "after": float(after), "relocked": False,
                   "px": float(f["px"]), "side": f["side"]}
            eps.append(cur)
        elif cur is not None and after >= 0 and inv["UP"][0] and \
                inv["DOWN"][0]:
            cur["relocked"] = True
            cur = None
    return eps


def no_break_after(w, T):
    """Counterfactual: from time T on, refuse any fill that would take a
    LOCKED position below zero; keep every other fill (applied to the
    counterfactual inventory) only if it keeps worst >= min(worst, 0) --
    i.e. the trajectory dip is set to 0 after T. First-order: later
    controller decisions are held fixed."""
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    ev = ZERO
    skipped = 0
    for f in w["fills"]:
        fee = (D("0.11") * f["px"] * (ONE - f["px"])) if f["taker"] else ZERO
        kpx = f["px"] + fee
        cur = min(A.payoffs(inv)) if inv["UP"][0] and inv["DOWN"][0] \
            else None
        i2 = {a: [b[0], b[1]] for a, b in inv.items()}
        i2[f["side"]][0] += f["qty"]
        i2[f["side"]][1] += f["qty"] * kpx
        aft = min(A.payoffs(i2))
        if f["t"] >= T and cur is not None and cur >= 0 and aft < 0:
            skipped += 1
            continue
        inv = i2
        if f["mid_up"] is not None:
            m = f["mid_up"] if f["side"] == "UP" else ONE - f["mid_up"]
            ev += f["qty"] * (m - kpx)
    pu, pd = A.payoffs(inv)
    return {"settled": pu if w["yes"] == 1 else pd, "worst": min(pu, pd),
            "ev_mid": ev, "skipped": skipped}


def null_entry_search(good, cand, camps, deltas, n=300, seed=5):
    """How many entry rules pass 'OOS settled+ and worst>=0 in both folds
    and in-sample+' when each feature is shuffled across windows within
    its campaign (destroying any real relation)."""
    rnd = random.Random(seed)
    counts = []
    for _ in range(n):
        perm = {}
        for c in camps:
            ws = [w for w in good if w["campaign"] == c]
            for feat in cand:
                vals = [w["row"].get(feat) for w in ws]
                rnd.shuffle(vals)
                for w, v in zip(ws, vals):
                    perm[(w["window"], c, feat)] = v
        counts.append(_entry_search(good, cand, camps, deltas,
                                    lambda w, f: perm[(w["window"],
                                                       w["campaign"], f)]))
    return counts


def _entry_search(good, cand, camps, deltas, get):
    """Number of robust entry rules using precomputed per-window deltas."""
    robust = 0
    for feat in cand:
        for khi, klo in K_PAIRS:
            ok = True
            for fit in camps:
                xs = [_num(get(w, feat)) for w in good if w["campaign"] == fit]
                xs = [x for x in xs if x is not None]
                if not xs:
                    ok = False
                    break
                thr = statistics.median(xs)
                for part in ("ins", "out"):
                    ws = [w for w in good if (w["campaign"] == fit) ==
                          (part == "ins")]
                    ds = dw = 0.0
                    for w in ws:
                        x = _num(get(w, feat))
                        if x is None:
                            continue
                        k = khi if x >= thr else klo
                        a, b = deltas[(w["campaign"], w["window"], k)]
                        ds += a
                        dw += b
                    if ds <= 0 or (part == "out" and dw < 0):
                        ok = False
                if not ok:
                    break
            robust += ok
    return robust


K_PAIRS = ((2, 0.5), (0.5, 2), (2, 1), (1, 0.5), (0.5, 1), (1, 2))


def entry_rules(feature, thr, hi_k, lo_k):
    def rule(row):
        x = _num(row.get(feature))
        if x is None or not row.get("entered"):
            return None
        return {"ENTRY": D(str(hi_k if x >= thr else lo_k))}
    return rule


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--date", required=True)
    ap.add_argument("--windows", action="append", required=True)
    ap.add_argument("--settled", action="append", default=[])
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    over, metrics = {}, {}
    for pth in a.settled:
        for w in json.load(open(pth)).get("windows") or []:
            metrics[w["window"]] = w
            if w.get("settled_net_usd") is not None:
                over[w["window"]] = D(str(w["settled_net_usd"]))
    steps, reps, settle = A.load(a.logs)
    blk_raw = load_blocked(a.logs)
    all_w = []
    for sp in a.windows:
        lo, hi = sp.replace("z", "").split("-")
        for w in S.campaign(steps, reps, settle, a.date, (lo, hi), over):
            mk = next(m for m in steps if m.endswith(w["window"]) and
                      a.date in m)
            w["market"], w["campaign"] = mk, "%sz" % lo
            ok = w["yes"] is not None and w["pnl"] is not None and \
                abs(S.replay(w["fills"], w["yes"], {}, coupled=False)
                    ["settled"] - w["pnl"]) <= D("0.0001")
            w["ok"] = ok
            all_w.append(w)
    # windows in the metrics but with no STEP lines at all
    seen = {w["window"] for w in all_w}
    rows = []
    for w in all_w:
        r = window_study(w, steps[w["market"]], reps.get(w["market"]),
                         metrics.get(w["window"]) or {},
                         blocked_times(blk_raw, w["market"]))
        r["class"] = classify(r)
        w["row"] = r
        rows.append(r)
    missing = [k for k in metrics if k not in seen]
    win, lose, cmp_ = compare(rows)
    print("windows studied %d (metrics %d; no steps: %s); reproduced from "
          "fills %d" % (len(rows), len(metrics), missing,
                        sum(1 for r in rows if r["reproduced"])))
    print("winners %d  losers %d  flat/none %d" % (
        len(win), len(lose), len(rows) - len(win) - len(lose)))
    print("\n%-30s %-5s %9s %9s  %5s %6s" % ("feature", "when", "WIN med",
                                             "LOSE med", "AUC", "perm p"))
    for c in cmp_:
        fm = lambda v: "   -" if v is None else "%9.4f" % v  # noqa: E731
        print("%-30s %-5s %s %s  %5s %6s" % (
            c["label"][:30], c["when"], fm(c["win_med"]), fm(c["lose_med"]),
            "-" if c["auc"] is None else "%.2f" % c["auc"],
            "-" if c["p"] is None else "%.3f" % c["p"]))
    cls = collections.Counter(r["class"] for r in lose)
    loss_by = collections.defaultdict(float)
    for r in lose:
        loss_by[r["class"]] += r["settled"]
    print("\nloser classes:", {k: (v, round(loss_by[k], 4))
                               for k, v in sorted(cls.items())})
    for r in sorted(lose, key=lambda r: r["settled"]):
        print("  %s %s %+.4f %s side=%s px=%.2f mo5=%s mo30=%s opp=%s "
              "locked=%.0f%% peakW=%+.4f lockavail=%d blk=%d matched=%s" % (
                  r["campaign"], r["window"], r["settled"], r["class"],
                  r.get("first_side"), r.get("first_px") or 0,
                  r.get("mo_5"), r.get("mo_30"), r.get("t_to_opp"),
                  100 * (r.get("locked_share") or 0),
                  r.get("peak_worst") or 0, r.get("lock_available") or 0,
                  r.get("blocked_any") or 0, r.get("matched_ratio")))
    # -- entry-sizing rules, cross-campaign -----------------------------------
    good = [w for w in all_w if w["ok"] and w["fills"]]
    camps = sorted({w["campaign"] for w in good})
    cand = [c["feature"] for c in cmp_ if c["when"] == "PRE"
            and c["feature"] not in ("first_qty", "first_t")]
    results = []
    print("\nENTRY-size rules (k_hi if feature >= threshold else k_lo), "
          "threshold = fitting-campaign median, evaluated on the OTHER "
          "campaign:")
    for feat in cand:
        for khi, klo in K_PAIRS:
            res = {"feature": feat, "k_hi": khi, "k_lo": klo, "oos": {}}
            for fit in camps:
                xs = [_num(w["row"].get(feat)) for w in good
                      if w["campaign"] == fit]
                xs = [x for x in xs if x is not None]
                if not xs:
                    continue
                thr = statistics.median(xs)
                test = [w for w in good if w["campaign"] != fit]
                ins = [w for w in good if w["campaign"] == fit]
                res["oos"][fit] = dict(thr=thr, ins=rule_eval(
                    ins, entry_rules(feat, thr, khi, klo)),
                    out=rule_eval(test, entry_rules(feat, thr, khi, klo)))
            results.append(res)
    #: robust = improves settled AND sum-worst out of sample in BOTH folds
    robust = [r for r in results if len(r["oos"]) == 2 and all(
        f["out"]["d_settled"] > 0 and f["out"]["d_sum_worst"] >= 0 and
        f["ins"]["d_settled"] > 0 for f in r["oos"].values())]
    either = [r for r in results if len(r["oos"]) == 2 and all(
        f["out"]["d_settled"] > 0 for f in r["oos"].values())]
    print("rules tested %d; OOS settled+ in both folds: %d; also worst-case "
          ">= 0 and in-sample+: %d" % (len(results), len(either),
                                       len(robust)))
    for r in sorted(either, key=lambda r: -sum(
            f["out"]["d_settled"] for f in r["oos"].values()))[:12]:
        print("  %-22s hi=%s lo=%s  " % (r["feature"], r["k_hi"], r["k_lo"])
              + "  ".join("fit %s thr=%.4f OOS Δset %+.4f Δworst %+.4f "
                          "(%d+/%d-)" % (k, v["thr"], v["out"]["d_settled"],
                                         v["out"]["d_sum_worst"],
                                         v["out"]["win_better"],
                                         v["out"]["win_worse"])
                          for k, v in r["oos"].items()))
    deltas = {}
    for w in good:
        base = S.replay(w["fills"], w["yes"], {})
        for k in (0.5, 1, 2):
            alt = S.replay(w["fills"], w["yes"], {"ENTRY": D(str(k))})
            deltas[(w["campaign"], w["window"], k)] = (
                float(alt["settled"] - base["settled"]),
                float(alt["worst"] - base["worst"]))
    real = _entry_search(good, cand, camps, deltas,
                         lambda w, f: w["row"].get(f))
    null = null_entry_search(good, cand, camps, deltas)
    p_null = sum(1 for c in null if c >= real) / len(null)
    print("PERMUTATION NULL (features shuffled within campaign, 300x): "
          "robust rules real=%d, null median=%s, 95th pct=%s, "
          "P(null >= real)=%.3f" % (
              real, statistics.median(null),
              sorted(null)[int(0.95 * len(null))], p_null))
    for r in robust:
        print("  robust: %s hi=%s lo=%s " % (r["feature"], r["k_hi"],
                                             r["k_lo"]) + "  ".join(
            "fit %s OOS Δset %+.4f Δev_mid %+.4f" % (
                k, v["out"]["d_settled"], v["out"]["d_ev_mid"])
            for k, v in r["oos"].items()))
    # -- uniform entry sizes, winners and losers separately -------------------
    print("\nUNIFORM entry k (coupled; completion follows the gap):")
    uni = {}
    for k in ("0", "0.5", "1.5", "2", "3"):
        rr = {}
        for grp, sel in (("winners", lambda r: r["settled"] > 0),
                         ("losers", lambda r: r["settled"] < 0)):
            ws = [w for w in good if sel(w["row"])]
            rr[grp] = rule_eval(ws, lambda row, k=k: {"ENTRY": D(k)})
        for c in camps:
            ws = [w for w in good if w["campaign"] == c]
            rr[c] = rule_eval(ws, lambda row, k=k: {"ENTRY": D(k)})
        uni[k] = rr
        print("  k=%-4s winners Δ %+.4f  losers Δ %+.4f  | %s" % (
            k, rr["winners"]["d_settled"], rr["losers"]["d_settled"],
            "  ".join("%s Δset %+.4f Δworst %+.4f" % (
                c, rr[c]["d_settled"], rr[c]["d_sum_worst"])
                for c in camps)))
    # -- accumulation as opportunities develop (early markout known) ----------
    print("\nACCUMULATION rules conditioned on EARLY information "
          "(+5/+10 s markout of the first fill, known before any add):")
    acc = {}
    for feat in ("mo_5", "mo_10"):
        for roles, ks in ((("COMPLETION", "OPPOSITE"), ("1.5", "2")),
                          (("REPLENISH",), ("1.5", "2")),
                          (("SAME_SIDE", "AVG_DOWN"), ("0", "0.5"))):
            for k in ks:
                for sign in ("adverse", "favourable"):
                    def rule(row, feat=feat, roles=roles, k=k, sign=sign):
                        x = row.get(feat)
                        if x is None:
                            return None
                        hit = x < 0 if sign == "adverse" else x > 0
                        return {r_: D(k) for r_ in roles} if hit else None
                    key = "%s %s %s k=%s" % (feat, sign, "+".join(roles), k)
                    rr = {c: rule_eval([w for w in good
                                        if w["campaign"] == c], rule)
                          for c in camps}
                    acc[key] = rr
                    flag = "BOTH+" if all(v["d_settled"] > 0 and
                                          v["d_sum_worst"] >= 0
                                          for v in rr.values()) else ""
                    print("  %-46s %s %s" % (key, "  ".join(
                        "%s Δset %+.4f Δw %+.4f (%d+/%d-)" % (
                            c, v["d_settled"], v["d_sum_worst"],
                            v["win_better"], v["win_worse"])
                        for c, v in rr.items()), flag))
    # -- lock episodes: was a profitable lock subsequently destroyed? ---------
    print("\nLOCK EPISODES (fill takes a locked position below zero):")
    ep_rows = []
    for w in good:
        for e in lock_episodes(w):
            e.update(window=w["window"], campaign=w["campaign"],
                     settled=float(w["pnl"]), winner=w["pnl"] > 0)
            ep_rows.append(e)
    for grp, sel in (("winners", lambda e: e["winner"]),
                     ("losers", lambda e: not e["winner"])):
        es = [e for e in ep_rows if sel(e)]
        nw = len({(e["campaign"], e["window"]) for e in es})
        print("  %s: %d breaks in %d windows; re-locked %d; roles %s; "
              "median t %.0f s; median lock %+.4f -> %+.4f" % (
                  grp, len(es), nw, sum(e["relocked"] for e in es),
                  dict(collections.Counter(e["role"] for e in es)),
                  statistics.median(e["t"] for e in es) if es else 0,
                  statistics.median(e["lock"] for e in es) if es else 0,
                  statistics.median(e["after"] for e in es) if es else 0))
    print("  re-lock rate by time of the break:")
    for lo, hi in ((0, 60), (60, 120), (120, 180), (180, 240), (240, 300)):
        es = [e for e in ep_rows if lo <= e["t"] < hi]
        if es:
            print("    t %3d-%3d s: %2d breaks, re-locked %2d (%.0f%%), "
                  "windows ending positive %d" % (
                      lo, hi, len(es), sum(e["relocked"] for e in es),
                      100 * sum(e["relocked"] for e in es) / len(es),
                      sum(1 for e in es if e["winner"])))
    print("  rule: refuse lock-breaking fills from time T on (dip -> 0):")
    nb = {}
    for T in (0, 60, 120, 150, 180, 210, 240, 270, 999):
        out = {}
        for c in camps + ["winners", "losers"]:
            ws = [w for w in good if (w["campaign"] == c) or
                  (c == "winners" and w["pnl"] > 0) or
                  (c == "losers" and w["pnl"] < 0)]
            ds = dw = de = 0.0
            pos = neg = sk = 0
            for w in ws:
                b = S.replay(w["fills"], w["yes"], {}, coupled=False)
                x = no_break_after(w, T)
                d = float(x["settled"] - b["settled"])
                ds += d
                dw += float(x["worst"] - b["worst"])
                de += float(x["ev_mid"] - b["ev_mid"])
                pos += d > 1e-9
                neg += d < -1e-9
                sk += x["skipped"]
            out[c] = dict(d_settled=ds, d_sum_worst=dw, d_ev_mid=de,
                          better=pos, worse=neg, skipped=sk)
        nb[T] = out
        print("    T=%3d  " % T + "  ".join(
            "%s Δset %+.4f Δw %+.4f Δev %+.4f (%d+/%d-)" % (
                c, v["d_settled"], v["d_sum_worst"], v["d_ev_mid"],
                v["better"], v["worse"]) for c, v in out.items()))
    if a.json:
        def clean(o):
            if isinstance(o, dict):
                return {k: clean(v) for k, v in o.items()}
            if isinstance(o, (list, tuple)):
                return [clean(v) for v in o]
            if isinstance(o, D):
                return float(o)
            return o
        json.dump(clean({"rows": rows, "compare": cmp_, "entry_rules":
                         results, "uniform_entry": uni,
                         "accumulation": acc, "missing": missing,
                         "lock_episodes": ep_rows, "no_break_after": nb,
                         "entry_null": {"real": real, "null": null,
                                        "p": p_null}}),
                  open(a.json, "w"), indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
