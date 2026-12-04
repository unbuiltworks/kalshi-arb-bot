#!/usr/bin/env python3
"""Read-only audit of the BTC5m controller's DYNAMIC SIZING on live windows.

Every fill of every window is assigned the ROLE it played in the whole
position at the moment it filled (inventory before the fill, from our own
fills only):

  ENTRY        inventory flat
  SAME_SIDE    adds to the side already >= the other, at >= that side's avg
  AVG_DOWN     adds to the side already >= the other, BELOW its avg cost
  COMPLETION   adds to the lighter side, the part that closes the gap
  OPPOSITE     adds to the lighter side, the part BEYOND the gap (crossing)
and, as a cross-cut, REPLENISH: the order was placed <= 10 s after a fill on
the same side (the controller re-posting after being filled).

For each role it reports quantity, realized settlement edge (actual winner),
the edge vs the decision mid at the fill, and per-window consistency. It
then re-prices ALTERNATIVE QUANTITIES: each role's fills scaled by k, in
time order on the counterfactual inventory, clipped by the live caps (side
$0.30, unmatched $0.10, window worst-case loss $0.20, aggregate $0.55).
k > 1 is granted only to orders that FILLED IN FULL (a partially filled
order was liquidity-bound, so more size would not have filled), and only up
to 0.75 x the displayed depth at the decision. Maker fills: no fee (the
venue charged 0 on every order); taker fills at the 0.11 floor.

LABELS. Everything is a counterfactual on recorded fills and books. Scaling
holds the controller's later decisions fixed, which a different inventory
would have changed; it is a first-order sensitivity, not a replay result.
Nothing here is realized.

Usage: l5_btc5m_sizing_audit.py LOGS... --date 2026-12-04 --windows 1505-1700
       [--windows 1800-1955] [--json out.json]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import sys
from datetime import datetime
from decimal import Decimal as D
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l5_btc5m_opportunity_audit as A  # noqa: E402

ZERO, ONE = D(0), D(1)
CAPS = {"side": D("0.30"), "unmatched": D("0.10"), "window_loss": D("0.20"),
        "aggregate": D("0.55")}
ROLES = ("ENTRY", "SAME_SIDE", "AVG_DOWN", "COMPLETION", "OPPOSITE")
KS = (D("0"), D("0.5"), D("1"), D("1.5"), D("2"), D("3"))


def _ts(u: str) -> float:
    return datetime.fromisoformat(u).timestamp()


def _other(s: str) -> str:
    return "DOWN" if s == "UP" else "UP"


def _win_start(mkt: str) -> float:
    m = A.MRE.match(mkt)
    return datetime.fromisoformat("%sT%s:%s:00+00:00" % (
        m.group(1), m.group(2)[:2], m.group(2)[2:])).timestamp()


def _mid_at(st, t):
    """UP mid of the last step at or before window-time t (else first)."""
    best = None
    for b in st:
        if float(b.get("t_in_window_s") or 0) <= t:
            best = b
    b = best or (st[0] if st else {})
    bid, ask = A._d(b.get("bid")), A._d(b.get("ask"))
    return None if bid is None or ask is None else (bid + ask) / 2


def complete_from_report(mkt, st, fills, rep):
    """Add the fills the exported STEP lines missed, from the venue-
    confirmed SESSION_REPORT: per order, filled_qty beyond what the steps
    saw, at our limit price (maker fills print at the limit), timed at the
    venue's lastTransactTime. Returns (fills, n_added)."""
    seen = collections.defaultdict(D)
    for f in fills:
        seen[f["oid"]] += f["qty"]
    t0 = _win_start(mkt)
    added = 0
    for o in (rep or {}).get("orders") or []:
        oid = o.get("venue_order_id")
        fq = A._d(o.get("filled_qty")) or ZERO
        miss = fq - seen.get(oid, ZERO)
        if miss <= 0 or o.get("side") not in ("UP", "DOWN"):
            continue
        v = o.get("venue") or {}
        try:
            t = _ts(str(v.get("lastTransactTime")).replace("Z", "")[:26]
                    + "+00:00") - t0
        except Exception:
            continue
        fills.append({"side": o["side"], "qty": miss,
                      "px": A._d(o.get("price")), "oid": oid, "t": t,
                      "mid_up": _mid_at(st, t), "pl": None, "taker":
                      o.get("sent_post_only") is False, "order_full": True,
                      "from_report": True})
        added += 1
    fills.sort(key=lambda f: f["t"])
    return fills, added


