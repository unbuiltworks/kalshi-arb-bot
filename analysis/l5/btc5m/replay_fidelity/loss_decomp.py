#!/usr/bin/env python3
"""Where do the per-contract losses come from? OFFLINE.

Each acquired share is valued in isolation at settlement:
    v = qty * (1{share's side won} - price) - fee
Because settlement payoff is linear in holdings, the sum of v over a
window's fills equals that window's settled net exactly, so the
decomposition is additive (no allocation rule needed).
Role of each fill from the inventory BEFORE it:
  OPEN      inventory flat
  EXTEND    fill on the heavier side, or on either side when balanced
  COMPLETE  fill on the lighter side, up to the imbalance; any excess is
            counted as EXTEND (overshoot)
Buckets: favourite (price >= 0.50) / underdog, price, time in window,
whether the share's side won. Capital: price * qty held from acquisition
to the 300 s settlement; opportunity cost is reported as $-minutes tied up
and as net per $-hour (no hurdle rate is assumed).

Sources:
  LIVE      Friday fills.csv (venue-confirmed, venue fees) + settlement.csv
  OPENLOOP  the replay fill model on Friday's own orders (friday_fidelity.py,
            tt_ext maker fills at limit + taker at ask+1t with 0.11 p(1-p))
  REPLAY_*  held-out recorder-tape replay arms (ladder_taker.py fill_steps;
            fills aggregated per side per 10 s step; MODELED)
"""
import csv, json, os, sys
from collections import defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import friday_fidelity as FF                      # noqa: E402

BK = {"price": [(0, .2), (.2, .4), (.4, .6), (.6, .8), (.8, 1.01)],
      "time_s": [(0, 60), (60, 120), (120, 180), (180, 240), (240, 301)]}


def roles(fills):
    """fills: window-ordered dicts with side, qty, px, fee, t, won. Splits
    a COMPLETE that overshoots the imbalance into COMPLETE + EXTEND."""
    out, inv, cw = [], {"UP": 0.0, "DOWN": 0.0}, None
    for f in fills:
        if f["w"] != cw:
            inv, cw = {"UP": 0.0, "DOWN": 0.0}, f["w"]
        s, o = f["side"], "DOWN" if f["side"] == "UP" else "UP"
        q = f["q"]
        if inv[s] == 0 and inv[o] == 0:
            parts = [("OPEN", q)]
        elif inv[s] >= inv[o]:
            parts = [("EXTEND", q)]
        else:
            c = min(q, inv[o] - inv[s])
            parts = [("COMPLETE", c)] + ([("EXTEND", q - c)] if q - c > 1e-9 else [])
        for role, qq in parts:
            out.append(dict(f, q=qq, fee=f["fee"] * qq / q, role=role))
        inv[s] += q
    return out


