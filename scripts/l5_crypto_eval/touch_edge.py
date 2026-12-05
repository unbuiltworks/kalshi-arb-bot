"""Maker edge at the touch, adverse selection per resting share-hour, and
size-dependent reward per resting share-hour, for every crypto series in the
public snapshot sample. RESEARCH ONLY: markouts are not P&L, rewards are
MODELLED (no crypto reward has ever been paid to us).

Framework follows reports/evidence/queue_position_20261205/README.md s.3-4
(hypothetical 1-share maker BUY at the touch on each side, FRONT / BACK
queue classes, abandon when the touch moves 2 ticks away or after 300 s,
edge = mid 60 s after the fill minus our price, AS = -sum(edge60) / resting
share-hours, 90% CIs bootstrapped), adapted to 12-30 s REST snapshots:

  placement  one per market per side every >= 30 s (as the tape study)
  FRONT      fills when the venue's traded count rises with the last print
             at or through our price, or the opposite touch reaches it
             (queue ahead = 0: an upper bound)
  BACK       fills only when cumulative traded count printed at or through
             our price exceeds the displayed size we joined behind, or the
             opposite touch goes strictly through our price (pessimistic;
             traded count is market-wide, so this still over-credits fills)
  DOWN side  a DOWN bid at 1 - ask is an UP offer at ask (single instrument)
  bootstrap  unit = (market, 10-minute block), 2,000 resamples

Rewards (src.pmus_crypto_rewards.assess, venue rule) at q shares a side at
the touch, so our share is NON-LINEAR in q (our size lengthens the walk to
Target Size and dilutes itself). $/resting share-hour = pool rate x share
x 3600 / (2q). Bases: CENTRAL = equal split across the programme's legs
(no crypto PAID calibration exists); UPPER = whole pool per leg x 0.365
(sports late-Nov calibration of that model; a transfer).

Capacity = shares a side we could rest without dominating the book:
min(10% of median touch size, 10% of mean 5-minute traded count), x the
median resting price, both sides.

AS upper bound where no fill occurred: one fill at -4 c over the sample's
resting share-hours (flow too thin to measure; not an estimate).

Usage: python3 touch_edge.py [EVIDENCE_DIR]
Output: EVIDENCE_DIR/touch_edge.json and a console table.
"""
from __future__ import annotations

import collections
import json
import os
import random
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(__file__))
import analyze as A  # noqa: E402  (loader, outcomes, programme lookup)
from src import pmus_crypto_rewards as CR  # noqa: E402

E = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    A.gw.REPO, "reports/evidence/crypto_opportunities_20261205")
A.D, A.OUT = E, E
TTL, MOVE, H = 300.0, 0.02, 60.0
SIZES = (1, 5, 25, 100)
CAL = 0.365
BTC5M_PRIOR = {"edge_c": -0.58, "ci90": [-1.80, 0.57]}


def place_orders(rs, we, outcome_up):
    """Hypothetical 1-share orders. Returns list of dicts per (order, class)."""
    out = []
    last_t = {"UP": -1e18, "DOWN": -1e18}
    for i, r in enumerate(rs):
        if r["t"] >= we - 2:
            break
        for side in ("UP", "DOWN"):
            if r["t"] - last_t[side] < 30:
                continue
            if side == "UP" and r["bid"] is None:
                continue
            if side == "DOWN" and r["ask"] is None:
                continue
            last_t[side] = r["t"]
            if side == "UP":
                px, q_ahead = r["bid"], r["b"][0][1]
            else:
                px, q_ahead = 1.0 - r["ask"], r["a"][0][1]   # DOWN price
            for cls in ("FRONT", "BACK"):
                o = sim(rs, i, side, px, q_ahead if cls == "BACK" else 0.0,
                        cls, we)
                o.update(side=side, cls=cls, px=px, t0=r["t"],
                         settled=(None if outcome_up is None else
                                  ((outcome_up if side == "UP" else 1 - outcome_up)
                                   - px)))
                out.append(o)
    return out