def yes_from_book(st):
    """Winner from the last recorded book when no settlement value was
    logged: UP mid >= 0.85 -> UP, <= 0.15 -> DOWN, else None."""
    for b in reversed(st):
        bid, ask = A._d(b.get("bid")), A._d(b.get("ask"))
        if bid is None or ask is None:
            continue
        m = (bid + ask) / 2
        if m >= D("0.85"):
            return ONE
        if m <= D("0.15"):
            return ZERO
        return None
    return None


def window_fills(st: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Fills in time order with their order's placement record and the
    decision book of the step that reported them."""
    placed: Dict[str, Dict[str, Any]] = {}
    ordered: Dict[str, D] = collections.defaultdict(D)
    last_fill_t = {"UP": None, "DOWN": None}
    out, seen = [], set()
    for b in st:
        t = float(b.get("t_in_window_s") or 0)
        bid, ask = A._d(b.get("bid")), A._d(b.get("ask"))
        dd = b.get("depth_at_decision") or {}
        for f in b.get("fills") or []:
            try:
                s, q, p, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            except Exception:
                continue
            k = (oid, str(q), str(p))
            if k in seen or s not in ("UP", "DOWN"):
                continue
            seen.add(k)
            mid = None if bid is None or ask is None else (bid + ask) / 2
            out.append({"side": s, "qty": q, "px": p, "oid": oid, "t": t,
                        "mid_up": mid, "pl": placed.get(oid),
                        "taker": b.get("why") == "STRADDLE_COMPLETING_CROSS"
                        and (placed.get(oid) or {}).get("t") == t})
            last_fill_t[s] = t
        ps = (b.get("sizing") or {}).get("payoff_sizing") or {}
        for p in b.get("placed") or []:
            if not p or p[3] in placed:
                continue
            s = p[0]
            lf = last_fill_t.get(s)
            placed[p[3]] = {
                "t": t, "qty": D(str(p[2])), "px": D(str(p[1])),
                "path": ((ps.get(s) or {}).get("why") or "BASE").split(":")[0],
                "replenish": lf is not None and t - lf <= 10.0,
                "depth": A._d(dd.get("bid_shares" if s == "UP" else
                                     "ask_shares")),
                "why": b.get("why")}
            ordered[p[3]] += D(str(p[2]))
    filled = collections.defaultdict(D)
    for f in out:
        filled[f["oid"]] += f["qty"]
    for f in out:
        pl = f["pl"]
        f["order_full"] = bool(pl) and filled[f["oid"]] >= pl["qty"]
    return out


def split_roles(inv, f) -> List[tuple]:
    """[(role, qty)] for one fill against the inventory before it."""
    s, q, p = f["side"], f["qty"], f["px"]
    o = _other(s)
    if inv[s][0] == 0 and inv[o][0] == 0:
        return [("ENTRY", q)]
    if inv[s][0] >= inv[o][0]:
        avg = inv[s][1] / inv[s][0] if inv[s][0] else p
        return [("SAME_SIDE" if p >= avg else "AVG_DOWN", q)]
    gap = inv[o][0] - inv[s][0]
    if q <= gap:
        return [("COMPLETION", q)]
    return [("COMPLETION", gap), ("OPPOSITE", q - gap)]


def worst(inv) -> D:
    return min(A.payoffs(inv))


def fits(inv, s, q, k_px) -> D:
    """Largest part of q (0.01 grid) that keeps every live cap."""
    lo, hi = 0, int(q / D("0.01"))
    def ok(x):
        i2 = {a: [b[0], b[1]] for a, b in inv.items()}
        i2[s][0] += x
        i2[s][1] += x * k_px
        if i2[s][1] > CAPS["side"]:
            return False
        if i2["UP"][1] + i2["DOWN"][1] > CAPS["aggregate"]:
            return False
        h = "UP" if i2["UP"][0] >= i2["DOWN"][0] else "DOWN"
        un = i2[h][0] - i2[_other(h)][0]
        if un > 0 and un * (i2[h][1] / i2[h][0]) > CAPS["unmatched"]:
            # only binding if this fill increased the unmatched leg
            h0 = "UP" if inv["UP"][0] >= inv["DOWN"][0] else "DOWN"
            un0 = inv[h0][0] - inv[_other(h0)][0]
            if un > un0:
                return False
        if worst(i2) < -CAPS["window_loss"]:
            return False
        return True
    while lo < hi:
        m = (lo + hi + 1) // 2
        if ok(D("0.01") * m):
            lo = m
        else:
            hi = m - 1
    return D("0.01") * lo


def replay(fills, yes, scale: Dict[str, D], coupled: bool = True
           ) -> Dict[str, D]:
    """Settled, EV-at-mid and worst of the window with role-scaled fills.

    COUPLED (default): the controller sizes the light side to the GAP
    (WIN_WIN / trajectory close the deficit), so a COMPLETION part is
    re-sized in proportion to the counterfactual gap at that moment --
    smaller entries mean smaller completions, larger extends mean larger
    ones (the latter only for an order that filled in full). Then the
    role's own k applies on top."""
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}  # actual (for roles)
    cf = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    ev = ZERO
    for f in fills:
        fee = (D("0.11") * f["px"] * (ONE - f["px"])) if f["taker"] else ZERO
        kpx = f["px"] + fee
        want = ZERO
        s_, o_ = f["side"], _other(f["side"])
        a_gap = inv[o_][0] - inv[s_][0]
        c_gap = max(cf[o_][0] - cf[s_][0], ZERO)
        for role, q in split_roles(inv, f):
            k = scale.get(role, ONE)
            if f["pl"] and f["pl"].get("replenish"):
                #: REPLENISH is a cross-cut tag, applied on top of the role
                k = k * scale.get("REPLENISH", ONE)
            if coupled and role == "COMPLETION" and a_gap > 0:
                k = k * (c_gap / a_gap)
            if k > ONE and not f["order_full"]:
                k = ONE
            x = q * k
            if k > ONE and f["pl"] and f["pl"]["depth"] is not None:
                x = min(x, q + f["pl"]["depth"] * D("0.75"))
            want += x
        inv[f["side"]][0] += f["qty"]
        inv[f["side"]][1] += f["qty"] * kpx
        if want > f["qty"]:
            base = fits(cf, f["side"], f["qty"], kpx)
            extra = fits({a: [b[0] + (base if a == f["side"] else 0),
                              b[1] + (base * kpx if a == f["side"] else 0)]
                          for a, b in cf.items()}, f["side"],
                         want - f["qty"], kpx) if base == f["qty"] else ZERO
            x = base + extra
        else:
            x = A.floor_q(want) if want > 0 else ZERO
        cf[f["side"]][0] += x
        cf[f["side"]][1] += x * kpx
        if f["mid_up"] is not None:
            m = f["mid_up"] if f["side"] == "UP" else ONE - f["mid_up"]
            ev += x * (m - kpx)
    pu, pd = A.payoffs(cf)
    return {"settled": pu if yes == 1 else pd, "worst": min(pu, pd),
            "ev_mid": ev, "cost": cf["UP"][1] + cf["DOWN"][1]}