def table(name, rows):
    P = []
    Q = sum(r["q"] for r in rows)
    V = sum(r["q"] * (r["won"] - r["px"]) - r["fee"] for r in rows)
    cap = sum(r["q"] * r["px"] * (300 - r["t"]) / 60 for r in rows)
    P.append(f"\n{name}: shares {Q:.2f}  net ${V:+.4f}  net/ct {V/Q:+.4f}  "
             f"capital ${sum(r['q']*r['px'] for r in rows):.2f}, ${cap:.1f}-min tied up, "
             f"net per $-hour {V/(cap/60):+.4f}")
    P.append(f"  {'dimension':10} {'bucket':12} {'shares':>7} {'share%':>6} {'net$':>9} {'net/ct':>8} "
             f"{'avg_px':>6} {'win%':>5} {'fees$':>7}")

    def emit(dim, key, keys):
        g = defaultdict(list)
        for r in rows:
            g[key(r)].append(r)
        for k in keys or sorted(g):
            rs = g.get(k, [])
            if not rs:
                continue
            q = sum(r["q"] for r in rs)
            v = sum(r["q"] * (r["won"] - r["px"]) - r["fee"] for r in rs)
            P.append(f"  {dim:10} {str(k):12} {q:7.2f} {q/Q:6.1%} {v:+9.4f} {v/q:+8.4f} "
                     f"{sum(r['q']*r['px'] for r in rs)/q:6.3f} {sum(r['q']*r['won'] for r in rs)/q:5.0%} "
                     f"{sum(r['fee'] for r in rs):7.4f}")
    bucket = lambda x, b: next(f"{lo:g}-{hi if hi <= 1 or hi < 300 else 300:g}" for lo, hi in b if lo <= x < hi)  # noqa: E731
    emit("role", lambda r: r["role"], ["OPEN", "EXTEND", "COMPLETE"])
    emit("fav/dog", lambda r: "FAV>=.5" if r["px"] >= .5 else "DOG<.5", None)
    emit("price", lambda r: bucket(r["px"], BK["price"]), None)
    emit("time_s", lambda r: bucket(r["t"], BK["time_s"]), [bucket(lo, BK["time_s"]) for lo, _ in BK["time_s"]])
    emit("side_won", lambda r: "WON" if r["won"] else "LOST", None)
    emit("role/won", lambda r: r["role"] + ("/W" if r["won"] else "/L"), None)
    emit("role/fav", lambda r: r["role"] + ("/FAV" if r["px"] >= .5 else "/DOG"), None)
    return "\n".join(P)


def live(d):
    win = {r["window"]: r["winner"] for r in csv.DictReader(open(f"{d}/settlement.csv"))}
    fs = sorted(csv.DictReader(open(f"{d}/fills.csv")), key=lambda r: (r["window"], float(r["t_fill_s"])))
    return [{"w": r["window"], "side": r["side"], "q": float(r["qty"]), "px": float(r["own_price"]),
             "fee": float(r["venue_fee"] or 0), "t": float(r["t_fill_s"]),
             "won": 1.0 if win[r["window"]] == r["side"] else 0.0, "liq": r["liquidity"]} for r in fs]


def openloop(d):
    rows, *_ = FF.main(d)
    out = []
    for r in rows:
        if r["cls"] == "TAKER":
            if r["live"] and "rp_px" in r:
                out.append({"w": r["w"], "side": r["side"], "q": r["q"], "px": r["rp_px"],
                            "fee": r["q"] * r["rp_fee"], "t": r["live_t"], "won": r["won"]})
        elif r["tt_ext"] is not None:
            out.append({"w": r["w"], "side": r["side"], "q": r["q"], "px": r["px"], "fee": 0.0,
                        "t": r["tt_ext"], "won": r["won"]})
    return sorted(out, key=lambda x: (x["w"], x["t"]))


def replay(js, arm):
    out = []
    for r in js["fill_steps"][arm]:
        q = float(r["qty"])
        out.append({"w": r["window"], "side": r["side"], "q": q, "px": float(r["cost"]) / q,
                    "fee": 0.0, "t": float(r["off"]), "won": 1.0 if r["winner"] == r["side"] else 0.0})
    tot = sum(float(x["qty"]) for x in js["window_totals"][arm])
    net = sum(float(x["net"]) for x in js["window_totals"][arm])
    return sorted(out, key=lambda x: (x["w"], x["t"])), tot, net


if __name__ == "__main__":
    d, jf = sys.argv[1], sys.argv[2]
    print(table("LIVE Friday (venue fills, venue fees)", roles(live(d))))
    lv = roles(live(d))
    print(table("LIVE Friday, MAKER fills only", [r for r in lv if r["liq"] == "MAKER"]))
    print(table("OPEN-LOOP replay fill model on Friday orders (MODELED)", roles(openloop(d))))
    js = json.load(open(jf))
    for arm in ("C_MAKER_ONLY", "C", "A"):
        rs, tot, net = replay(js, arm)
        print(table(f"REPLAY held-out arm {arm} (MODELED; fee folded into price)", roles(rs)))
        print(f"  coverage: step-diff shares {sum(r['q'] for r in rs):.2f} of {tot:.2f} "
              f"window total; window-total net ${net:+.4f}")
