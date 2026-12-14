"""Reconstruction of cpc-btc-updown-5m-2026-12-14-0320z (MODELED from public/ws-evidence logs; not realized).

Input: railql rows JSON (BTC5M_QUOTE, PMUS_LADDER_ROWS, PMUS_TRADE_ROWS, BTC5M_SETTLED) -- read-only file.
For each entry delay s: the first authenticated ladder at/after s (best bid/ask + depth per side), the arm D
seed (0.5/side, `ticks` below each side's touch; DOWN bid pd == UP ask 1 - pd), maker fill = a later venue
trade THROUGH our price (UP: a trade at px < our UP bid, or at it with dir sell; DOWN: a UP trade at
px > 1 - pd, or at it with dir buy), taker cost of both legs at the ask + fee 0.0695*p*(1-p) per share,
and settlement economics (one-sided risk when only one leg fills).

  python analysis/l5/btc5m/preopen/w0320_reconstruct.py logs_0320.json
"""
import json
import sys

S, WS, Q = "cpc-btc-updown-5m-2026-12-14-0320z", 1797218400, 0.5
TH = 0.0695


def fee(p):
    return TH * p * (1 - p)


def load(path):
    d = json.load(open(path))["rows"]["rows"]
    lad, tr, settled = [], [], None
    for _ts, _sv, m in d:
        k, _, b = m.partition(" ")
        try:
            j = json.loads(b)
        except ValueError:
            continue
        if k == "PMUS_LADDER_ROWS":
            lad += [dict(x, ti=x["t"] - WS) for x in j["markets"].get(S, []) if x.get("bid") and x.get("ask")]
        elif k == "PMUS_TRADE_ROWS":
            tr += [dict(x, ti=x["t"] - WS) for x in j["markets"].get(S, [])]
        elif k == "BTC5M_SETTLED" and j.get("slug") == S:
            settled = json.loads(j["settled"])
    lad.sort(key=lambda x: x["ti"])
    tr.sort(key=lambda x: x["ti"])
    up_won = settled is not None and settled[0] == "1"
    return lad, tr, up_won


def seed(lad, tr, up_won, s, ticks):
    bk = next((x for x in lad if x["ti"] >= s), None)
    if bk is None:
        return None
    b, a = float(bk["bid"]), float(bk["ask"])
    pu, pd = round(b - ticks * 0.01, 2), round((1 - a) - ticks * 0.01, 2)
    fu = fd = None
    for t in tr:
        if t["ti"] < bk["ti"] or t["ti"] > 270:
            continue
        px = float(t["px"])
        if fu is None and (px < pu or (px == pu and t["dir"] == "sell")):
            fu = t["ti"]
        if fd is None and (px > 1 - pd or (px == 1 - pd and t["dir"] == "buy")):
            fd = t["ti"]
    qu, qd = (Q if fu else 0), (Q if fd else 0)
    net = (qu if up_won else qd) - qu * pu - qd * pd
    dep = lambda lv: sum(float(z[1]) for z in lv[:3])  # noqa: E731
    return {"s": s, "book_t": round(bk["ti"], 2), "up_bid": b, "up_ask": a, "dn_bid": round(1 - a, 2),
            "dn_ask": round(1 - b, 2), "depth_up_bid3": round(dep(bk["bids"])), "depth_up_ask3": round(dep(bk["asks"])),
            "seed_up": pu, "seed_dn": pd, "fill_up_t": None if fu is None else round(fu, 1),
            "fill_dn_t": None if fd is None else round(fd, 1),
            "outcome": "pair" if fu and fd else "one-sided" if fu or fd else "none", "net": round(net, 4),
            "taker_pair_cost": round(a + (1 - b) + fee(a) + fee(1 - b), 4)}


def main(path):
    lad, tr, up_won = load(path)
    print("MODELED. %s settled %s. first ladder at t=%.2f s; %d ladder rows, %d trades." % (
        S, "UP" if up_won else "DOWN", lad[0]["ti"], len(lad), len(tr)))
    for ticks in (0, 5):
        print("\n### seed %d tick(s) below each touch, 0.5/side" % ticks)
        print("| entry s | book t | UP bid/ask | DOWN bid/ask | depth UP bid/ask (3 lvls) | seed UP/DOWN | UP fill t |"
              " DOWN fill t | outcome | settled net $ | taker pair cost (both asks + fees) |")
        print("|---|---|---|---|---|---|---|---|---|---|---|")
        for s in (0, 1, 2, 5, 10, 15):
            r = seed(lad, tr, up_won, s, ticks)
            print("| %(s)s | %(book_t)s | %(up_bid).2f/%(up_ask).2f | %(dn_bid).2f/%(dn_ask).2f | %(depth_up_bid3)s/"
                  "%(depth_up_ask3)s | %(seed_up).2f/%(seed_dn).2f | %(fill_up_t)s | %(fill_dn_t)s | %(outcome)s | "
                  "%(net)+.4f | %(taker_pair_cost).4f |" % r)


if __name__ == "__main__":
    main(sys.argv[1])