def campaign(steps, reps, settle, date, span, pnl_over=None):
    wins = []
    for mk, st in sorted(steps.items()):
        if not A.in_windows(mk, [span], date):
            continue
        se = settle.get(mk) or {}
        pnl = se.get("pnl") if se.get("pnl") is not None else se.get("mid_pnl")
        if pnl_over and pnl_over.get(mk[-5:]) is not None:
            #: the campaign-metrics settled figure, which carries the venue
            #: restatement of rows first booked at the $1 bound
            pnl = pnl_over[mk[-5:]]
        fills, added = complete_from_report(mk, st, window_fills(st),
                                            reps.get(mk))
        yes, ysrc = se.get("yes"), "LIVE_SETTLED"
        if yes is None and pnl is not None:
            inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
            for f in fills:
                inv[f["side"]][0] += f["qty"]
                inv[f["side"]][1] += f["qty"] * f["px"]
            pu, pd = A.payoffs(inv)
            mu, md = abs(pu - pnl) <= D("0.0001"), abs(pd - pnl) <= D("0.0001")
            yes, ysrc = (ONE, "PNL_MATCH") if mu and not md else (
                (ZERO, "PNL_MATCH") if md and not mu else (None, None))
        if yes is None:
            yes, ysrc = yes_from_book(st), "LAST_BOOK"
        wins.append({"window": mk[-5:], "yes": yes, "pnl": pnl,
                     "fills": fills, "added": added, "yes_src": ysrc})
    return wins