def sim(rs, i, side, px, q_ahead, cls, we):
    t0 = rs[i]["t"]
    cum = 0.0
    for j in range(i + 1, len(rs)):
        r, p = rs[j], rs[j - 1]
        if r["t"] > t0 + TTL or r["t"] >= we - 2:
            return {"fill": False, "rest_h": (min(t0 + TTL, we) - t0) / 3600}
        # UP-book view: an UP bid at px, or a DOWN bid = UP offer at 1 - px
        if side == "UP":
            touch_away = r["bid"] is not None and r["bid"] >= px + MOVE - 1e-9
            printed = (r["lp"] is not None and r["lp"] <= px + 1e-9)
            through_touch = r["ask"] is not None and r["ask"] <= px + 1e-9
            through_strict = r["ask"] is not None and r["ask"] < px - 1e-9
        else:
            off = 1.0 - px
            touch_away = r["ask"] is not None and r["ask"] <= off - MOVE + 1e-9
            printed = (r["lp"] is not None and r["lp"] >= off - 1e-9)
            through_touch = r["bid"] is not None and r["bid"] >= off - 1e-9
            through_strict = r["bid"] is not None and r["bid"] > off + 1e-9
        dv = (r["sh"] - p["sh"]) if (r["sh"] is not None and p["sh"] is not None) else 0.0
        if dv > 0 and printed:
            cum += dv
        if cls == "FRONT":
            hit = (dv > 0 and printed) or through_touch
        else:
            hit = cum > q_ahead + 1e-9 or through_strict
        if hit:
            m60 = A.mid_at(rs, j, r["t"] + H, 25)
            edge = None
            if m60 is not None and r["t"] + H < we - 2:
                edge = (m60 - px) if side == "UP" else ((1 - m60) - px)
            return {"fill": True, "rest_h": (r["t"] - t0) / 3600, "edge60": edge,
                    "tf": r["t"]}
        if touch_away:
            return {"fill": False, "rest_h": (r["t"] - t0) / 3600}
    return {"fill": False, "rest_h": (min(rs[-1]["t"], we) - t0) / 3600}


def boot(units, fn, n=2000, seed=7):
    keys = list(units)
    if len(keys) < 2:
        return None
    rnd = random.Random(seed)
    vals = []
    for _ in range(n):
        smp = [units[keys[rnd.randrange(len(keys))]] for _ in keys]
        v = fn([x for u in smp for x in u])
        if v is not None:
            vals.append(v)
    if len(vals) < 50:
        return None
    vals.sort()
    return [round(vals[int(0.05 * len(vals))], 4), round(vals[int(0.95 * len(vals)) - 1], 4)]


def edge_c(orders):
    e = [o["edge60"] for o in orders if o["fill"] and o.get("edge60") is not None]
    return 100 * sum(e) / len(e) if e else None


def as_per_sh(orders):
    rest = sum(o["rest_h"] for o in orders)
    e = [o["edge60"] for o in orders if o["fill"] and o.get("edge60") is not None]
    return (-sum(e) / rest) if rest > 0 and e else None


def settled_c(orders):
    s = [o["settled"] for o in orders if o["fill"] and o["settled"] is not None]
    return 100 * sum(s) / len(s) if s else None


def reward_curve(rs, prog, M):
    """$ per resting share-hour at q shares a side, CENTRAL and UPPER."""
    pool = float(prog.get("rewardPool") or 0)
    out = {}
    for q in SIZES:
        sh = []
        for r in rs:
            md = {"bids": [{"px": p, "qty": x} for p, x in r["b"]],
                  "offers": [{"px": p, "qty": x} for p, x in r["a"]]}
            qs = []
            if r["bid"] is not None:
                qs.append(("YES", r["bid"], q))
            if r["ask"] is not None:
                qs.append(("NO", 1 - r["ask"], q))
            sh.append(CR.assess(md, prog, A.TICK, quotes=qs)["share"] if qs else 0.0)
        share = sum(sh) / len(sh) if sh else 0.0
        per_sh_h_whole = share * pool / 86400 * 3600 / (2 * q)
        out[q] = {"share": round(share, 6),
                  "central": round(per_sh_h_whole / max(M, 1), 7),
                  "upper": round(per_sh_h_whole * CAL, 6)}
    return out