def role_table(wins):
    agg = collections.defaultdict(lambda: collections.defaultdict(D))
    perw = collections.defaultdict(lambda: collections.defaultdict(D))
    for w in wins:
        if w["yes"] is None:
            continue
        inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
        for f in w["fills"]:
            val = w["yes"] if f["side"] == "UP" else ONE - w["yes"]
            m = None if f["mid_up"] is None else (
                f["mid_up"] if f["side"] == "UP" else ONE - f["mid_up"])
            tags = []
            for role, q in split_roles(inv, f):
                tags.append((role, q))
            if f["pl"] and f["pl"]["replenish"]:
                tags.append(("REPLENISH*", f["qty"]))
            for role, q in tags:
                a = agg[role]
                a["fills"] += 1
                a["qty"] += q
                a["cost"] += q * f["px"]
                a["settle_edge"] += q * (val - f["px"])
                if m is not None:
                    a["edge_mid"] += q * (m - f["px"])
                perw[role][w["window"]] += q * (val - f["px"])
            inv[f["side"]][0] += f["qty"]
            inv[f["side"]][1] += f["qty"] * f["px"]
    return agg, perw


def boot(perw_role: Dict[str, D], n=4000, seed=7):
    v = [float(x) for x in perw_role.values()]
    if not v:
        return None
    rnd = random.Random(seed)
    tot = sorted(sum(rnd.choice(v) for _ in v) for _ in range(n))
    return round(tot[int(0.05 * n)], 4), round(tot[int(0.95 * n)], 4)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--date", required=True)
    ap.add_argument("--windows", action="append", required=True)
    ap.add_argument("--settled", action="append", default=[],
                    help="campaign-metrics json(s) whose per-window "
                         "settled_net_usd overrides the log figure")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    over = {}
    for pth in a.settled:
        for w in json.load(open(pth)).get("windows") or []:
            if w.get("settled_net_usd") is not None:
                over[w["window"]] = D(str(w["settled_net_usd"]))
    steps, reps, settle = A.load(a.logs)
    report = {}
    for sp in a.windows:
        lo, hi = sp.replace("z", "").split("-")
        wins = campaign(steps, reps, settle, a.date, (lo, hi), over)
        ok = []
        dropped = []
        for w in wins:
            if w["yes"] is None or w["pnl"] is None:
                dropped.append(w["window"])
                continue
            r0 = replay(w["fills"], w["yes"], {}, coupled=False)["settled"]
            if abs(r0 - w["pnl"]) > D("0.0001"):
                dropped.append(w["window"])
                continue
            ok.append(w)
        agg, perw = role_table(ok)
        roles = {}
        print(f"\n== {lo}-{hi}: {len(ok)}/{len(wins)} windows whose fills "
              f"reproduce the settled result (dropped {dropped}); fills "
              f"added from SESSION_REPORT: "
              f"{sum(w['added'] for w in wins)}; winner sources "
              f"{dict(collections.Counter(w['yes_src'] for w in ok))}")
        print("role         fills   qty   avgpx  settle_edge  /sh     "
              "edge_vs_mid  win+/win-  90%CI(window bootstrap)")
        for r in ROLES + ("REPLENISH*",):
            x = agg.get(r)
            if not x:
                continue
            pw = perw[r]
            pos = sum(1 for v in pw.values() if v > 0)
            neg = sum(1 for v in pw.values() if v < 0)
            ci = boot(pw)
            roles[r] = {k: str(round(v, 6)) for k, v in x.items()}
            roles[r].update(win_pos=pos, win_neg=neg, ci90=ci)
            print(f"{r:12s} {int(x['fills']):5d} {x['qty']:6.2f} "
                  f"{x['cost']/x['qty']:.4f} {x['settle_edge']:+.4f}    "
                  f"{x['settle_edge']/x['qty']:+.4f} {x['edge_mid']:+.4f}"
                  f"      {pos:2d}/{neg:2d}     {ci}")
        base = [replay(w["fills"], w["yes"], {}) for w in ok]
        b_set = sum(x["settled"] for x in base)
        b_ev = sum(x["ev_mid"] for x in base)
        b_w = sum(x["worst"] for x in base)
        print(f"baseline(recomputed): settled {b_set:+.4f} ev_mid "
              f"{b_ev:+.4f} sum_worst {b_w:+.4f} "
              f"min_worst {min(x['worst'] for x in base):+.4f}")
        alts = {}
        print("alternative qty  (Δ vs baseline; k applied to one role)")
        print("role        k     Δsettled   Δev_mid   Δsum_worst  min_worst "
              " Δsettled_losing_windows")
        losing = [i for i, w in enumerate(ok) if base[i]["settled"] < 0]
        for r in ROLES + ("REPLENISH",):
            for k in KS:
                if k == ONE:
                    continue
                res = [replay(w["fills"], w["yes"], {r: k}) for w in ok]
                ds = sum(x["settled"] for x in res) - b_set
                de = sum(x["ev_mid"] for x in res) - b_ev
                dw = sum(x["worst"] for x in res) - b_w
                mw = min(x["worst"] for x in res)
                dl = sum(res[i]["settled"] - base[i]["settled"]
                         for i in losing)
                alts["%s@%s" % (r, k)] = {
                    "d_settled": str(round(ds, 6)), "d_ev_mid": str(round(de, 6)),
                    "d_sum_worst": str(round(dw, 6)), "min_worst": str(mw),
                    "d_settled_losing": str(round(dl, 6))}
                print(f"{r:11s} {str(k):4s} {ds:+.4f}    {de:+.4f}   "
                      f"{dw:+.4f}    {mw:+.4f}    {dl:+.4f}")
        report[f"{lo}-{hi}"] = {"roles": roles, "alternatives": alts,
                                "baseline": {"settled": str(b_set),
                                             "ev_mid": str(b_ev),
                                             "sum_worst": str(b_w)},
                                "windows": len(ok), "dropped": dropped}
    if a.json:
        json.dump(report, open(a.json, "w"), indent=1, default=str)
    return 0




# ------------------------------------------------------------------ MISSED
#: Orders the controller did NOT place. At every step where a side got no
#: order and its recorded refusal is one of these, a counterfactual MAKER
#: buy rests at that side's own best bid (UP = bid, DOWN = 1 - ask) for the
#: live clip ($0.05 / price), clipped by the live caps on the inventory as
#: it then stood (actual fills plus earlier counterfactual fills). It fills
#: only if, within 30 s and before t=270 s, that side's own ASK reaches the
#: price: an offer at or below our bid cannot coexist with it, so the level
#: -- and an order of our size, tiny against the displayed depth -- traded.
#: One counterfactual order per side at a time. Settled at the actual winner.
CLIP = D("0.05")


def missed(st, fills, yes, reasons=None):
    by = collections.defaultdict(lambda: collections.defaultdict(D))
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    extra = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    fi = 0
    pend = {"UP": None, "DOWN": None}
    fills = sorted(fills, key=lambda f: f["t"])
    for b in st:
        t = float(b.get("t_in_window_s") or 0)
        while fi < len(fills) and fills[fi]["t"] <= t:
            f = fills[fi]
            inv[f["side"]][0] += f["qty"]
            inv[f["side"]][1] += f["qty"] * f["px"]
            fi += 1
        bid, ask = A._d(b.get("bid")), A._d(b.get("ask"))
        if bid is None or ask is None:
            continue
        own_bid = {"UP": bid, "DOWN": ONE - ask}
        own_ask = {"UP": ask, "DOWN": ONE - bid}
        both = {s: [inv[s][0] + extra[s][0], inv[s][1] + extra[s][1]]
                for s in inv}
        for s in ("UP", "DOWN"):
            p = pend[s]
            if p is None:
                continue
            if t > p["t"] + 30 or t > 270:
                pend[s] = None
            elif own_ask[s] <= p["px"]:
                q = fits(both, s, p["qty"], p["px"])
                if q > 0:
                    role = split_roles(both, {"side": s, "qty": q,
                                              "px": p["px"]})[-1][0]
                    val = yes if s == "UP" else ONE - yes
                    m = (bid + ask) / 2
                    m = m if s == "UP" else ONE - m
                    a = by[(p["why"], role)]
                    a["fills"] += 1
                    a["qty"] += q
                    a["settle_edge"] += q * (val - p["px"])
                    a["edge_mid"] += q * (m - p["px"])
                    extra[s][0] += q
                    extra[s][1] += q * p["px"]
                    both[s][0] += q
                    both[s][1] += q * p["px"]
                pend[s] = None
        if t > 240:
            continue
        sr = (b.get("sizing") or {}).get("side_refusals") or {}
        placed = {p[0] for p in b.get("placed") or [] if p}
        for s in ("UP", "DOWN"):
            why = sr.get(s)
            if s in placed or not why or pend[s] is not None:
                continue
            why = str(why).split(":")[0] if not str(why).startswith(
                "PAYOFF_NO_QUANTITY") else ":".join(str(why).split(":")[:3])
            if reasons and why not in reasons:
                continue
            px = own_bid[s]
            if not (D("0.02") <= px <= D("0.97")):
                continue
            pend[s] = {"px": px, "qty": A.floor_q(CLIP / px), "t": t,
                       "why": why}
    pu, pd = A.payoffs(inv)
    both = {s: [inv[s][0] + extra[s][0], inv[s][1] + extra[s][1]] for s in inv}
    qu, qd = A.payoffs(both)
    return by, {"settled": (qu if yes == 1 else qd) - (pu if yes == 1 else pd),
                "worst": min(qu, qd) - min(pu, pd)}