def main():
    rows, meta, oc, progs = A.load()
    by = collections.defaultdict(list)
    for slug, rs in rows.items():
        if rs:
            by[A.series_key(rs[0])].append(slug)
    res = {}
    for series, slugs in sorted(by.items()):
        orders, units = [], collections.defaultdict(list)
        touch, vol5, mids, rw = [], [], [], None
        settle_src = set()
        for slug in slugs:
            rs = rows[slug]
            o = oc.get(slug)
            ws, we = A.window_bounds(slug, o, rs)
            rs = [r for r in rs if r["t"] < we]
            if not rs:
                continue
            if o and o.get("index"):
                settle_src.add(o["index"])
            for x in place_orders(rs, we, A.up_outcome(o)):
                orders.append(x)
                units[(slug, int(x["t0"] // 600))].append(x)
            for r in rs:
                if r["bid"] is not None:
                    touch.append(r["b"][0][1])
                if r["ask"] is not None:
                    touch.append(r["a"][0][1])
                if r["mid"] is not None:
                    mids.append(r["mid"])
            for i in range(1, len(rs)):
                a, b = rs[i - 1], rs[i]
                if a["sh"] is not None and b["sh"] is not None and 0 < b["t"] - a["t"] <= 90:
                    vol5.append(max(0.0, b["sh"] - a["sh"]) / (b["t"] - a["t"]) * 300)
            prog, why = A.programme_for(slug, series, meta, progs)
            if prog and rw is None:
                rw = {"programme": {k: prog.get(k) for k in (
                    "programId", "rewardPool", "targetSize", "maxSpread",
                    "discountFactor", "period")},
                    "evidence": why, "verified_paid": False,
                    "M_sharing": A.m_sharing(prog.get("programId"), progs),
                    "rs": []}
            if prog and rw is not None:
                rw["rs"] += rs
        if rw:
            rw["curve"] = reward_curve(rw.pop("rs"), rw["programme"] | {
                "rewardPool": rw["programme"]["rewardPool"]}, rw["M_sharing"])
        cls_out = {}
        for cls in ("FRONT", "BACK"):
            os_ = [o for o in orders if o["cls"] == cls]
            u = {k: [o for o in v if o["cls"] == cls] for k, v in units.items()}
            n_f = sum(o["fill"] for o in os_)
            cls_out[cls] = {
                "orders": len(os_), "fills": n_f,
                "p_fill": round(n_f / len(os_), 3) if os_ else None,
                "edge60_c": None if edge_c(os_) is None else round(edge_c(os_), 2),
                "edge60_c_ci90": (lambda c: None if c is None else
                                  [round(100 * x / 100, 2) for x in c])(boot(u, edge_c)),
                "settled_c": None if settled_c(os_) is None else round(settled_c(os_), 2),
                "AS_usd_per_share_h": None if as_per_sh(os_) is None else round(as_per_sh(os_), 4),
                "AS_ci90": boot(u, as_per_sh),
                "rest_share_h": round(sum(o["rest_h"] for o in os_), 2),
                "AS_upper_if_no_fill": (round(0.04 / sum(o["rest_h"] for o in os_), 4)
                                        if os_ and sum(o["rest_h"] for o in os_) > 0
                                        else None)}
        mid = st.median(mids) if mids else None
        px_rest = st.median([o["px"] for o in orders]) if orders else None
        cap_sh = None
        if touch:
            cap_sh = 0.10 * st.median(touch)
            if vol5:
                cap_sh = min(cap_sh, 0.10 * (sum(vol5) / len(vol5)))
        res[series] = {"markets": len(slugs), "settlement_index": sorted(settle_src),
                       "classes": cls_out, "reward": rw,
                       "median_touch_size": st.median(touch) if touch else None,
                       "mean_traded_per_5min": round(sum(vol5) / len(vol5), 1) if vol5 else None,
                       "capacity_shares_per_side": None if cap_sh is None else round(cap_sh, 2),
                       "capacity_usd": None if cap_sh is None or px_rest is None
                       else round(2 * cap_sh * px_rest, 2),
                       "median_resting_px": px_rest, "median_mid": mid}
    json.dump({"label": "markouts are NOT P&L; rewards MODELLED, none paid; "
                        "REST-snapshot proxy of the tape queue study",
               "btc5m_live_prior": BTC5M_PRIOR, "series": res},
              open(os.path.join(E, "touch_edge.json"), "w"), indent=1)
    for s, r in res.items():
        f, b = r["classes"]["FRONT"], r["classes"]["BACK"]
        c = (r["reward"] or {}).get("curve") or {}
        print(f"{s:20s} pF={f['p_fill']} eF={f['edge60_c']}{f['edge60_c_ci90']} "
              f"pB={b['p_fill']} eB={b['edge60_c']}{b['edge60_c_ci90']} "
              f"AS_B={b['AS_usd_per_share_h']}{b['AS_ci90']} "
              f"R1c={c.get(1, {}).get('central')} R25c={c.get(25, {}).get('central')} "
              f"R1u={c.get(1, {}).get('upper')} cap$={r['capacity_usd']}")


if __name__ == "__main__":
    main()