def missed_main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--date", required=True)
    ap.add_argument("--windows", action="append", required=True)
    ap.add_argument("--settled", action="append", default=[])
    a = ap.parse_args(argv)
    over = {}
    for pth in a.settled:
        for w in json.load(open(pth)).get("windows") or []:
            if w.get("settled_net_usd") is not None:
                over[w["window"]] = D(str(w["settled_net_usd"]))
    steps, reps, settle = A.load(a.logs)
    for sp in a.windows:
        lo, hi = sp.replace("z", "").split("-")
        tot = collections.defaultdict(lambda: collections.defaultdict(D))
        win = collections.defaultdict(lambda: [0, 0])
        for w in campaign(steps, reps, settle, a.date, (lo, hi), over):
            if w["yes"] is None:
                continue
            st = steps["cpc-btc-updown-5m-%s-%s" % (a.date, w["window"])]
            by, _ = missed(st, w["fills"], w["yes"])
            for k, v in by.items():
                for kk, vv in v.items():
                    tot[k][kk] += vv
                win[k][0 if v["settle_edge"] > 0 else 1] += 1
        print(f"\n== MISSED (unplaced maker at own bid, clip $0.05) {lo}-{hi}")
        print("refusal / role at fill                     fills  qty   "
              "settle_edge  edge_vs_mid  win+/win-")
        for k, v in sorted(tot.items(), key=lambda kv: kv[1]["settle_edge"]):
            print(f"{k[0][:40]:40s} {k[1]:10s} {int(v['fills']):4d} "
                  f"{v['qty']:5.2f}  {v['settle_edge']:+.4f}     "
                  f"{v['edge_mid']:+.4f}      {win[k][0]}/{win[k][1]}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "missed":
        sys.exit(missed_main(sys.argv[2:]))
    sys.exit(main())
